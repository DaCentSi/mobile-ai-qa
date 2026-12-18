# 后端镜像配方：用 uv 按 uv.lock 锁定版本安装依赖，保证和本地完全一致
FROM python:3.12-slim

# PYTHONUNBUFFERED：日志实时输出不缓冲，方便 docker logs 查看
# UV_COMPILE_BYTECODE：预编译字节码加快启动；UV_LINK_MODE=copy：容器内复制而非硬链接
ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

# 从 uv 官方镜像复制 uv 程序本体（多阶段构建的常见写法）
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# 先只复制依赖清单并安装：代码改动时这一层有缓存，不用重装依赖，构建快很多
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

# 把虚拟环境的 bin 放进 PATH，后面直接用 uvicorn / celery / python 命令
ENV PATH="/app/.venv/bin:$PATH"

# 再复制业务代码
COPY app ./app
COPY scripts ./scripts
COPY alembic ./alembic
COPY alembic.ini .

EXPOSE 8000
# 健康检查：每 30 秒请求一次 /health，连续失败 3 次标记容器不健康
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

# 容器启动命令：启动 Web 服务（Worker 容器在 docker-compose 里覆盖为 celery 命令）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
