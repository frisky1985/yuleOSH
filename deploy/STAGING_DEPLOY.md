# yuleOSH Staging 部署手册

Staging 用于在类生产环境验证 `main` 分支最新镜像与数据库迁移，与生产的关键差异：
**直连阿里云托管 RDS**（无本地 PG 容器）、**只拉取 CI 推送的镜像**（无 `build:`）、
`YULEOSH_ENV=staging`。编排文件见 [docker-compose.staging.yml](./docker-compose.staging.yml)。

## 0. 前置条件

- [ ] 已准备阿里云 ACR：创建命名空间 `yuleosh`、仓库 `yuleosh` / `yuleosh-frontend`，
      并在「访问凭证」设置固定密码。
- [ ] CI/CD 流水线 [`.github/workflows/deploy-images.yml`](../.github/workflows/deploy-images.yml)
      已在 GitHub 配置 `REGISTRY_USERNAME` / `REGISTRY_PASSWORD`（**ACR 访问凭证**，
      不是阿里云 AK/SK），且 `main` 推送后镜像
      `registry.cn-hangzhou.aliyuncs.com/yuleosh/yuleosh:latest` 与
      `.../yuleosh-frontend:latest` 已存在。
      > 仓库地址与命名空间可用仓库 Variable `REGISTRY` / `IMAGE_NAMESPACE` 覆盖，
      > 默认即 `registry.cn-hangzhou.aliyuncs.com` / `yuleosh`。
- [ ] 已创建阿里云 RDS PostgreSQL 16 实例（地域建议华东1/2，与 ECS 同 VPC 内网访问）。
- [ ] RDS 白名单已放通 staging ECS 的内网 IP。
- [ ] ECS 已安装 Docker + Compose 插件，并 clone 仓库到 `/opt/yuleosh`。

## 0.1 ACR 拉取认证（部署侧）

流水线推送需要凭据，**ECS 拉取同样需要**（ACR 私有仓库不允许匿名 pull）。二选一：

```bash
# 方式 A：ECS 上登录一次（凭据写入 ~/.docker/config.json）
docker login registry.cn-hangzhou.aliyuncs.com -u <ACR用户名>
# 方式 B：ACR 企业版 + 同 VPC，在控制台开启「免密拉取」插件后无需登录
```

若把仓库设为**公开**，可匿名拉取，但生产不建议。

## 1. RDS 初始化（首次）

在 RDS 控制台创建数据库 `yuleosh_staging` 与账号 `yuleosh`（授予该库 owner 权限）。
**无需手动建表** —— 后端容器首次启动会自动执行幂等迁移（含 SEC-PK P3 的
`provider_secret_audit` 表与索引）。

> 迁移已在本地真实 PostgreSQL 16 上验证：全新库建到 v19、v18→v19 升级保留历史行、
> 审计表读写与 org 隔离正常。生产切换前同样会在真实 RDS 上自动完成迁移。

## 2. 配置环境变量

```bash
cd /opt/yuleosh
cp deploy/.env.staging.example deploy/.env.staging
# 编辑填入：RDS 连接、JWT secret（openssl rand -hex 32）、admin 密码等
# IMAGE_PREFIX 需与流水线 vars.REGISTRY + vars.IMAGE_NAMESPACE 拼出的前缀一致
vim deploy/.env.staging
```

`deploy/.env.staging` 已被 `.gitignore` 忽略，切勿提交。

关键变量：`DOMAIN`（nginx 用它做 server_name 与证书路径）、`IMAGE_PREFIX`（ACR 前缀）、
`STAGING_PG_*`（RDS 连接）、`YULEOSH_JWT_SECRET`（`openssl rand -hex 32`）。

## 3. 首次签发证书（必须在 `up -d` 之前）

nginx 启动时必须能读到证书，否则容器直接退出。首次用 certbot **standalone** 占 80 端口签发：

