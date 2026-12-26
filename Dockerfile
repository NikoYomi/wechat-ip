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

# 版本号：GitHub Actions 构建镜像时通过 --build-arg APP_VERSION=x.y.z 注入
# （tag 触发的构建注入 tag 版本，分支构建注入 pyproject 版本）。
# 不传时为空，应用回退读取安装包元数据里的 pyproject 版本（单一来源）。
ARG APP_VERSION=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    WECHATIP_DATA_DIR=/app/data \
    WECHATIP_STATIC_DIR=/app/web/dist \
    WECHATIP_VERSION=${APP_VERSION} \
    TZ=Asia/Shanghai

WORKDIR /app

COPY pyproject.toml ./
COPY LICENSE ./
COPY backend ./backend

# Playwright 驱动自带的 node 二进制依赖 libatomic1 / libstdc++6 / libgcc-s1，
# 但 `playwright install --with-deps chromium-headless-shell` 的依赖清单里没有它们
# （libatomic1 只出现在 webkit 组），node 启动失败会导致整个 CLI 跑不起来，
# 所以在运行 playwright 之前先手动安装这几个基础库。
# 之后 playwright 的 install-deps 会自行执行 apt-get update 并安装 Chromium 所需依赖；
# 只装 chromium-headless-shell（比完整 Chromium 小），最后清理 apt 缓存。
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 libstdc++6 libgcc-s1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir . \
    && python -m playwright install --with-deps chromium-headless-shell \
    && rm -rf /var/lib/apt/lists/* /root/.cache /tmp/*

# 前端静态资源放到 /app/web/dist（与 config.default_static_dir 的容器候选路径一致）。
# 注意：pip 把包装进 site-packages 后包的 __file__ 不再指向 /app，因此必须显式设置
# WECHATIP_STATIC_DIR（上面 ENV 已设）；代码里另有 /app/web/dist 的自动探测兜底。
COPY --from=web-build /web/dist ./web/dist

RUN mkdir -p /app/data
VOLUME ["/app/data"]
EXPOSE 8723

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8723/api/health', timeout=4).status == 200 else 1)"]

CMD ["python", "-m", "wechatip.main"]
