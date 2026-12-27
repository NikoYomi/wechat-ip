# WeChatIP · 企业微信可信 IP 自动维护工具

[![GitHub release](https://img.shields.io/github/v/release/NikoYomi/wechat-ip?label=release)](https://github.com/NikoYomi/wechat-ip/releases)
[![Build & Push Docker Image](https://github.com/NikoYomi/wechat-ip/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/NikoYomi/wechat-ip/actions/workflows/docker-publish.yml)
[![CI](https://github.com/NikoYomi/wechat-ip/actions/workflows/ci.yml/badge.svg)](https://github.com/NikoYomi/wechat-ip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

把家里动态公网 IP 自动写进企业微信自建应用的「企业可信 IP」白名单。

**扫码登录一次，后台自动保活 Cookie；公网 IP 变化时，自动把新 IP 合并进所有已配置应用，并确认保存成功。登录失效时还能把登录二维码直接推送到你的企业微信里，扫码即可重新登录。**

> 替代 MoviePilot 插件 DynamicWeChat：不再需要反复人工扫码，登录失效会在页面上显著提示（并可通过企业微信应用消息推送二维码）；所有静态资源本地化，单容器部署；支持版本检查与 GitHub Actions 自动构建 GHCR 镜像。

当前版本：**v0.1.3**（版本号单一来源为 `pyproject.toml`，见「版本检查与更新」）。

<p align="center">
  <img src="测试/screenshots/01-dashboard-dark.png" alt="总览（暗色）" width="49%" />
  <img src="测试/screenshots/02-dashboard-light.png" alt="总览（亮色）" width="49%" />
</p>

更多截图见 [界面截图](#界面截图)。

---

## 功能特性

- **扫码登录**：前端弹窗展示企业微信管理后台登录二维码（115 秒倒计时 + 手动刷新），支持登录过程中的**短信验证码**二次验证；登录成功后会话（Cookie）加密保存在服务端数据目录，**不会出现在页面、事件日志或接口响应里**。
- **Cookie 自动保活**：后台定时（默认每 5 分钟）用保存的会话访问管理后台维持登录，并把每次访问后**响应更新/轮换的 Cookie 整体落盘**（`storage_state` 全量覆盖，不会像旧插件那样丢失其它 Cookie）。会话状态区分：有效 / 已过期 / 待校验 / 未登录；过期时页面顶部显著提示「登录已失效，请重新扫码」，并只在状态变化时记录事件，不刷屏。
- **公网 IP 检测**：并发查询多个 IP 源（默认 6 个）并**交叉验证**（多数一致才采信；全部失败时保留上次结果并告警）。支持偶发多出口 IP（同一源返回多个合法 IPv4 时以 `;` 连接展示与写入）。
- **可信 IP 自动更新**：IP 变化时对每个已启用应用：
  1. 打开 `https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/<应用ID>`；
  2. 点「企业可信IP」的「配置」入口，读取已有 IP 列表；
  3. 把新 IP **合并进已有列表**（去重、保留旧 IP、保持顺序；超过上限时从最旧开始淘汰）；
  4. 点击确定保存，**重新打开弹窗回读校验**新 IP 确实已保存——而不是只看点击成功；
  5. 每个应用记录最近一次成功/失败、时间与中文原因。
- **多应用管理 + 批量添加**：支持粘贴完整应用管理页地址（`...#apps/modApiApp/1000002`）或纯应用 ID（`1000002`）自动规范化；**一次可输入多个**（英文/中文逗号、分号、顿号、空格或换行分隔），一次提交全部添加（最多 50 个），重复的自动跳过并提示、无效项逐条报告具体原因（不会因为一个坏的导致全部失败）；可添加、启用/停用、删除。
- **弱性能设备适配**：页面就绪判定结合 URL（`/wework_admin/frame` 且非 loginpage）+ 关键选择器/正文文字轮询（一出现即继续），页面等待默认 45 秒（`WECHATIP_PAGE_TIMEOUT`）且超时自动重试一次（同 URL 用 `reload` 真正重新加载）；失败消息附带诊断（URL 的 host+path#hash（去掉 query）、页面标题、正文前 80 字，不含 Cookie/Token）；保活校验超时按「未完成」处理，不误判登录失效、不误触发通知；保存后弹窗等待同时监听错误提示，出错立即返回原因。
- **手动操作**：「立即检测 IP」「立即更新可信 IP」「刷新二维码」；「退出企业微信登录」清除服务端保存的企业微信托管会话；「退出登录」（网页鉴权）退出当前网页登录；手动与定时任务互斥，冲突返回 409，不会并发打架。
- **企业微信登录失效通知**：配置企业微信自建应用的 corpid / AgentId / Secret / 接收人后，一旦检测到未登录或 Cookie 失效，自动启动扫码登录流程，把该次登录二维码（图片消息）和文字提示（带 `?login=1` 网页链接）**直接推送到企业微信**；二维码过期自动重新生成并再次推送（默认最多连续 5 次、最小间隔 30 秒，可配）；扫码后需要短信验证码会推送提醒；登录成功会推送「已恢复保活」。Secret 只写不读，任何接口/页面都不回显。详见[企业微信登录失效通知](#企业微信登录失效通知)。
- **版本检查 / 检查更新**：总览等页面在有新版本时显示「发现新版本 vX」提示（当前版本 → 最新版本、发布时间、Release 说明、前往 GitHub 查看），支持「忽略此版本」（localStorage）与「本次不再提醒」（sessionStorage）；「设置 → 关于与版本」可显示当前版本并手动检查更新。检查失败不打扰正常使用。**仓库为 Private 时**：可用 `WECHATIP_GITHUB_TOKEN` 读取 GitHub Release；未配置 token 且匿名 GitHub API 返回 404 时，自动回退到公开的 GHCR 镜像标签列表（`ghcr.io/v2/<repo>/tags/list`）判定最新版本（无 Release 说明/发布时间）。详见[版本检查与更新](#版本检查与更新)。
- **事件日志**：记录登录、IP 检测、可信 IP 更新、企业微信通知、系统设置等事件（保留最近 500 条），前端可按级别筛选。
- **登录鉴权（v0.1.3 起）**：未登录访问任何页面都会显示中文登录页（暗/亮主题、移动端可用，回车提交、错误有明确提示、登录后回到原来想访问的页面）；登录后侧边栏/设置页可「退出登录」，会话过期或被踢时任意 API 401 会自动回到登录页。用户名由环境变量 `WECHATIP_USERNAME` 指定（默认 `admin`，页面不可修改）；默认密码 `admin123456` 开箱即用，可在「设置 → 账号与安全」修改（需当前密码，新密码 ≥ 8 位；**改密码后当前会话保持、其它已登录会话全部失效**）；密码只存 PBKDF2-HMAC-SHA256 加盐哈希；登录失败按 IP/账号限流防爆破。详见[登录与访问控制](#登录与访问控制)。
- **精致前端**：深色（默认）/亮色双主题、响应式（手机 / 平板 / 桌面）、键盘可达、可见焦点环、`prefers-reduced-motion` 降级、无任何外部 CDN（图标内联 SVG，拉丁字体本地打包，中文走系统字体栈）。
- **轻量部署**：单个 Docker 容器，后端 FastAPI + SQLite（标准库 sqlite3）+ 单个复用的无头 Chromium（仅 `chromium-headless-shell`），前端构建为 400KB 左右的静态资源由后端托管；GitHub Actions 自动构建并推送 GHCR 镜像（`ghcr.io/nikoyomi/wechat-ip`），NAS 上 `docker compose pull && docker compose up -d` 即可升级。

---

## 工作原理

```
浏览器（React SPA，/api/* 与静态资源同源）
        │  JSON（绝不含 Cookie 与 Secret）
FastAPI（uvicorn，端口 8723）
  ├── api.py          路由：status / apps / login / ip / events / settings / version
  ├── scheduler.py    后台循环：IP 检测（默认 180s）、Cookie 保活（默认 300s）；会话失效回调
  ├── login.py        扫码登录状态机：qr_pending → need_captcha ↔ … → success / expired
  ├── wecom.py        Playwright 自动化：校验会话、保活、更新并回读确认可信 IP（慢页面等待/重试/诊断）
  ├── notify.py       企业微信应用消息：配置校验（Secret 只写不读）+ WeCom API 客户端（httpx）+ 登录失效通知协调器
  ├── version.py      版本号（pyproject / WECHATIP_VERSION）+ GitHub Releases 检查（可选 token；私有仓库 404 回退 GHCR 镜像标签；5 分钟成功缓存 / 1 分钟失败缓存）
  ├── auth.py         网页登录鉴权：PBKDF2 加盐密码哈希、随机会话 token（库存哈希）、登录失败限流
  ├── browser.py      单个 Chromium 实例懒启动、跨任务复用，任务间用独立 BrowserContext 隔离
  ├── ip_service.py   纯逻辑：IPv4 解析、可信 IP 合并/淘汰、多源交叉验证
  ├── session.py      会话文件原子写（0600），cookie 只存在这里
  └── db.py           SQLite：kv 状态 / apps / events / auth_password / auth_sessions
```

### 会话与保活

- 会话保存在 `data/session.json`（Playwright `storage_state` 格式，含 cookie），文件权限固定 `0600`，原子写入。
- 每次保活/登录/更新页面后都会调用 `context.storage_state()` 把**所有域**的最新 Cookie 覆盖落盘——企业微信在响应里轮换的 Cookie 会随之更新，因此保活更稳。
- 登录成功后自动触发一次「检测 IP → 如有变化即同步所有启用应用」。
- 退出登录会删除本地会话文件并记录事件。

### 可信 IP 合并策略

| 场景 | 行为 |
|---|---|
| 已有 `[A, B]`，新 IP `C`，上限 3 | `[A, B, C]`（保留旧 IP） |
| 已有 `[A, B, C]`，新 IP `D`，上限 3 | `[B, C, D]`（淘汰最旧的 A） |
| 已有 `[A, B]`，新 IP 已存在 | 不写入，直接记为成功「无需修改」 |
| 保存后回读缺少新 IP / 弹窗未关闭 | 判为失败，把页面错误文案写进应用状态 |

上限默认 3（企业微信自建应用「企业可信IP」上限为 3 个），可通过 `WECHATIP_TRUSTED_IP_LIMIT` 调整；不同版本或应用类型上限不同时请按实际修改。
写入文本框的默认分隔符是 `;`（与旧插件多出口行为一致），可通过 `WECHATIP_TRUSTED_IP_SEPARATOR` 改为 `\n` 等；读取时兼容换行、分号、逗号、空白混排。

### 登录失效判定

- 带会话访问管理后台被重定向回登录页 → 状态 `expired`，记录一次「登录已失效，请重新扫码登录」事件；前端总览页顶部出现红色告警条并给出「重新扫码登录」按钮。
- 未登录（从未扫码或已退出）→ 状态 `none`。
- 有会话文件但尚未校验 → `unknown`（启动后第一次保活/检测会很快给出结果）。
- 若已启用并配置好「企业微信通知」，以上失效/未登录事件还会触发自动推送登录二维码（见下一节）；服务启动时也会检查一次（没有会话文件/会话已过期 → 立即推送；有会话文件但未校验 → 先校验，失败再推送）。

### IP 来源与交叉验证

默认并发查询：`myip.ipip.net`、`ddns.oray.com/checkip`、`ip.3322.net`、`4.ipw.cn`（以上来自旧插件）、`api.ipify.org`、`icanhazip.com`（备选）。所有源都查，不随机跳过；按结果集合分组投票，≥2 票一致优先，票数并列时取配置顺序靠前的来源；全部失败则本次检测失败并保留上次 IP。可用 `WECHATIP_IP_SOURCES` 自定义。

---

## 登录与访问控制

从 **v0.1.3** 起 WeChatIP 自带登录鉴权，防止内网中其它设备直接打开页面操作。

### 账号与默认密码

| 项 | 值 |
|---|---|
| 默认用户名 | `admin`（**只能**用环境变量 `WECHATIP_USERNAME` 修改；页面/设置里仅只读展示，没有修改入口） |
| 默认密码 | `admin123456`（**首次部署直接可用**；**登录后请尽快在「设置 → 账号与安全」修改**） |
| 初始密码覆盖（可选） | `WECHATIP_PASSWORD`（≥ 8 位）：**仅在还没有自定义/初始哈希时**用于首次初始化；一旦初始化（无论用默认还是该环境变量），之后改环境变量不再影响已保存密码 |
| 修改密码 | 「设置 → 账号与安全」：当前密码 + 新密码（≥ 8 位）+ 确认新密码。当前会话保持登录，**其它已登录会话全部失效**；新密码成为唯一有效密码，旧密码/默认密码不再可用 |
| 退出登录 | 侧边栏底部（桌面）/「设置 → 账号与安全 → 退出当前登录」/移动端顶栏图标；仅退出当前网页登录，不影响已保存的企业微信托管会话（“退出企业微信登录”在总览的登录会话卡片里） |
| 忘记密码 | 停止容器后删除密码记录即可回退到初始/默认密码，再启动即可用 `admin`/初始密码登录：
`docker compose run --rm --entrypoint python wechatip -c "import sqlite3; c=sqlite3.connect('/app/data/wechatip.db'); c.execute('DELETE FROM auth_password'); c.execute('DELETE FROM auth_sessions'); c.commit()"`（数据卷 `./data` 里的其它状态不受影响） |

### 密码与会话的安全实现

- 密码哈希：**PBKDF2-HMAC-SHA256 + 16 字节随机盐**（默认 300,000 次迭代，`WECHATIP_PBKDF2_ITERATIONS` 可调），存储于 SQLite `auth_password` 表（`algo/iterations/salt_hex/hash_hex/updated_at`）；**不落明文**，日志、事件、API 响应、错误信息里都不出现密码/哈希。
- 初始密码处理：首次启动（没有任何密码记录）时把初始密码（`WECHATIP_PASSWORD` 或默认 `admin123456`）哈希后落库；此后修改密码写入新哈希，**不会回退默认密码**，重启/升级不丢（在 `./data/wechatip.db`）。
- 会话：登录成功生成 256 位随机 token（`secrets.token_urlsafe(32)`）写入 Cookie **`wechatip_session`**：`HttpOnly`、`SameSite=Lax`、`Path=/`、`Max-Age=604800`（默认 7 天，`WECHATIP_SESSION_TTL` 秒可调，300–7776000）；**HTTP 内网部署不强制 `Secure`**（否则 http 下无法登录），检测到 HTTPS（直连或 `X-Forwarded-Proto: https`）时自动加 `Secure`。服务端 `auth_sessions` 表只保存 token 的 **SHA-256 哈希**、用户名、创建/过期时间；过期会话自动清理。
- 登出/改密：登出删除当前 token 记录并清除 Cookie；改密码保留当前会话的 token、删除其它所有会话记录（其它浏览器/设备立即 401）；重放旧 token 无效。
- 保护范围：除 `/api/health`（Docker 健康检查，无鉴权 200）、`/api/auth/*`（`me`/`login`/`logout`/`password`）以及登录页所需的静态前端资源外，**所有 `/api/*` 都要求登录**，未登录返回 `401 {"detail":"未登录或登录已过期，请重新登录"}`（含 `/api/version`、`/docs` 等）；`/api/auth/password` 与 `/api/auth/logout` 在路由内校验会话。任意页面路径返回的都是同一个 SPA，由前端守卫在未登录时显示登录页（保留地址 hash，登录后回到原来想访问的页面；通知链接 `/?login=1` 在登录后自动打开企业微信扫码弹窗）。
- 防爆破：`/api/auth/login` 按**客户端 IP**（优先 `X-Forwarded-For` 首项）与**账号**分别计数；连续失败默认 **5 次**后锁定 **300 秒**（`WECHATIP_AUTH_MAX_FAILS` / `WECHATIP_AUTH_LOCK_SECONDS` 可调），锁定期间即使密码正确也返回 `429 {"detail":"登录失败次数过多，请在 N 分钟后重试"}` 并带 `Retry-After` 头；登录成功清零。计数保存在进程内存（重启清零）；失败/成功/登出/改密都会记入事件日志（不含密码/token）。
- 登录接口：`POST /api/auth/login {"username","password"}` → 成功 `200 {"ok":true,"username","expires_at"}` + `Set-Cookie`（token 只在 Cookie 里，不在响应体）；失败 `401 用户名或密码错误` / `429`；`GET /api/auth/me` → `{"authenticated","username","expires_at"}`（未登录也返回 200）；`POST /api/auth/logout` → 清除会话与 Cookie；`POST /api/auth/password {"current_password","new_password","confirm_password?"}` → `200 {"ok":true,"message","revoked_sessions"}` 或 `400` 中文原因（当前密码不正确 / 新密码长度至少 8 位 / 两次输入的新密码不一致 / 新密码不能与当前密码相同）。
- 前端：登录页与现有设计语言一致（暗色默认/亮色切换、品牌标识、用户名/密码、显示密码、错误提示、加载态、回车提交、移动端自适应）；侧边栏底部显示当前用户名与「退出」；设置页「账号与安全」展示只读用户名、退出当前登录、修改密码表单（客户端同步校验，后端再校验）；任意 API 返回 401 时自动回到登录页并提示「登录已过期，请重新登录」。

---

## 企业微信登录失效通知

> 目标：登录失效 / 未登录时，把**这一次的登录二维码直接推送到企业微信**，在微信里长按识别（或扫一扫）就能重新登录，不用再自己打开网页。

### 配置步骤

1. 在企业微信管理后台进入你的自建应用，拿到 **企业ID（corpid）**、**应用 AgentId**、**应用 Secret**，以及接收人的成员账号（或填 `@all`）。
2. 打开 WeChatIP 的「设置 → 企业微信通知」，填写上述字段、可选填站点地址（例如 `http://192.0.2.10:8723`，用于消息里的链接），打开「启用企业微信通知」并保存。
3. 点「发送测试消息」，确认手机企业微信收到测试文本。
4. （可选）用环境变量 `WECHATIP_NOTIFY_*` 作为默认值，页面里保存的值优先；Secret 在页面里**只写不读**——保存后接口/页面/事件日志都不会再出现明文，输入框留空表示保持原 Secret 不变。

### 触发与推送行为

| 情况 | 行为 |
|---|---|
| 保活发现 Cookie 失效 / 更新可信 IP 时被重定向登录页 / 更新时本地没有会话 / 启动时没有有效会话 | 自动启动扫码登录流程（与网页端**共用同一个 LoginManager 状态机**），推送一条 **textcard**（标题「WeChatIP 登录已失效」，附 `{站点地址}/?login=1` 链接）+ 一条 **image**（登录页 iframe 里 `img.qrcode_login_img` 的原始 PNG，经 `media/upload` 上传后以 image 消息发送） |
| 二维码过期（约 115 秒）仍未登录 | 自动重新生成二维码并再次推送；默认一次失效事件最多连续推送 **5 次**（`WECHATIP_NOTIFY_MAX_PUSHES`）、两次推送最小间隔 **30 秒**（`WECHATIP_NOTIFY_MIN_INTERVAL`）。达到上限后写一条事件提醒并停止，直到登录成功/重新保存通知配置/重启服务 |
| 扫码后进入「需要短信验证码」 | 推送一条文本：「已扫码，如提示需要短信验证码，请打开 {站点地址}/?login=1 输入验证码完成登录（短信验证码需在网页上输入）」——**同一轮扫码只推一次** |
| 登录成功（通知流程进行中） | 推送「WeChatIP 重新登录成功，Cookie 已恢复保活，可信 IP 将自动同步。」 |
| 用户主动「退出登录」 | **不会**自动触发登录二维码推送（静默直到下次登录成功，或重新保存通知设置）；保活/更新在退出后也不会触发 |
| 同一状态/同一二维码 | 只推送一次（按二维码 `expires_at` 去重；通知流程进行中重复的失效事件不会重开一轮） |
| 未配置 / 未启用通知 | 完全保持原有行为，不报错、不推送 |
| 推送失败 | 记录中文事件（含 errcode/errmsg，不含 Secret/token），按上限继续/停止；不拖垮保活与 IP 更新 |

- **网页端共享**：通知流程生成的二维码/验证码状态就是网页登录弹窗的状态——此时打开页面（或点消息里的 `?login=1` 链接自动弹出登录弹窗）会**复用正在进行的二维码或验证码面板**，不会重新生成；在网页上输入短信验证码即可完成登录，随后会收到成功通知。用户手动关闭该弹窗等价于取消本轮登录流程，通知也随之停止。
- **站点地址**：优先用配置的站点地址；留空时自动取最近一次访问本页面的 `Host`（反向代理场景会尊重 `X-Forwarded-Host`/`X-Forwarded-Proto`），都拿不到时退回 `http://localhost:8723`。消息链接为 `{站点地址}/?login=1`。
- **API 直连**：`GET /cgi-bin/gettoken`（缓存 access_token，过期前 60 秒刷新；40014/42001 失效时自动刷新并重试一次）→ `POST /cgi-bin/media/upload?type=image` → `POST /cgi-bin/message/send`（text / textcard / image）；API 基址默认 `https://qyapi.weixin.qq.com`，可用 `WECHATIP_WECOM_API_ORIGIN` 覆盖（测试指向本地 mock）。所有异常转成中文信息，**不包含 corpsecret / access_token / 含查询串的 URL**；`httpx` 的 INFO 访问日志已压到 WARNING，避免 Secret 出现在容器日志里。
- **通知通道状态**：总览「登录会话」卡片内显示「企业微信通知」状态（未配置 / 已关闭 / 已启用 / 正在推送登录二维码（n/max））；设置页显示更详细的配置状态与测试结果。
- **限制**：短信验证码仍然必须回到网页输入（企业微信应用消息无法完成网页内二次验证），所以通知里会在需要验证码时给出网页链接；出于企业微信 API 限制，服务器调用 `qyapi.weixin.qq.com` 的公网 IP 需在该应用的「企业可信IP」里（否则报 errcode 60020 —— 本项目管理的正是这个列表，但首次配置时可能仍需先在后台手动添加 NAS 公网 IP）。

---

## 版本检查与更新

- **当前版本号**：单一来源是 `pyproject.toml` 的 `version`（读取安装后的包元数据），可用环境变量 `WECHATIP_VERSION` 覆盖（Docker 构建时由 CI 通过 `--build-arg APP_VERSION=...` 注入）。前端侧边栏底部、「设置 → 关于与版本」都会显示当前版本。
- **后端接口**：`GET /api/version`（支持 `?force=1` 强制刷新）默认请求 `https://api.github.com/repos/NikoYomi/wechat-ip/releases/latest`（`Accept: application/vnd.github+json`，`User-Agent: wechatip/<当前版本>`），返回：
  ```json
  {"current":"0.1.3","latest":"0.2.0","has_update":true,"release_url":"https://github.com/NikoYomi/wechat-ip/releases/tag/v0.2.0","published_at":"...","release_notes":"...","checked_at":1798295507,"error":""}
  ```
  - 成功缓存 **5 分钟**，失败缓存 **1 分钟**；`force=1` 绕过缓存；
  - 语义化版本比较（忽略 `v` 前缀与 `-rc1`/`+build` 后缀，按 `x.y.z` 数字段逐位比较）；
  - Release 说明超过 6000 字会截断并追加 `…`；
  - GitHub 401/404/限流（403）、超时、网络错误、非法 JSON 等一律以中文 `error` 字段返回（HTTP 200），**不会 500**；
  - 仓库地址可用 `WECHATIP_UPDATE_URL` 覆盖（`owner/repo` 或完整 `releases/latest` API 地址；测试用本地 mock 服务器）。
- **私有仓库（Private）下的行为**：
  - 可选环境变量 **`WECHATIP_GITHUB_TOKEN`**（GitHub Token，仅需读取 Releases/仓库内容的权限）：存在时请求 GitHub API 带 `Authorization: Bearer <token>`；该 Token 只用于请求头，**不会出现在任何 API 响应、页面、事件日志或错误信息里**（`/api/settings`、`/api/status` 均不返回）。
  - **未配置 token 且 GitHub API 返回 404**（私有仓库匿名不可见）时，自动回退到公开的 GHCR 镜像标签列表判定最新版本：
    1. `GET {GHCR基址}/token?service=ghcr.io&scope=repository:<repo>:pull` 匿名获取令牌（内存缓存，到期前自动刷新；遇到 401 自动刷新并重试一次）；
    2. `GET {GHCR基址}/v2/<repo>/tags/list`（`Authorization: Bearer <token>`）；
    3. 从 tags 里筛出形如 `x.y.z` 或 `vx.y.z` 的版本号（`latest`、`sha-<哈希>`、`0.2` 等忽略），取语义版本最大者作为 `latest`；`has_update = latest > current`；
    4. 此时 `release_url` 为 `https://github.com/NikoYomi/wechat-ip/releases`（Releases 页），`release_notes` / `published_at` 为空、`error` 为空；
    5. GHCR 令牌/标签接口失败、没有可识别版本标签、网络错误等，才以中文 `error` 返回。
  - 配置了 token 但 GitHub 仍返回 401/404 时不回退 GHCR（直接给出中文错误说明 Token 无效/无权限/未发布 Release）。
  - GHCR 回退相关环境变量：`WECHATIP_GHCR_API_ORIGIN`（默认 `https://ghcr.io`，可指向镜像/本地 mock）、`WECHATIP_GHCR_REPOSITORY`（默认 `nikoyomi/wechat-ip`）。CI 推送的 tag 同时包含 `0.1.1` 与 `v0.1.1`，正好可被识别；GitHub Release 仍然建议创建（用于展示更新说明，且 token 模式/公开仓库走 Release API）。
- **前端行为**：
  - 页面加载时自动检查一次（静默失败，不打扰使用）；有更新时在页面顶部显示「发现新版本 vX」横幅：当前版本 → 最新版本、发布时间、Release 说明（有内容时才显示可滚动区块，GHCR 回退等无说明场景正常显示不报错）、「前往 GitHub 查看 Release」按钮；可点「忽略此版本」（写入 `localStorage`，只在版本号变化时重新提示）或「本次不再提醒」（写入 `sessionStorage`，关闭标签页后恢复提醒）。
  - 「设置 → 关于与版本」：显示当前版本、项目主页/Releases 链接、「检查更新」按钮及结果（已是最新版本 / 发现新版本 + Release 链接 / 失败原因可重试）；无 Release 说明/发布时间时该区块同样正常显示。

---

## 如何发版（GHCR 镜像 + 版本检查）

1. 修改 `pyproject.toml` 的 `version`（例如 `0.2.0`）并提交；同步更新 `README.md` 的「当前版本」。
2. 打 tag 并推送：`git tag v0.2.0 && git push origin v0.2.0`（同时把 main 推上 GitHub）。
3. GitHub Actions（`.github/workflows/docker-publish.yml`）会：
   - 校验 tag 版本与 `pyproject.toml` 一致（不一致直接失败，避免版本混乱）；
   - 用 buildx 构建 `linux/amd64` 镜像并推送到 **`ghcr.io/nikoyomi/wechat-ip`**，标签包括：`latest`、`sha-<短哈希>`，tag 推送时额外有 `0.2.0`、`v0.2.0`、`0.2`；使用 GitHub Actions 缓存（`type=gha`）；
   - `push` 到 `main`（非 tag）也会构建并更新 `latest` 与 `sha-<短哈希>`；支持手动 `workflow_dispatch`。
4. 在 GitHub 上基于该 tag **创建 Release** 并填写说明（推荐）——公开仓库/配置了 `WECHATIP_GITHUB_TOKEN` 时 `/api/version` 读取的 `releases/latest` 就是它，旧版本实例即可看到「发现新版本」与更新说明。**即使不创建 Release**，私有仓库（匿名 GitHub API 404）也会回退到公开 GHCR 镜像标签，CI 推送的 `0.1.1`/`v0.1.1` 已足够让旧版本检测到新版本（只是没有 Release 说明/发布时间）。
5. NAS 升级：`docker compose pull && docker compose up -d`（默认 compose 只用 GHCR 镜像，不会本地构建）。

其他工作流：`.github/workflows/ci.yml` 在 push 到 main / PR 时运行后端 `uv run pytest -v`（含本地假站点/假 API 的 Playwright 端到端）与前端 `npm test` + `npm run build`。

> GHCR package 现已由工作流在推送后自动设为 Public（匿名可拉取/可读标签，版本检查的 GHCR 回退依赖这一点）；若你 fork 或改名，请同步修改 workflow 里的公开步骤与 `WECHATIP_GHCR_REPOSITORY`。

---

## 快速开始（Docker Compose）

> 需要 NAS/服务器上有 Docker 与 Docker Compose v2。

默认 `docker-compose.yml` **只声明 GHCR 镜像、不包含 `build:`**，所以在飞牛 NAS 的 Compose 界面点「构建」/普通 `docker compose up -d` 都只会拉取/使用镜像，不会触发很慢的本地 `docker build`。

```bash
# 默认用法（推荐）：拉取 GitHub Actions 构建好的 GHCR 镜像并启动
docker compose pull
docker compose up -d

# 可选：本地从源码构建（需要访问 npm / PyPI / Playwright CDN，NAS 上较慢）
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

# 查看日志（确认启动成功）
docker compose logs -f wechatip
```

- 镜像：`${WECHATIP_IMAGE:-ghcr.io/nikoyomi/wechat-ip:latest}`，可用环境变量 `WECHATIP_IMAGE` 覆盖（例如国内访问 ghcr.io 慢时可设为 `ghcr.nju.edu.cn/nikoyomi/wechat-ip:latest`，或写进 `.env`）。
- 本地构建的 `build: .` 放在可选叠加文件 `docker-compose.build.yml`，与基础文件一起使用时仍写入/使用同一个 `image` 标签。

启动后访问：**`http://<NAS_IP>:8723`**

- 端口：`8723`（可在 `docker-compose.yml` 的 `ports` 中改左侧宿主端口；容器内始终监听 8723）
- 持久化：`./data:/app/data`（SQLite 数据库 `wechatip.db` 与会话文件 `session.json` 都在这里，升级/重启不会丢登录）
- 健康检查：`GET /api/health`

首次使用流程：

0. 打开页面 → 先用默认账号 **`admin` / `admin123456`** 登录（可在 `docker-compose.yml` 用 `WECHATIP_USERNAME` / `WECHATIP_PASSWORD` 改用户名与初始密码）；随后到「设置 → 账号与安全」修改默认密码。
1. 登录后在总览页 → 点击「扫码登录」→ 用企业微信 App 扫码并在手机上确认（若提示短信验证，在弹窗里输入短信验证码）。
2. 进入「应用管理」，把自建应用的管理页地址（如 `https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002`）或应用 ID（`1000002`）粘贴到输入框 → 「添加应用」。**可一次输入多个**（用逗号/中文逗号/分号/顿号/空格/换行分隔，如 `1000002, 1000003、1000004`），系统逐项规范化并全部添加：重复的自动跳过、无效项逐条提示原因；结果面板会列出已添加/已跳过/无效项。
3. 回到「总览」：当前公网 IP、来源一致性、上次/下次检测、登录会话心跳一目了然；IP 变化时会在下一次检测自动更新所有已启用应用的可信 IP。也可以点「立即更新可信 IP」手动触发。
4. （可选）在「设置 → 企业微信通知」配置通知，之后登录失效会自动把登录二维码推送到企业微信（见[企业微信登录失效通知](#企业微信登录失效通知)）。
5. 在「事件日志」查看每次登录、检测、更新结果；「设置 → 关于与版本」可查看当前版本并检查更新。

停止 / 升级：

```bash
docker compose down                     # 停止（data/ 保留）
docker compose pull && docker compose up -d   # 拉取新版 GHCR 镜像并启动
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build  # 或本地重新构建
```

**数据备份**：只需备份 `./data` 目录（包含会话，属于敏感数据，注意权限）。**重置登录**：页面点「退出登录」，或停止容器后删除 `./data/session.json`。

---

## 配置项（环境变量）

均可写在 `docker-compose.yml` 的 `environment` 中；可不写，使用默认值。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `WECHATIP_PORT` | `8723` | 容器内监听端口（改端口需同时改 compose 的 ports 映射） |
| `WECHATIP_DATA_DIR` | `/app/data`（本地开发为 `<项目>/data`） | 数据目录（SQLite + 会话文件） |
| `WECHATIP_IP_CHECK_INTERVAL` | `180` | 公网 IP 检测间隔（秒，30–3600）；也可在页面「设置」中改 |
| `WECHATIP_KEEPALIVE_INTERVAL` | `300` | Cookie 保活间隔（秒，30–3600）；也可在页面「设置」中改 |
| `WECHATIP_AUTO_UPDATE` | `1` | IP 变化后是否自动更新可信 IP（`1`/`0`）；也可在页面「设置」中改 |
| `WECHATIP_TRUSTED_IP_LIMIT` | `3` | 单个应用可信 IP 数量上限，超限淘汰最旧 |
| `WECHATIP_IP_SOURCES` | 6 个默认源（见上） | 逗号分隔的 IP 查询源 URL |
| `WECHATIP_SOURCE_TIMEOUT` | `6` | 单个 IP 源超时（秒） |
| `WECHATIP_TRUSTED_IP_SEPARATOR` | `;` | 写入企业微信文本框时的 IP 分隔符（支持 `\n`） |
| `WECHATIP_LOGIN_QR_TTL` | `115` | 登录二维码展示有效期（秒） |
| `WECHATIP_HEADLESS` | `1` | 是否无头运行 Chromium（调试可设 `0`，需有显示器） |
| `WECHATIP_USERNAME` | `admin` | 网页登录用户名（只能通过环境变量设置，页面只读；字母/数字/`_ . @ -`，1–64 位） |
| `WECHATIP_PASSWORD` | 空（默认初始密码 `admin123456`） | 初始登录密码（≥ 8 位）；**仅在还没有保存过密码哈希时**用于首次初始化，之后以页面修改的密码为准 |
| `WECHATIP_SESSION_TTL` | `604800` | 网页登录会话有效期（秒，默认 7 天，300–7776000） |
| `WECHATIP_AUTH_MAX_FAILS` | `5` | 连续登录失败次数上限（2–50），达到后锁定 |
| `WECHATIP_AUTH_LOCK_SECONDS` | `300` | 登录锁定时间（秒，10–86400） |
| `WECHATIP_PBKDF2_ITERATIONS` | `300000` | 密码哈希 PBKDF2-HMAC-SHA256 迭代次数（1000–2000000） |
| `WECHATIP_PAGE_TIMEOUT` | `45` | 打开管理后台/应用页并等待渲染完成的总预算（秒，3–600）；超时自动重试一次。弱性能 NAS（如 J1900）可适当加大 |
| `WECHATIP_ACTION_TIMEOUT` | `15` | 单个页面动作等待预算（秒，1–300）：等配置入口、编辑框、保存后弹窗关闭 |
| `WECHATIP_USER_AGENT` | 桌面版 Chrome UA | 浏览器 User-Agent |
| `WECHATIP_WECOM_ORIGIN` | `https://work.weixin.qq.com` | 企业微信管理后台源地址（测试时可指向本地假站点） |
| `WECHATIP_BROWSER_EXECUTABLE` | 空 | 指定使用系统 Chrome/Chromium 可执行文件（否则用 Playwright 下载的 headless shell） |
| `WECHATIP_STATIC_DIR` | 自动探测（源码 `<项目>/web/dist` → 容器 `/app/web/dist` → 当前目录） | 前端构建产物目录；Dockerfile 已显式设为 `/app/web/dist` |
| `TZ` | `Asia/Shanghai` | 容器时区（事件时间在前端按浏览器本地时区显示） |
| `WECHATIP_WECOM_API_ORIGIN` | `https://qyapi.weixin.qq.com` | 企业微信应用消息 API 基址（测试时指向本地 mock） |
| `WECHATIP_NOTIFY_ENABLED` | `0` | 是否启用登录失效通知（`1`/`0`）；页面保存的通知配置优先 |
| `WECHATIP_NOTIFY_CORPID` | 空 | 通知应用的企业ID（corpid）默认值 |
| `WECHATIP_NOTIFY_AGENT_ID` | `0` | 通知应用的 AgentId 默认值 |
| `WECHATIP_NOTIFY_SECRET` | 空 | 通知应用的 Secret 默认值（页面填写后以页面为准，只写不读） |
| `WECHATIP_NOTIFY_TOUSER` | `@all` | 接收人默认值，多个用 `\|` 分隔 |
| `WECHATIP_NOTIFY_BASE_URL` | 空 | 通知消息里的站点地址默认值（留空自动取最近访问地址） |
| `WECHATIP_NOTIFY_MAX_PUSHES` | `5` | 一次失效事件最多连续推送二维码次数（1–20） |
| `WECHATIP_NOTIFY_MIN_INTERVAL` | `30` | 两次推送二维码的最小间隔秒数（0–3600） |
| `WECHATIP_UPDATE_URL` | 空（= `NikoYomi/wechat-ip`） | 检查更新的仓库：`owner/repo` 或完整的 `releases/latest` API 地址 |
| `WECHATIP_GITHUB_TOKEN` | 空 | 可选 GitHub Token：私有仓库读取 Release 时带 `Authorization: Bearer`；绝不回显/记日志 |
| `WECHATIP_GHCR_API_ORIGIN` | `https://ghcr.io` | 私有仓库无 token 时回退查询镜像标签的 GHCR API 基址（可指向 mock/镜像） |
| `WECHATIP_GHCR_REPOSITORY` | `nikoyomi/wechat-ip` | 回退查询的 GHCR 镜像仓库（`owner/name`） |
| `WECHATIP_VERSION` | 空（= `pyproject.toml` 版本） | 覆盖当前版本号（Docker 构建时由 CI 注入 tag 版本） |

页面「设置」中修改的检测/保活间隔、自动更新开关与企业微信通知配置会保存到 SQLite（`kv` 表的 `settings` / `notify_settings`），优先级高于环境变量；`WECHATIP_TRUSTED_IP_LIMIT`、`WECHATIP_NOTIFY_MAX_PUSHES` 等其余项仅由环境变量控制。通知配置里如果留空（如未填站点地址、Secret 输入框为空），分别表示自动取访问地址 / 保持原 Secret 不变。

---

## 本地开发

环境要求：Python ≥ 3.12（推荐用 [uv](https://docs.astral.sh/uv/)）、Node.js ≥ 22。

```bash
# 后端依赖（在项目根目录）
uv sync
# 如本机没有系统 Chrome，需要安装 Playwright 的 headless Chromium（也可设置 WECHATIP_BROWSER_EXECUTABLE 指向系统 Chrome）
uv run playwright install chromium-headless-shell

# 后端（默认 0.0.0.0:8723；若 web/dist 已构建会自动托管前端）
uv run python -m wechatip.main

# 前端开发（另开终端；Vite 开发服务器 http://localhost:5173 会把 /api 代理到 8723）
cd web && npm install && npm run dev

# 前端生产构建（输出到 web/dist，由后端托管）
cd web && npm run build
```

### 测试

```bash
# 后端测试（337 项：IP 逻辑、应用 ID 规范化、批量添加、存储、调度器、API、登录鉴权（默认账号/密码哈希/会话 Cookie/限流/改密码/持久化）、通知、版本检查（含私有仓库 GHCR 回退）、容器路径与 Compose 拆分校验、慢渲染页面等待/重试/诊断，
# 以及针对本地假企业微信后台 / 假企业微信消息 API / 假 GitHub API 的真实 Playwright 端到端测试）
uv run pytest -v

# 若本机没有 Playwright 自带浏览器，可用系统 Chrome 跑浏览器测试（未设该变量且未安装浏览器时，浏览器测试会自动跳过）：
WECHATIP_BROWSER_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" uv run pytest -v

# 界面冒烟测试 + 截图（启动本地演示服务，用真实浏览器走完登录页（错误提示/亮暗主题/回车提交）/改密码/退出/登录后回到原页面/401 自动回登录页/批量添加应用/更新 IP/扫码弹窗/验证码/过期刷新/移动端/
# 通知配置与测试发送/过期告警自动推送/发现新版本提示（忽略、本次不再提醒、关于页检查更新）等全流程）
uv run python 测试/scripts/ui_smoke.py

# 前端测试（30 项：格式化函数、批量输入预览、登录/改密码表单校验、更新提示的忽略/稍后提醒偏好）
cd web && npm test

# 类型检查
cd web && npx tsc --noEmit
```

测试与演示相关文件全部在 `测试/` 目录：

- `测试/backend/`：pytest 测试、内存替身（`fakes.py`）、本地假企业微信后台（`mock_wecom.py`，可 `python3 测试/backend/mock_wecom.py 8899` 单独启动）、本地假企业微信消息 API（`mock_wecom_api.py`，gettoken / message/send / media/upload，可注入 errcode 故障）、本地假 GitHub Releases API（`mock_github_server.py`）、本地假 GHCR API（`mock_ghcr_server.py`：匿名 token + 镜像标签 + 故障注入）；
- `测试/web/`：Vitest 测试（格式化函数与批量输入预览、登录/改密码表单校验 `authValidation.ts`、`version.ts` 的忽略/稍后提醒逻辑）；
- `测试/scripts/`：本地演示服务（`demo_server.py`）与界面冒烟/截图脚本（`ui_smoke.py`），使用假的企业微信自动化、假 IP 检测器、假企业微信消息 API 与假 GitHub API，**不会访问真实企业微信或外网**；
- `测试/screenshots/`：界面截图（见下方「界面截图」）。

`测试/` 内的假数据只使用文档保留地址（`192.0.2.x` / `198.51.100.x` / `203.0.113.x`）与假应用 ID（`1000002` 等）、假 Secret（`test-secret-*` / `demo-*`）。

---

## 安全与隐私

- **Cookie 只保存在服务端** `data/session.json`（权限 `0600`），不进入 SQLite、不进入事件日志、不出现在任何 API 响应中；页面上只展示会话状态与时间。
- **GitHub Token（`WECHATIP_GITHUB_TOKEN`）只来自环境变量**，不写入 SQLite、不通过任何接口返回（`/api/settings`、`/api/status` 均无此字段），只作为请求 GitHub API 的 `Authorization` 头；错误信息与事件日志不包含它。
- **通知设置里的应用 Secret 只写不读**：保存在本地 SQLite（`data/wechatip.db` 的 `kv` 表），任何 API 响应只返回 `has_secret` 布尔值；页面输入框不回显、事件日志不记录；调用企业微信 API 失败时的错误信息不含 Secret / access_token / 含查询串的 URL；`httpx` 的 INFO 访问日志被压到 WARNING，避免 Secret 出现在容器日志。与 `session.json` 一样，`data/` 目录属于敏感数据，备份/分享前请注意。
- 事件日志与 Python 日志不记录 Cookie/Token；异常消息会截断后再展示。
- `data/` 与测试临时产物已加入 `.gitignore`，不会被提交。
- **内置登录鉴权**（v0.1.3 起，替代旧的“无鉴权”状态）：除 `/api/health`、`/api/auth/*` 与登录页静态资源外，所有 `/api/*` 均需登录；密码只存 PBKDF2-HMAC-SHA256 加盐哈希，会话 token 只存 SHA-256 哈希，明文密码/token 不落盘、不进日志/事件/接口响应。但它是为**内网自托管**设计的单账号方案：HTTP 部署下 Cookie 不带 Secure（仅检测到 HTTPS 或 `X-Forwarded-Proto=https` 时加 Secure），**仍不要把 8723 端口直接映射到公网**；外网访问请走 HTTPS 反向代理或 VPN，首次登录后立即修改默认密码。全部环境变量在 `docker-compose.yml` 中有注释。
- 容器内以 root 运行以便 Chromium 与挂载目录（NAS 上常见 root 属主的 `./data`）正常工作；Chromium 以 `--no-sandbox` 无头模式运行，仅访问企业微信管理后台与你配置的 IP 查询源；通知功能会访问 `qyapi.weixin.qq.com`（可配），版本检查会访问 `api.github.com`（可配/可关闭网络）。

---

## 待真实环境验证清单

开发阶段没有扫码登录真实企业微信（按要求），以下项目用本地假站点做了等价验证，但**首次部署后请按此清单确认**：

1. **登录二维码提取**：真实登录页 `iframe` 内的 `img.qrcode_login_img` 选择器是否仍匹配（如页面改版需更新 `backend/wechatip/login.py` 的 `_find_qr_src`）。
2. **登录成功判定**：扫码确认后页面跳转与成功特征（`.frame_nav`、`#_hmt_click`、`.index_colLeft` 等，见 `wecom.py` 的 `LOGIN_SUCCESS_SELECTORS`）。
3. **短信验证码**：真实页面 `.receive_captcha_panel` / `.confirm_btn` 的输入方式（当前会先找面板内 `input` 聚焦键入，找不到则点击面板后直接键盘输入）。
4. **保存确认**：真实点击 `.js_ipConfig_confirmBtn` 后弹窗关闭方式、是否存在「确定修改」二次确认（已注册自动接受对话框）、重新打开弹窗的按钮是否稳定。若真实页面在保存后刷新整页，回读步骤会自动重新定位「配置」链接。
   - 复核（0.1.2 对应 199 NAS 实际环境）：J1900 上真实管理后台渲染耗时是否在默认 45 秒预算内；若仍超时，失败消息现在会给出 `URL=/标题=/正文=` 诊断，据此决定是否加大 `WECHATIP_PAGE_TIMEOUT`。
5. **可信 IP 上限**：默认为 3；若你的应用类型允许更多/更少，请设置 `WECHATIP_TRUSTED_IP_LIMIT`。
6. **多 IP 分隔符**：默认 `;`；若真实文本框只接受换行，请设 `WECHATIP_TRUSTED_IP_SEPARATOR=\n`。
7. **保活效果**：企业微信实际会话时长与保活间隔的匹配情况——观察「上次保活」是否持续推进、会话是否长期保持有效；若仍经常过期，可把保活间隔调小（如 120 秒）。
8. **附加风控**：如果扫码后出现滑块、人脸等无法自动处理的验证，页面会停留在登录中或提示超时，此时请在浏览器中手动完成一次登录（或把 `WECHATIP_HEADLESS=0` 排查）。
9. **企业微信通知的真实 API**：首次在「设置 → 企业微信通知」填入真实 corpid / AgentId / Secret / 接收人并保存后点「发送测试消息」，确认能收到文本（若报 60020，先在管理后台把 NAS 公网 IP 加入该应用的「企业可信IP」）；触发一次真实登录失效（例如手动让会话过期或重启后换掉会话），确认能收到 textcard + 二维码图片消息，且在手机企业微信里扫码后网页弹窗能复用同一状态输入短信验证码、成功后收到「重新登录成功」通知。本地开发仅用 `mock_wecom_api.py` 等价验证过协议与流程。
10. **登录鉴权**：升级到 0.1.3 后首次打开应显示登录页，用默认 `admin` / `admin123456` 登录；到「设置 → 账号与安全」改密码（另一个浏览器/设备用旧会话应立即 401）；重启容器后新密码仍有效、旧密码失效；登出后需重新登录；如果前面有反向代理请确认 `X-Forwarded-Proto`/`Host` 传递正确（影响 Secure Cookie 与限流 IP）。
11. **版本检查**：公开仓库/配置 `WECHATIP_GITHUB_TOKEN` 时走 GitHub `releases/latest`；私有仓库匿名 404 时回退 GHCR 标签列表（`ghcr.io/v2/nikoyomi/wechat-ip/tags/list`）。推新版本 tag 并在 NAS 拉新镜像后，旧容器点「设置 → 关于与版本 → 检查更新」应看到「发现新版本」（无 Release 说明）；本地测试用 `mock_github_server.py` + `mock_ghcr_server.py` 覆盖了成功/404/401/限流/超时/缓存/token 缓存与 401 刷新/截断等分支，真实 GHCR/GitHub 端点仍需首次发版后确认。

如果真实页面与选择器不符，日志事件里会出现「未找到「企业可信IP」的配置入口」或「登录页面未找到二维码」等明确提示，选择器集中在 `backend/wechatip/wecom.py` 与 `login.py` 顶部常量，便于更新。

---

## 已知限制

- 单账号：只维护一个企业微信管理员账号的会话。
- **企业微信通知**：短信验证码仍需回到网页输入（应用消息无法完成网页二次验证，通知会在该状态给出网页链接）；一次失效事件连续推送二维码达上限（默认 5 次）或登录二维码多次生成失败后会暂停自动推送，直到登录成功、重新保存通知设置或重启服务；主动「退出登录」后静默直到下次登录成功；调用企业微信 API 的服务器公网 IP 需在该应用的「企业可信IP」白名单中（否则 errcode 60020）；二维码以图片消息发送（`media/upload` 得到的 media_id 有效期约 3 天，仅用于当次推送）。
- **登录鉴权（单账号、内网导向）**：只有一个管理员账号，用户名只能改环境变量（改后旧会话仍显示旧用户名直到重新登录，密码不变）；没有 2FA/找回密码流程（忘记密码按上文命令清空 `auth_password`）；会话是绝对过期（默认 7 天，不滑动续期）；登录失败限流计数在内存中，容器重启清零；HTTP 部署 Cookie 不带 Secure（需 HTTPS/反代才加密传输）。
- **弱性能 NAS 与慢渲染**：企业微信管理后台 SPA 在 Celeron J1900 等设备上首次渲染可能需要十几秒；默认页面预算 45 秒、超时重试一次、单个动作 15 秒（可用 `WECHATIP_PAGE_TIMEOUT`/`WECHATIP_ACTION_TIMEOUT` 调整）。若网络/设备更慢仍超时，失败消息会带 URL/标题/正文摘要，可再加大预算；单应用最坏耗时约为 `2 × (PAGE_TIMEOUT + 单次动作)`，应用多时请耐心等待或错峰手动更新。
- **批量添加**：一次最多 50 项；只识别以逗号/分号/顿号/空格/换行分隔的纯 ID 或应用管理页地址（URL 本身不能包含这些分隔符）；输入内重复只保留第一次出现并提示，已存在的应用跳过。
- **版本检查**：公开仓库/配置 token 时依赖 GitHub Releases API（匿名访问有每小时 60 次的限流，命中后显示中文错误并缓存 1 分钟）；私有仓库未配置 token 且 GitHub 404 时回退 GHCR 镜像标签——只能识别严格的 `x.y.z` / `vx.y.z` 标签（`latest`、`sha-*`、`1.2`、`1.2.3-rc1` 等忽略），且没有 Release 说明/发布时间，`release_url` 指向 Releases 页；GHCR 标签列表未分页（当前镜像标签远少于 100 个，超过时需改用 token 模式）；版本比较只按 `x.y.z` 数字段（忽略 `v` 前缀与预发布后缀）；Release 说明超过 6000 字会截断。
- 不自动处理超出短信验证码之外的风控（滑块、人脸等）。
- 浏览器自动化依赖企业微信管理后台当前页面结构；后台改版可能导致选择器失效（见上节）。
- 每个应用依次串行更新（避免并发触发风控），应用很多时一轮更新时间会相应变长。
- 多出口 IP 仅支持「IP 查询源本身返回多个 IP」的场景，不支持按网卡/出口程序化探测。

## 常见问题

- **页面提示「无法连接到服务」**：确认容器正在运行（`docker compose ps`），或刷新重试；状态栏会保留上次数据并给出提示。
- **登录相关**：默认账号 `admin`、默认密码 `admin123456`（升级后第一次打开先登录；登录后请改密码）。提示「用户名或密码错误」→ 检查 `WECHATIP_USERNAME` 与密码（注意不是企业微信密码）；提示「登录失败次数过多，请在 N 分钟后重试」→ 触发了登录限流（默认 5 次失败锁 5 分钟），等或重启容器；忘记密码见[登录与访问控制](#登录与访问控制)的重置命令；「登录已过期，请重新登录」→ 会话到期或改密码导致其它会话失效，重新登录即可。注意「退出登录」（网页鉴权）与总览登录会话卡片里的「退出企业微信登录」（清除企业微信托管会话）是两件事。
- **「登录已失效，请重新扫码」**：点击横幅里的「重新扫码登录」重新扫码即可；重新登录成功后会自动补一次可信 IP 同步。若已启用企业微信通知，直接在企业微信里扫推送来的二维码即可，点消息卡片或 `?login=1` 链接会打开页面并自动弹出登录弹窗（复用同一张二维码/验证码状态）。
- **应用更新失败「保存后配置弹窗未关闭：…」**：括号里通常是企业微信返回的错误（如超出上限、IP 格式不允许），弹窗出现错误提示时会立即返回；修正后点「立即更新可信 IP」重试。
- **更新失败提示「应用页面加载超时，未能进入管理后台（已重试 1 次）：URL=…；标题=…；正文=…」**（0.1.1 及以前只等 8 秒，弱性能 NAS 上常误报）：0.1.2 起默认等待 45 秒并自动重试一次；仍失败时看诊断——`URL` 不是 `…/wework_admin/frame#apps/modApiApp/<id>` 说明被重定向/网关拦截，`标题`/`正文` 显示是否停在登录页、错误页或空白加载中。可适当增大 `WECHATIP_PAGE_TIMEOUT`（如 90）与 `WECHATIP_ACTION_TIMEOUT`（如 30）后重启容器。
- **添加多个应用**：在应用管理页输入框一次粘贴多个 ID/地址（逗号/中文逗号/分号/顿号/空格/换行均可）；结果面板会逐条列出已添加、已跳过（重复）和无效项及原因。只有空输入或超过 50 项会整体拒绝，其它情况不会因为一个坏项而全部失败。
- **添加应用时提示无法识别**：请粘贴应用管理页完整地址（含 `#apps/modApiApp/<数字>`）或纯数字应用 ID。
- **「发送测试消息」失败**：常见原因——`40013/40001`（corpid 或 Secret 填错）、`60020`（服务器公网 IP 不在该应用的「企业可信IP」白名单里，请先在管理后台手动加上 NAS 的公网 IP）、`81013`（接收人无效，检查 touser 成员账号或直接用 `@all`）、`40056`（AgentId 填错）。错误信息（含 errcode）会显示在按钮下方并记入事件日志。
- **收不到登录失效通知**：确认通知已启用且配置完整（设置页右上角状态应为「已启用」）、没有点过「退出登录」（退出后静默到下次登录成功，或重新保存通知设置）、看「事件日志」里是否有「检测到登录失效，已通过企业微信推送登录二维码」或发送失败原因；推送上限（默认 5 次）用完后需重新登录/保存设置/重启。
- **版本提示一直出现 / 想恢复提醒**：横幅上点「忽略此版本」会永久忽略该版本号（新版本仍会提示）；「本次不再提醒」只在当前浏览器标签页会话内生效。清除浏览器站点数据可重置。
- **私有仓库（Private）下「检查更新」返回 404**：`0.1.1` 起会自动回退 GHCR 镜像标签（要求 GHCR package 为 Public）；若仍失败，可设置 `WECHATIP_GITHUB_TOKEN`（读取 Releases 权限）走 Release API，或检查 `WECHATIP_GHCR_REPOSITORY` 是否与本仓库一致。
- **`0.1.0` 容器里打开页面 404 / 显示「前端尚未构建」**：`0.1.1` 已修复（Dockerfile 显式设置 `WECHATIP_STATIC_DIR=/app/web/dist`，且默认路径解析在 pip 安装布局下会兜底 `/app/web/dist` 与 `/app/data`），升级镜像即可。
- **飞牛 NAS 的 Compose「构建」很慢 / 不想本地构建**：默认 `docker-compose.yml` 已不含 `build:`，只拉 GHCR 镜像；需要本地构建时才叠加 `-f docker-compose.build.yml`。
- **想换端口**：修改 `docker-compose.yml` 中 `ports` 左侧端口即可（如 `"18723:8723"`）。
- **查看容器日志**：`docker compose logs -f wechatip`（只有运行日志，不含 Cookie/Secret）。
- **`docker compose pull` 拉不到镜像（unauthorized / denied）**：GHCR package 首次发布后默认可能是私有的——在 GitHub 仓库的 Packages 设置里把 `wechat-ip` 设为 Public，或在 NAS 上先 `docker login ghcr.io`。
- **`docker compose build` 很慢或下载失败**：构建需要访问 npm、PyPI 与 Playwright 浏览器 CDN（下载约 100MB 的 headless shell）。网络不佳时优先使用 GHCR 镜像（`docker compose pull`）；必须本地构建时可配置代理/镜像源，或设置 `PLAYWRIGHT_DOWNLOAD_HOST` 指向可用的 Playwright 镜像。

---

## 项目结构

```
WeChatIP/
├── Dockerfile / docker-compose.yml / docker-compose.build.yml / .dockerignore
├── LICENSE（MIT） / README.md
├── pyproject.toml / uv.lock
├── .github/
│   ├── workflows/docker-publish.yml   # 构建并推送 ghcr.io/nikoyomi/wechat-ip
│   ├── workflows/ci.yml               # 后端 pytest + 前端 test/build
│   └── ISSUE_TEMPLATE/                # 问题反馈模板
├── backend/wechatip/          # FastAPI 后端
│   ├── main.py  api.py  config.py  db.py  session.py
│   ├── scheduler.py  ip_service.py  app_ids.py
│   ├── browser.py  wecom.py  login.py
│   ├── auth.py                         # 网页登录鉴权（密码哈希 / 会话 / 限流）
│   └── notify.py  version.py          # 企业微信通知 / 版本检查
├── web/                       # React + TypeScript + Vite + Tailwind CSS v4 前端
│   ├── index.html  vite.config.ts  tsconfig.json  package.json
│   └── src/{main.tsx,App.tsx,styles.css,api.ts,hooks.ts,format.ts,version.ts,authValidation.ts,icons.tsx,types.ts}
│       ├── components/{AppShell,LoginPage,LoginModal,Toast,EventRow,UpdateNotice,ui}.tsx
│       └── pages/{Dashboard,AppsPage,EventsPage,SettingsPage}.tsx
├── 测试/                      # 测试、假站点/假 API、演示与截图（见“测试”一节）
├── docs/superpowers/          # 设计文档与实施计划
└── .claude/skills/            # 开发使用的技能（superpowers / ui-ux-pro-max）
```

## 界面截图

截图均由 `uv run python 测试/scripts/ui_smoke.py` 用真实浏览器驱动本地演示服务生成，保存在 `测试/screenshots/`：

| 页面 | 截图 |
|---|---|
| 登录页（暗色 / 错误提示 / 亮色 / 会话过期回登录 / 移动端） | `00a-login-dark.png` · `00b-login-error.png` · `00c-login-light.png` · `00e-login-session-expired.png` · `00d-mobile-login.png` |
| 总览（暗色 / 亮色） | `01-dashboard-dark.png` · `02-dashboard-light.png` |
| 应用管理（单个 / 批量添加结果） | `03-apps.png` · `03b-apps-batch-add.png` |
| 事件日志 | `04-events.png` |
| 设置（基础 / 企业微信通知 + 测试发送 / 关于与版本 / 账号与安全 + 修改密码） | `05-settings.png` · `05b-settings-notify.png` · `05c-settings-about.png` · `05d-settings-password.png` |
| 扫码登录弹窗（二维码 / 短信验证码 / 错误 / 成功 / 过期） | `07-login-qr.png` · `12-login-captcha.png` · `13-login-captcha-error.png` · `14-login-success.png` · `15-login-expired.png` |
| 登录失效告警（已启用通知 → 自动推送二维码） | `16-dashboard-session-expired.png` |
| 发现新版本提示 / 关于页检查更新 | `17-update-banner.png` · `18-settings-about-update.png` |
| 私有仓库回退 GHCR 标签（无 Release 说明） | `19-update-ghcr-no-notes.png` · `20-settings-about-ghcr.png` |
| 移动端（总览 / 登录弹窗 / 应用管理 / 事件日志） | `08-mobile-dashboard.png` · `09-mobile-login.png` · `10-mobile-apps.png` · `11-mobile-events.png` |
| 更新 IP 后的总览 | `06-dashboard-after-update.png` |

<p>
  <img src="测试/screenshots/03-apps.png" alt="应用管理" width="49%" />
  <img src="测试/screenshots/07-login-qr.png" alt="扫码登录" width="26%" />
</p>
<p>
  <img src="测试/screenshots/16-dashboard-session-expired.png" alt="登录失效（自动推送二维码）" width="49%" />
  <img src="测试/screenshots/17-update-banner.png" alt="发现新版本" width="49%" />
</p>

## 设计说明与取舍

- **为什么用 Playwright 而不是纯 HTTP**：企业微信管理后台是扫码登录 + 前端渲染的单页应用，纯 HTTP 需要复刻未公开的内部接口与签名，风险高且开发阶段无法对真实站点验证；Playwright 可复用已被旧插件验证过的页面入口与选择器，同时通过「回读校验」弥补旧插件“点了就算成功”的缺陷。
- **为什么单实例浏览器 + 串行任务**：NAS 资源有限，避免每次任务冷启动 Chromium；任务间用 `asyncio.Lock` 互斥，手动与定时不会重复操作同一会话。
- **为什么会话单独存文件**：`storage_state` 含 Cookie，放独立文件便于设置 `0600` 权限、独立排除出日志/数据库，且删除即退出登录。
- **为什么通知与网页共用 LoginManager**：通知流程只是「由失效事件自动发起」的同一套扫码登录状态机，网页弹窗打开时直接复用正在进行的二维码/验证码面板，不会出现两套会话互相顶掉；站点链接带 `?login=1` 自动弹出面板。
- **为什么通知要有上限与去重**：二维码 115 秒过期后自动重发最多 N 次（默认 5 次、最小间隔 30 秒），同一二维码按 `expires_at` 去重、验证码/成功提示各只推一次，主动退出登录后静默——避免刷屏与被误触发。
- **为什么 Secret 只写不读**：通知配置存本地 SQLite，接口只返回 `has_secret`；保存时留空表示保持不变；错误信息与日志不携带 Secret/token/含查询串的 URL。
- **为什么用 `;` 作为默认分隔符**：旧插件在多出口场景下把 `;` 连接的 IP 写入文本框，说明后台接受该格式；同时支持配置为换行等。
- **为什么是老实的失败**：保存后必须重新打开弹窗读回并确认所有新 IP 存在，任何一步不满足都判失败并记录原因——宁可提示重试，也不谎报成功；版本检查失败也以中文 `error` 返回而不是 500，前端静默处理不打扰正常使用。
- **为什么默认 compose 不带 `build:`**：飞牛 NAS 的 Compose「构建」动作会对含 `build:` 的服务做本地 `docker build`（Playwright/Chromium + 前端构建在 NAS 上极慢）；镜像已由 GitHub Actions 构建推送到 GHCR，本地构建拆到可选叠加文件。
- **为什么版本检查要回退 GHCR**：仓库可以是 Private 而镜像 package 是 Public；GitHub Release 匿名 404 时，公开的 GHCR tag（CI 自动化推送的 `x.y.z`/`vx.y.z`）足以判断有没有新版本，无需用户配 token。
- **为什么默认路径不依赖安装位置**：pip 安装进 site-packages 后 `__file__` 不再指向 `/app`；默认静态/数据目录按「源码目录 → `/app/...` → 当前目录」探测，同时 Dockerfile 显式设置 `WECHATIP_STATIC_DIR`/`WECHATIP_DATA_DIR` 双保险。
- **为什么这样设计登录鉴权**：用户名固定来自环境变量（不提供页面修改，避免被已登录会话悄悄改账号）；密码用 PBKDF2-HMAC-SHA256+随机盐只存哈希（不引入额外依赖、J1900 可接受）；会话 token 随机 256 位、库里只存 SHA-256 哈希；Cookie 用 HttpOnly+SameSite=Lax 且 HTTP 不强制 Secure（否则内网 http 无法登录）；改密码保留当前会话、踢掉其它会话（体验与安全折中）；限流同时按 IP 与账号计数（防单 IP 爆破也防撞库），计数在内存中（单进程足够，重启清零可接受）；初始密码在首次启动时哈希落库，之后环境变量不再生效（避免“删掉 env 又变回默认密码”）。
- **为什么页面判定不只靠选择器、超时要可配且带诊断**：弱性能 NAS 上 SPA 渲染可能超过 10 秒且选择器可能改版——用「URL 非 loginpage + 轮询关键选择器/正文关键字」尽快继续，预算默认 45 秒并重试一次（重试用 `reload`，因为同 URL 仅改 hash 的 `goto` 不会重新加载页面）；失败时把去掉 query 的 URL/标题/正文摘要写进应用状态，下一轮无需盲猜。
- **为什么批量添加逐项报告**：一次粘贴多个 ID 时，坏项/重复项不应拖累其它有效项；后端 `POST /api/apps/batch` 返回 `added`/`skipped`/`invalid` 三类明细与中文汇总（前端另有输入预览）。

## 致谢

- 参考了 MoviePilot 插件 [DynamicWeChat](https://github.com/RamenRa/MoviePilot-Plugins) 的页面入口与选择器经验（重新实现了全部代码与架构）。
- 版本检查交互参考了 [Mook](https://github.com/NikoYomi/mook) 的「发现新版本」提示与关于页设计。
- 开发流程使用 [superpowers](https://github.com/obra/superpowers) 的技能；界面设计系统由 [ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) 生成（Swiss minimalism、暗色 shield 调色板、Lexend 字体）。

## 许可证

[MIT](LICENSE) © 2026 NikoYomi
