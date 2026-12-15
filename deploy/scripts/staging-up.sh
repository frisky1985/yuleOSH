#!/usr/bin/env bash
# =============================================================================
# yuleOSH — Staging 一键部署脚本（幂等）
# =============================================================================
# 用法:
#   deploy/scripts/staging-up.sh up           # 预检 → 证书 → 拉镜像 → up → 健康验证（默认）
#   deploy/scripts/staging-up.sh cert         # 仅签发/确认证书
#   deploy/scripts/staging-up.sh verify       # 仅健康检查
#   deploy/scripts/staging-up.sh reload       # reload nginx（续期后用）
#   deploy/scripts/staging-up.sh logs [svc]   # 跟踪日志
#   deploy/scripts/staging-up.sh down         # 停止并移除容器
#
# 选项:
#   --test-cert     首次签证书时用 Let's Encrypt 测试环境（避免触发限流）
#   --no-update     up 时不执行 git pull（默认会 fast-forward 拉取最新 main）
#   --skip-cert     up 时跳过证书签发/确认（证书已存在且不想动时用）
#   -h, --help      显示帮助
#
# 前置: deploy/.env.staging 已从 .env.staging.example 复制并填好（含 RDS、JWT、
#       ACR 拉取凭据 REGISTRY_USERNAME / REGISTRY_PASSWORD 等）。该文件已被
#       .gitignore 忽略，不会进版本库。
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$REPO_ROOT"

ENV_FILE="$REPO_ROOT/deploy/.env.staging"
COMPOSE_FILE="$REPO_ROOT/deploy/docker-compose.staging.yml"
SSL_DIR="$REPO_ROOT/deploy/ssl"

# ── 输出工具 ──────────────────────────────────────────────────────────────────
c_reset=$'\033[0m'; c_green=$'\033[32m'; c_yellow=$'\033[33m'; c_red=$'\033[31m'; c_cyan=$'\033[36m'
log()  { printf '%s[yuleosh-staging]%s %s\n' "$c_cyan" "$c_reset" "$*"; }
ok()   { printf '%s[yuleosh-staging] ✓%s %s\n' "$c_green" "$c_reset" "$*"; }
warn() { printf '%s[yuleosh-staging] !%s %s\n' "$c_yellow" "$c_reset" "$*" >&2; }
die()  { printf '%s[yuleosh-staging] ✗%s %s\n' "$c_red" "$c_reset" "$*" >&2; exit 1; }

usage() { sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0; }

# ── 加载并校验环境变量 ─────────────────────────────────────────────────────────
load_env() {
  [ -f "$ENV_FILE" ] || die "未找到 $ENV_FILE —— 请先执行: cp deploy/.env.staging.example deploy/.env.staging 并填值"
  set -a
  # 受控的用户自有 env 文件（路径动态，shellcheck 无法静态跟随）
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a

  : "${DOMAIN:?DOMAIN 未设置（在 $ENV_FILE 中）}"
  : "${IMAGE_PREFIX:?IMAGE_PREFIX 未设置（在 $ENV_FILE 中）}"
  : "${STAGING_PG_HOST:?STAGING_PG_HOST 未设置}"
  : "${STAGING_PG_PASSWORD:?STAGING_PG_PASSWORD 未设置}"
  : "${YULEOSH_JWT_SECRET:?YULEOSH_JWT_SECRET 未设置（openssl rand -hex 32 生成）}"

  # 推断 ACR 仓库地址（IMAGE_PREFIX = <registry>/<namespace>）
  REGISTRY_HOST="${IMAGE_PREFIX%%/*}"
  export DOMAIN IMAGE_PREFIX REGISTRY_HOST
}

