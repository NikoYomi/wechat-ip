# WeChatIP · 企业微信可信 IP 自动维护工具

[![GitHub release](https://img.shields.io/github/v/release/NikoYomi/wechat-ip?label=release)](https://github.com/NikoYomi/wechat-ip/releases)
[![Build & Push Docker Image](https://github.com/NikoYomi/wechat-ip/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/NikoYomi/wechat-ip/actions/workflows/docker-publish.yml)
[![CI](https://github.com/NikoYomi/wechat-ip/actions/workflows/ci.yml/badge.svg)](https://github.com/NikoYomi/wechat-ip/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

把家里动态公网 IP 自动写进企业微信自建应用的「企业可信 IP」白名单。

**扫码登录一次，后台自动保活 Cookie；公网 IP 变化时自动把新 IP 合并进所有已配置应用并回读确认；登录失效时把登录二维码直接推送到企业微信，配置回调后还能在企业微信里回复短信验证码、发送「登录」「查看IP」「更新IP」命令。**

> 替代 MoviePilot 插件 DynamicWeChat：不再需要反复人工扫码，所有静态资源本地化，单容器部署，GitHub Actions 自动构建 GHCR 镜像。

当前版本：**v0.1.14**（单一来源 `pyproject.toml`；更新记录见 [docs/CHANGELOG.md](docs/CHANGELOG.md) 与 [Releases](https://github.com/NikoYomi/wechat-ip/releases)）。

<p align="center">
  <img src="web/public/logo.svg" alt="WeChatIP Logo" width="92" height="92" />
</p>
<p align="center">
  <img src="测试/screenshots/01-dashboard-dark.png" alt="总览（暗色）" width="49%" />
  <img src="测试/screenshots/02-dashboard-light.png" alt="总览（亮色）" width="49%" />
</p>
<p align="center">
  <img src="测试/screenshots/03-apps.png" alt="应用管理" width="49%" />
  <img src="测试/screenshots/07-login-qr.png" alt="扫码登录" width="26%" />
</p>

**文档导航**：[公网回调接入](docs/公网回调接入.md) · [企业微信通知与回调](docs/企业微信通知与回调.md) · [工作原理](docs/工作原理.md) · [登录与访问控制](docs/登录与访问控制.md) · [版本检查与更新](docs/版本检查与更新.md) · [排障](docs/排障.md) · [安全与隐私](docs/安全与隐私.md) · [已知限制与待验证](docs/已知限制与待验证.md) · [开发与测试](docs/开发与测试.md) · [界面截图](docs/界面截图.md) · [设计说明](docs/设计说明.md) · [CHANGELOG](docs/CHANGELOG.md)

---

## 功能特性

- **扫码登录**：弹窗展示企业微信管理后台登录二维码（115 秒倒计时 + 手动刷新），支持短信验证码二次验证；会话 Cookie 保存在服务端 `data/session.json`（权限 `0600`），不出现在页面、事件日志或接口响应里。
- **Cookie 自动保活**：后台定时（默认每 5 分钟）访问管理后台维持登录，并把响应轮换后的 Cookie 全量落盘；状态区分有效 / 已过期 / 待校验 / 未登录，只在状态变化时记录事件。
- **公网 IP 检测**：并发查询多个 IP 源（默认 6 个）并交叉验证（多数一致才采信；全部失败保留上次结果并告警）；支持同一源返回多个合法 IPv4（以 `;` 连接展示与写入）。
- **可信 IP 自动更新**：IP 变化时逐个打开已启用应用 → 读取已有可信 IP → 合并新 IP（去重、保留旧 IP、超上限从最旧淘汰）→ 保存 → 重新打开弹窗回读确认新 IP 已写入。打开弹窗后等待编辑框真正可编辑（不可编辑/弹窗关闭会自动重开重试）；`fill` 失败时依次用键盘输入、JS 赋值并触发 `input` 事件兜底，编辑框与「确定/取消」按钮多选择器兼容（可信 IP 为空的新应用同样适用）；点击「确定」后等待最长 `WECHATIP_CONFIRM_TIMEOUT`（默认 20 秒）并自动点击二次确认弹窗里的「确定」；若保存接口已返回成功但弹窗没关，会重新打开弹窗回读确认（已生效即成功）；点击后没有任何请求时会依次尝试再次点击确定、按 Enter、键盘编辑编辑框后再点确定；检测到验证码/滑块等安全验证会直接提示「请在管理后台手动保存一次该应用的可信 IP」；若该应用尚未配置「接收消息 → 设置 API 接收」，企业微信不会发出保存请求，失败提示会直接告知先补全该配置；失败时附带弹窗/编辑框/确定按钮状态、写入是否生效、弹窗文字、页面提示、点击命中元素、DOM 摘要、全量请求列表（method、host+path、resource_type、状态、errcode/errmsg，不记 headers/Cookie/请求体）、frames/新窗口/iframe、原生对话框与页面摘要诊断。
- **多应用管理 + 批量添加**：粘贴应用管理页地址或纯应用 ID 均可自动规范化；一次可添加多个（逗号/分号/顿号/空格/换行分隔，最多 50 个），重复跳过、无效项逐条报告；支持启用/停用/删除。
- **应用名称自动获取**：添加时、服务启动后、扫码登录成功后自动回填名称（应用清单接口 → 列表页 XHR → 详情页多策略）；失败显示简短中文原因，可手动「编辑名称」（手动命名永不被自动覆盖）。
- **弱性能设备适配**：页面就绪判定结合 URL + 选择器/正文轮询，等待默认 45 秒（`WECHATIP_PAGE_TIMEOUT`）且超时自动重试一次；失败附带脱敏诊断（URL/标题/正文前 80 字）；J1900 等慢设备可加大预算。
- **企业微信登录失效通知**：配置 corpid / AgentId / Secret / 接收人后，检测到未登录或 Cookie 失效会自动生成登录二维码并推送到企业微信（图片 + 文字卡片，带 `?login=1` 链接），二维码过期自动重发（默认最多 5 次、最小间隔 30 秒）。
- **企业微信回调与命令交互**：配置回调 Token / EncodingAESKey 后，可直接给应用发「登录」（检查 Cookie，失效则定向推送二维码）、「查看IP」（当前 IP、同步状态、应用列表）、「更新IP」（立即检测公网 IP 并更新所有启用应用的可信 IP，回复当前 IP、已更新/已是最新的应用与失败原因；IP 没变化也会逐应用检查并回复；命令回复只显示应用名称，未命名应用显示「未命名应用（ID）」）、`#验证码`（如 `#123456`，必须带 `#`）提交短信验证码，其它文本回复引导。可选设置 `WECHATIP_CALLBACK_PORT` 拆分独立回调专用端口（该端口只服务 `GET/POST /api/wecom/callback`，其它路径一律 404；主端口不再处理回调），公网只需映射回调端口。
- **IP 变化并更新成功通知**：检测到 IP 变化且至少一个应用更新成功时推送一次通知（旧 IP → 新 IP、时间、成功/失败应用及原因），同一新 IP 只通知一次；设置项「开启更新IP通知」默认开启。
- **需要手动配置的失败提醒**：应用因未配置「接收消息 → 设置 API 接收」等原因保存可信 IP 失败时（可判断的失败类别 `need_receive_config`），除页面/事件提示外还会通过企业微信通知接收人一次（应用名称+ID、原因、配置步骤与「立即更新可信 IP」/「更新IP」指引）；同一应用同一类别只提醒一次，成功后重置，通知未启用/未配置或关闭「开启更新IP通知」时不发。
- **事件日志与清理**：记录登录、IP 检测、更新、通知、系统设置等事件（保留最近 500 条）；支持手动清理（全部 / 已完成，二次确认）与自动清理（默认关闭 / 每 7 天 / 已完成）。
- **登录鉴权**：未登录访问任何页面显示中文登录页；默认 `admin` / `admin123456`，登录后请立即修改；用户名可在「设置 → 账号与安全」修改；密码 PBKDF2-HMAC-SHA256 加盐哈希，登录失败按 IP/账号限流。
- **版本检查 / 检查更新**：发现新版本时显示横幅（可忽略此版本 / 本次不再提醒）；「设置 → 关于与版本」可手动检查；私有仓库无 token 时自动回退 GHCR 镜像标签。
- **轻量部署**：单 Docker 容器（FastAPI + SQLite + 单个复用的无头 Chromium），前端静态资源由后端托管；`docker compose pull && docker compose up -d` 即可升级。

---

## 快速开始

环境要求：能运行 Docker 与 Docker Compose v2 的 Linux 服务器 / NAS / 小主机（amd64）。

**不使用 `.env` 文件**：配置直接写在 `docker-compose.yml` 的 `environment:` 下（按「变量名: 值」一行一项），其余可选变量见[配置项（环境变量）](#配置项环境变量)。

```yaml
# docker-compose.yml（精简版，完整文件见仓库根目录）
services:
  wechatip:
    image: ${WECHATIP_IMAGE:-ghcr.io/nikoyomi/wechat-ip:latest}
    container_name: wechatip
    restart: unless-stopped
    ports:
      - "8723:8723"
      # 可选：启用企微回调专用端口（需同时设置 WECHATIP_CALLBACK_PORT，见下方 environment）
      # - "8724:8724"
    volumes:
      - ./data:/app/data
    environment:
      TZ: Asia/Shanghai
      WECHATIP_USERNAME: ${WECHATIP_USERNAME:-admin}   # 仅首次初始化生效
      # 可选：按需添加，例如
      # WECHATIP_PASSWORD: "你的初始密码"
      # WECHATIP_PAGE_TIMEOUT: "60"
      # WECHATIP_CALLBACK_PORT: "8724"   # 企微回调专用端口（只服务 /api/wecom/callback）
    shm_size: "256m"
    healthcheck:
      test: ["CMD", "python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8723/api/health', timeout=4).status == 200 else 1)"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 20s
```

```bash
# 拉取 GHCR 镜像并启动
git clone https://github.com/NikoYomi/wechat-ip.git && cd wechat-ip
docker compose pull && docker compose up -d

# 查看日志 / 状态
docker compose logs -f wechatip
docker compose ps

# 可选：本地从源码构建（需要访问 npm / PyPI / Playwright CDN，NAS 上较慢）
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

- 访问地址：**`http://<服务器或 NAS 地址>:8723`**（宿主端口可改 `ports` 左侧；容器内始终 8723）。
- **独立回调端口（可选，推荐）**：在 compose 增加 `ports: - "8723:8723"` 与 `- "8724:8724"`，并在 `environment:` 设置 `WECHATIP_CALLBACK_PORT: "8724"` 后，企业微信回调只由 8724 端口提供（只服务 `GET/POST /api/wecom/callback`，其它路径一律 404），主端口 8723 不再处理回调（返回 404）、只保留 Web 管理界面；公网只需把 frp/反向代理直接指向回调端口。不设置时行为与之前完全一致。详见 [docs/公网回调接入.md](docs/公网回调接入.md)。
- 数据持久化：`./data:/app/data`（SQLite `wechatip.db` 与会话 `session.json`，升级/重启不丢）；健康检查 `GET /api/health`。
- 镜像：默认 `ghcr.io/nikoyomi/wechat-ip:latest`；国内访问慢可把 `image:` 改成镜像源（如 `ghcr.nju.edu.cn/nikoyomi/wechat-ip:latest`），或固定版本（如 `...:0.1.14`）。
- **首次登录**：默认用户名 **`admin`**、默认密码 **`admin123456`**。`WECHATIP_USERNAME` 只作为初始用户名（首次初始化写入数据库，之后在「设置 → 账号与安全」修改）；`WECHATIP_PASSWORD` 可覆盖初始密码（≥ 8 位，仅首次初始化生效）。**登录后请立刻修改默认密码。**
- **扫码登录**：总览页 →「扫码登录」→ 用企业微信 App 扫码并确认（若提示短信验证码，在弹窗里输入）。
- **添加应用**：进入「应用管理」，粘贴应用管理页地址（如 `https://work.weixin.qq.com/wework_admin/frame#/apps/modApiApp/1000002`）或纯应用 ID（`1000002`）→「添加应用」；支持一次输入多个（最多 50 个）。添加前请先在管理后台把运行机器的出口公网 IP 加入该应用的「企业可信IP」，否则发通知/回复会报 `60020`。
- 准备企业微信自建应用时需要：**企业ID（corpid）**（「我的企业 → 企业信息」页面底部）、**AgentId** 与 **Secret**（应用详情页）、**接收人 touser**（成员账号，多个用 `|` 分隔，或 `@all`）。

### 升级与回滚

```bash
# 升级到最新版（数据在 ./data，不会丢会话/配置/密码哈希）
docker compose pull && docker compose up -d

# 固定/回滚到某个版本：改 docker-compose.yml 的 image 行后启动
#   image: ghcr.io/nikoyomi/wechat-ip:0.1.14
docker compose up -d
```

- 升级/回滚前建议先备份 `./data`（含登录 Cookie、通知 Secret、回调密钥、密码哈希，属敏感数据）。
- 页面「检查更新」只做提示，升级仍手动 `docker compose pull` 完成；发版流程见[开发与测试](#开发与测试)。

---

## 企业微信通知与回调

**1. 配置通知（可选，推荐）**：打开「设置 → 企业微信通知」，填「企业ID（corpid）」「应用 AgentId」「应用 Secret」「接收人（touser）」→ 打开「启用/关闭微信通知」→「保存设置」→「发送测试消息」确认手机收到。
- 报 `60020` 把服务器出口公网 IP 加入该应用的「企业可信IP」；`40013/40001` 检查 corpid/Secret；`40056` 检查 AgentId；`81013` 检查接收人。
- 保存为「已启用且配置完整」后表单折叠为「启用/关闭微信通知」「开启更新IP通知」两个开关 +「修改配置」。Secret 只写不读，留空表示保持原值。
- 站点地址自动取当前访问地址（反代会尊重 `X-Forwarded-Host`/`X-Forwarded-Proto`），需要固定时用 `WECHATIP_NOTIFY_BASE_URL`。

**2. 配置回调（可选，用于在企业微信里回复验证码 / 发命令）**：
- **独立回调端口（可选，推荐）**：设置环境变量 `WECHATIP_CALLBACK_PORT`（如 `8724`，并在 compose 映射 `"8724:8724"`）后，回调只在 8724 端口提供（`GET/POST /api/wecom/callback`，其它路径一律 404），主端口 8723 不再处理回调（返回 404）只保留管理面板；公网 frp/反代直接指向回调端口即可，NPM 的路径白名单可选保留。
- 企业微信对回调 URL 的硬性限制：**只支持 `http://` 的 80 端口或 `https://` 的 443 端口**（可填 IP 或域名，不支持 `http://<IP>:8723` 这类自定义端口）。
- 企业微信后台：自建应用 →「接收消息」→「设置 API 接收」：URL 填 `https://<your-domain>/api/wecom/callback`（或 `http://<公网IP>/api/wecom/callback`），Token 自设 1–64 位字母数字，EncodingAESKey 点随机生成（43 位），消息加解密方式选**安全模式**。
- WeChatIP：在「设置 → 企业微信通知 → 修改配置 → 短信验证码回调（可选）」填**同样的** Token 与 EncodingAESKey 并保存（页面会显示按当前访问地址推导的回调地址并可一键复制：经公网反代访问时为 `https://<域名>/api/wecom/callback`；内网直连主端口访问且已开启回调专用端口时会自动显示 `http://<当前主机>:<回调端口>/api/wecom/callback`）；也可用环境变量 `WECHATIP_NOTIFY_CALLBACK_TOKEN` / `WECHATIP_NOTIFY_CALLBACK_AES_KEY` 提供默认值（页面保存值优先）。保存后状态显示「回调已配置」，再回企业微信后台点保存完成 GET 验证。
- 使用：在企业微信里给应用发文本消息（只处理接收人列表成员的文本消息）——「**登录**」检查 Cookie / 失效则推送二维码；「**查看IP**」查看当前 IP、同步状态与应用列表；「**更新IP**」（同义写法：更新 / 更新可信IP / 立即更新 / 刷新IP / 更新ip 等，忽略大小写、空格与标点）立即检测公网 IP 并更新所有启用应用的可信 IP，结果回复给发消息的人（命令回复只显示应用名称，不带应用编号；未命名应用回退「未命名应用（ID）」）；等待短信验证码时回复 `#123456`（必须带 `#`，兼容全角 `＃`、`# 123456`、`#123456?`）；其它文本回复引导。

> **安全提醒**：管理面板（8723）只应在内网 / Tailscale / VPN 访问，**不要把 8723 暴露到公网**。推荐设置 `WECHATIP_CALLBACK_PORT` 启用独立回调端口，让 frp/反代直接指向回调端口（该端口只有 `/api/wecom/callback`，其它路径 404）；不启用时公网入口只放行 `/api/wecom/callback` 这一条路径（Nginx 里用 `if ($uri != /api/wecom/callback) { return 404; }`，不要用 `$request_uri`）。NPM 面板配置、方案 0/A/B、frp 与 Cloudflare Tunnel 详见 [docs/公网回调接入.md](docs/公网回调接入.md)；通知触发规则、命令表、接口细节与限制见 [docs/企业微信通知与回调.md](docs/企业微信通知与回调.md)。

---

## 配置项（环境变量）

在 `docker-compose.yml` 的 `environment:` 中按需添加（按「变量名: 值」一行一项，例如 `WECHATIP_PASSWORD: "你的初始密码"`、`WECHATIP_PAGE_TIMEOUT: "60"`）；不写即使用默认值，**不需要 `.env` 文件**。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `WECHATIP_IMAGE` | `ghcr.io/nikoyomi/wechat-ip:latest` | 仅 `docker-compose.yml` 的 `image:` 行使用；换镜像源或固定版本直接改 `image:` 行 |
| `WECHATIP_PORT` | `8723` | 主端口（Web 界面与 API；1–65535），改端口需同时改 compose 的 ports 映射 |
| `WECHATIP_CALLBACK_PORT` | 空（关闭） | 企业微信回调专用端口（1–65535，不能与主端口相同）；设置后额外监听该端口且**只服务 `GET/POST /api/wecom/callback`**（其它路径一律 404），主端口不再处理回调（返回 404）；关闭时行为与之前完全一致。Docker 需同时在 compose 映射该端口（如 `- "8724:8724"`） |
| `WECHATIP_DATA_DIR` | `/app/data`（本地开发 `<项目>/data`） | 数据目录（SQLite + 会话文件） |
| `WECHATIP_IP_CHECK_INTERVAL` | `180` | 公网 IP 检测间隔（秒，30–3600）；页面「设置」可改 |
| `WECHATIP_KEEPALIVE_INTERVAL` | `300` | Cookie 保活间隔（秒，30–3600）；页面「设置」可改 |
| `WECHATIP_AUTO_UPDATE` | `1` | IP 变化后是否自动更新可信 IP（`1`/`0`）；页面「设置」可改 |
| `WECHATIP_TRUSTED_IP_LIMIT` | `3` | 单应用可信 IP 上限，超限淘汰最旧（页面不显示，仅环境变量） |
| `WECHATIP_IP_SOURCES` | 6 个默认源 | 逗号分隔的 IP 查询源 URL（默认源见 [工作原理](docs/工作原理.md#ip-来源与交叉验证)） |
| `WECHATIP_SOURCE_TIMEOUT` | `6` | 单个 IP 源超时（秒） |
| `WECHATIP_TRUSTED_IP_SEPARATOR` | `;` | 写入企业微信文本框时的 IP 分隔符（支持 `\n`） |
| `WECHATIP_LOGIN_QR_TTL` | `115` | 登录二维码展示有效期（秒） |
| `WECHATIP_HEADLESS` | `1` | 是否无头运行 Chromium（调试可设 `0`，需有显示器） |
| `WECHATIP_USERNAME` | `admin` | 网页登录**初始用户名**（仅首次初始化写入数据库，之后以数据库为准；1–64 位字母/数字/`_ . @ -`） |
| `WECHATIP_PASSWORD` | 空（默认 `admin123456`） | 初始登录密码（≥ 8 位），仅在还没有密码哈希时生效 |
| `WECHATIP_SESSION_TTL` | `604800` | 网页登录会话有效期（秒，默认 7 天，300–7776000） |
| `WECHATIP_AUTH_MAX_FAILS` | `5` | 连续登录失败次数上限（2–50），达到后锁定 |
| `WECHATIP_AUTH_LOCK_SECONDS` | `300` | 登录锁定时间（秒，10–86400） |
| `WECHATIP_PBKDF2_ITERATIONS` | `300000` | 密码哈希 PBKDF2-HMAC-SHA256 迭代次数（1000–2000000） |
| `WECHATIP_PAGE_TIMEOUT` | `45` | 打开管理后台/应用页并等待渲染的总预算（秒，3–600），超时重试一次；弱性能 NAS（如 J1900）可加大 |
| `WECHATIP_ACTION_TIMEOUT` | `15` | 单个页面动作等待预算（秒，1–300） |
| `WECHATIP_CONFIRM_TIMEOUT` | `20` | 点击「确定」后等待弹窗关闭/保存接口响应的预算（秒，3–120；实际等待取本值与 `WECHATIP_ACTION_TIMEOUT` 的较大者，期间自动点击二次确认弹窗） |
| `WECHATIP_APP_NAME_DELAY` | `1` | 应用名称自动获取时逐详情页间隔（秒，0–30） |
| `WECHATIP_USER_AGENT` | 桌面版 Chrome UA | 浏览器 User-Agent |
| `WECHATIP_WECOM_ORIGIN` | `https://work.weixin.qq.com` | 企业微信管理后台源地址（测试可指向本地假站点） |
| `WECHATIP_BROWSER_EXECUTABLE` | 空 | 指定系统 Chrome/Chromium 可执行文件（否则用 Playwright headless shell） |
| `WECHATIP_STATIC_DIR` | 自动探测（`<项目>/web/dist` → `/app/web/dist` → 当前目录） | 前端构建产物目录；Dockerfile 已设为 `/app/web/dist` |
| `TZ` | `Asia/Shanghai` | 容器时区 |
| `WECHATIP_WECOM_API_ORIGIN` | `https://qyapi.weixin.qq.com` | 企业微信应用消息 API 基址（测试可指向本地 mock） |
| `WECHATIP_NOTIFY_ENABLED` | `0` | 是否启用登录失效通知（`1`/`0`）；页面保存配置优先 |
| `WECHATIP_NOTIFY_CORPID` | 空 | 通知应用企业ID（corpid）默认值 |
| `WECHATIP_NOTIFY_AGENT_ID` | `0` | 通知应用 AgentId 默认值 |
| `WECHATIP_NOTIFY_SECRET` | 空 | 通知应用 Secret 默认值（页面填写优先，只写不读） |
| `WECHATIP_NOTIFY_TOUSER` | `@all` | 接收人默认值，多个用 `\|` 分隔 |
| `WECHATIP_NOTIFY_BASE_URL` | 空 | 站点地址默认值（留空自动取最近访问地址） |
| `WECHATIP_NOTIFY_ON_IP_UPDATE` | `1` | IP 变化且至少一个应用更新成功时是否推送通知（`1`/`0`） |
| `WECHATIP_NOTIFY_CALLBACK_TOKEN` | 空 | 企业微信回调 Token 默认值（1–64 位字母数字，页面优先，只写不读） |
| `WECHATIP_NOTIFY_CALLBACK_AES_KEY` | 空 | 企业微信回调 EncodingAESKey 默认值（43 位 Base64，页面优先，只写不读） |
| `WECHATIP_NOTIFY_MAX_PUSHES` | `5` | 一次失效事件最多连续推送二维码次数（1–20） |
| `WECHATIP_NOTIFY_MIN_INTERVAL` | `30` | 两次推送二维码的最小间隔秒数（0–3600） |
| `WECHATIP_UPDATE_URL` | 空（= `NikoYomi/wechat-ip`） | 检查更新的仓库：`owner/repo` 或完整 `releases/latest` API 地址 |
| `WECHATIP_GITHUB_TOKEN` | 空 | 可选 GitHub Token：私有仓库读 Release 用；绝不回显/记日志 |
| `WECHATIP_GHCR_API_ORIGIN` | `https://ghcr.io` | 私有仓库无 token 时回退查询镜像标签的 GHCR API 基址 |
| `WECHATIP_GHCR_REPOSITORY` | `nikoyomi/wechat-ip` | 回退查询的 GHCR 镜像仓库（`owner/name`） |
| `WECHATIP_VERSION` | 空（= `pyproject.toml` 版本） | 覆盖当前版本号（Docker 构建时由 CI 注入 tag 版本） |

页面「设置」中修改的 IP 检测/保活间隔、自动更新开关、用户名、通知配置（含回调 Token/EncodingAESKey 与 `notify_on_ip_update`）会保存到 SQLite（`kv` 表 `settings` / `auth_username` / `notify_settings`），优先级高于环境变量（空值除外）；`WECHATIP_TRUSTED_IP_LIMIT`、`WECHATIP_NOTIFY_MAX_PUSHES`、`WECHATIP_NOTIFY_BASE_URL` 等其余项仅由环境变量控制。回调 Token 与 EncodingAESKey 需同时填写（或已有环境变量默认值补齐），AESKey 必须为 43 位 Base64；`WECHATIP_NOTIFY_ON_IP_UPDATE` 需为布尔值（1/0/true/false）。

---

## 常见问题

- **无法连接到服务 / 页面打不开**：确认容器运行（`docker compose ps`）、访问 `http://<地址>:8723`、查看 `docker compose logs -f wechatip`；容器内健康检查是 `GET /api/health`。
- **登录失败 / 忘记密码**：默认 `admin` / `admin123456`（不是企业微信密码）；用户名可能已在页面改过（`WECHATIP_USERNAME` 只首次生效）。连续失败 5 次锁定 5 分钟，等或重启容器。忘记密码：停止容器后执行
  `docker compose run --rm --entrypoint python wechatip -c "import sqlite3; c=sqlite3.connect('/app/data/wechatip.db'); c.execute('DELETE FROM auth_password'); c.execute('DELETE FROM auth_sessions'); c.commit()"`，再启动即可用初始密码登录（详见 [登录与访问控制](docs/登录与访问控制.md)）。
- **「登录已失效，请重新扫码」**：点横幅「重新扫码登录」；已启用通知时直接扫企业微信里推送的二维码即可，登录成功后会自动补一次可信 IP 同步。
- **应用更新超时（弱性能 NAS / J1900）**：默认页面预算 45 秒并自动重试一次；仍超时看失败消息里的 `URL=/标题=/正文=` 诊断，可把 `WECHATIP_PAGE_TIMEOUT`（如 90）与 `WECHATIP_ACTION_TIMEOUT`（如 30）加到 compose 的 `environment:` 后重启。
- **新加的自建应用无法保存可信 IP（点确定后没反应/弹窗不关/提示未发出保存请求）**：企业微信要求该应用先在管理后台「接收消息 → 设置 API 接收」配置 URL、Token、EncodingAESKey（回调服务器配置），未配置时保存可信 IP 的请求不会发出（编辑框变灰、弹窗不关）。在管理后台配好接收消息后点「立即更新可信 IP」重试，或在企业微信里直接发送「更新IP」；v0.1.11 起失败消息会直接给出这条提示，v0.1.12 起还会通过企业微信通知接收人一次（同一应用只提醒一次，配好成功后不再提醒）。
- **应用更新失败「写入可信 IP 失败」/「未找到「确定」按钮」/「保存后配置弹窗未关闭」/「企业微信要求安全验证…」/「保存接口返回成功但…」**（v0.1.8–0.1.11）：失败消息会带简短诊断——`弹窗=打开/未找到或已关闭`、`编辑框[选择器]=可见可编辑/不可见/disabled/readonly`、`确定按钮=可见/不可见/未找到[/disabled][/文字=…][/class=…]`、`写入校验=一致/不一致(期望N字/实际M字)`、`网络=POST host/path[resource_type]→状态[,errcode=…][,errmsg=…]`（全量请求，host+path 去 query，不含 headers/Cookie/请求体；无请求时 `网络=未捕获到任何请求`）、`点击命中=元素(命中/未命中确定按钮)`、`探测=…`（无请求时尝试过哪些兜底触发）、`安全验证=…`、`原生对话框=…`、`页面提示=…`、`弹窗文字=…`、`弹窗文案=…`、`接收消息=…`、`DOM=…`、`frames=…`、`新窗口=…`、`iframe=…` 以及 `URL=/标题=/正文=`。若出现「企业微信要求安全验证，请在管理后台手动保存一次该应用的可信 IP」请按提示人工保存一次；持续失败时把这段诊断反馈给开发者并按[已知限制与待验证](docs/已知限制与待验证.md) 补充选择器。详见 [docs/排障.md](docs/排障.md)。
- **应用名称不对 / 显示「未命名应用」**：按条目上的原因处理（未登录 / 登录失效 → 先扫码登录；超时 → 加大 `WECHATIP_PAGE_TIMEOUT` 后点「重新获取」；页面已改版 → 点「编辑名称」手动填写）。手动命名不会被自动覆盖。
- **「发送测试消息」失败**：`40013/40001` 检查 corpid/Secret，`60020` 把服务器出口公网 IP 加入该应用的「企业可信IP」，`81013` 检查接收人，`40056` 检查 AgentId。
- **收不到登录失效通知**：确认通知已启用且配置完整、没有点过「退出登录」（退出后静默到下次登录成功）、看事件日志；推送上限（默认 5 次）用完后需重新登录 / 保存设置 / 重启。
- **企业微信后台保存回调 URL 失败**：URL 只能是 `http://<公网IP或域名>/api/wecom/callback`（80）或 `https://<域名>/api/wecom/callback`（443），不支持 `:8723`；确认设置页 Token / EncodingAESKey / 企业ID 与后台完全一致，且选「安全模式」；NPM 反代 404 问题见 [docs/公网回调接入.md](docs/公网回调接入.md) 与 [docs/排障.md](docs/排障.md)。
- **在企业微信里回复验证码 / 发命令没反应**：确认状态为「回调已配置」、发送者在接收人列表（或 `@all`）、当前正处于等待短信验证码阶段、验证码带 `#` 前缀（如 `#123456`）；「登录」命令 10 秒内重复发送会被忽略；「更新IP」执行期间定时任务与其它更新互斥，忙时回复「正在更新中，请稍候～」。
- **拉不到镜像 / 构建很慢**：把 `image:` 改成可用镜像源（如 `ghcr.nju.edu.cn/nikoyomi/wechat-ip:latest`）或 `docker login ghcr.io`；默认 compose 不含 `build:`，需要本地构建才叠加 `docker-compose.build.yml`（需访问 npm / PyPI / Playwright CDN）。
- **想换端口**：改 `docker-compose.yml` 中 `ports` 左侧（如 `"18723:8723"`）。
- **更多问题**：完整排查条目（版本检查 404、GHCR 回退、回调验证失败、私有仓库、v0.1.0 静态资源等）见 [docs/排障.md](docs/排障.md)。

---

## 开发与测试

环境要求：Python ≥ 3.12（推荐 [uv](https://docs.astral.sh/uv/)）、Node.js ≥ 22。

```bash
uv sync                                                        # 后端依赖
uv run playwright install chromium-headless-shell              # 无系统 Chrome 时需要
uv run python -m wechatip.main                                 # 后端（默认 0.0.0.0:8723）
cd web && npm install && npm run dev                           # 前端开发（5173，/api 代理到 8723）
cd web && npm run build                                        # 前端生产构建（输出 web/dist）
uv run pytest -v                                               # 后端测试（含 Playwright 端到端）
cd web && npm test && npx tsc --noEmit                         # 前端测试（Vitest）+ 类型检查
uv run python 测试/scripts/ui_smoke.py                         # 界面冒烟测试 + 截图
```

测试与演示文件都在 `测试/`（`backend/` pytest、`web/` Vitest、`scripts/` 演示/冒烟/Logo 脚本、`screenshots/` 截图）；假数据只使用文档保留地址与假 ID。详细说明见 [docs/开发与测试.md](docs/开发与测试.md)。

### 目录结构（简）

```
WeChatIP/
├── Dockerfile / docker-compose.yml / docker-compose.build.yml / .dockerignore
├── LICENSE（PolyForm Noncommercial 1.0.0） / README.md / pyproject.toml / uv.lock
├── .github/workflows/            # docker-publish.yml（GHCR 构建）/ ci.yml（pytest + 前端 test/build）
├── backend/wechatip/             # FastAPI 后端：main api config db session scheduler ip_service
│                                 #   browser wecom login app_names auth notify version callback callback_app wecom_crypto event_cleanup
├── web/                          # React + TypeScript + Vite + Tailwind CSS v4 前端
│   ├── public/                   # logo.svg / favicon.ico / favicon-32.png / apple-touch-icon.png
│   └── src/                      # components/ pages/ 及 api.ts hooks.ts 等
├── 测试/                         # 测试、假站点/假 API、演示/冒烟脚本与截图
└── docs/                         # 分文档（README 精简后拆出的详细说明、设计说明与界面截图）
```

完整目录树与模块说明见 [docs/开发与测试.md](docs/开发与测试.md) 与 [docs/工作原理.md](docs/工作原理.md)。

### 发版流程与版本规则

- **版本号单一来源**：`pyproject.toml` 的 `version`（Docker 构建时 CI 通过 `--build-arg APP_VERSION` 注入 `WECHATIP_VERSION` 覆盖）；采用 `x.y.z` 语义化版本，tag 为 `vX.Y.Z`。
- **发版**：① 改 `pyproject.toml` 的 `version` 并提交（同步更新 README「当前版本」与 docs/CHANGELOG.md）；② `git tag vX.Y.Z && git push origin vX.Y.Z`；③ GitHub Actions 校验 tag 与 `pyproject.toml` 一致后构建 `linux/amd64` 镜像并推送 `ghcr.io/nikoyomi/wechat-ip`（标签 `latest`、`sha-<短哈希>`、`X.Y.Z`、`vX.Y.Z`、`X.Y`）；④ 在 GitHub 基于 tag 创建 Release 并填写说明（推荐）；⑤ NAS 升级 `docker compose pull && docker compose up -d`。
- **更新记录**：[docs/CHANGELOG.md](docs/CHANGELOG.md) 与 [GitHub Releases](https://github.com/NikoYomi/wechat-ip/releases)；版本检查细节见 [docs/版本检查与更新.md](docs/版本检查与更新.md)。

---

## 安全说明与免责声明

- 管理面板为**内网自托管**的单账号方案：不要直接把 8723 映射到公网；推荐启用独立回调端口 `WECHATIP_CALLBACK_PORT` 并只把该端口映射到公网反代/frp，未启用时公网只放行 `/api/wecom/callback`；面板走内网 / Tailscale / VPN，外网请用 HTTPS 反代；首次登录后立即修改默认密码。
- `data/` 目录（`session.json` 企业微信登录态、`wechatip.db` 中的通知 Secret / 回调密钥 / 密码哈希）属敏感数据，备份或分享前请注意；Secret、回调 Token / EncodingAESKey 只写不读，不落日志。
- 本项目为个人自用工具，与企业微信官方无关；依赖企业微信管理后台页面结构，后台改版可能导致自动化失效；请遵守企业微信相关服务条款，使用风险自负。详见 [docs/安全与隐私.md](docs/安全与隐私.md) 与 [docs/已知限制与待验证.md](docs/已知限制与待验证.md)。

## 许可证

本项目采用 [PolyForm Noncommercial License 1.0.0](LICENSE)（非商用许可），Copyright (c) 2026 NikoYomi。

- **允许**：个人及任何非商业目的（个人学习、研究、实验、爱好项目、非营利组织、教育机构等）免费使用、修改和分发本软件；分发时请保留版权声明、许可声明与 `Required Notice` 行。
- **禁止**：任何商业用途（包括但不限于企业内部生产经营、对外提供付费服务、集成进商业产品售卖等）。
- **商用授权**：如需商业使用，请联系作者获取授权。
- 详细条款以 [LICENSE](LICENSE) 英文原文为准。

**免责声明**：本项目是非官方个人工具，与腾讯公司及企业微信官方无关；依赖企业微信管理后台页面结构，后台改版可能导致功能失效；使用本软件即表示你理解并自行承担相关风险。

## 文档索引

| 文档 | 内容 |
|---|---|
| [docs/公网回调接入.md](docs/公网回调接入.md) | 公网只放行 `/api/wecom/callback`：独立回调端口（推荐）、NPM 面板配置、方案 0 / A / B、frp、Cloudflare Tunnel |
| [docs/企业微信通知与回调.md](docs/企业微信通知与回调.md) | 登录失效通知触发规则、IP 变更通知、事件日志清理、设置页说明、回调端点与命令表 |
| [docs/工作原理.md](docs/工作原理.md) | 后端模块、会话保活、应用名称自动获取、可信 IP 合并策略、失效判定、IP 源交叉验证 |
| [docs/登录与访问控制.md](docs/登录与访问控制.md) | 默认账号/密码、改用户名/密码、忘记密码重置、密码与会话实现、鉴权接口 |
| [docs/版本检查与更新.md](docs/版本检查与更新.md) | `/api/version`、私有仓库回退 GHCR、前端更新提示、发版细节 |
| [docs/排障.md](docs/排障.md) | 完整常见问题与排查条目 |
| [docs/安全与隐私.md](docs/安全与隐私.md) | 部署安全建议、Cookie / Secret / Token / 回调安全实现 |
| [docs/已知限制与待验证.md](docs/已知限制与待验证.md) | 已知限制、首次部署后的真实环境验证清单 |
| [docs/开发与测试.md](docs/开发与测试.md) | 本地开发、测试命令与测试目录、完整项目结构 |
| [docs/界面截图.md](docs/界面截图.md) | 完整界面截图表与预览图 |
| [docs/设计说明.md](docs/设计说明.md) | 关键设计取舍与致谢 |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | 版本更新记录 |