```bash
cd /opt/yuleosh
set -a; . deploy/.env.staging; set +a

docker run --rm -p 80:80 \
  -v "$PWD/deploy/ssl:/etc/letsencrypt" \
  certbot/certbot certonly --standalone \
  -d "$DOMAIN" -m "$CERT_EMAIL" --agree-tos --non-interactive
```

产物落在 `deploy/ssl/live/$DOMAIN/{fullchain.pem,privkey.pem}`，nginx 已按该路径读取。
续期由 compose 里的 `certbot` 服务（webroot 模式）每 12 小时自动执行。

> **续期后必须 reload nginx**，否则容器里仍是旧证书（certbot 容器无法直接操作 nginx）。
> 在宿主机加一条 cron 即可：
>
> ```bash
> # 每周一 03:00 reload 一次
> 0 3 * * 1 cd /opt/yuleosh && docker compose --env-file deploy/.env.staging \
>   -f deploy/docker-compose.staging.yml exec -T nginx nginx -s reload
> ```

> 若 80 端口已被占用（例如已有 nginx 在跑），先停掉再签发。
> 后续如改用 webroot 续期失败，可执行 `docker compose ... exec nginx nginx -s reload`。

## 4. 部署与验证

```bash
cd /opt/yuleosh
docker compose --env-file deploy/.env.staging \
  -f deploy/docker-compose.staging.yml up -d

# 确认迁移完成、服务健康
docker compose --env-file deploy/.env.staging -f deploy/docker-compose.staging.yml ps
docker compose --env-file deploy/.env.staging -f deploy/docker-compose.staging.yml logs -f yuleosh
curl -I https://staging.yuleosh.io/api/health
```

预期：`ps` 中 backend / frontend / nginx / certbot 均为 running；后端日志出现
`migration_version=19`；`/api/health` 返回 200。

## 4.1 nginx 配置机制（改动说明）

- 挂载的是 `/etc/nginx/templates/default.conf.template`，由 nginx 镜像启动时做 envsubst；
  `NGINX_ENVSUBST_FILTER=^DOMAIN$` 限定只替换 `DOMAIN`，不会误伤 `$host`、`$remote_addr`。
- 上游改为 compose 服务名：`proxy_pass` / upstream 指向 `yuleosh:8080`（不再用
  `backend`），staging 与 prod 服务名一致，换环境不会 502。
- 证书路径统一为 `/etc/nginx/ssl/live/${DOMAIN}/…`。

## 5. 前端 API 地址说明（重要）

Next.js 的 `NEXT_PUBLIC_API_BASE_URL` 在**镜像构建期**注入，无法在运行时改。
让 staging 前端浏览器调用指向 staging 后端：

- 在 GitHub 仓库 **Settings → Secrets and variables → Actions → Variables** 中设置
  `NEXT_PUBLIC_API_BASE_URL=https://staging.yuleosh.io`，然后触发一次镜像构建
  （推送到 main 或手动 `workflow_dispatch`）。
- 新镜像推送后，staging 重新拉取即可：
  ```bash
  docker compose --env-file deploy/.env.staging -f deploy/docker-compose.staging.yml pull
  docker compose --env-file deploy/.env.staging -f deploy/docker-compose.staging.yml up -d
  ```
- Nginx 已将同域 `/api/*` 反代到后端容器，因此即使 base URL 未单独配置，
  同域调用也能工作。

## 5. 回滚

把 `deploy/.env.staging` 中的 `YULEOSH_TAG` / `FRONTEND_TAG` 改成上一个可用版本
（如 `v3.12.1`），再 `pull && up -d`。镜像 tag 由流水线在打 `v*` tag 时产出。

## 6. 与生产的隔离

- 独立网络 `yuleosh_staging_net`、独立 volume、独立 RDS 库 `yuleosh_staging`。
- Staging 的 LLM key、Stripe key 必须使用测试/独立密钥，**切勿复用生产密钥**。
