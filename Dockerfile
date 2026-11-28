# syntax=docker/dockerfile:1

# ---- 阶段 1：构建管理端静态文件 ----
FROM node:22-slim AS admin-ui-build

WORKDIR /admin-ui

COPY admin-ui/package.json admin-ui/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY admin-ui/ ./
RUN npm run build


# ---- 阶段 2：安装 Node.js WAF 层依赖 ----
FROM node:22-slim AS node-proxy-deps

ARG NPM_REGISTRY=https://registry.npmmirror.com

WORKDIR /node-proxy

COPY node-proxy/package.json node-proxy/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund --registry="${NPM_REGISTRY}" \
    && npm cache clean --force


# ---- 阶段 3：单容器运行时（Node.js + 3 个 Python 代理 + Web 管理端） ----
FROM python:3.11-slim

LABEL maintainer="SLA-2API"
LABEL description="All-in-one AnyRouter proxy: Node WAF layer + Anthropic/OpenAI/Codex endpoints + admin console"

# Node.js 运行时（用于容器内的 WAF 代理层）
COPY --from=node:22-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node-proxy-deps /node-proxy/node_modules /app/node-proxy/node_modules

# 国内服务器默认走镜像源，可通过 --build-arg 覆盖
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    NODE_ENV=production \
    HOST=0.0.0.0 \
    RUN_MODE=all \
    NODE_PROXY_HOST=127.0.0.1 \
    NODE_PROXY_PORT=4000 \
    PORT=9998 \
    OPENAI_PROXY_PORT=9999 \
    CODEX_PROXY_PORT=9996 \
    NODE_PROXY_URL=http://127.0.0.1:4000 \
    ENV_FILE_PATH=/app/config/.env

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i "${PIP_INDEX_URL}"

COPY node-proxy/package.json /app/node-proxy/package.json
COPY node-proxy/server.mjs /app/node-proxy/server.mjs
COPY anyrouter2anthropic.py anyrouter2openai.py codex_anyrouter_proxy.py model_catalog.py /app/
COPY docker/entrypoint.py /app/docker/entrypoint.py
COPY --from=admin-ui-build /admin-static /app/admin-static

# 管理端配置持久化目录：docker run -v $(pwd)/data:/app/config 即可保留
RUN mkdir -p /app/config \
    && useradd -m -u 1000 appuser \
    && chown -R root:root /app \
    && chown -R 1000:1000 /app/config \
    && chmod -R a+rX /app 

USER 1000:1000

EXPOSE 9996 9998 9999
# 4000 仅在容器内网使用，不对外暴露

VOLUME ["/app/config"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${CODEX_PROXY_PORT}/health" >/dev/null 2>&1; codex=$?; \
        curl -fsS "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; anthropic=$?; \
        curl -fsS "http://127.0.0.1:${OPENAI_PROXY_PORT}/health" >/dev/null 2>&1; openai=$?; \
        case ",${RUN_MODE}," in *,all,*) [ $codex -eq 0 ] && [ $anthropic -eq 0 ] && [ $openai -eq 0 ];; *,codex,*) [ $codex -eq 0 ];; *,anthropic,*) [ $anthropic -eq 0 ];; *,openai,*) [ $openai -eq 0 ];; *) exit 1;; esac

STOPSIGNAL SIGTERM
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python3", "/app/docker/entrypoint.py"]
