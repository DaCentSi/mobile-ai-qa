# 部署手册：从 Mac 本地到云服务器

本文分三部分：本地两种跑法（细节见根目录 README）、云服务器正式部署、
安全与运维清单。照着做即可，每步都有验证方法。

## 一、本地运行（复习）

- **轻量模式**（无 Docker）：SQLite + Mock 模型，
  `cd backend && uvicorn app.main:app --port 8000`，适合学习调试。
- **完整模式**（Docker Compose）：仓库根目录 `docker compose up --build`，
  PostgreSQL+pgvector / Redis / MinIO / 后端 / Worker 全拉起，
  适合验证接近生产的行为。

验证：`curl http://127.0.0.1:8000/health` 返回 `{"status":"ok",...}`。

## 二、云服务器部署（正式对外提供服务）

### 准备

- 一台云服务器（阿里云/腾讯云/AWS 等，2 核 4G 起步，Ubuntu 22.04/24.04）
- 一个域名（可选但推荐，HTTPS 需要），解析 A 记录指向服务器公网 IP
- 大模型与 Embedding 的 API Key

### 步骤 1：服务器装 Docker

```bash
ssh root@你的服务器IP
curl -fsSL https://get.docker.com | sh
docker --version && docker compose version   # 验证安装成功
```

### 步骤 2：拉代码并配置

```bash
git clone https://github.com/DaCentSi/mobile-ai-qa.git
cd mobile-ai-qa
cp backend/.env.example backend/.env
nano backend/.env    # 填入真实 AI_API_KEY / EMBEDDING_API_KEY，并改 JWT_SECRET 为随机长串
```

生成随机密钥：`openssl rand -hex 32`。

### 步骤 3：改掉所有默认密码（重要！）

`docker-compose.yml` 里的 PostgreSQL 密码、MinIO 账号密码都是演示默认值。
正式部署前必须改：编辑 `docker-compose.yml` 中 `POSTGRES_PASSWORD`、
`MINIO_ROOT_USER/PASSWORD`，以及 backend/worker 环境变量里对应的
`DATABASE_URL`、`S3_ACCESS_KEY/S3_SECRET_KEY`，保持前后一致。

### 步骤 4：启动

```bash
docker compose up -d --build     # -d 后台运行
docker compose ps                # 所有服务应为 running/healthy
curl http://127.0.0.1:8000/health
docker compose exec backend python scripts/seed_demo.py   # 可选：演示数据
```

### 步骤 5：HTTPS 反向代理（Caddy，自动申请证书）

不要把 8000 端口直接暴露公网。用 Caddy 在前面做 HTTPS：

```bash
# 安装 Caddy（Ubuntu）
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install caddy
```

`/etc/caddy/Caddyfile` 写两行（换成你的域名）：

```
api.你的域名.com {
    reverse_proxy 127.0.0.1:8000
}
```

```bash
sudo systemctl restart caddy
curl https://api.你的域名.com/health   # 验证 HTTPS 通
```

App 里服务器地址改成 `https://api.你的域名.com` 即可。
注意 SSE 流式接口经 Caddy 代理默认不缓冲，打字机效果正常；
若换 Nginx，需对该接口加 `proxy_buffering off;`。

### 步骤 6：防火墙只开必要端口

云控制台安全组 + 服务器防火墙只放行：22（SSH，建议改端口/限 IP）、
80、443。**不要**放行 5432 / 6379 / 9000 / 9001 / 8000 到公网——
数据库、Redis、MinIO 控制台暴露公网是常见入侵入口。

## 三、更新与回滚

```bash
cd mobile-ai-qa
git pull
docker compose up -d --build     # 重建并滚动重启
docker compose logs -f backend   # 看日志确认无报错
```

回滚：`git checkout <上一个commit>` 后重复上面两条命令。
数据库结构变更时先备份（见下），再跑迁移：
`docker compose exec backend alembic upgrade head`。

## 四、备份

```bash
# 数据库备份（在服务器上，建议加 crontab 每天跑）
docker compose exec postgres pg_dump -U mobile_ai_qa mobile_ai_qa > backup-$(date +%F).sql
# 原始文档在 MinIO 数据卷 minio-data 中，随整机快照或用 mc 工具同步到云对象存储
```

恢复：`cat backup-xxxx.sql | docker compose exec -T postgres psql -U mobile_ai_qa mobile_ai_qa`。

## 五、安全清单（上线前逐项确认）

- [ ] PostgreSQL / MinIO 默认密码已改，`JWT_SECRET` 为随机长串
- [ ] `backend/.env` 不在 Git 里（已被 .gitignore 排除），Key 未泄露
- [ ] 安全组只开 22/80/443，数据库等端口不暴露公网
- [ ] HTTPS 已启用，App 使用 https 地址
- [ ] 演示账号已删除或改密码（seed 的 demo 账号只用于体验）
- [ ] 服务器开启自动安全更新，SSH 禁用密码登录（用密钥）

## 六、扩容路径（流量涨了以后）

1. 后端无状态，可多开几个 backend 容器，前面加负载均衡。
2. Worker 按文档量横向加副本：`docker compose up -d --scale worker=3`。
3. PostgreSQL 迁到云托管版（RDS 等，需支持 pgvector 扩展）。
4. MinIO 换云对象存储（S3/OSS/COS），改 .env 的 S3_* 配置即可，代码不用动。
5. 向量量到千万级再考虑独立向量库（Qdrant/Milvus），检索层已隔离在
   `backend/app/retrieval.py`，替换范围可控。

## 七、常见故障排查

| 现象 | 排查 |
| --- | --- |
| `docker compose up` 某服务起不来 | `docker compose logs 服务名` 看报错；多为端口占用或密码不一致 |
| 后端连不上数据库 | 检查 compose 里 `DATABASE_URL` 密码与 `POSTGRES_PASSWORD` 是否一致 |
| 文档一直 processing | `docker compose logs worker`；Redis 是否 healthy |
| 问答无引用/说没有 | 文档是否 ready；Embedding Key 是否有效；换过 Embedding 模型需重新入库 |
| App 连不上 | 先 curl 服务器 `/health`；再查域名解析、证书、安全组 |
| 回答很慢 | 大模型服务商延迟或网络；看后端日志耗时，考虑换模型/加超时重试 |
