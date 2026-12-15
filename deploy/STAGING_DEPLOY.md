# yuleOSH Staging 部署手册

Staging 用于在类生产环境验证 `main` 分支最新镜像与数据库迁移，与生产的关键差异：
**直连阿里云托管 RDS**（无本地 PG 容器）、**只拉取 CI 推送的镜像**（无 `build:`）、
`YULEOSH_ENV=staging`。编排文件见 [docker-compose.staging.yml](./docker-compose.staging.yml)。

## 0. 前置条件

- [ ] CI/CD 流水线 [`.github/workflows/deploy-images.yml`](../.github/workflows/deploy-images.yml)
      已在 GitHub 配置 `REGISTRY_USERNAME` / `REGISTRY_PASSWORD`（默认 Docker Hub，
      即 `frisky1985` 的 access token），且 `main` 推送后镜像
      `frisky1985/yuleosh:latest` 与 `frisky1985/yuleosh-frontend:latest` 已存在。
- [ ] 已创建阿里云 RDS PostgreSQL 16 实例（地域建议华东1/2，与 ECS 同 VPC 内网访问）。
- [ ] RDS 白名单已放通 staging ECS 的内网 IP。
- [ ] ECS 已安装 Docker + Compose 插件，并 clone 仓库到 `/opt/yuleosh`。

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
vim deploy/.env.staging
```

`deploy/.env.staging` 已被 `.gitignore` 忽略，切勿提交。

## 3. 部署与验证

```bash
cd /opt/yuleosh
docker compose --env-file deploy/.env.staging \
  -f deploy/docker-compose.staging.yml up -d

# 确认迁移完成、服务健康
docker compose --env-file deploy/.env.staging -f deploy/docker-compose.staging.yml logs -f yuleosh
curl -k https://staging.yuleosh.io/api/health
```

预期：后端日志出现迁移至 `migration_version=19`、`/api/health` 返回 200。

## 4. 前端 API 地址说明（重要）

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
