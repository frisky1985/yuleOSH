# =============================================================================
# yuleOSH Frontend — Next.js static-export Dockerfile (multi-stage)
# =============================================================================
# next.config.ts uses `output: "export"`, so the build produces a static site
# in `out/`. This image serves that export with nginx on port 3000; the
# staging/prod nginx sidecar reverse-proxies to frontend:3000.
#
# Build:
#   docker build -t yuleosh-frontend:latest \
#     --build-arg NEXT_PUBLIC_API_BASE_URL=https://staging.yuleosh.io frontend/
# Run:
#   docker run -p 3000:3000 yuleosh-frontend:latest
# =============================================================================

# ── Stage 1: Dependencies ─────────────────────────────────────────────────────
# Install ALL dependencies (not --omit=dev): `next build` needs devDeps such as
# typescript / tailwind. The final image copies only the static `out/`, so the
# extra devDeps never bloat the runtime image.
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --prefer-offline --no-audit --no-fund

# ── Stage 2: Build the static export ──────────────────────────────────────────
FROM node:22-alpine AS builder
# The `build` chain calls `python3 scripts/inject-meta-csp.py` after next build.
RUN apk add --no-cache python3
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG NEXT_PUBLIC_API_BASE_URL
ENV NEXT_PUBLIC_API_BASE_URL=${NEXT_PUBLIC_API_BASE_URL:-https://yuleosh.io}
ENV NODE_ENV=production
# NOTE: we deliberately do NOT run `npm run build`, because that triggers the
# `prebuild` hook (`python3 ../scripts/gen_role_contract.py`), which needs the
# repo-root Python source (`../scripts` + `src/yuleosh`) — outside the frontend
# build context and unavailable in this image. Its generated artifact
# `src/lib/role-contract.generated.ts` is already committed to the repo, so we
# run the build chain directly: next build → inject CSP → mirror prefixed assets.
RUN npx next build && \
    python3 scripts/inject-meta-csp.py && \
    node scripts/mirror-prefix-assets.mjs

# ── Stage 3: Serve the static export with nginx on :3000 ──────────────────────
FROM nginx:1.27-alpine AS runner
COPY --from=builder /app/out /usr/share/nginx/html
# trailingSlash is enabled in next.config.ts; fall back to index.html for SPAs.
RUN printf 'server {\n\
 listen 3000;\n\
 server_name _;\n\
 root /usr/share/nginx/html;\n\
 index index.html;\n\
 location / {\n\
  try_files $uri $uri/ /index.html;\n\
 }\n\
}\n' > /etc/nginx/conf.d/default.conf
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:3000/ || exit 1
CMD ["nginx", "-g", "daemon off;"]