compose() { docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"; }

# ── 预检 ─────────────────────────────────────────────────────────────────────
preflight() {
  log "预检…"
  command -v docker >/dev/null || die "未安装 docker"
  docker compose version >/dev/null 2>&1 || die "未安装 docker compose 插件"
  [ -f "$COMPOSE_FILE" ] || die "未找到 $COMPOSE_FILE"

  # 端口 80/443 占用提示（证书存在则 nginx 占用 80 属正常）
  if [ ! -f "$SSL_DIR/live/$DOMAIN/fullchain.pem" ]; then
    if command -v ss >/dev/null 2>&1 && ss -ltn 2>/dev/null | grep -qE ':80\b'; then
      die "80 端口被占用，无法用 certbot standalone 首次签发证书。请先停掉占用进程，或先手动签发后置 --skip-cert。"
    fi
  fi

  # DNS 解析提示（不阻塞，仅告警）
  if command -v getent >/dev/null 2>&1; then
    if ! getent hosts "$DOMAIN" >/dev/null 2>&1; then
      warn "DNS 无法解析 $DOMAIN —— 请确认 A 记录已指向本 ECS 公网 IP，否则证书签发与访问都会失败。"
    fi
  fi
  ok "预检通过"
}

# ── 首次签发证书（幂等：已存在则跳过）─────────────────────────────────────────
issue_cert() {
  local cert="$SSL_DIR/live/$DOMAIN/fullchain.pem"
  if [ -f "$cert" ]; then
    ok "证书已存在: $cert（跳过签发，续期由 compose certbot 服务每 12h 处理）"
    return 0
  fi
  if [ -z "${CERT_EMAIL:-}" ]; then die "CERT_EMAIL 未设置（Let's Encrypt 通知邮箱，在 .env.staging 中配置）"; fi
  mkdir -p "$SSL_DIR"
  log "首次签发 Let's Encrypt 证书（standalone，占用 80 端口）…"
  local staging_flag=""
  [ "${TEST_CERT:-0}" = "1" ] && staging_flag="--staging" && warn "使用 Let's Encrypt 测试环境（--test-cert），证书不被浏览器信任，仅用于联调。"
  # shellcheck disable=SC2086
  docker run --rm -p 80:80 \
    -v "$SSL_DIR:/etc/letsencrypt" \
    certbot/certbot certonly --standalone \
    $staging_flag \
    -d "$DOMAIN" -m "$CERT_EMAIL" --agree-tos --non-interactive
  [ -f "$cert" ] || die "证书签发后未找到 $cert"
  ok "证书签发完成: $cert"
}

# ── ACR 登录（凭据来自 .env.staging，未配置则假设已登录）──────────────────────
registry_login() {
  if [ -n "${REGISTRY_USERNAME:-}" ] && [ -n "${REGISTRY_PASSWORD:-}" ]; then
    log "登录镜像仓库 $REGISTRY_HOST …"
    printf '%s' "$REGISTRY_PASSWORD" | docker login "$REGISTRY_HOST" -u "$REGISTRY_USERNAME" --password-stdin
    ok "已登录 $REGISTRY_HOST"
  else
    warn "未配置 REGISTRY_USERNAME/REGISTRY_PASSWORD（.env.staging）—— 假设 ECS 已 docker login，拉取失败请先登录或在 .env.staging 填凭据。"
  fi
}

# ── 更新代码（幂等 fast-forward）─────────────────────────────────────────────
update_repo() {
  if [ "${NO_UPDATE:-0}" = "1" ]; then return 0; fi
  if [ -d "$REPO_ROOT/.git" ]; then
    log "拉取最新 main（git pull --ff-only）…"
    git -C "$REPO_ROOT" pull --ff-only origin main || warn "git pull 失败（可能有本地改动）—— 继续使用当前代码。"
  else
    warn "未检测到 .git 目录（非 clone 部署？）—— 跳过代码更新。"
  fi
}

# ── 拉镜像 + 起服务 ───────────────────────────────────────────────────────────
do_up() {
  log "拉取最新镜像（pull_policy: always）…"
  compose pull
  log "启动服务…"
  compose up -d
  ok "服务已启动，见 compose ps:"
  compose ps
}

# ── 健康验证 ─────────────────────────────────────────────────────────────────
verify() {
  log "健康验证（最多 90s）…"
  local url="https://${DOMAIN}/api/health"
  local i
  for i in $(seq 1 30); do
    local code
    code="$(curl -k -s -o /dev/null -w '%{http_code}' --max-time 8 "$url" 2>/dev/null || echo 000)"
    if [ "$code" = "200" ]; then
      ok "健康检查通过: $url → 200"
      # 顺带确认后端迁移版本
      local mig
      mig="$(compose logs yuleosh 2>/dev/null | grep -oE 'migration_version=[0-9]+' | tail -1 || true)"
      [ -n "$mig" ] && ok "后端日志: $mig"
      return 0
    fi
    log "  等待中… ($i/30) HTTP $code"
    sleep 3
  done
  compose ps
  die "健康检查超时: $url 未返回 200。请查看: compose logs yuleosh / frontend / nginx"
}

reload_nginx() { compose exec -T nginx nginx -s reload && ok "nginx 已 reload"; }

# ── 子命令 ───────────────────────────────────────────────────────────────────
cmd_up() {
  load_env
  preflight
  [ "${SKIP_CERT:-0}" = "1" ] || issue_cert
  registry_login
  update_repo
  do_up
  verify
  ok "部署完成 ✅  https://${DOMAIN}"
}
cmd_cert()   { load_env; preflight; issue_cert; }
cmd_verify() { load_env; verify; }
cmd_reload() { load_env; reload_nginx; }
cmd_logs() {
  load_env
  if [ -n "${SERVICE:-}" ]; then compose logs -f "$SERVICE"; else compose logs -f; fi
}
cmd_down() { load_env; compose down; ok "已停止 staging 服务（数据卷保留）"; }

# ── 参数解析 ─────────────────────────────────────────────────────────────────
TEST_CERT=0; NO_UPDATE=0; SKIP_CERT=0
SUBCOMMAND="up"
SERVICE=""

while [ $# -gt 0 ]; do
  case "$1" in
    up|cert|verify|reload|logs|down) SUBCOMMAND="$1"; shift ;;
    --test-cert) TEST_CERT=1; shift ;;
    --no-update) NO_UPDATE=1; shift ;;
    --skip-cert) SKIP_CERT=1; shift ;;
    -h|--help) usage ;;
    *)
      # logs 子命令可带一个服务名参数（如：logs yuleosh）
      if [ "$SUBCOMMAND" = "logs" ] && [ -z "$SERVICE" ]; then
        SERVICE="$1"; shift
      else
        die "未知参数: $1 （用 -h 查看帮助）"
      fi
      ;;
  esac
done

case "$SUBCOMMAND" in
  up)     cmd_up ;;
  cert)   cmd_cert ;;
  verify) cmd_verify ;;
  reload) cmd_reload ;;
  logs)   cmd_logs ;;
  down)   cmd_down ;;
  *)      usage ;;
esac
