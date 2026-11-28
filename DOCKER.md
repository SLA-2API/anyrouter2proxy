# AnyRouter2Proxy 单容器部署指南

## 架构

```
一个容器 (anyrouter2proxy:allinone)
├── node       :4000  Node.js WAF 层（仅容器内网）
├── anthropic  :9998  Anthropic 协议   ──┐
├── openai     :9999  OpenAI 协议      ──┼── 转发到 node:4000
└── codex      :9996  Codex/Responses + Web 管理端（直连上游 /v1）
```

容器内由 `docker/entrypoint.py` 作为 supervisor 统一启动与看护子进程，
任一 Python 服务崩溃会自动重启；Node.js 层是其它服务的依赖，会先启动并等待 `/health` 就绪。

配置持久化在 `/app/config`（`docker run -v ...:/app/config`），管理端写入的 `.env` 与备份都在这里。

---

## 快速开始

```bash
git clone https://github.com/SLA-2API/anyrouter2proxy.git
cd anyrouter2proxy
cp .env.example .env      # 可选

# 一次构建
docker build -t anyrouter2proxy:allinone .

# 一条命令启动
docker run -d --name anyrouter \
  -p 9996:9996 -p 9998:9998 -p 9999:9999 \
  -v "$(pwd)/data:/app/config" \
  --restart unless-stopped \
  anyrouter2proxy:allinone

docker ps                                  # (healthy)
curl http://localhost:9996/health
docker logs anyrouter | grep 自动生成管理员密码
```

或使用 compose：

```bash
docker compose up -d --build
docker compose logs -f
docker compose down
```

---

## 构建

```bash
# 默认走国内镜像源（清华 PyPI + npmmirror）
docker build -t anyrouter2proxy:allinone .

# 境外网络/使用代理时
docker build -t anyrouter2proxy:allinone \
  --build-arg PIP_INDEX_URL=https://pypi.org/simple \
  --build-arg NPM_REGISTRY=https://registry.npmjs.org \
  .

# 旧版 Docker（buildx 不可用）
DOCKER_BUILDKIT=0 docker build -t anyrouter2proxy:allinone .
```

镜像为多阶段构建：Node 阶段编译 React 管理端并安装 `tough-cookie`，Python 阶段安装依赖并复制产物。
最终镜像约 440 MB（`docker image ls` 的 DISK USAGE，含 Node 运行时与管理端静态文件）。

### 让 Docker 走代理拉镜像

Docker 守护进程不读 shell 的 `http_proxy`，需要单独配置：

- **Docker Desktop**：`Settings → Resources → Proxies` 填 `http://127.0.0.1:7897`
- **Linux**：`/etc/systemd/system/docker.service.d/http-proxy.conf`

```ini
[Service]
Environment="HTTP_PROXY=http://127.0.0.1:7897"
Environment="HTTPS_PROXY=http://127.0.0.1:7897"
Environment="NO_PROXY=localhost,127.0.0.1"
```

改完 `sudo systemctl daemon-reload && sudo systemctl restart docker`。

---

## 运行模式

`RUN_MODE` 决定启动哪些子进程，可逗号组合：

| 值 | 启动的服务 |
|----|-------------|
| `all`（默认） | node + anthropic + openai + codex |
| `codex` | node + codex |
| `anthropic,openai` | node + anthropic + openai |
| `node` | 仅 WAF 层（调试用） |

> 只写 Python 服务名时也会自动带上 `node`，因为 Python 侧固定连 `http://127.0.0.1:4000`。

---

## 环境变量

| 变量名 | 默认值 | 说明 |
|--------|--------|------|
| `RUN_MODE` | `all` | 启动哪些服务 |
| `ANYROUTER_BASE_URL` | `https://anyrouter.top` | Node.js 层上游 |
| `NODE_PROXY_TIMEOUT_MS` | `300000` | Node 层上游超时（毫秒） |
| `ANYROUTER_OPENAI_BASE_URL` | `https://anyrouter.top/v1` | Codex 代理上游 |
| `ANYROUTER_API_KEY` | 空 | 服务端上游 Key，逗号分隔支持多 Key |
| `PROXY_API_KEY` | 空 | 对外代理 Key；配置上游 Key 时强烈建议同时配置 |
| `HTTP_TIMEOUT` | `120` | Python 侧超时（秒） |
| `DEFAULT_MAX_TOKENS` | `8192` | 默认最大 tokens |
| `FORCE_NON_STREAM` | `false` | OpenAI 代理强制非流式后端 |
| `MAX_BODY_MB` | `50` | 请求体大小上限 |
| `DEBUG_REQUEST_LOG` | `false` | 打印脱敏后的请求头/请求体 |
| `CORS_ORIGINS` | `*` | 浏览器跨域来源 |
| `CODEX_PROXY_MODEL` | `gpt-5.5` | Codex 默认模型 |
| `CODEX_PROXY_FORCE_MODEL` | `false` | 强制覆盖请求里的 model |
| `ADMIN_USERNAME` | `admin` | 管理端用户名 |
| `ADMIN_PASSWORD` | 自动生成 | 留空时首次启动生成并写入 `/app/config/.env` |
| `ADMIN_TOKEN_SECRET` | 自动生成 | 管理端 token 签名密钥 |
| `ADMIN_TOKEN_TTL_SECONDS` | `86400` | 管理端登录有效期 |
| `ADMIN_LOGIN_MAX_ATTEMPTS` | `10` | 登录失败限流阈值 |
| `ADMIN_LOGIN_WINDOW_SECONDS` | `300` | 登录失败限流窗口 |
| `ENV_FILE_PATH` | `/app/config/.env` | 容器内配置路径 |

构建期参数：`PIP_INDEX_URL`、`NPM_REGISTRY`。

---

## 运维

```bash
docker logs -f anyrouter                  # 全部日志（[node] / [anthropic] / [openai] / [codex] 前缀）
docker restart anyrouter                  # 重启；管理端密码保存在挂载卷中，不会变
docker exec -it anyrouter sh              # 进容器排查
docker exec anyrouter curl -s localhost:4000/health   # 直接探 WAF 层
docker stats anyrouter                    # 资源占用
```

数据卷内容：

```
data/
├── .env                # 管理端写入的配置（权限 600）
└── .env.backup.xxx     # 每次写入前的备份
```

---

## 故障排查

| 现象 | 原因 / 处理 |
|------|-------------|
| `buildx ... operation not permitted` | 用 `DOCKER_BUILDKIT=0` 走经典构建器 |
| 构建时 `failed to download` / 超时 | 配 Docker 守护进程代理，或用 `--build-arg` 换源 |
| 容器 `unhealthy` | `docker logs` 看哪个子进程退出；4000 必须是 ok |
| `401 无效的令牌` | 客户端提供的 AnyRouter Key 无效，属于上游返回，代理已原样透传 |
| `/v1/messages/count_tokens` 返回 `estimated: true` | 上游未实现该接口，容器内本地估算（响应头 `x-token-count: estimated`） |
| 管理端登录不了 | `docker logs` 里找自动生成的密码，或删除 `data/.env` 后重启重新生成 |
| 忘记密码 | 停容器 → 删除 `data/.env` 中的 `ADMIN_PASSWORD` 行 → 重启，日志里会打印新密码 |
