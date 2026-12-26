# syntax=docker/dockerfile:1

# ---------- 阶段一：构建前端静态资源 ----------
FROM node:22-alpine AS web-build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---------- 阶段二：运行镜像（后端 + 无头浏览器） ----------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    WECHATIP_DATA_DIR=/app/data \
    TZ=Asia/Shanghai

WORKDIR /app

COPY pyproject.toml ./
COPY backend ./backend

# 只安装 chromium-headless-shell（比完整 Chromium 小），并清理 apt 缓存
RUN pip install --no-cache-dir . \
    && python -m playwright install --with-deps chromium-headless-shell \
    && rm -rf /var/lib/apt/lists/* /root/.cache /tmp/*

COPY --from=web-build /web/dist ./web/dist

RUN mkdir -p /app/data
VOLUME ["/app/data"]
EXPOSE 8723

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8723/api/health', timeout=4).status == 200 else 1)"]

CMD ["python", "-m", "wechatip.main"]
