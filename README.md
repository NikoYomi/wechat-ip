# WeChatIP · 企业微信可信 IP 自动维护工具

[![GitHub release](https://img.shields.io/github/v/release/NikoYomi/wechat-ip?label=release)](https://github.com/NikoYomi/wechat-ip/releases)
[![Build & Push Docker Image](https://github.com/NikoYomi/wechat-ip/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/NikoYomi/wechat-ip/actions/workflows/docker-publish.yml)
[![CI](https://github.com/NikoYomi/wechat-ip/actions/workflows/ci.yml/badge.svg)](https://github.com/NikoYomi/wechat-ip/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

把家里动态公网 IP 自动写进企业微信自建应用的「企业可信 IP」白名单。

**扫码登录一次，后台自动保活 Cookie；公网 IP 变化时，自动把新 IP 合并进所有已配置应用，并确认保存成功。登录失效时还能把登录二维码直接推送到你的企业微信里，扫码即可重新登录；配置回调后，短信验证码也可以直接在企业微信里回复。**

> 替代 MoviePilot 插件 DynamicWeChat：不再需要反复人工扫码，登录失效会在页面上显著提示（并可通过企业微信应用消息推送二维码）；所有静态资源本地化，单容器部署；支持版本检查与 GitHub Actions 自动构建 GHCR 镜像。

当前版本：**v0.1.7**（版本号单一来源为 `pyproject.toml`，见「版本检查与更新」）。

<p align="center">
  <img src="web/public/logo.svg" alt="WeChatIP Logo" width="92" height="92" />
</p>

<p align="center">
  <img src="测试/screenshots/01-dashboard-dark.png" alt="总览（暗色）" width="49%" />
  <img src="测试/screenshots/02-dashboard-light.png" alt="总览（亮色）" width="49%" />
</p>

更多截图见 [界面截图](#界面截图)。

---

## v0.1.7 更新说明

- **前端整体重设计**：按 ui-ux-pro-max 的 Minimalism & Swiss Style + Developer Tool / IDE 配色重做全部页面与组件（登录页 / 登录弹窗 / 启动页、总览、应用管理、事件日志、设置四个 tab）；扁平单层面板 + 细分割线 + 留白分组，不再层层嵌套带边框卡片；桌面侧边栏 + 移动端底部导航；设置项「左标签 + 右控件/开关」行式布局、下划线标签页；页面内不放解释性段落，表单提示全部放进 placeholder（详见「精致前端」与「设置页」）。
- **应用管理改回卡片网格**：`已配置的应用` 使用新设计语言的扁平卡片（桌面两列、移动端单列），卡片内包含应用名称 / 应用编号 / 状态胶囊 / 可信 IP 信息 / 最近尝试与成功时间 /「编辑名称」「获取名称 / 重新获取」/ 启用开关 / 删除按钮；事件日志与总览最近事件保持行式列表。
- **事件日志清理**：事件日志页右上角新增「清理日志」（危险操作二次确认弹窗，可选范围并实时显示将清理多少条）与「自动清理」（开启/关闭、每 N 天、范围：全部 / 已完成）；设置持久化到 SQLite `kv`（键 `event_cleanup`，默认关闭 / 每 7 天 / 已完成），调度器按设置定时执行并记一条「已自动清理 N 条日志（范围：…）」事件；手动清理记「已清理 N 条日志（范围：…）」。新增需登录鉴权的接口 `GET /api/events/cleanup`、`PATCH /api/events/cleanup`、`POST /api/events/cleanup`（参数严格校验，非法返回 400/422）。「已完成」= `info` + `success`（保留 `warning` / `error` 告警）。
- **设置页操作按钮右对齐**：保存设置、发送测试消息、修改密码 / 保存新密码、保存用户名、修改配置 / 收起配置、检查更新、退出当前登录等保存/操作类按钮统一放在各自卡片/表单底部右侧。
- **真实 `/favicon.ico`**：新增 `web/public/favicon.ico`（16×16 + 32×32 多尺寸真实 ICO，`Content-Type: image/x-icon`，前 4 字节 `00 00 01 00`），`<head>` 保留 icon 链接并补充 `favicon.ico`；`/favicon.svg`、`/robots.txt` 等带扩展名但不存在的静态路径返回 404，不再落到 SPA 兜底返回 `index.html`。
- 版本号升至 0.1.7（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；前端 `npx tsc --noEmit`、`npm test`、`npm run build`、`ui_smoke.py` 与后端 `pytest` 全部通过。

---

## v0.1.6 更新说明

- **应用名称自动获取增强**：已有但名称为空的应用会在服务启动 / 扫码登录成功后自动串行回填（限速、调度器忙时先等待）；名称读取改为多策略——管理后台应用清单接口（`getCorpApplication`）→ 应用管理列表页（`#/apps`）XHR 捕获 → 应用详情页（新版 `#/apps/modApiApp/<id>` 优先、旧版兜底；候选选择器 / 「应用名称」标签 / 页面标题）。取不到名称时条目显示简短中文原因（未登录 / 登录失效 / 超时 / 页面已改版 / 应用不存在或无权限），新增「获取名称 / 重新获取 / 获取全部名称」按钮；手动命名始终优先且不会被自动覆盖，页面超时不误判登录失效，同类失败事件合并去重不刷屏。
- **docker-compose.yml 精简**：与线上部署保持一致，只保留 GHCR 镜像、端口/数据卷、`TZ`、初始用户名（`WECHATIP_USERNAME`，默认 `admin`）、可选回调凭据环境变量、`shm_size` 与 healthcheck；其余可选变量见[配置项（环境变量）](#配置项环境变量)。
- **README 不再使用 `.env`**：需要调整镜像、用户名、密码或其它可选变量时，直接编辑 `docker-compose.yml` 的 `image:` / `environment:`（按「变量名: 值」一行一项）。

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
- **企业微信回调与消息交互（v0.1.4 起，v0.1.5 升级为命令交互）**：在「设置 → 企业微信通知」里配置回调 Token / EncodingAESKey（页面会直接给出按当前访问地址推导的回调地址 `/api/wecom/callback` 与一键复制）后，可直接在企业微信里给应用发指令：
  - 🔐 **登录**：发送「登录」（或「微信登录」「重新登录」「登陆」等，忽略大小写/空格/标点）→ 后台立即检查 Cookie 是否有效：有效回复「登录状态正常，Cookie 有效，无需重新登录」；无效/过期则自动生成登录二维码并**把文字卡片 + 二维码图片直接发给发消息的用户**（复用现有推送与二维码过期重发逻辑，带 10 秒频控不刷屏、已有未过期二维码不重复生成）。
  - 🌐 **查看IP**：发送「IP」「查看IP」「当前IP」「我的IP」「IP地址」等 → 回复当前公网 IP、上次检测时间、与 `last_synced_ip` 比较的同步状态（✅ 已更新到最新 / ⚠️ 尚未同步），以及已启用应用的数量与状态列表。
  - #️⃣ **短信验证码**：登录需要短信验证码时，只接受带 `#` 前缀的验证码，例如 `#123456`（兼容全角 `＃123456`、`# 123456`、`#123456?`/`#123456？`）；等待验证码时发送裸数字会提示「验证码请在前面加 # 哦，例如 #123456」，不在等待时发送 `#验证码` 会提示当前无需验证码。
  - 🤖 **兜底引导**：其它文本回复带 emoji 的亲和引导（提示可发送「登录」「查看IP」以及 `#验证码` 格式）。
  回调端点 `/api/wecom/callback` 免网页登录，靠企业微信签名（SHA1）+ AES-256-CBC 加解密校验身份；只处理配置接收人的文本消息、按 `MsgId` 去重；Token/EncodingAESKey/验证码不落日志与事件，回调响应始终快速 200（命令处理、验证码提交与回复都在后台任务）。详见[企业微信回调与短信验证码交互](#企业微信回调与短信验证码交互)。
- **IP 变化并更新成功通知（v0.1.5）**：设置项「开启更新IP通知」（`notify_on_ip_update`，默认开启；环境变量 `WECHATIP_NOTIFY_ON_IP_UPDATE` 可设默认值）。当检测到公网 IP 发生变化、且更新流程结束后至少有一个应用更新成功时，通过企业微信向接收人推送一条排版清晰的通知（旧 IP → 新 IP、时间、已更新应用名称/ID、失败项及原因）；IP 没变化 / 全部失败 / 通知未启用 / 开关关闭都不发，同一新 IP 只通知一次。
- **版本检查 / 检查更新**：总览等页面在有新版本时显示「发现新版本 vX」提示（当前版本 → 最新版本、发布时间、Release 说明、前往 GitHub 查看），支持「忽略此版本」（localStorage）与「本次不再提醒」（sessionStorage）；「设置 → 关于与版本」可显示当前版本并手动检查更新。检查失败不打扰正常使用。**仓库为 Private 时**：可用 `WECHATIP_GITHUB_TOKEN` 读取 GitHub Release；未配置 token 且匿名 GitHub API 返回 404 时，自动回退到公开的 GHCR 镜像标签列表（`ghcr.io/v2/<repo>/tags/list`）判定最新版本（无 Release 说明/发布时间）。详见[版本检查与更新](#版本检查与更新)。
- **事件日志**：记录登录、IP 检测、可信 IP 更新、企业微信通知、系统设置、日志清理等事件（保留最近 500 条），前端可按级别筛选；支持手动清理（全部 / 已完成，需二次确认）与自动清理（可设置开启/关闭、每 N 天、范围，默认关闭 / 每 7 天 / 已完成），详见[事件日志清理](#事件日志清理v017)。
- **登录鉴权（v0.1.3 起，v0.1.5 起用户名可在页面修改）**：未登录访问任何页面都会显示中文登录页（暗/亮主题、移动端可用，回车提交、错误有明确提示、登录后回到原来想访问的页面）；登录后侧边栏/设置页可「退出登录」，会话过期或被踢时任意 API 401 会自动回到登录页。环境变量 `WECHATIP_USERNAME` 只作为**初始用户名**（默认 `admin`，首次初始化写入数据库）；之后以数据库保存的用户名为准，可在「设置 → 账号与安全」点「编辑」修改（当前会话保持、旧用户名立即失效、重启/升级保持）。默认密码 `admin123456` 开箱即用，可在「设置 → 账号与安全」修改（需当前密码，新密码 ≥ 8 位；**改密码后当前会话保持、其它已登录会话全部失效**）；密码只存 PBKDF2-HMAC-SHA256 加盐哈希；登录失败按 IP/账号限流防爆破。详见[登录与访问控制](#登录与访问控制)。
- **应用名称自动获取 + 可编辑（v0.1.5 引入，v0.1.6 增强）**：添加应用时自动读取应用名称；**已有但名称为空的应用会在服务启动后、扫码登录成功后自动串行回填**（串行、限速，逐个详情页之间默认间隔 1 秒，调度器执行 IP 更新/保活时先等待，避免弱性能 NAS 卡顿），也可在应用卡片上点「获取名称 / 重新获取」或列表顶部「获取全部名称」手动重试。名称读取采用多策略：① 管理后台「应用管理」页自身使用的应用清单接口（`getCorpApplication`，一次拿到全部应用名称，不渲染页面）；② 打开应用管理列表页（`#/apps`）捕获页面自身发出的应用清单 XHR；③ 逐个打开应用详情页（新版路由 `#/apps/modApiApp/<id>` 优先、旧版 `#apps/modApiApp/<id>` 兜底），按候选 CSS 选择器、「应用名称」标签附近的输入框/文本、页面标题依次尝试。取不到名称时卡片显示「未命名应用」并给出**简短中文原因**（尚未登录 / 登录已失效 / 页面超时 / 页面已改版未找到名称 / 应用不存在或无权限），失败不阻塞添加，也不刷屏（同一原因只记一条事件，原因变化才再记）；页面超时只记超时原因，不误判登录失效。**手动命名（「编辑名称」，最多 64 字）永远优先，自动获取不会覆盖手动名称**；清空手动名称后可重新自动获取。应用管理页与总览的应用列表均为**行式布局**（移动端单列），每行优先显示应用名称、下方显示应用编号（ID），再显示状态、可信 IP 信息与最近尝试/成功时间；应用输入框明确支持「完整应用管理页地址」或「应用 ID」两种写法（仍支持批量分隔符）。
- **品牌 Logo 与 favicon（v0.1.5）**：自绘自包含矢量 Logo（`web/public/logo.svg`：深蓝圆角底 + 绿色盾牌 + 由网络节点组成的对勾，呼应「企业可信 IP 守护」），浏览器 favicon 使用该 SVG 并提供 32×32 PNG 与 180×180 `apple-touch-icon`；登录页、侧边栏、登录弹窗与启动页统一使用同一 Logo。预览图：`测试/screenshots/logo-preview.png`。
- **精致前端（前端重设计）**：按 ui-ux-pro-max 的 **Minimalism & Swiss Style** 与 Developer Tool / IDE 配色（暗色默认：`#0d1420` 背景 / `#141c2b` 表面 / `#22c55e` 强调色 + 状态绿/琥珀/红；亮色对应一套语义 token）重做全部页面；扁平单层面板 + 细分割线 + 留白分组，不再层层嵌套带边框卡片；Lexend Variable（本地打包）+ 系统等宽字体，4/8px 间距节奏，可见焦点环，`prefers-reduced-motion` 降级，无任何外部 CDN。桌面左侧 240px 侧边栏（总览 / 应用管理 / 事件日志 / 设置），移动端顶栏 + 底部 4 项导航；每页标题 + 一个主操作，次要操作为幽灵按钮/图标按钮，状态用小圆点与胶囊标签；事件日志与总览最近事件为行式列表（分隔线分组，无逐项边框），应用管理页的「已配置的应用」为两列扁平卡片网格（移动端单列）；设置页为**顶部下划线标签页**（账号与安全 / IP 检测与更新 / 企业微信通知 / 关于与版本，首个默认「账号与安全」），设置项为「左标签 + 右控件/开关」的行式布局：账号页默认只展示当前用户名 + 编辑 + 修改密码（点开才展开表单）+ 退出当前登录；IP 页三行设置项（IP 检测间隔 / Cookie 保活间隔 / 自动更新可信 IP，删除「可信 IP 上限」UI，仅保留环境变量 `WECHATIP_TRUSTED_IP_LIMIT`，默认仍为 3）；通知页已配置且启用时默认折叠为「启用/关闭微信通知」「开启更新IP通知」两个开关行 + 修改配置按钮（并显示状态/回调小标），未配置时直接展开；站点地址输入框已从页面移除（仍支持 `WECHATIP_NOTIFY_BASE_URL`），回调地址按当前访问地址推导。**操作按钮右对齐**：保存设置、发送测试消息、修改密码 / 保存新密码、保存用户名、修改配置 / 收起配置、检查更新、退出当前登录等保存/操作类按钮统一放在各自卡片/表单底部右侧（登录页与登录弹窗内的主按钮保持常规布局）。**文案精简**：页面内不放解释性段落，表单字段只保留 label + 输入框内 placeholder（未填时才提示，如 Secret / 回调 Token / EncodingAESKey 的「只写不读」说明与企业ID 的查看位置），删除应用管理页 3 段说明、事件日志页说明、通知页输入框外说明与底部说明、登录页/弹窗底部说明；错误/成功提示与状态保持简短。
- **轻量部署**：单个 Docker 容器，后端 FastAPI + SQLite（标准库 sqlite3）+ 单个复用的无头 Chromium（仅 `chromium-headless-shell`），前端构建为 400KB 左右的静态资源由后端托管；GitHub Actions 自动构建并推送 GHCR 镜像（`ghcr.io/nikoyomi/wechat-ip`），NAS 上 `docker compose pull && docker compose up -d` 即可升级。

---

## 新用户部署与使用指南

第一次使用？按下面 6 步走即可（更细的原理与参数见后面的专节）。文中 `<...>` 都是需要你替换的占位符（`<your-domain>` 是你的域名，`<wechatip-host>` 是运行 WeChatIP 的机器地址，`example.com` 仅作示例）。

### 1. 启动服务（Docker Compose）

环境要求：能运行 Docker 与 Docker Compose v2 的 Linux 服务器 / NAS / 小主机（amd64）。

```bash
# 方式一：克隆仓库（只需要 docker-compose.yml；镜像会从 GHCR 拉取）
git clone https://github.com/NikoYomi/wechat-ip.git
cd wechat-ip
docker compose pull
docker compose up -d

# 方式二：只下载 docker-compose.yml（或从 GitHub Releases 下载源码包后解压）
# 然后同样执行 docker compose pull && docker compose up -d
```

- 默认镜像：`ghcr.io/nikoyomi/wechat-ip:latest`；拉取慢或访问不了 GHCR 时，可直接把 `docker-compose.yml` 里的 `image:` 行改成可用的镜像源地址（见[常见问题](#常见问题)），或本地构建：`docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build`（需要访问 npm / PyPI / Playwright CDN）。
- 数据持久化：`./data:/app/data`（SQLite 数据库、登录会话 `session.json` 都在这里，升级/重启不丢）。
- 首次启动后访问：**`http://<你的服务器或 NAS 地址>:8723`**（端口映射可改 `docker-compose.yml` 的 `ports` 左侧）。
- 首次登录：默认用户名 **`admin`**、默认密码 **`admin123456`**。
  - `WECHATIP_USERNAME` 只是**初始用户名**（首次初始化写入数据库；之后可在「设置 → 账号与安全」点「编辑」修改，当前会话保持、旧用户名立即失效）；需要改初始用户名时，直接在 `docker-compose.yml` 的 `environment:` 下把 `WECHATIP_USERNAME` 的值改掉即可；
  - 初始密码可在 `docker-compose.yml` 的 `environment:` 下按「变量名: 值」加一行覆盖（≥ 8 位，仅在首次初始化时生效）：
    ```yaml
    WECHATIP_PASSWORD: "你的初始密码"
    ```
  - **首次登录后请立刻到「设置 → 账号与安全」修改默认密码**（会退出其它已登录会话）。
- **不使用 `.env` 环境配置文件**：Compose 保持简单，需要调整的配置直接写在 `docker-compose.yml` 的 `environment:` 里（按「变量名: 值」一行一项，其余可选变量见[配置项（环境变量）](#配置项环境变量)）。
- 网页管理面板只应在内网 / Tailscale / VPN 中访问，**不要直接把 8723 映射到公网**（需要公网回调时见第 4 步：推荐用 NPM 面板只放行 `/api/wecom/callback` 这一条路径，另有方案 0 / A / B 可供选择）。

### 2. 准备企业微信自建应用

1. 在企业微信管理后台 →「应用管理」创建（或选择已有的）**自建应用**，记下三项：
   - **企业ID（corpid）**：「我的企业 → 企业信息」页面底部；
   - **AgentId**：应用详情页；
   - **Secret**：应用详情页（只显示给管理员，注意保密）。
2. **企业可信 IP**：应用详情 →「企业可信IP」里添加**运行 WeChatIP 的机器的出口公网 IP**（否则发送通知/回复会报 errcode `60020`）。如果家里是动态公网 IP：先手动把当前 IP 加进去以便完成首次登录，然后在 WeChatIP「应用管理」里添加这个应用（粘贴应用管理页地址 `https://work.weixin.qq.com/wework_admin/frame#/apps/modApiApp/<应用编号>` 或直接填 `<应用编号>`，旧的 `#apps/modApiApp/<应用编号>` 地址也可识别），之后 IP 变化时 WeChatIP 会自动把新 IP 合并进可信 IP 列表；添加时会自动尝试读取应用名称，之前已添加但名称为空的应用会在启动/登录成功后自动回填，也可点条目上的「获取名称 / 重新获取」；取不到时条目会显示原因，仍可在应用条目上点「编辑名称」手动填写。
3. **通知接收人（touser）**：填你自己在企业微信里的成员账号（通讯录里的账号/UserID），多个成员用 `|` 分隔，或填 `@all`（应用可见范围内全部成员）。建议填自己的账号——它同时决定「谁可以回复验证码」。
4. **登录一次**：打开 WeChatIP「总览」→「扫码登录」，用企业微信 App 扫描弹窗里的二维码并在手机上确认（若提示短信验证码，在弹窗里输入）。登录成功后会话由服务端自动保存和保活。

### 3. 配置登录失效通知（可选，推荐）

打开 WeChatIP「设置 → 企业微信通知」：

1. 填「企业ID（corpid）」「应用 AgentId」「应用 Secret」「接收人（touser）」；
2. 打开「启用/关闭微信通知」→「保存设置」→ 展开状态下点「发送测试消息」，确认手机企业微信收到测试文本（报 `60020` 就把服务器出口公网 IP 加进该应用的「企业可信IP」；`40013/40001` 检查 corpid/Secret；`40056` 检查 AgentId）。站点地址不再在页面填写：消息链接自动用当前访问地址（反向代理会尊重 `X-Forwarded-Host`/`X-Forwarded-Proto`），需要固定时用环境变量 `WECHATIP_NOTIFY_BASE_URL`。
3. 保存为「已启用且配置完整」后通知表单默认折叠成两个开关：「**启用/关闭微信通知**」和「**开启更新IP通知**」（默认开启：检测到公网 IP 变化且至少一个应用更新成功时推送一次通知），点「修改配置」可重新展开。

之后登录失效 / Cookie 过期时，会自动把登录二维码（图片 + 文字卡片）推送到企业微信，扫码即可重新登录；二维码过期会按上限自动重发。Secret 只写不读，接口/页面/日志都不回显，留空表示保持原值。详见[企业微信登录失效通知](#企业微信登录失效通知)。

### 4. 配置回调：在企业微信里直接回复短信验证码（可选）

**不配置也能用**：登录遇到短信验证码时，在网页弹窗里输入即可（通知消息里也会带网页链接）。

**想在企业微信里直接回复验证码**（类似 MoviePilot 的体验），需要让企业微信服务器能从公网访问 WeChatIP 的固定回调路径 `/api/wecom/callback`。企业微信对回调 URL 的硬性限制：**可以填 IP 地址，也可以填域名；但只支持 `http://` 的 80 端口或 `https://` 的 443 端口**（不支持 `http://<IP>:8723` 这类自定义端口，也不支持非 443 端口的 https）。常见写法：

- `http://<你的公网IP>/api/wecom/callback`（80 端口，不需要域名/证书，但明文传输，不推荐长期使用）
- `https://<your-domain>/api/wecom/callback`（443 端口，需要域名 + HTTPS 证书，推荐）

**企业微信后台设置**：自建应用 →「接收消息」→「设置 API 接收」：

| 字段 | 填写 |
|---|---|
| URL | `http://<你的公网IP>/api/wecom/callback`（80 端口）或 `https://<your-domain>/api/wecom/callback`（443 端口）；可填 IP 或域名，不支持自定义端口 |
| Token | 自己设定一个字母数字串（1–64 位） |
| EncodingAESKey | 点「随机生成」（固定 43 位 Base64 字符） |
| 消息加解密方式 | **安全模式** |

**WeChatIP 设置**：在「设置 → 企业微信通知 → 短信验证码回调（可选）」填**同样的** Token 与 EncodingAESKey 并保存（页面里的「回调地址」就是当前应填的 URL，可一键复制）；也可启动时用环境变量 `WECHATIP_NOTIFY_CALLBACK_TOKEN` / `WECHATIP_NOTIFY_CALLBACK_AES_KEY` 提供默认值（页面保存值优先）。保存后设置页状态显示「**回调已配置**」，再回企业微信后台点保存，企业微信会发 GET 验证请求，通过即成功。

**使用方式**：配置完成后，直接在企业微信里给应用发文本消息即可交互（仅处理配置接收人列表里的成员的文本消息）：

- 🔐 发送「**登录**」：检查一次 Cookie 是否有效（有效回复「登录状态正常，Cookie 有效，无需重新登录」；无效/已过期则自动生成登录二维码并把文字卡片 + 二维码图片直接发给发消息的你；已有未过期二维码会复用；10 秒内重复发送会被忽略防刷屏）；
- 🌐 发送「**查看IP**」（或「IP」「当前IP」「我的IP」「IP地址」等）：查看当前公网 IP、上次检测时间、是否已同步以及已启用应用状态；
- #️⃣ 登录需要短信验证码时，会收到「已扫码，如提示需要短信验证码，请直接回复本消息输入验证码（格式 #123456）…」——**必须带 # 前缀**，回复 `#123456`（或 `# 123456`、`#123456?`、全角 `＃123456`）即可提交；裸数字（如 `123456`）会收到「验证码请在前面加 # 哦」提示而不会被提交；系统先回「已收到验证码，正在完成登录…」，成功后沿用通知推送「重新登录成功」，回错提示「验证码不正确或已过期，请重新输入验证码后再试」；
- 🤖 其它文本会收到带 emoji 的引导（提示可发送「登录」「查看IP」以及 `#验证码` 格式）。

详见[企业微信回调与短信验证码交互](#企业微信回调与短信验证码交互)。

#### 公网接入（让企业微信回调能访问 `/api/wecom/callback`）

> **重要**：推荐只在公网暴露 `/api/wecom/callback` 这一条路径，**不要**把整个管理面板（8723 端口）暴露到公网。下面给出公网接入方案：**推荐用 Nginx Proxy Manager（NPM）面板配置**（见紧跟的小节；NPM / Caddy / Nginx 的作用只是**复用 80/443 做路径限制与（可选）HTTPS**，不要求先有域名）；**方案 0** 最省事但会把整站暴露在公网（不推荐，仅用于临时验证）；**方案 A/B** 是手工反代 / 隧道配置，供参考或没有 NPM 时使用。

> **为什么这么做（安全）**：WeChatIP 的管理面板涉及登录凭据与密码管理、网页登录会话、应用配置、企业微信扫码登录会话（Cookie）以及通知 Secret 等敏感功能；如果把整个服务直接暴露到公网，任何人都能访问登录页和全部 API，会显著增加暴力尝试与攻击面。因此公网**只放行 `/api/wecom/callback` 这一条路径**——它本身有企业微信签名校验（SHA1，常量时间比较）+ AES-256-CBC 加解密（receiveid 必须等于 corpid），伪造/篡改的请求会被拒绝（403），且只处理配置接收人的文本消息；管理面板继续只在内网 / Tailscale / VPN 访问，并配合强密码（改掉默认密码）与 HTTPS。这也是推荐用反代（NPM / Nginx / Caddy）做路径限制、而不是像方案 0 那样把 8723 直接映射到公网 80 的原因。

#### 推荐：用 Nginx Proxy Manager（NPM）面板配置

如果已经用 NPM（Nginx Proxy Manager）面板管理反向代理与证书（例如通配证书），推荐直接在面板里配置：不需要手写整段 Nginx 配置，只在 Advanced 里加一条路径白名单规则，就能做到「公网只开放回调路径」。

1. **新建 Proxy Host**：NPM 面板 → **Hosts → Proxy Hosts → Add Proxy Host**。
2. **Details 标签**：
   - **Domain Names**：填你的回调域名（占位符 `<你的回调域名>`，例如 `wechatip.example.com`）；
   - **Scheme**：`http`；
   - **Forward Hostname / IP**：填 NPM 能访问到的 frp 映射入口或内网地址（例如 `172.17.0.1`——NPM 跑在 Docker 里时访问宿主机的地址，或 `127.0.0.1`；按 NPM 与 frp 的实际部署选择）；
   - **Forward Port**：填 frp 映射端口（示例 `6016`；若按下方 frp 配置示例则为 `18723`，以实际 `remote_port` 为准）。如果 NPM 与 WeChatIP 在同一台机器上、能直接访问容器映射端口，也可以直填 `8723`；
   - **Cache Assets**：**不勾选**（回调是动态 GET/POST，不能缓存）；
   - **Block Common Exploits**：**不要勾选**——NPM 这一项会按 `query_string` 做正则拦截，可能误伤回调请求里的 `msg_signature`、`timestamp`、`nonce`、`encrypt` 等参数；
   - **Websockets Support**：不需要勾选。
3. **SSL 标签**：
   - **SSL Certificate**：选 `*.example.com` 通配证书（或为 `<你的回调域名>` 单独申请的证书，按 NPM 里的实际证书条目选择）；
   - **Force SSL**：打开；
   - **HTTP/2 Support**：打开。
4. **Advanced 标签 → Custom Nginx Configuration** 填入下面这段路径白名单：

   ```nginx
   if ($uri != /api/wecom/callback) {
       return 404;
   }
   ```

   说明：
   - 必须用 **`$uri`**（只包含请求路径，不含查询串）。不要写成 `$request_uri`——它会把 `?msg_signature=...&timestamp=...&nonce=...` 一起参与比较，导致真正的回调请求也被判为不等于 `/api/wecom/callback` 而**全部 404**；
   - 这条规则让除 `/api/wecom/callback` 以外的所有请求（首页 `/`、`/api/health`、`/api/status`、`/api/version`、静态资源等）直接返回 404，根本不会转发到 WeChatIP，管理面板不会暴露到公网。
5. **保存**：点 Save 后 NPM 会自动生成对应 Nginx 配置并 reload，无需手动改配置文件。
6. **验证**：
   - 用公网地址 `https://<你的回调域名>` 打开 WeChatIP 设置页，「回调地址」会自动显示为 `https://<你的回调域名>/api/wecom/callback`（页面已无站点地址输入框；如需覆盖可用环境变量 `WECHATIP_NOTIFY_BASE_URL=https://<你的回调域名>`）；企业微信后台「接收消息 → 设置 API 接收」的 URL 填同样的地址；
   - 配置正确时，公网回调 URL 的 GET 验证应返回 200 与正确的 echostr 明文（事件日志出现「企业微信回调 URL 验证成功」）；
   - 同时 `https://<你的回调域名>/`、`/api/health`、`/api/status`、`/api/version` 应该全部是 **404**（在 NPM 层就被挡掉，不会到达 WeChatIP）。

**链路上游**：`企业微信 → NPM 监听 80/443（HTTPS 终止）→ frp 映射入口（NPM 里填的 Forward Hostname/IP + Forward Port，即 frps 的 remote_port / 内网地址，如 6016；NPM 与 WeChatIP 同机时可直接填 8723）→ WeChatIP 容器 8723 → 企业微信 API`。NPM 上没有 frp 映射端口、能直连 WeChatIP 时，把 Forward Hostname/IP 与 Forward Port 改成 WeChatIP 的地址和 `8723` 即可。

**如果域名走了 Cloudflare 代理（橙色云）并用 Cloudflare Origin 证书**：请确认 Cloudflare DNS 里该域名是 **Proxied（橙色云）** 而不是 DNS only（灰色云）——否则对外出示的是 Cloudflare 源站证书，客户端/企业微信不会信任。用 DDNS Go 等工具自动新建的 Cloudflare 记录默认可能是 `proxied=false`（DNS only），需要到 Cloudflare DNS 面板手动打开橙色云代理；或者不走 Cloudflare 代理，改用域名自己的 Let's Encrypt 证书（在 NPM 的 SSL 标签里申请）。走 Cloudflare 代理时也请确保 `/api/wecom/callback` 不被缓存、POST 请求体不被改写。

#### 方案 0：有独立公网 IP 且 80/443 空闲（最简，不推荐）

如果服务器有**独立公网 IP** 且 **80 端口空闲**，最简单的验证方式是直接把本服务映射到公网 80 端口，不需要 NPM、域名或 HTTPS：

- 改 `docker-compose.yml` 的端口映射为 `ports: - "80:8723"`，然后 `docker compose up -d`；
- 或在已有 frp 的情况下把远端端口改成 80：`frpc.toml` 里 `localPort = 8723`、`remotePort = 80`（云服务器 `frps` 防火墙放行 80）；
- 回调 URL 填 **`http://<你的公网IP>/api/wecom/callback`**（用 `http://<你的公网IP>` 打开设置页即可复制到一致的回调地址；如需覆盖可用环境变量 `WECHATIP_NOTIFY_BASE_URL=http://<你的公网IP>`），再按上面保存相同的 Token / EncodingAESKey 即可完成 GET 验证。

**为什么不推荐**：这样映射后**整台服务（管理面板 + 所有 `/api/*`）都会暴露在公网 80 端口上**，而且 HTTP 是明文（登录密码、Cookie 都未加密传输），面板只有登录鉴权一道防线。它只适合临时打通链路验证回调；验证完请改用下面的方案 A/B。

#### 方案 A（手工配置参考）：有公网 IP（Nginx / Caddy 监听 80/443，只反代回调路径）

不管有没有域名，都建议在公网入口放一个反向代理（Nginx、Caddy、群晖反向代理等；用 NPM 面板的见上方[推荐：用 Nginx Proxy Manager（NPM）面板配置](#推荐用-nginx-proxy-managernpm面板配置)），**只反代 `/api/wecom/callback` 这一个精确路径**到 WeChatIP 的 8723 端口，其它路径一律 404——这样面板只留在内网，公网只多出回调这一个端点。是否需要 HTTPS 只取决于你有没有域名：有域名就挂证书用 `https://<your-domain>/api/wecom/callback`（443）；暂时没有域名/证书也可以让反代只监听 80，用 `http://<你的公网IP>/api/wecom/callback`（IP 一般不好签证书，能上域名后建议尽快换 HTTPS）。

有域名 + HTTPS 的手工 Nginx 配置参考：

```nginx
server {
    listen 443 ssl;
    server_name <your-domain>;

    ssl_certificate     /etc/letsencrypt/live/<your-domain>/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/<your-domain>/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    # 只公开企业微信回调这一条路径（GET 验证 + POST 消息）
    location = /api/wecom/callback {
        proxy_pass http://<wechatip-host>:8723;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # 其它路径（含管理面板）一律不对外
    location / {
        return 404;
    }
}
```

暂时没有域名/证书时，同一份配置去掉 ssl 改成监听 80 即可（回调 URL 用 `http://<你的公网IP>/api/wecom/callback`）：

```nginx
server {
    listen 80;
    server_name <你的公网IP>;

    location = /api/wecom/callback {
        proxy_pass http://<wechatip-host>:8723;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
    location / { return 404; }
}
```

Caddy 等价配置（有域名时自动申请 HTTPS 证书；没有域名时把站点地址写成 `http://<你的公网IP>`，Caddy 对 `http://` 前缀会只监听 80 明文，不再配证书）：

```caddyfile
<your-domain> {
    handle /api/wecom/callback {
        reverse_proxy <wechatip-host>:8723
    }
    handle {
        respond 404
    }
}
```

- 用 NPM（Nginx Proxy Manager）面板配置的反代见上方[推荐：用 Nginx Proxy Manager（NPM）面板配置](#推荐用-nginx-proxy-managernpm面板配置)；群晖反向代理同理：它们只是监听 80/443 的入口，作用是**把 `/api/wecom/callback` 转发到 8723、其它路径返回 404**，以及有域名时顺便挂证书。注意默认的 `/` 规则不要指向 WeChatIP（否则面板会暴露），只保留回调路径的规则/自定义 location。
- 管理面板继续只在内网 / Tailscale / VPN 访问（例如 `http://<内网地址>:8723`）。
- 反向代理不要把 POST body 缓存或改写；`/api/wecom/callback` 的查询串（`msg_signature`/`timestamp`/`nonce`）与请求体必须原样转发。
- 用 `https://<your-domain>`（无域名时用 `http://<你的公网IP>`）打开 WeChatIP 设置页，页面显示的回调地址就会正好是后台要填的 URL（页面已无站点地址输入框；需要固定地址时用环境变量 `WECHATIP_NOTIFY_BASE_URL`）。

#### 方案 B：家里 NAS 没有公网 IP（Cloudflare Tunnel 或 frp 内网穿透）

**B1. Cloudflare Tunnel（cloudflared）**：域名 DNS 托管在 Cloudflare（该方式需要有一个域名），在本机/NAS 运行 `cloudflared` 创建 tunnel，Public Hostname 只把回调路径指向 `http://<内网地址>:8723`：

- Zero Trust 控制台 → Networks → Tunnels → 你的 tunnel → Public Hostname 添加一条：Subdomain 例如 `wechatip-cb`（对应 `wechatip-cb.<your-domain>`），**Path 填 `/api/wecom/callback`**（只匹配这一条路径；若控制台不接受前导斜杠则按提示去掉），Service 选 HTTP → `127.0.0.1:8723`（或 NAS 内网地址）。
- 回调 URL 即 `https://wechatip-cb.<your-domain>/api/wecom/callback`（或自定义域名 `https://<your-domain>/api/wecom/callback`）。若用 `config.yml` 管理 ingress，可写成：

```yaml
tunnel: <your-tunnel-id>
credentials-file: /etc/cloudflared/<your-tunnel-id>.json
ingress:
  - hostname: <your-domain>
    path: ^/api/wecom/callback$
    service: http://127.0.0.1:8723
  - service: http_status:404
```

- 不要为管理面板（`/`、`/api/status` 等）建任何公网 hostname/path。

**B2. frp（frpc + 公网云服务器上的 frps）**：NAS 上的 `frpc` 把本机 8723 映射到有公网 IP 的云服务器，由云服务器上的 Nginx 再只反代 `/api/wecom/callback`。公网入口同样要落在云服务器的 80 或 443 端口：有域名就配 HTTPS（443）；没有域名时可以让云服务器 Nginx 监听 80 并访问 `http://<云服务器公网IP>/api/wecom/callback`（IP 不好签证书，建议尽快换域名 + HTTPS）。下方示例按有域名 + HTTPS（443）给出：

```toml
# NAS 上的 frpc.toml（示例，地址/端口/认证按你的云服务器实际情况修改）
serverAddr = "<your-frp-server>"
serverPort = 7000
auth.method = "token"
auth.token = "<frp-auth-token>"

[[proxies]]
name = "wechatip-callback"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8723
remotePort = 18723
```

```ini
# 云服务器上的 frps.toml（只让映射端口监听在 127.0.0.1，不直接暴露公网）
bindPort = 7000
proxyBindAddr = "127.0.0.1"
auth.method = "token"
auth.token = "<frp-auth-token>"
```

```nginx
# 云服务器上的 Nginx（只暴露回调路径，转发到本机 frp 映射端口）
server {
    listen 443 ssl;
    server_name <your-domain>;
    ssl_certificate     /etc/letsencrypt/live/<your-domain>/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/<your-domain>/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    location = /api/wecom/callback {
        proxy_pass http://127.0.0.1:18723;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
    location / { return 404; }
}
```

- frps 的 `remotePort`（如 18723）只监听 `127.0.0.1`，云服务器安全组/防火墙不要放行 18723 或 8723；公网只开放 443（以及 frps 的 7000，可限源 IP）。
- 使用 `type = "http"` 的 frp 代理同理：只在 Nginx 层对公网开放 `/api/wecom/callback`。

**验证回调链路**：配置完成后，用手机企业微信给应用发送「查看IP」应收到当前公网 IP 与同步状态，发送任意文本应收到带 emoji 的指令引导；能收到说明企业微信 → 公网 80/443（HTTP 或 HTTPS）→ 反向代理/端口映射 → WeChatIP → 企业微信 API 的整条链路已通。

### 5. 升级与回滚

```bash
# 升级到最新版（数据在 ./data，不会丢会话/配置/密码哈希）
docker compose pull && docker compose up -d

# 固定到某个版本：把 docker-compose.yml 里的 image 行直接改成对应版本，再启动
#   image: ghcr.io/nikoyomi/wechat-ip:0.1.7
docker compose up -d

# 回滚到旧版本：把 image 行改成旧版本号，再启动
#   image: ghcr.io/nikoyomi/wechat-ip:0.1.4
docker compose up -d

# 查看日志 / 状态
docker compose logs -f wechatip
docker compose ps
```

- 升级前建议备份 `./data` 目录（含登录 Cookie、通知 Secret、回调密钥、密码哈希，注意权限，不要公开分享）。
- 回滚前同样先备份 `./data`；SQLite 表结构向下兼容，但跨版本回滚用旧镜像启动即可。
- 页面上「检查更新」会读 GitHub Release（私有仓库回退 GHCR 标签）提示新版本；升级仍手动 `docker compose pull` 完成。发版流程见[如何发版](#如何发版ghcr-镜像--版本检查)。

### 6. 安全建议（部署必读）

- **改默认密码**：首次登录后立即在「设置 → 账号与安全」修改 `admin123456`；不要把默认密码暴露到公网。
- **只暴露回调路径**：保持 8723 面板只在可信内网；公网入口（Nginx / Caddy / NPM / Tunnel / frp）只转发 `location = /api/wecom/callback`（GET + POST）到 8723，其它路径返回 404。**永远不要把 8723 管理面板整体映射到公网**；方案 0 直接映射 80 会让面板和所有 API 都公网可达，仅适合临时验证，验证完请换成方案 A/B。
- **管理面板走内网 / VPN**：局域网、Tailscale、WireGuard 等可信网络访问；面板自带登录鉴权只是第二道防线。
- **优先使用 HTTPS**：企业微信支持 `http://` 80 或 `https://` 443；`http://`（IP 或域名）是明文传输，仅建议临时/内网链路验证用。长期请给域名配 HTTPS 证书（TLS 1.2+，Let's Encrypt 等；IP 一般不好签证书），回调 URL 用 `https://<your-domain>/api/wecom/callback`。内网面板用 HTTP 时 Cookie 不带 `Secure`，反代提供 HTTPS 时请正确传递 `X-Forwarded-Proto: https`。
- **不要公开 `data/`**：其中 `session.json` 是企业微信登录态，`wechatip.db` 含通知 Secret、回调 Token / EncodingAESKey、密码哈希；备份文件同样按敏感数据处理。
- **精确设置接收人**：接收人不仅是通知对象，也是允许提交验证码的白名单；填自己的企业微信账号比 `@all` 更安全。
- **回调身份校验**：`/api/wecom/callback` 不需要网页登录，但必须通过企业微信签名（SHA1，常量时间比较）+ AES-256-CBC 加解密（receiveid 必须等于 corpid）校验；未配置回调、签名/解密/企业ID 不匹配一律 403 并记脱敏事件；XML 拒绝 `DOCTYPE`/`ENTITY` 防 XXE。Token / EncodingAESKey 只写不读，泄漏后到企业微信后台重置并在设置页更新即可。
- **回调响应限制**：回调处理始终只做验签/解密/过滤/去重后立即返回 200，验证码提交与回复发消息在后台完成；同类失败事件 60 秒节流，避免公网扫描刷事件列表。
- 其余细节见[安全与隐私](#安全与隐私)与[已知限制](#已知限制)。

---

## 工作原理

```
浏览器（React SPA，/api/* 与静态资源同源）
        │  JSON（绝不含 Cookie 与 Secret）
FastAPI（uvicorn，端口 8723）
  ├── api.py          路由：status / apps / login / ip / events / settings / version
  ├── scheduler.py    后台循环：IP 检测（默认 180s）、Cookie 保活（默认 300s）；会话失效回调
  ├── login.py        扫码登录状态机：qr_pending → need_captcha ↔ … → success / expired
  ├── wecom.py        Playwright 自动化：校验会话、保活、更新并回读确认可信 IP、多策略读取应用名称（应用清单接口/列表页 XHR/详情页选择器+标签+标题，慢页面等待/重试/诊断）
  ├── app_names.py    应用名称后台获取服务：启动/登录后自动回填未命名应用 + 手动重新获取（串行、限速、失败原因与事件节流、不覆盖手动名称）
  ├── notify.py       企业微信应用消息：配置校验（Secret / 回调密钥只写不读）+ WeCom API 客户端（httpx）+ 登录失效通知协调器（支持定向推送给发命令的用户）+ IP 变更更新成功通知
  ├── callback.py     企业微信回调服务：GET URL 验证、POST 消息解密/去重/接收人过滤、命令交互（登录 / 查看IP / #验证码 / 兜底引导）
  ├── wecom_crypto.py 回调协议纯标准库实现：SHA1 签名（常量时间比较）、AES-256-CBC + PKCS7(32)、receiveid 校验、安全 XML 解析
  ├── version.py      版本号（pyproject / WECHATIP_VERSION）+ GitHub Releases 检查（可选 token；私有仓库 404 回退 GHCR 镜像标签；5 分钟成功缓存 / 1 分钟失败缓存）
  ├── auth.py         网页登录鉴权：PBKDF2 加盐密码哈希、随机会话 token（库存哈希）、登录失败限流、可修改用户名（入库）
  ├── browser.py      单个 Chromium 实例懒启动、跨任务复用，任务间用独立 BrowserContext 隔离
  ├── ip_service.py   纯逻辑：IPv4 解析、可信 IP 合并/淘汰、多源交叉验证
  ├── session.py      会话文件原子写（0600），cookie 只存在这里
  └── db.py           SQLite：kv 状态（含用户名/指标）/ apps（含应用名称 name 及获取状态 name_status / name_message / name_checked_at）/ events / auth_password / auth_sessions
```

### 会话与保活

- 会话保存在 `data/session.json`（Playwright `storage_state` 格式，含 cookie），文件权限固定 `0600`，原子写入。
- 每次保活/登录/更新页面后都会调用 `context.storage_state()` 把**所有域**的最新 Cookie 覆盖落盘——企业微信在响应里轮换的 Cookie 会随之更新，因此保活更稳。
- 登录成功后自动触发一次「检测 IP → 如有变化即同步所有启用应用」。
- 退出登录会删除本地会话文件并记录事件。

### 应用名称自动获取

- **触发时机**：添加应用（`POST /api/apps`、`POST /api/apps/batch`）后；服务启动后（自动回填所有名称为空的应用）；扫码登录成功后（自动回填所有名称为空的应用）；手动调用 `POST /api/apps/{app_id}/fetch-name`（单个获取/重新获取）或 `POST /api/apps/fetch-names`（所有未命名应用）。
- **调度**：`backend/wechatip/app_names.py` 的 `AppNameService` 用单队列串行执行，逐应用间隔 `WECHATIP_APP_NAME_DELAY`（默认 1 秒，0–30）；调度器正在执行 IP 更新/保活时先等待其空闲（最多 120 秒）；同一应用不会重复排队。
- **多策略读取**（`WeComAutomation.fetch_app_names`）：
  1. **应用清单接口**：用已登录会话请求管理后台「应用管理」页自身使用的 `getCorpApplication` 接口（`POST` 失败再试 `GET`），递归解析返回 JSON 里的 `app_id` / `appid` / `agentid` / `app_open_id` 与 `name` 等字段，一次拿到全部应用名称，不需要渲染页面；
  2. **应用管理列表页 XHR 捕获**：直连接口不可用时，打开 `#/apps` 列表页（失败再试 `frame` 首页）并监听页面自身发出的 XHR/fetch JSON 响应，提取应用清单；
  3. **逐个应用详情页**：仍取不到时，串行打开应用详情页（新版路由 `#/apps/modApiApp/<id>` 优先、旧版 `#apps/modApiApp/<id>` 兜底），按候选 CSS 选择器（`APP_NAME_SELECTORS`）→「应用名称」标签附近的输入框/兄弟文本 → 页面标题（去掉「- 企业微信」等后缀）依次尝试。
- **结果与原因**：`GET /api/apps` 每条记录带 `name_status`（`""` 未获取 / `pending` 获取中 / `ok` 自动获取 / `failed` 失败 / `manual` 手动命名）、`name_message`（失败时的简短中文原因）、`name_checked_at`。常见原因：`尚未登录企业微信管理后台，请先扫码登录`、`登录已失效，请先扫码登录后再获取`、`打开应用管理列表页超时（N 秒），可稍后点「重新获取」`、`打开应用详情页超时（N 秒），可稍后点「重新获取」`、`页面已改版，未找到应用名称（可在卡片上手动填写）`、`应用不存在或没有管理权限，无法读取应用名称`。**页面超时/找不到名称不会把会话标成过期**，只有被重定向回登录页（或应用清单接口明确返回会话失效）才标记登录失效。
- **事件与不刷屏**：成功写入名称记 `已自动获取应用 <id> 的名称：<name>`；失败只在原因变化时记一条（多个应用同一原因合并为一条 `获取 N 个应用的名称失败：<原因>`），重复重试原因不变不重复记录。
- **手动命名优先**：`PATCH /api/apps/{id}` 保存非空名称时标记 `manual`，自动获取/重新获取都不会覆盖；清空名称（`name=""`）后回到未命名状态，可再次自动获取；对 `manual` 应用调用 `POST /api/apps/{id}/fetch-name` 返回 400。重命名只影响本工具展示与通知里的名称，不修改企业微信后台的应用名称。
- **不抓整页 HTML**：只解析应用清单 JSON 与页面上的少量文本/标题，日志、事件与接口都不包含整页 HTML 或 Cookie。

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
| 默认用户名 | `admin`。环境变量 `WECHATIP_USERNAME` 只作为**初始用户名**（首次初始化写入数据库）；之后以数据库里保存的用户名为准，可在「设置 → 账号与安全」点「编辑」修改（当前会话保持有效，旧用户名立即失效，重启/升级保持；下次登录需使用新用户名） |
| 默认密码 | `admin123456`（**首次部署直接可用**；**登录后请尽快在「设置 → 账号与安全」修改**） |
| 初始密码覆盖（可选） | `WECHATIP_PASSWORD`（≥ 8 位）：**仅在还没有自定义/初始哈希时**用于首次初始化；一旦初始化（无论用默认还是该环境变量），之后改环境变量不再影响已保存密码 |
| 修改密码 | 「设置 → 账号与安全」：当前密码 + 新密码（≥ 8 位）+ 确认新密码。当前会话保持登录，**其它已登录会话全部失效**；新密码成为唯一有效密码，旧密码/默认密码不再可用 |
| 修改用户名 | 「设置 → 账号与安全」→ 用户名旁「编辑」→ 输入新用户名（字母/数字/`_ . @ -`，1–64 位）→「保存用户名」；当前会话与其他已登录会话保持有效并同步显示新用户名，旧用户名立即无法登录 |
| 退出登录 | 侧边栏底部（桌面）/「设置 → 账号与安全 → 退出当前登录」/移动端顶栏图标；仅退出当前网页登录，不影响已保存的企业微信托管会话（“退出企业微信登录”在总览的登录会话区域里） |
| 忘记密码 | 停止容器后删除密码记录即可回退到初始/默认密码，再启动即可用 `admin`/初始密码登录：
`docker compose run --rm --entrypoint python wechatip -c "import sqlite3; c=sqlite3.connect('/app/data/wechatip.db'); c.execute('DELETE FROM auth_password'); c.execute('DELETE FROM auth_sessions'); c.commit()"`（数据卷 `./data` 里的其它状态不受影响） |

### 密码与会话的安全实现

- 密码哈希：**PBKDF2-HMAC-SHA256 + 16 字节随机盐**（默认 300,000 次迭代，`WECHATIP_PBKDF2_ITERATIONS` 可调），存储于 SQLite `auth_password` 表（`algo/iterations/salt_hex/hash_hex/updated_at`）；**不落明文**，日志、事件、API 响应、错误信息里都不出现密码/哈希。
- 初始密码处理：首次启动（没有任何密码记录）时把初始密码（`WECHATIP_PASSWORD` 或默认 `admin123456`）哈希后落库；此后修改密码写入新哈希，**不会回退默认密码**，重启/升级不丢（在 `./data/wechatip.db`）。
- 用户名持久化：首次启动（没有保存过用户名）时把 `WECHATIP_USERNAME`（默认 `admin`）写入 SQLite `kv` 的 `auth_username`；之后 `WECHATIP_USERNAME` 不再影响已有实例（避免环境变量改回旧用户名）。改用户名时同步更新 `auth_sessions` 里所有会话的用户名（当前会话保持有效），并在事件日志记录「管理员 旧名 修改了登录用户名为 新名」；用户名不落密码/哈希。
- 会话：登录成功生成 256 位随机 token（`secrets.token_urlsafe(32)`）写入 Cookie **`wechatip_session`**：`HttpOnly`、`SameSite=Lax`、`Path=/`、`Max-Age=604800`（默认 7 天，`WECHATIP_SESSION_TTL` 秒可调，300–7776000）；**HTTP 内网部署不强制 `Secure`**（否则 http 下无法登录），检测到 HTTPS（直连或 `X-Forwarded-Proto: https`）时自动加 `Secure`。服务端 `auth_sessions` 表只保存 token 的 **SHA-256 哈希**、用户名、创建/过期时间；过期会话自动清理。
- 登出/改密：登出删除当前 token 记录并清除 Cookie；改密码保留当前会话的 token、删除其它所有会话记录（其它浏览器/设备立即 401）；重放旧 token 无效。
- 保护范围：除 `/api/health`（Docker 健康检查，无鉴权 200）、`/api/auth/*`（`me`/`login`/`logout`/`password`）、`/api/wecom/callback`（企业微信服务器回调，改用回调签名 + 加解密校验身份，见[企业微信回调与短信验证码交互](#企业微信回调与短信验证码交互)）以及登录页所需的静态前端资源外，**所有 `/api/*` 都要求登录**，未登录返回 `401 {"detail":"未登录或登录已过期，请重新登录"}`（含 `/api/version`、`/docs` 等）；`/api/auth/password` 与 `/api/auth/logout` 在路由内校验会话。任意页面路径返回的都是同一个 SPA，由前端守卫在未登录时显示登录页（保留地址 hash，登录后回到原来想访问的页面；通知链接 `/?login=1` 在登录后自动打开企业微信扫码弹窗）。
- 防爆破：`/api/auth/login` 按**客户端 IP**（优先 `X-Forwarded-For` 首项）与**账号**分别计数；连续失败默认 **5 次**后锁定 **300 秒**（`WECHATIP_AUTH_MAX_FAILS` / `WECHATIP_AUTH_LOCK_SECONDS` 可调），锁定期间即使密码正确也返回 `429 {"detail":"登录失败次数过多，请在 N 分钟后重试"}` 并带 `Retry-After` 头；登录成功清零。计数保存在进程内存（重启清零）；失败/成功/登出/改密都会记入事件日志（不含密码/token）。
- 登录接口：`POST /api/auth/login {"username","password"}` → 成功 `200 {"ok":true,"username","expires_at"}` + `Set-Cookie`（token 只在 Cookie 里，不在响应体）；失败 `401 用户名或密码错误` / `429`；`GET /api/auth/me` → `{"authenticated","username","expires_at"}`（未登录也返回 200）；`POST /api/auth/logout` → 清除会话与 Cookie；`POST /api/auth/password {"current_password","new_password","confirm_password?"}` → `200 {"ok":true,"message","revoked_sessions"}` 或 `400` 中文原因（当前密码不正确 / 新密码长度至少 8 位 / 两次输入的新密码不一致 / 新密码不能与当前密码相同）；`POST /api/auth/username {"username"}`（需已登录）→ `200 {"ok":true,"username","message"}` 或 `400` 中文原因（用户名不能为空 / 只能包含字母、数字及 `_ . @ -`，长度 1–64 位）。
- 前端：登录页与现有设计语言一致（暗色默认/亮色切换、品牌标识、用户名/密码、显示密码、错误提示、加载态、回车提交、移动端自适应）；侧边栏底部显示当前用户名与「退出」；设置页顶部横向标签页，首项「账号与安全」默认只显示当前用户名（旁有「编辑」按钮可改用户名）、「修改密码」按钮（点开才展开当前密码/新密码/确认新密码表单）与「退出当前登录」按钮；任意 API 返回 401 时自动回到登录页并提示「登录已过期，请重新登录」。

---

## 企业微信登录失效通知

> 目标：登录失效 / 未登录时，把**这一次的登录二维码直接推送到企业微信**，在微信里长按识别（或扫一扫）就能重新登录，不用再自己打开网页。

### 配置步骤

1. 在企业微信管理后台进入你的自建应用，拿到 **企业ID（corpid）**、**应用 AgentId**、**应用 Secret**，以及接收人的成员账号（或填 `@all`）。
2. 打开 WeChatIP 的「设置 → 企业微信通知」，填写上述字段（企业ID / AgentId / Secret / 接收人），打开「启用/关闭微信通知」并保存。页面已不再提供「站点地址」输入框：通知消息里的链接自动取最近一次访问本站的地址（反向代理会尊重 `X-Forwarded-Host`/`X-Forwarded-Proto`），需要固定地址时用环境变量 `WECHATIP_NOTIFY_BASE_URL`（如 `https://<your-domain>` 或 `http://<内网地址>:8723`）。通知配置保存为「已启用且配置完整」后，通知页表单默认折叠，只显示「启用/关闭微信通知」「开启更新IP通知」两个开关和「修改配置」按钮，点「修改配置」再展开其余表单。
3. 点「发送测试消息」，确认手机企业微信收到测试文本（折叠状态下需先点「修改配置」展开）。
4. （可选）用环境变量 `WECHATIP_NOTIFY_*` 作为默认值，页面里保存的值优先；Secret 在页面里**只写不读**——保存后接口/页面/事件日志都不会再出现明文，输入框留空表示保持原 Secret 不变。旧数据里存的空 `base_url` 会回退使用环境变量 `WECHATIP_NOTIFY_BASE_URL`。
5. 想在登录需要短信验证码时**直接在企业微信里回复 `#123456`、发送「登录」「查看IP」等命令**？继续看下一节[企业微信回调与短信验证码交互](#企业微信回调与短信验证码交互)。

### 触发与推送行为

| 情况 | 行为 |
|---|---|
| 保活发现 Cookie 失效 / 更新可信 IP 时被重定向登录页 / 更新时本地没有会话 / 启动时没有有效会话 | 自动启动扫码登录流程（与网页端**共用同一个 LoginManager 状态机**），推送一条 **textcard**（标题「WeChatIP 登录已失效」，附 `{站点地址}/?login=1` 链接）+ 一条 **image**（登录页 iframe 里 `img.qrcode_login_img` 的原始 PNG，经 `media/upload` 上传后以 image 消息发送） |
| 二维码过期（约 115 秒）仍未登录 | 自动重新生成二维码并再次推送；默认一次失效事件最多连续推送 **5 次**（`WECHATIP_NOTIFY_MAX_PUSHES`）、两次推送最小间隔 **30 秒**（`WECHATIP_NOTIFY_MIN_INTERVAL`）。达到上限后写一条事件提醒并停止，直到登录成功/重新保存通知配置/重启服务 |
| 扫码后进入「需要短信验证码」 | 推送一条文本（同一轮扫码只推一次）：已配置回调时为「已扫码，如提示需要短信验证码，请直接回复本消息输入验证码（格式 #123456），也可打开 {站点地址}/?login=1 输入。」；未配置回调时为「已扫码，如提示需要短信验证码，请打开 {站点地址}/?login=1 输入验证码完成登录（短信验证码需在网页上输入）。」 |
| 登录成功（通知流程进行中） | 推送「WeChatIP 重新登录成功，Cookie 已恢复保活，可信 IP 将自动同步。」 |
| 用户主动「退出登录」 | **不会**自动触发登录二维码推送（静默直到下次登录成功，或重新保存通知设置）；保活/更新在退出后也不会触发 |
| 同一状态/同一二维码 | 只推送一次（按二维码 `expires_at` 去重；通知流程进行中重复的失效事件不会重开一轮） |
| 未配置 / 未启用通知 | 完全保持原有行为，不报错、不推送 |
| 推送失败 | 记录中文事件（含 errcode/errmsg，不含 Secret/token），按上限继续/停止；不拖垮保活与 IP 更新 |
| 回调收到「登录」命令并确认 Cookie 失效 | 见下一节：走同一套登录流程与二维码过期重发逻辑，但推送目标改为**发命令的用户**（不影响普通通知的接收人配置） |

- **网页端共享**：通知流程生成的二维码/验证码状态就是网页登录弹窗的状态——此时打开页面（或点消息里的 `?login=1` 链接自动弹出登录弹窗）会**复用正在进行的二维码或验证码面板**，不会重新生成；在网页上输入短信验证码即可完成登录，随后会收到成功通知。用户手动关闭该弹窗等价于取消本轮登录流程，通知也随之停止。
- **站点地址**：优先用 `WECHATIP_NOTIFY_BASE_URL`（或旧 kv 里保存的非空 `base_url`；页面已不显示站点地址输入框），留空时自动取最近一次访问本站的 `Host`（反向代理场景会尊重 `X-Forwarded-Host`/`X-Forwarded-Proto`），都拿不到时退回 `http://localhost:8723`。消息链接为 `{站点地址}/?login=1`。
- **API 直连**：`GET /cgi-bin/gettoken`（缓存 access_token，过期前 60 秒刷新；40014/42001 失效时自动刷新并重试一次）→ `POST /cgi-bin/media/upload?type=image` → `POST /cgi-bin/message/send`（text / textcard / image）；API 基址默认 `https://qyapi.weixin.qq.com`，可用 `WECHATIP_WECOM_API_ORIGIN` 覆盖（测试指向本地 mock）。所有异常转成中文信息，**不包含 corpsecret / access_token / 含查询串的 URL**；`httpx` 的 INFO 访问日志已压到 WARNING，避免 Secret 出现在容器日志里。
- **通知通道状态**：总览「登录会话」区域显示「企业微信通知」状态（未配置 / 已关闭 / 已启用 / 正在推送登录二维码（n/max）），配置回调后还会多一枚「回调已配置」小标；设置页通知标签显示更详细的配置状态（含「已启用 / 已配置，未启用 / 回调已配置 / 回调未配置」等）与测试结果，已配置且启用时默认折叠成两个开关（启用/关闭微信通知、开启更新IP通知）+「修改配置」按钮。
- **限制**：未配置回调时，短信验证码仍然必须回到网页输入（通知里会给出网页链接）；配置回调后可直接在企业微信里回复 `#123456` 这种带 # 的验证码，或发送「登录」「查看IP」命令（见下一节）。出于企业微信 API 限制，服务器调用 `qyapi.weixin.qq.com` 的公网 IP 需在该应用的「企业可信IP」里（否则报 errcode 60020 —— 本项目管理的正是这个列表，但首次配置时可能仍需先在后台手动添加 NAS 公网 IP）。

### IP 变化并更新成功通知（v0.1.5）

- **开关**：通知设置里的 `notify_on_ip_update`（默认**开启**），页面「企业微信通知」折叠/展开状态下都有「开启更新IP通知」开关；环境变量 `WECHATIP_NOTIFY_ON_IP_UPDATE`（`1`/`0`，默认 `1`）提供默认值，页面保存后覆盖环境变量。
- **触发条件**（全部满足才发送）：通知已启用且配置完整；`notify_on_ip_update` 开启；本次检测确实检测到公网 IP 变化（与上一次记录的 `last_ip` 不同）；更新流程（自动更新或手动「立即更新可信 IP」）结束后**至少有一个应用更新成功**。
- **不发送的情况**：IP 没变化（包括只重试失败的更新）；所有应用都失败；通知未启用或配置不完整；开关关闭；同一个新 IP 已经通知过（`notify_last_ip_notified` 记录最近通知过的 IP，一次 IP 变更只发一次；之后即使重复检测/重试也不会重复发送）。
- **通知内容**（企业微信文本消息，发给 `touser`）：

  ```text
  🌐 公网 IP 已变化并更新完成
  📡 旧 IP：198.51.100.7 → 新 IP：203.0.113.5
  🕒 时间：2026-01-01 12:00:00
  ✅ 已更新：影视插件（1000002）、消息通知助手（2000003）
  ❌ 失败：其它应用（2000004）：保存后配置弹窗未关闭
  ```

  - 应用优先显示名称（括号里附应用 ID），没有名称时只显示应用 ID；
  - 部分失败时仍会发送（列出 ✅ 成功项与 ❌ 失败项及原因）；全部失败不发；
  - 发送失败只记事件（`IP 变更通知发送失败：…`，不含 Secret/token），不影响更新结果；发送成功记事件「已推送公网 IP 变更通知：旧 IP → 新 IP」。
- **实现位置**：`Scheduler` 在更新流程结束后回调 `NotifyCoordinator.handle_ip_updated`；通知文案与去重标记在 `backend/wechatip/notify.py`。

### 事件日志清理（v0.1.7）

- **入口**：事件日志页右上角「清理日志」（危险操作，二次确认弹窗）与「自动清理」按钮。
- **手动清理**：弹窗内选择范围（`已完成` 或 `全部日志`），实时显示「将清理 N 条日志」与当前各范围条数；确认后调用 `POST /api/events/cleanup`（body `{"scope": "done" | "all"}`），成功后记录事件「已清理 N 条日志（范围：已完成/全部）」。
- **自动清理设置**：弹窗内设置开启/关闭、清理间隔（每天 / 每 3 天 / 每 7 天 / 每 14 天 / 每 30 天，默认 **每 7 天**）与范围（默认 **已完成**）；保存调用 `PATCH /api/events/cleanup`。
- **存储与默认值**：保存在 SQLite `kv` 表，键 `event_cleanup`，值为 `{"enabled": false, "interval_days": 7, "scope": "done"}`；重启/升级保持，损坏或缺失字段回退默认值。
- **清理范围定义**：`all` = 全部日志；`done`（已完成）= 级别为 `info` / `success` 的日志，**保留 `warning` / `error` 告警**（登录失败、IP 检测失败、更新失败、回调异常等告警不会被自动清理）。
- **定时任务**：调度器的 `_cleanup_loop` 按设置的间隔执行（关闭时不执行，设置变更后重新计时）；执行后记录事件「已自动清理 N 条日志（范围：已完成/全部）」。`GET /api/events/cleanup` 返回 `settings`、`counts`（`all` / `done` 当前条数）与 `next_cleanup_at`（下次自动清理时间，关闭时为 `null`）。
- **鉴权与校验**：三个接口均需登录会话（未登录返回 401）；`scope` 仅接受 `all` / `done`，`interval_days` 仅接受 1–365 的整数，`enabled` 仅接受布尔值，非法参数返回 400（未知字段/类型错误返回 422）。
- **测试**：`测试/backend/test_event_cleanup.py` 覆盖存储、设置校验、API 持久化（重启保持）、鉴权、定时任务与事件记录；`测试/backend/test_auth.py` 覆盖三个接口的未登录 401；`ui_smoke.py` 覆盖自动清理设置弹窗与手动清理确认流程。

### 设置页（v0.1.7）

- 顶部横向标签页：**账号与安全**（第一个，默认） | **IP 检测与更新** | **企业微信通知** | **关于与版本**；移动端标签栏可横向滚动。
- **账号与安全**：默认只显示当前用户名（点「编辑」可修改用户名并保存）、「修改密码」按钮（点开才展开当前密码/新密码/确认新密码表单）、「退出当前登录」按钮。
- **IP 检测与更新**：三行设置项（IP 检测间隔 / Cookie 保活间隔 / 自动更新可信 IP 开关，左侧标签、右侧控件/开关）；「可信 IP 上限」已从页面移除（仍由 `WECHATIP_TRUSTED_IP_LIMIT` 控制，默认 3）；已删除「定期查询本机公网出口 IP 并交叉验证」说明文字；保存按钮与状态文字位于卡片底部右侧。
- **企业微信通知**：已配置且启用时默认折叠为「启用/关闭微信通知」「开启更新IP通知」两个开关行 +「修改配置」按钮；点开后才显示企业ID / AgentId / Secret / 接收人 / 回调 Token / EncodingAESKey / 回调地址 / 发送测试消息等；未配置时直接展开。输入框外的解释段落已全部移除，精简后的提示放入对应 placeholder（企业ID「ww…，在「我的企业」页面底部查看」、AgentId「用于发送通知的自建应用 ID，如 1000002」、Secret「只写不读，填入应用 Secret」/「已配置，留空保持不变（只写不读）」、接收人「多个成员用 | 分隔；@all 表示全部可见成员」、回调 Token「只写不读，企业微信后台设置的 Token（字母数字）」、EncodingAESKey「43 位 Base64 字符（只写不读）」）；站点地址输入框已移除（用 `WECHATIP_NOTIFY_BASE_URL`）；回调地址按当前访问地址自动推导；「修改配置 / 收起配置」「发送测试消息」「保存设置」等操作按钮位于右侧。

---

## 企业微信回调与短信验证码交互

> v0.1.4 接入企业微信「接收消息」回调并支持回复短信验证码；**v0.1.5 升级为完整的文本命令交互**：发送「登录」检查/执行登录、发送「查看IP」查看公网 IP 与同步状态、发送 `#123456` 提交登录短信验证码，其它文本会收到带 emoji 的引导。路由固定为 **`/api/wecom/callback`**（GET 验证 + POST 接收消息）。

### 配置步骤

1. 先按上一节把企业微信通知配置好（corpid / AgentId / Secret / 接收人，能收到测试消息；回复消息同样走 `message/send`，需要「企业可信IP」里有 NAS 公网 IP）。
2. 打开 WeChatIP「设置 → 企业微信通知 → 修改配置（若已折叠）→ 短信验证码回调（可选）」，记下页面显示的**回调地址**：`{当前访问地址}/api/wecom/callback`（页面已移除站点地址输入框，回调地址自动按当前访问地址推导；反向代理后用公网地址打开设置页，显示的就是 `https://<你的域名>/api/wecom/callback`；没有域名时也可以是 `http://<你的公网IP>/api/wecom/callback`）。旁边的「复制回调地址」可一键复制。如确需覆盖当前访问地址，可用环境变量 `WECHATIP_NOTIFY_BASE_URL`。
3. 在企业微信管理后台进入对应自建应用 →「接收消息」→「设置 API 接收」：**URL** 填上面的回调地址；**Token** 自己填一个英文数字串；**EncodingAESKey** 点随机生成（固定 43 位）；消息加解密方式选**安全模式**。
4. 回到 WeChatIP 设置页，把同样的 Token 与 EncodingAESKey 填到「回调 Token」「回调 EncodingAESKey」并保存——保存后状态显示「**回调已配置**」。之后在企业微信后台点保存时，企业微信会发 GET 验证请求，WeChatIP 验签并解密后原样返回 echostr 即配置成功。（顺序也可以反过来：先填好 WeChatIP 保存，再到企业微信后台点保存验证。）
5. 也可以用环境变量 `WECHATIP_NOTIFY_CALLBACK_TOKEN` / `WECHATIP_NOTIFY_CALLBACK_AES_KEY` 作为默认值（页面保存的值优先，同 Secret 语义：留空表示保持已有值/未设置，**只写不读**）；`WECHATIP_NOTIFY_BASE_URL` 提供默认站点地址（页面/旧数据里存的空 `base_url` 会回退到这个环境变量，不会被空串顶掉）。
6. 验证：手机企业微信里给应用发一条任意文本（例如「你好」），应收到带 emoji 的引导（提示可发送「登录」「查看IP」以及验证码格式 `#123456`）。

### 回调端点 `/api/wecom/callback`

- **免网页登录**：该路径在鉴权白名单里（不要求 `wechatip_session` Cookie），身份校验完全依赖企业微信回调签名与 AES 加解密；除 `/api/health`、`/api/auth/*` 与静态资源外，其它 `/api/*` 仍要求登录。
- **GET（URL 验证）**：参数 `msg_signature`、`timestamp`、`nonce`、`echostr`。校验 `sha1("".join(sorted([token, timestamp, nonce, echostr])))`（常量时间比较）后，按企业微信协议解密 echostr（详见下方「加解密实现」），校验 receiveid 必须等于配置的 corpid，成功返回明文 echostr（`text/plain` 200）；缺参数返回 400，未配置回调 / 签名错误 / 解密失败 / ReceiveID 不匹配返回 403（响应体只有 `bad request` / `forbidden`，不泄露细节）。
- **POST（接收消息）**：query 带 `msg_signature`、`timestamp`、`nonce`，body 为 `<xml><ToUserName>…</ToUserName><Encrypt>…</Encrypt><AgentID>…</AgentID></xml>`；从 `<Encrypt>` 取密文 → 验签 → 解密 → 校验 receiveid → 解析明文消息 XML。按 `MsgId` 去重（10 分钟窗口、最多记录 500 条；企业微信 5 秒内没收到 200 会用同一 `MsgId` 重试，重复只处理一次）。
- **加解密实现**：AES-256-CBC，key = `Base64Decode(EncodingAESKey + "=")`，iv = key[:16]，PKCS7 按 **32 字节**块填充；明文结构为 `random(16) + msg_len(4 字节大端) + msg(UTF-8) + receiveid(UTF-8)`，receiveid 必须等于通知配置的企业ID（corpid）。为保持镜像轻量（不引入原生加密依赖），AES-256 用纯标准库实现（GF(2^8) 生成 S 盒），已用 FIPS-197 Appendix C.3、NIST SP 800-38A F.2.5 已知答案向量以及企业微信官方示例（GET echostr 与 POST 加密消息）做单元测试。
- **XML 安全**：标准库 `xml.etree.ElementTree` 解析，并显式拒绝含 `DOCTYPE` / `ENTITY` 声明的请求（防 XXE 与实体扩展），限制 XML 大小（1MB）。
- **快速响应**：回调 POST 只做验签/解密/过滤/去重，立即返回 200（`success`）；命令检查（可能校验 Cookie / 生成二维码）、验证码提交（可能等待页面跳转数秒）以及回复消息发送都在后台任务里执行，不占用企业微信 5 秒超时。回复用已有 `WeComNotifier` 的 `message/send` 文本消息发给 `FromUserName`；发送失败只记一条脱敏事件，不影响回调返回 200。
- **错误事件**：签名/解密/ReceiveID 失败、未配置回调、未授权发送者、AgentID 不一致等都会记入事件日志（同类失败 60 秒节流，避免公网扫描刷爆事件列表）；事件里不包含 Token、EncodingAESKey、密文、验证码或明文验证码。

### 支持的命令与行为

所有回复均带 emoji / 换行排版、语气亲和。机器人自称「小的」；所有文本消息在通过发送者 / AgentID 过滤后都进入后台命令处理器：

| 收到的情况 | 行为 |
|---|---|
| GET URL 验证（签名/解密/ReceiveID 均正确） | 返回明文 echostr（200 text/plain），记一条「企业微信回调 URL 验证成功」事件（30 秒节流） |
| GET/POST 签名错误、解密失败、ReceiveID 不匹配、未配置回调 | 403（XML 非法/缺参数为 400），记脱敏事件，不回复 |
| 非文本消息（event / image / voice 等） | 200 忽略，不回复 |
| 消息里的 `AgentID` 与配置的应用 AgentId 不一致 | 200 忽略并记事件（消息没带 `AgentID` 时跳过这项检查） |
| 发送者 `FromUserName` 不在接收人列表 | 接收人是 `@all` 时允许任何人；否则按 `|` 拆分接收人列表（大小写不敏感），不包含则 200 忽略、不回复（记事件） |
| **登录命令**（`登录` / `登陆` / `登` / `微信登录` / `重新登录` / `登录检查` / `检查登录状态` 等） | 后台立即调用一次会话校验（与保活同一套逻辑与互斥锁）：<br>• Cookie **有效** → 回复「✅ 登录状态正常，Cookie 有效，无需重新登录。」（附最近保活时间）；<br>• Cookie **无效 / 已过期 / 未登录** → 启动登录流程生成二维码，并把 **文字卡片 + 二维码图片直接发给发消息的用户**（复用通知协调器：过期自动重发、进入短信验证提醒、登录成功提醒都沿用现有逻辑，但目标改为发命令的人）；同时回复「🔐 检测到登录已失效，正在重新生成登录二维码并发送给您，请稍候扫码登录～」；<br>• 当前已有未过期的二维码（`qr_pending`，且没有其它通知任务在推送中）→ **复用已有二维码**重新发给该用户，不重新生成；若通知流程正忙则回复稍后再试；<br>• 当前正在等短信验证码（`need_captcha`）→ 回复提示直接回复 `#验证码`；<br>• 后台有其它任务在执行 → 回复稍等再试；检查超时（页面过慢）→ 回复暂未判定失效请稍后再试；通知应用未配置完整 → 回复错误并给出网页登录链接。<br>• **频控**：10 秒内重复发送「登录」会直接忽略（不重复检查、不重复生成/推送二维码）；不消耗通知的推送次数上限，也不受「主动退出登录后静默」限制（用户显式要求）。 |
| **IP 命令**（`IP` / `查看IP` / `当前IP` / `查IP` / `我的IP` / `IP地址` / `查看IP地址` 等） | 回复当前检测到的公网 IP、上次检测时间、同步状态（与 `last_synced_ip` 比较）：一致 → 「✅ 已更新到最新，无需操作」；不一致 → 「⚠️ 当前 IP 尚未同步（与上次更新不一致）」并列出上次已同步 IP 与上次更新时间（失败会标注）；顺带列出已启用应用数量、各状态数量与每个应用（名称/ID + ✅/❌/⏳）的状态；还没检测到 IP 时给出友好提示。 |
| **`#验证码`**（`#123456`，必须以 # 开头；兼容全角 `＃123456`、`# 123456`、`#123456?`、`#123456？`）且当前正在等待短信验证码 | 先回复「✅ 已收到验证码，正在完成登录啦，请稍候…」，再在后台提交给共享的登录状态机（与网页 `/api/login/captcha` 完全相同，同一时间只提交一条）。登录成功会照常保存会话并触发 IP 检测，沿用现有通知推送「重新登录成功」；验证码错误/过期（仍是 `need_captcha`）回复「❌ 验证码不正确或已过期，请重新输入验证码后再试（记得带 # 哦，例如 #123456）。」（可继续回复下一条验证码）；流程已结束回复「⌛ 登录流程已结束或已过期，请重新扫码后再试。」 |
| `#验证码` 格式不对（如 `#123`、`#abc`）且正在等待验证码 | 回复「⚠️ 验证码格式不对哦，请发送「#验证码」，例如 #123456。」，不提交 |
| `#验证码` 但当前不在等待验证码 | 回复「ℹ️ 当前无需输入短信验证码哦～」，不改状态、不触发登录 |
| **裸数字**（如 `123456` / `123456?`）且当前正在等待验证码 | 不再接受裸数字提交；回复「🔐 验证码请在前面加 # 哦，例如 #123456。」，不提交、状态不变 |
| **裸数字**但当前不在等待验证码 | 按未知消息兜底引导回复 |
| 其它任意文本（非登录、非 IP、非 `#验证码`） | 回复亲和引导：<br>`🤖 小的不太明白您的意思呢～`<br>`您可以发送下面的指令试试：`<br>`🔐 「登录」— 检查登录状态 / 重新登录`<br>`🌐 「查看IP」— 查看当前公网 IP 与同步情况`<br>`#️⃣ 登录短信验证码请发送「#123456」这种格式哦` |
| 同一 `MsgId` 重试 | 200 直接返回，不重复处理/回复 |
| 回复消息发送失败（如 60020 / 网络错误） | 只记脱敏事件，回调仍返回 200，命令/验证码流程照常执行 |

**命令识别规则**（`backend/wechatip/callback.py` 的 `normalize_command_text` / `classify_command`）：

- 先做规范化：去首尾空白、去常见中英文标点（`，。！？、,.!?:：;；~～-_=+()（）[]【】` 等）、统一小写、`登陆` → `登录`、全角 `＃` → `#`；`#` 不会被去掉（用于验证码判断）。
- 登录命令：规范化后等于上述登录词集合，或**包含「登录」且长度 ≤ 8**（如「帮我登录一下？」），或规范化后等于 `登`。
- IP 命令：规范化后等于 IP 命令集合，或**包含 `ip` 且长度 ≤ 8**（如「查一下ip？」）。
- 验证码判断在命令之前：以 `#`（或 `＃`）开头时只按验证码处理：`^#\s*(\d{4,8})\s*[?？!！。.\s]*$`（必须 # 开头 + 4–8 位数字，允许 # 后空格和结尾问号/标点）。
- 裸数字判断：去掉首尾空白与 `?？!！。.` 后完全是 4–8 位数字；只在 `need_captcha` 状态下触发「请加 #」提示，其它状态走兜底引导。

### 限制与说明

- 验证码只在登录流程处于「需要短信验证码」（`need_captcha`，网页弹窗显示验证码输入面板）时生效，且必须带 `#` 前缀（如 `#123456`）；网页端弹窗仍按原方式直接输入数字验证码，不受影响。
- 只处理**文本**消息；只接受配置接收人列表中的成员（或 `@all`）；「登录」命令推送二维码/提示时只发给发消息的用户；回复消息与二维码卡片仍走 `message/send`，同样受「企业可信IP」限制（errcode 60020 时发送失败，事件日志会提示）。
- 「登录」命令 10 秒内重复发送会被忽略；同一时间只运行一轮登录流程（当前已有未过期二维码且没有其它推送任务时会复用该二维码而不是重新生成；通知流程正在推送时回复稍后再试）。
- 「查看IP」展示的是服务端最近一次检测/同步记录（`last_ip`、`last_check_at`、`last_synced_ip`、`last_update_at` 等），不会在命令里重新检测 IP。
- 仅支持**安全模式**（AES）加解密；不支持明文模式/兼容模式。回调 URL 必须能被企业微信服务器从公网访问——URL 可填 IP 或域名，但只支持 `http://` 的 80 端口或 `https://` 的 443 端口（自定义端口不行）；无论直连映射还是反向代理，都要把 `/api/wecom/callback` 原样转发到容器 8723，保留查询串和请求体。
- 消息去重表保存在进程内存（重启后清空，但重试一般只发生在数秒内）。
- 回调配置与通知配置相互独立：未启用通知时，只要回调 Token/EncodingAESKey 与 corpid 配好，GET 验证、验证码提交与「登录」命令的检查/定向推送仍可工作（登录命令需要应用 Secret/AgentId/接收人完整才能发二维码）；回复消息同样需要应用配置完整，否则回复失败只记事件。
- **尚未在真实企业微信环境验证**：开发阶段只用了企业微信官方示例向量与本地 mock（见「待真实环境验证清单」），首次部署请按清单确认。

---

## 版本检查与更新

- **当前版本号**：单一来源是 `pyproject.toml` 的 `version`（读取安装后的包元数据），可用环境变量 `WECHATIP_VERSION` 覆盖（Docker 构建时由 CI 通过 `--build-arg APP_VERSION=...` 注入）。前端侧边栏底部、「设置 → 关于与版本」都会显示当前版本。
- **后端接口**：`GET /api/version`（支持 `?force=1` 强制刷新）默认请求 `https://api.github.com/repos/NikoYomi/wechat-ip/releases/latest`（`Accept: application/vnd.github+json`，`User-Agent: wechatip/<当前版本>`），返回：
  ```json
  {"current":"0.1.7","latest":"0.2.0","has_update":true,"release_url":"https://github.com/NikoYomi/wechat-ip/releases/tag/v0.2.0","published_at":"...","release_notes":"...","checked_at":1798295507,"error":""}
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

默认 `docker-compose.yml` 是精简版：**只声明 GHCR 镜像、不包含 `build:`**，只带 `TZ`、`WECHATIP_USERNAME`（初始用户名，默认 `admin`）与两个可选回调凭据环境变量，**不使用 `.env` 环境配置文件**；所以在飞牛 NAS 的 Compose 界面点「构建」/普通 `docker compose up -d` 都只会拉取/使用镜像，不会触发很慢的本地 `docker build`。需要改镜像、用户名、密码或其它可选变量时，直接编辑 `docker-compose.yml` 的 `environment:`（按「变量名: 值」一行一项，例如 `WECHATIP_PASSWORD: "你的初始密码"`），完整变量说明见[配置项（环境变量）](#配置项环境变量)。

```bash
# 默认用法（推荐）：拉取 GitHub Actions 构建好的 GHCR 镜像并启动
docker compose pull
docker compose up -d

# 可选：本地从源码构建（需要访问 npm / PyPI / Playwright CDN，NAS 上较慢）
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

# 查看日志（确认启动成功）
docker compose logs -f wechatip
```

- 镜像：`image: ${WECHATIP_IMAGE:-ghcr.io/nikoyomi/wechat-ip:latest}` 是通用写法（默认直接使用 `ghcr.io/nikoyomi/wechat-ip:latest`）；国内访问 ghcr.io 慢时可把这一行直接改成镜像源地址，例如 `image: ghcr.nju.edu.cn/nikoyomi/wechat-ip:latest`；要固定版本同样直接改这一行（如 `image: ghcr.io/nikoyomi/wechat-ip:0.1.7`）。
- 本地构建的 `build: .` 放在可选叠加文件 `docker-compose.build.yml`，与基础文件一起使用时仍写入/使用同一个 `image` 标签。

启动后访问：**`http://<NAS_IP>:8723`**

- 端口：`8723`（可在 `docker-compose.yml` 的 `ports` 中改左侧宿主端口；容器内始终监听 8723）
- 持久化：`./data:/app/data`（SQLite 数据库 `wechatip.db` 与会话文件 `session.json` 都在这里，升级/重启不会丢登录）
- 健康检查：`GET /api/health`

首次使用流程：

0. 打开页面 → 先用默认账号 **`admin` / `admin123456`** 登录（需要改初始密码时，在 `docker-compose.yml` 的 `environment:` 下加 `WECHATIP_PASSWORD: "你的密码"`；`WECHATIP_USERNAME` 只作为初始用户名，可在 compose 的 `environment:` 中修改，之后也可在页面「设置 → 账号与安全」编辑）；随后到「设置 → 账号与安全」修改默认密码。
1. 登录后在总览页 → 点击「扫码登录」→ 用企业微信 App 扫码并在手机上确认（若提示短信验证，在弹窗里输入短信验证码）。
2. 进入「应用管理」，把自建应用的管理页地址（如 `https://work.weixin.qq.com/wework_admin/frame#/apps/modApiApp/1000002` 或旧的 `#apps/modApiApp/1000002`）或应用 ID（`1000002`）粘贴到输入框 → 「添加应用」。**可一次输入多个**（用逗号/中文逗号/分号/顿号/空格/换行分隔，如 `1000002, 1000003、1000004`），系统逐项规范化并全部添加：重复的自动跳过、无效项逐条提示原因；结果面板会列出已添加/已跳过/无效项。条目优先显示自动读取到的应用名称；之前已添加但名称为空的应用会在启动/登录成功后自动回填，也可点条目上的「获取名称 / 重新获取」或列表顶部「获取全部名称」；取不到时条目显示原因，可点「编辑名称」手动填写。
3. 回到「总览」：当前公网 IP、来源一致性、上次/下次检测、登录会话心跳一目了然；IP 变化时会在下一次检测自动更新所有已启用应用的可信 IP。也可以点「立即更新可信 IP」手动触发。
4. （可选）在「设置 → 企业微信通知」配置通知，之后登录失效会自动把登录二维码推送到企业微信（见[企业微信登录失效通知](#企业微信登录失效通知)）；再配置「短信验证码回调」后，登录需要短信验证码时可直接在企业微信里回复验证码（见[企业微信回调与短信验证码交互](#企业微信回调与短信验证码交互)）。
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

在 `docker-compose.yml` 的 `environment:` 中按需添加（按「变量名: 值」一行一项，例如 `WECHATIP_PASSWORD: "你的初始密码"`、`WECHATIP_PAGE_TIMEOUT: "60"`）；不写即使用默认值，**不需要 `.env` 文件**。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `WECHATIP_IMAGE` | `ghcr.io/nikoyomi/wechat-ip:latest` | 仅 `docker-compose.yml` 的 `image:` 行使用（`${WECHATIP_IMAGE:-...}` 通用写法）；一般不需要设置，直接改 `image:` 行即可（换镜像源或固定版本） |
| `WECHATIP_PORT` | `8723` | 容器内监听端口（改端口需同时改 compose 的 ports 映射） |
| `WECHATIP_DATA_DIR` | `/app/data`（本地开发为 `<项目>/data`） | 数据目录（SQLite + 会话文件） |
| `WECHATIP_IP_CHECK_INTERVAL` | `180` | 公网 IP 检测间隔（秒，30–3600）；也可在页面「设置」中改 |
| `WECHATIP_KEEPALIVE_INTERVAL` | `300` | Cookie 保活间隔（秒，30–3600）；也可在页面「设置」中改 |
| `WECHATIP_AUTO_UPDATE` | `1` | IP 变化后是否自动更新可信 IP（`1`/`0`）；也可在页面「设置」中改 |
| `WECHATIP_TRUSTED_IP_LIMIT` | `3` | 单个应用可信 IP 数量上限，超限淘汰最旧（页面已不显示该项，仅由环境变量调整） |
| `WECHATIP_IP_SOURCES` | 6 个默认源（见上） | 逗号分隔的 IP 查询源 URL |
| `WECHATIP_SOURCE_TIMEOUT` | `6` | 单个 IP 源超时（秒） |
| `WECHATIP_TRUSTED_IP_SEPARATOR` | `;` | 写入企业微信文本框时的 IP 分隔符（支持 `\n`） |
| `WECHATIP_LOGIN_QR_TTL` | `115` | 登录二维码展示有效期（秒） |
| `WECHATIP_HEADLESS` | `1` | 是否无头运行 Chromium（调试可设 `0`，需有显示器） |
| `WECHATIP_USERNAME` | `admin` | 网页登录**初始用户名**（仅首次初始化写入数据库；之后以数据库为准，可在「设置 → 账号与安全」编辑；字母/数字/`_ . @ -`，1–64 位） |
| `WECHATIP_PASSWORD` | 空（默认初始密码 `admin123456`） | 初始登录密码（≥ 8 位）；**仅在还没有保存过密码哈希时**用于首次初始化，之后以页面修改的密码为准 |
| `WECHATIP_SESSION_TTL` | `604800` | 网页登录会话有效期（秒，默认 7 天，300–7776000） |
| `WECHATIP_AUTH_MAX_FAILS` | `5` | 连续登录失败次数上限（2–50），达到后锁定 |
| `WECHATIP_AUTH_LOCK_SECONDS` | `300` | 登录锁定时间（秒，10–86400） |
| `WECHATIP_PBKDF2_ITERATIONS` | `300000` | 密码哈希 PBKDF2-HMAC-SHA256 迭代次数（1000–2000000） |
| `WECHATIP_PAGE_TIMEOUT` | `45` | 打开管理后台/应用页并等待渲染完成的总预算（秒，3–600）；超时自动重试一次。弱性能 NAS（如 J1900）可适当加大 |
| `WECHATIP_ACTION_TIMEOUT` | `15` | 单个页面动作等待预算（秒，1–300）：等配置入口、编辑框、保存后弹窗关闭 |
| `WECHATIP_APP_NAME_DELAY` | `1` | 应用名称自动获取时逐个打开应用详情页之间的间隔（秒，0–30）；应用清单接口/列表页策略无需逐页打开，不受此项影响 |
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
| `WECHATIP_NOTIFY_BASE_URL` | 空 | 站点地址默认值（通知消息链接用；页面已不显示站点地址输入框，留空自动取最近访问地址；页面/旧数据里的空站点地址会回退使用此环境变量） |
| `WECHATIP_NOTIFY_ON_IP_UPDATE` | `1` | IP 变化且更新流程结束后至少一个应用更新成功时是否推送企业微信通知（`1`/`0`，默认开启；页面「开启更新IP通知」开关可覆盖） |
| `WECHATIP_NOTIFY_CALLBACK_TOKEN` | 空 | 企业微信「接收消息」回调 Token 默认值（字母数字 1–64 位；页面保存值优先，只写不读） |
| `WECHATIP_NOTIFY_CALLBACK_AES_KEY` | 空 | 企业微信回调 EncodingAESKey 默认值（43 位 Base64 字符；页面保存值优先，只写不读） |
| `WECHATIP_NOTIFY_MAX_PUSHES` | `5` | 一次失效事件最多连续推送二维码次数（1–20） |
| `WECHATIP_NOTIFY_MIN_INTERVAL` | `30` | 两次推送二维码的最小间隔秒数（0–3600） |
| `WECHATIP_UPDATE_URL` | 空（= `NikoYomi/wechat-ip`） | 检查更新的仓库：`owner/repo` 或完整的 `releases/latest` API 地址 |
| `WECHATIP_GITHUB_TOKEN` | 空 | 可选 GitHub Token：私有仓库读取 Release 时带 `Authorization: Bearer`；绝不回显/记日志 |
| `WECHATIP_GHCR_API_ORIGIN` | `https://ghcr.io` | 私有仓库无 token 时回退查询镜像标签的 GHCR API 基址（可指向 mock/镜像） |
| `WECHATIP_GHCR_REPOSITORY` | `nikoyomi/wechat-ip` | 回退查询的 GHCR 镜像仓库（`owner/name`） |
| `WECHATIP_VERSION` | 空（= `pyproject.toml` 版本） | 覆盖当前版本号（Docker 构建时由 CI 注入 tag 版本） |

页面「设置」中修改的 IP 检测/保活间隔、自动更新开关、用户名、通知配置（含回调 Token/EncodingAESKey 与 `notify_on_ip_update`）会保存到 SQLite（`kv` 表的 `settings` / `auth_username` / `notify_settings`），优先级高于环境变量（空值除外）；`WECHATIP_TRUSTED_IP_LIMIT`、`WECHATIP_NOTIFY_MAX_PUSHES`、`WECHATIP_NOTIFY_BASE_URL` 等其余项仅由环境变量控制。用户名首次初始化取 `WECHATIP_USERNAME`，之后以数据库为准。通知配置里如果留空（Secret / 回调 Token / EncodingAESKey 输入框为空）表示保持原值（或环境变量默认值）不变；回调 Token 与 EncodingAESKey 需同时填写（或已有环境变量默认值补齐），AESKey 必须为 43 位 Base64 字符，格式错误返回 400 中文提示。`WECHATIP_NOTIFY_ON_IP_UPDATE` 需为布尔值（1/0/true/false），`WECHATIP_NOTIFY_CALLBACK_TOKEN` / `WECHATIP_NOTIFY_CALLBACK_AES_KEY` 环境变量格式不合法时服务启动会直接报中文错误。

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
# 后端测试（535 项：IP 逻辑、应用 ID 规范化、批量添加、应用名称自动获取/多策略解析/启动与登录后回填/手动重新获取/失败原因与事件节流/手动命名不被覆盖、存储与旧库迁移、调度器、API、登录鉴权（默认账号/密码哈希/会话 Cookie/限流/改密码/可改用户名/持久化）、通知（含 IP 变化并更新成功通知开关/去重/部分失败）、企业微信回调（官方示例向量 + AES 已知答案向量/GET 验证/命令交互（登录/查看IP/未知兜底/#验证码格式）/去重/权限过滤/配置校验/鉴权白名单/快速响应）、版本检查（含私有仓库 GHCR 回退）、容器路径与 Compose 拆分校验、慢渲染页面等待/重试/诊断，
# 以及针对本地假企业微信后台 / 假企业微信消息 API / 假 GitHub API 的真实 Playwright 端到端测试）
uv run pytest -v

# 若本机没有 Playwright 自带浏览器，可用系统 Chrome 跑浏览器测试（未设该变量且未安装浏览器时，浏览器测试会自动跳过）：
WECHATIP_BROWSER_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" uv run pytest -v

# 界面冒烟测试 + 截图（启动本地演示服务，用真实浏览器走完登录页（含 logo/favicon 检查）/设置页横向 tab/用户名编辑/改密码/折叠展开通知/应用行式列表与名称自动获取、手动改名/停用启用/批量添加/删除/更新 IP/扫码弹窗/验证码/过期刷新/移动端设置 tab/
# 通知配置与测试发送/回调地址展示与复制、回调密钥校验与保存（只写不读）/「开启更新IP通知」折叠态切换/过期告警自动推送/发现新版本提示（忽略、本次不再提醒、关于页检查更新）等全流程）
uv run python 测试/scripts/ui_smoke.py

# Logo 预览与 favicon PNG 重新生成（已提交生成物，通常无需运行）
uv run python 测试/scripts/render_logo.py

# 前端测试（42 项：格式化函数、批量输入预览、登录/改密码/用户名表单校验、回调 Token/EncodingAESKey 校验与回调地址拼接、更新提示的忽略/稍后提醒偏好）
cd web && npm test

# 类型检查
cd web && npx tsc --noEmit
```

测试与演示相关文件全部在 `测试/` 目录：

- `测试/backend/`：pytest 测试（含 `test_wecom_callback.py`：回调加解密/签名/URL 验证/命令交互/未知兜底/#验证码格式与裸数字提示/去重/权限过滤/配置校验/鉴权白名单；`test_notify.py`：含 IP 变更更新成功通知；`test_api.py`：含应用名称自动获取、启动回填、手动重新获取、失败原因/事件节流、手动命名不被覆盖；`test_app_names.py`：应用清单 JSON 解析、页面标题/通用文案过滤、`AppNameService` 串行/等待调度器/兼容旧接口/事件去重；`test_auth.py`：含用户名可改与持久化）、内存替身（`fakes.py`）、本地假企业微信后台（`mock_wecom.py`，可 `python3 测试/backend/mock_wecom.py 8899` 单独启动；支持应用清单接口、列表页 XHR、详情页名称的多种渲染方式）、本地假企业微信消息 API（`mock_wecom_api.py`，gettoken / message/send / media/upload，可注入 errcode 故障）、本地假 GitHub Releases API（`mock_github_server.py`）、本地假 GHCR API（`mock_ghcr_server.py`：匿名 token + 镜像标签 + 故障注入）；
- `测试/web/`：Vitest 测试（格式化函数与批量输入预览、登录/改密码/用户名表单校验 `authValidation.ts`、回调表单校验与回调地址拼接 `notifyValidation.ts`、`version.ts` 的忽略/稍后提醒逻辑）；
- `测试/scripts/`：本地演示服务（`demo_server.py`）与界面冒烟/截图脚本（`ui_smoke.py`）、Logo 渲染脚本（`render_logo.py`：用系统 Chrome 把 `web/public/logo.svg` 渲染为 favicon PNG 与预览拼图），使用假的企业微信自动化、假 IP 检测器、假企业微信消息 API 与假 GitHub API，**不会访问真实企业微信或外网**；
- `测试/screenshots/`：界面截图（见下方「界面截图」）；另含 Logo 预览 `logo-preview.png` 与 `logo.svg` 副本。

`测试/` 内的假数据只使用文档保留地址（`192.0.2.x` / `198.51.100.x` / `203.0.113.x`）与假应用 ID（`1000002` 等）、假 Secret（`test-secret-*` / `demo-*`）。

---

## 安全与隐私

- **Cookie 只保存在服务端** `data/session.json`（权限 `0600`），不进入 SQLite、不进入事件日志、不出现在任何 API 响应中；页面上只展示会话状态与时间。
- **GitHub Token（`WECHATIP_GITHUB_TOKEN`）只来自环境变量**，不写入 SQLite、不通过任何接口返回（`/api/settings`、`/api/status` 均无此字段），只作为请求 GitHub API 的 `Authorization` 头；错误信息与事件日志不包含它。
- **通知设置里的应用 Secret 只写不读**：保存在本地 SQLite（`data/wechatip.db` 的 `kv` 表），任何 API 响应只返回 `has_secret` 布尔值；页面输入框不回显、事件日志不记录；调用企业微信 API 失败时的错误信息不含 Secret / access_token / 含查询串的 URL；`httpx` 的 INFO 访问日志被压到 WARNING，避免 Secret 出现在容器日志。与 `session.json` 一样，`data/` 目录属于敏感数据，备份/分享前请注意。
- **企业微信回调（v0.1.4 起）的安全**：`/api/wecom/callback` 是唯一免网页登录的 `/api` 写接口，身份改由企业微信回调签名（SHA1 + `hmac.compare_digest` 常量时间比较）与 AES-256-CBC 加解密（EncodingAESKey，receiveid 必须等于配置的 corpid）校验；错误只返回 `forbidden` / `bad request`，不回显细节；XML 解析拒绝 `DOCTYPE` / `ENTITY`（防 XXE）并限制大小；只接受配置接收人（或 `@all`）的文本消息，消息带 AgentID 时必须匹配；**回调 Token 与 EncodingAESKey 同 Secret 一样只写不读**（接口只返回 `has_callback_token` / `has_callback_aes_key` / `callback_configured` 布尔值，页面/事件/日志里不出现明文）；短信验证码明文不写日志与事件、回复消息也不回显验证码；「登录」命令的二维码/提示只发给发消息的用户并带 10 秒频控；「查看IP」只返回已有的 IP/同步/应用状态摘要；同类失败事件 60 秒节流。
- **用户名与 IP 变更通知**：用户名保存在 SQLite `kv`（`auth_username`），修改后同步已有会话；不提供免密改用户名之外的操作，改密码仍需当前密码。IP 变更通知只包含旧/新 IP、时间、应用名称/ID 与失败原因（均来自本服务状态，不含 Cookie/Secret/token）。
- 事件日志与 Python 日志不记录 Cookie/Token；异常消息会截断后再展示。
- `data/` 与测试临时产物已加入 `.gitignore`，不会被提交。
- **内置登录鉴权**（v0.1.3 起，替代旧的“无鉴权”状态；v0.1.5 起用户名可在登录后于设置页修改）：除 `/api/health`、`/api/auth/*`、`/api/wecom/callback` 与登录页静态资源外，所有 `/api/*` 均需登录；密码只存 PBKDF2-HMAC-SHA256 加盐哈希，会话 token 只存 SHA-256 哈希，明文密码/token 不落盘、不进日志/事件/接口响应。但它是为**内网自托管**设计的单账号方案：HTTP 部署下 Cookie 不带 Secure（仅检测到 HTTPS 或 `X-Forwarded-Proto=https` 时加 Secure），**仍不要把 8723 端口直接映射到公网**；外网访问请走 HTTPS 反向代理或 VPN，首次登录后立即修改默认密码。常用环境变量见[配置项（环境变量）](#配置项环境变量)，按需在 `docker-compose.yml` 的 `environment:` 中添加。
- 容器内以 root 运行以便 Chromium 与挂载目录（NAS 上常见 root 属主的 `./data`）正常工作；Chromium 以 `--no-sandbox` 无头模式运行，仅访问企业微信管理后台与你配置的 IP 查询源；通知功能会访问 `qyapi.weixin.qq.com`（可配），版本检查会访问 `api.github.com`（可配/可关闭网络）。

---

## 待真实环境验证清单

开发阶段没有扫码登录真实企业微信（按要求），以下项目用本地假站点做了等价验证，但**首次部署后请按此清单确认**：

1. **登录二维码提取**：真实登录页 `iframe` 内的 `img.qrcode_login_img` 选择器是否仍匹配（如页面改版需更新 `backend/wechatip/login.py` 的 `_find_qr_src`）。
2. **登录成功判定**：扫码确认后页面跳转与成功特征（`.frame_nav`、`#_hmt_click`、`.index_colLeft` 等，见 `wecom.py` 的 `LOGIN_SUCCESS_SELECTORS`）。
3. **短信验证码**：真实页面 `.receive_captcha_panel` / `.confirm_btn` 的输入方式（当前会先找面板内 `input` 聚焦键入，找不到则点击面板后直接键盘输入）。
4. **保存确认**：真实点击 `.js_ipConfig_confirmBtn` 后弹窗关闭方式、是否存在「确定修改」二次确认（已注册自动接受对话框）、重新打开弹窗的按钮是否稳定。若真实页面在保存后刷新整页，回读步骤会自动重新定位「配置」链接。
   - 复核：J1900 等弱性能 NAS 实际环境上真实管理后台渲染耗时是否在默认 45 秒预算内；若仍超时，失败消息现在会给出 `URL=/标题=/正文=` 诊断，据此决定是否加大 `WECHATIP_PAGE_TIMEOUT`。
5. **可信 IP 上限**：默认为 3（页面已不显示该项，仍可用环境变量 `WECHATIP_TRUSTED_IP_LIMIT` 调整）；若你的应用类型允许更多/更少，请设置该环境变量。
6. **多 IP 分隔符**：默认 `;`；若真实文本框只接受换行，请设 `WECHATIP_TRUSTED_IP_SEPARATOR=\n`。
7. **保活效果**：企业微信实际会话时长与保活间隔的匹配情况——观察「上次保活」是否持续推进、会话是否长期保持有效；若仍经常过期，可把保活间隔调小（如 120 秒）。
8. **附加风控**：如果扫码后出现滑块、人脸等无法自动处理的验证，页面会停留在登录中或提示超时，此时请在浏览器中手动完成一次登录（或把 `WECHATIP_HEADLESS=0` 排查）。
9. **企业微信通知与 IP 变更通知的真实 API**：首次在「设置 → 企业微信通知」填入真实 corpid / AgentId / Secret / 接收人并保存后点「发送测试消息」，确认能收到文本（若报 60020，先在管理后台把 NAS 公网 IP 加入该应用的「企业可信IP」）；触发一次真实登录失效（例如手动让会话过期或重启后换掉会话），确认能收到 textcard + 二维码图片消息，且在手机企业微信里扫码后网页弹窗能复用同一状态输入短信验证码、成功后收到「重新登录成功」通知；在公网 IP 确实变化且更新成功时确认收到「🌐 公网 IP 已变化并更新完成」文本（含旧/新 IP、应用名称/ID、时间），关闭「开启更新IP通知」后不再收到，IP 未变化/全部失败时不发。本地开发仅用 `mock_wecom_api.py` 等价验证过协议与流程。
10. **登录鉴权与用户名**：首次打开应显示登录页，用默认 `admin` / `admin123456`（或 `WECHATIP_USERNAME` 初始用户名）登录；到「设置 → 账号与安全」改密码（另一个浏览器/设备用旧会话应立即 401）；点用户名「编辑」改成新用户名后当前会话保持、侧边栏显示新用户名、旧用户名无法登录、重启容器后仍用新用户名（即使环境变量 `WECHATIP_USERNAME` 未改）；重启后新密码仍有效、旧密码失效；登出后需重新登录；如果前面有反向代理请确认 `X-Forwarded-Proto`/`Host` 传递正确（影响 Secure Cookie 与限流 IP）。
11. **版本检查**：公开仓库/配置 `WECHATIP_GITHUB_TOKEN` 时走 GitHub `releases/latest`；私有仓库匿名 404 时回退 GHCR 标签列表（`ghcr.io/v2/nikoyomi/wechat-ip/tags/list`）。推新版本 tag 并在 NAS 拉新镜像后，旧容器点「设置 → 关于与版本 → 检查更新」应看到「发现新版本」（无 Release 说明）；本地测试用 `mock_github_server.py` + `mock_ghcr_server.py` 覆盖了成功/404/401/限流/超时/缓存/token 缓存与 401 刷新/截断等分支，真实 GHCR/GitHub 端点仍需首次发版后确认。
12. **企业微信回调与命令交互（0.1.4/0.1.5）**：在设置页（已折叠时先点「修改配置」）填好与后台一致的 Token / EncodingAESKey 并保存（状态「回调已配置」）后，到企业微信管理后台「接收消息 → 设置 API 接收」填 `http://<公网IP>/api/wecom/callback`（80 端口）或 `https://<域名>/api/wecom/callback`（443 端口）点保存，应验证通过（事件日志有「企业微信回调 URL 验证成功」）；用手机给应用发一条「你好」应收到带 emoji 的指令引导；发送「查看IP」应收到当前 IP/同步状态/应用列表；发送「登录」应收到「登录状态正常…」或二维码卡片+图片；触发一次真实登录失效并扫码，等「需要短信验证码」提醒后回复 `#123456?`（注意 # 前缀，裸数字应收到「请在前面加 #」提示），应先后收到「已收到验证码，正在完成登录啦」与「重新登录成功」；再故意回 `#000000` 应收到「验证码不正确或已过期…」；同时确认事件日志/容器日志里没有 Token、EncodingAESKey 或验证码明文。本地开发仅用官方示例向量（GET echostr / POST 加密消息）与本地 mock 验证过协议、命令、去重、接收人/AgentID 过滤与定向推送流程，真实企业微信后台的「接收消息」配置界面与安全模式回调尚未实测。
13. **应用名称自动获取（0.1.6 增强）**：结合 2026-12 前后公开的企业微信自动化项目（如 `TristeD9/wxip`、`alvin-7/MoviePilot-WeComIPGuard`、`RamenRa/MoviePilot-Plugins` 的 DynamicWeChat）与本地 mock 做了多策略实现：管理后台新版路由为 `#/apps` / `#/apps/modApiApp/<应用编号>`（旧 `#apps/...` 在部分版本会被重定向回首页，详情页策略先试新版再试旧版）；应用管理页自身会请求 `getCorpApplication`（`POST`/`GET`，返回 JSON 含 `app_id` / `app_open_id` / `name` 等字段）。读取顺序为：① 直连该应用清单接口 → ② 打开列表页捕获页面自身发出的 XHR → ③ 逐个打开应用详情页（`APP_NAME_SELECTORS` → 「应用名称」标签附近的输入框/文本 → 页面标题）。**真实企业微信环境尚未实测**：首次部署后请在「应用管理」确认 4 个已有应用是否自动出现名称；若失败，条目会显示具体中文原因（未登录 / 登录失效 / 超时 / 页面已改版未找到名称 / 应用不存在或无权限），点「重新获取」重试并对照事件日志；如确认到真实页面新的名称选择器或接口字段，补充到 `backend/wechatip/wecom.py` 的 `APP_NAME_SELECTORS` / `extract_app_name_map`。读取失败不会阻塞添加，手动「编辑名称」始终可用且不会被自动覆盖。
14. **Logo / favicon 显示**：升级后在浏览器标签页应看到新的绿色盾牌 Logo（SVG favicon；不支持 SVG favicon 的旧浏览器回退 32×32 PNG），登录页/侧边栏/登录弹窗/移动端均显示同一 Logo；`GET /logo.svg`、`/favicon-32.png`、`/apple-touch-icon.png` 应为 200。

如果真实页面与选择器不符，日志事件里会出现「未找到「企业可信IP」的配置入口」或「登录页面未找到二维码」等明确提示，选择器集中在 `backend/wechatip/wecom.py` 与 `login.py` 顶部常量，便于更新。

---

## 已知限制

- 单账号：只维护一个企业微信管理员账号的会话。
- **企业微信通知**：未配置回调时短信验证码仍需回到网页输入（通知会在该状态给出网页链接）；一次失效事件连续推送二维码达上限（默认 5 次）或登录二维码多次生成失败后会暂停自动推送，直到登录成功、重新保存通知设置或重启服务；主动「退出登录」后静默直到下次登录成功；调用企业微信 API 的服务器公网 IP 需在该应用的「企业可信IP」白名单中（否则 errcode 60020）；二维码以图片消息发送（`media/upload` 得到的 media_id 有效期约 3 天，仅用于当次推送）。
- **企业微信回调交互（v0.1.4 / v0.1.5）**：只处理文本消息；只接受通知接收人列表中的发送者（或 `@all`），消息带 `AgentID` 时必须与配置一致；仅支持安全模式（AES-256-CBC）回调，不支持明文/兼容模式；验证码必须带 `#` 前缀（4–8 位数字，不带 # 的裸数字不会被提交，只提示加 #）；只在登录状态机处于 `need_captcha` 时提交验证码，且一次只提交一条；「登录」命令 10 秒频控（重复发送忽略），同时只运行一轮登录流程（已有二维码会复用），检查 Cookie 可能需要数秒（后台执行，回调仍立即 200）；「查看IP」只展示已有检测/同步记录，不触发新的检测；`MsgId` 去重表保存在内存（重启清空）；命令关键词按「规范化后等于词表或以「登录」/「ip」开头且较短」识别，个别口语化表达可能落入兜底引导；回复走 `message/send`，同样受「企业可信IP」限制（60020）；回调 URL 必须公网可达（仅 `http://` 80 或 `https://` 443，可填 IP 或域名）并原样转发到容器 8723。
- **登录鉴权（单账号、内网导向）**：只有一个管理员账号；用户名可在页面修改（`WECHATIP_USERNAME` 仅首次初始化生效；改后当前/其它已登录会话同步显示新用户名，旧用户名立即无法登录；用户名规则为字母/数字/`_ . @ -` 1–64 位，不支持中文）；没有 2FA/找回密码流程（忘记密码按上文命令清空 `auth_password`；忘记用户名可查看数据库 `kv` 表 `auth_username` 或删除该键后重启回到环境变量初始值）；会话是绝对过期（默认 7 天，不滑动续期）；登录失败限流计数在内存中，容器重启清零（限流按输入用户名计数，改名后旧用户名的计数仍在内存直到清理）；HTTP 部署 Cookie 不带 Secure（需 HTTPS/反代才加密传输）。
- **IP 变化并更新成功通知**：只在检测到 IP 变化且至少一个应用更新成功的更新流程后发一次；部分失败也会发送（列出失败项）；全部失败/无变化/关闭/未启用不发；同一新 IP 只通知一次（`notify_last_ip_notified` 标记）；若通知开关在检测到变化时是关闭的、之后才打开，不会补发该次变化；发送失败只记事件不重试；自动更新被关闭（改用「立即更新可信 IP」）时，手动更新检测到变化且成功同样会触发。
- **应用名称**：自动获取是尽力而为（应用清单接口 → 列表页 XHR 捕获 → 应用详情页多策略），依赖企业微信管理后台的内部接口/页面结构，改版可能失效；失败时条目显示中文原因（未登录 / 登录失效 / 超时 / 页面已改版未找到名称 / 应用不存在或无权限），可点「获取名称 / 重新获取」或「编辑名称」手动填写；自动回填只在启动/登录成功时触发（不做周期重试），页面加载超时后本轮剩余应用不再逐个等待（避免 N × 45 秒）；手动编辑名称最长 64 字，自动获取不会覆盖手动名称；重命名应用只影响本工具展示与通知里的名称，不修改企业微信后台的应用名称；名称获取与 IP 更新共用同一个 Chromium，调度器执行 IP 更新/保活时会先等待其空闲。
- **Logo / favicon**：自包含 SVG（纯路径/渐变，无外链字体与图片），favicon 另外提供 32×32 PNG 与 180×180 apple-touch-icon；PNG 由 `测试/scripts/render_logo.py` 用 Playwright + Chrome 从 SVG 渲染生成。
- **弱性能 NAS 与慢渲染**：企业微信管理后台 SPA 在 Celeron J1900 等设备上首次渲染可能需要十几秒；默认页面预算 45 秒、超时重试一次、单个动作 15 秒（可用 `WECHATIP_PAGE_TIMEOUT`/`WECHATIP_ACTION_TIMEOUT` 调整）。若网络/设备更慢仍超时，失败消息会带 URL/标题/正文摘要，可再加大预算；单应用最坏耗时约为 `2 × (PAGE_TIMEOUT + 单次动作)`，应用多时请耐心等待或错峰手动更新。
- **批量添加**：一次最多 50 项；只识别以逗号/分号/顿号/空格/换行分隔的纯 ID 或应用管理页地址（URL 本身不能包含这些分隔符）；输入内重复只保留第一次出现并提示，已存在的应用跳过。
- **版本检查**：公开仓库/配置 token 时依赖 GitHub Releases API（匿名访问有每小时 60 次的限流，命中后显示中文错误并缓存 1 分钟）；私有仓库未配置 token 且 GitHub 404 时回退 GHCR 镜像标签——只能识别严格的 `x.y.z` / `vx.y.z` 标签（`latest`、`sha-*`、`1.2`、`1.2.3-rc1` 等忽略），且没有 Release 说明/发布时间，`release_url` 指向 Releases 页；GHCR 标签列表未分页（当前镜像标签远少于 100 个，超过时需改用 token 模式）；版本比较只按 `x.y.z` 数字段（忽略 `v` 前缀与预发布后缀）；Release 说明超过 6000 字会截断。
- 不自动处理超出短信验证码之外的风控（滑块、人脸等）。
- 浏览器自动化依赖企业微信管理后台当前页面结构；后台改版可能导致选择器失效（见上节）。
- 每个应用依次串行更新（避免并发触发风控），应用很多时一轮更新时间会相应变长。
- 多出口 IP 仅支持「IP 查询源本身返回多个 IP」的场景，不支持按网卡/出口程序化探测。

## 常见问题

- **页面提示「无法连接到服务」**：确认容器正在运行（`docker compose ps`），或刷新重试；状态栏会保留上次数据并给出提示。
- **登录相关**：默认账号 `admin`、默认密码 `admin123456`（升级后第一次打开先登录；登录后请改密码）。提示「用户名或密码错误」→ 检查当前用户名与密码（注意不是企业微信密码；用户名可能已在页面改过，`WECHATIP_USERNAME` 只在首次初始化时生效）；提示「登录失败次数过多，请在 N 分钟后重试」→ 触发了登录限流（默认 5 次失败锁 5 分钟），等或重启容器；忘记密码见[登录与访问控制](#登录与访问控制)的重置命令；「登录已过期，请重新登录」→ 会话到期或改密码导致其它会话失效，重新登录即可。注意「退出登录」（网页鉴权）与总览登录会话区域里的「退出企业微信登录」（清除企业微信托管会话）是两件事。
- **想改用户名 / 忘记用户名**：在「设置 → 账号与安全」点当前用户名旁的「编辑」，输入新用户名（字母/数字/`_ . @ -`，1–64 位）保存即可：当前会话保持、旧用户名立即无法登录、重启/升级保持。忘记用户名时可在 `./data/wechatip.db` 的 `kv` 表查看 `auth_username`（或删除该键后重启，回退到 `WECHATIP_USERNAME` 初始值）。
- **设置页的「站点地址」输入框去哪了 / 通知表单不见了**：v0.1.5 起页面不再显示站点地址输入框，消息里的站点地址自动取最近访问地址（或用环境变量 `WECHATIP_NOTIFY_BASE_URL` 固定）；回调地址按当前访问地址自动显示。通知已「启用且配置完整」时表单默认折叠成两个开关 +「修改配置」按钮，点「修改配置」即可展开企业ID / AgentId / Secret / 接收人 / 回调 Token / EncodingAESKey / 发送测试消息。
- **应用名称不对 / 显示「未命名应用」**：先看条目上的原因——「尚未登录 / 登录已失效」请先在总览扫码登录；「页面加载超时」可在弱性能 NAS 上适当加大 `WECHATIP_PAGE_TIMEOUT` 后点「重新获取」；「页面已改版，未找到应用名称」说明当前页面结构与候选选择器/接口不匹配，可点「编辑名称」手动填写（最多 64 字），并可按「待真实环境验证清单」补充 `backend/wechatip/wecom.py` 的 `APP_NAME_SELECTORS`；「应用不存在或没有管理权限」请确认应用编号正确且账号有管理权限。之前已添加但名称为空的应用会在服务启动/登录成功后自动串行回填，也可点列表顶部「获取全部名称」或条目上的「获取名称 / 重新获取」；手动命名后自动获取不会覆盖，清空名称（编辑名称留空保存）后可重新自动获取。事件日志里成功会记「已自动获取应用 … 的名称：…」，失败会记「获取应用 … 的名称失败：…」（同类失败合并、原因不变不重复记）。
- **IP 变化后没收到更新通知**：确认「开启更新IP通知」开关（通知折叠/展开态都有）与「启用/关闭微信通知」都是开启且通知配置完整；只有检测到公网 IP 确实变化、且更新流程结束后至少一个应用更新成功才会发；IP 没变化、全部应用失败、开关关闭、同一新 IP 已通知过都不会发；事件日志里有「已推送公网 IP 变更通知」或「IP 变更通知发送失败：…」可对照。
- **「登录已失效，请重新扫码」**：点击横幅里的「重新扫码登录」重新扫码即可；重新登录成功后会自动补一次可信 IP 同步。若已启用企业微信通知，直接在企业微信里扫推送来的二维码即可，点消息卡片或 `?login=1` 链接会打开页面并自动弹出登录弹窗（复用同一张二维码/验证码状态）。
- **应用更新失败「保存后配置弹窗未关闭：…」**：括号里通常是企业微信返回的错误（如超出上限、IP 格式不允许），弹窗出现错误提示时会立即返回；修正后点「立即更新可信 IP」重试。
- **更新失败提示「应用页面加载超时，未能进入管理后台（已重试 1 次）：URL=…；标题=…；正文=…」**（0.1.1 及以前只等 8 秒，弱性能 NAS 上常误报）：0.1.2 起默认等待 45 秒并自动重试一次；仍失败时看诊断——`URL` 不是 `…/wework_admin/frame#apps/modApiApp/<id>` 说明被重定向/网关拦截，`标题`/`正文` 显示是否停在登录页、错误页或空白加载中。可适当增大 `WECHATIP_PAGE_TIMEOUT`（如 90）与 `WECHATIP_ACTION_TIMEOUT`（如 30）后重启容器。
- **添加多个应用**：在应用管理页输入框一次粘贴多个 ID/地址（逗号/中文逗号/分号/顿号/空格/换行均可）；结果面板会逐条列出已添加、已跳过（重复）和无效项及原因。只有空输入或超过 50 项会整体拒绝，其它情况不会因为一个坏项而全部失败。
- **添加应用时提示无法识别**：请粘贴应用管理页完整地址（含 `#apps/modApiApp/<数字>`）或纯数字应用 ID。
- **「发送测试消息」失败**：常见原因——`40013/40001`（corpid 或 Secret 填错）、`60020`（服务器公网 IP 不在该应用的「企业可信IP」白名单里，请先在管理后台手动加上 NAS 的公网 IP）、`81013`（接收人无效，检查 touser 成员账号或直接用 `@all`）、`40056`（AgentId 填错）。错误信息（含 errcode）会显示在按钮下方并记入事件日志。
- **收不到登录失效通知**：确认通知已启用且配置完整（设置页右上角状态应为「已启用」）、没有点过「退出登录」（退出后静默到下次登录成功，或重新保存通知设置）、看「事件日志」里是否有「检测到登录失效，已通过企业微信推送登录二维码」或发送失败原因；推送上限（默认 5 次）用完后需重新登录/保存设置/重启。
- **用 NPM 反代后回调也是 404 / 或面板没有返回 404**：检查 NPM 的 **Advanced → Custom Nginx Configuration** 是否写的是 `if ($uri != /api/wecom/callback) { return 404; }`——写成 `$request_uri` 会把查询串一起比较，导致真正的回调请求也全部 404；**Block Common Exploits** 必须关闭（该项按 query_string 正则拦截，可能误伤 `msg_signature` 等回调参数），**Cache Assets** 也不要开。如果回调正常但首页/API 也能从公网打开，说明白名单规则没生效（确认填在正确的 Proxy Host 的 Advanced 标签并已 Save）；如果用了 Cloudflare 代理 + Origin 证书，确认 DNS 记录是 Proxied（橙色云）或改用 Let's Encrypt 证书。
- **企业微信后台保存回调 URL 失败 / 提示回调验证失败**：先确认后台填的 URL 符合企业微信限制——可以填 IP 或域名，但只能是 `http://<公网IP或域名>/api/wecom/callback`（80 端口）或 `https://<域名>/api/wecom/callback`（443 端口），**不支持 `:8723` 等自定义端口**；反向代理 / 端口映射需把该路径原样转发到容器 8723（保留查询串与请求体）；确认 WeChatIP 设置页已保存了与后台**完全一致**的 Token 与 EncodingAESKey，且「企业ID（corpid）」正确（receiveid 必须等于 corpid）；看「事件日志」里的原因——「签名校验失败」多为 Token/时间戳/随机数/密文不一致（检查 Token 是否填错或后台保存时 WeChatIP 里还没保存新 Token），「解密失败」多为 EncodingAESKey 不一致（注意必须 43 位，不要带 `=`），「ReceiveID 不匹配」为企业ID 不一致，「未配置回调」为 Token/EncodingAESKey/corpid 还没配齐。回调解密用的 AES-256 为纯标准库实现，已用官方示例向量验证，若仍失败可核对后台是否选了**安全模式**。
- **在企业微信里回复验证码没反应 / 收到提示但登录没完成**：先看设置页状态是否为「回调已配置」（已折叠时状态小标会显示「回调已配置」），且企业微信后台消息加解密方式为「安全模式」；确认发送者成员账号在通知「接收人」列表里（或接收人填 `@all`）；确认当前确实处于「需要短信验证码」阶段（网页登录弹窗正在显示验证码面板，或刚收到过「已扫码，如提示需要短信验证码…」那条提醒）——其它时候发送 `#验证码` 只会回复「当前无需输入短信验证码哦～」，不会触发登录；**验证码必须带 `#` 前缀**：支持 `#123456`、`# 123456`、`#123456?`、`#123456？`、全角 `＃123456`，裸数字（如 `123456`）只会收到「验证码请在前面加 # 哦」提示；若事件日志出现「企业微信回调回复消息发送失败」多为 60020（服务器公网 IP 不在该应用「企业可信IP」里）；若是「验证码不正确或已过期」则说明提交到了页面但被企业微信拒绝，按提示重新扫码或输入新验证码。
- **在企业微信里发送「登录」「查看IP」没反应 / 收到兜底引导**：命令只接受通知接收人列表里的成员（或 `@all`）发来的**文本**消息；确认设置页已「回调已配置」且事件日志没有「未授权发送者」「AgentID 不一致」记录。「登录」10 秒内重复发送会被忽略；若回复「暂未判定失效」说明后台校验超时（页面慢），稍后再试；若回复无法发送二维码说明通知应用 Secret/AgentId/接收人未配齐。「查看IP」展示的是服务端最近一次检测/同步记录。口语化表达若命中不了命令词表会收到兜底引导（可按引导发送「登录」或「查看IP」）。
- **版本提示一直出现 / 想恢复提醒**：横幅上点「忽略此版本」会永久忽略该版本号（新版本仍会提示）；「本次不再提醒」只在当前浏览器标签页会话内生效。清除浏览器站点数据可重置。
- **私有仓库（Private）下「检查更新」返回 404**：`0.1.1` 起会自动回退 GHCR 镜像标签（要求 GHCR package 为 Public）；若仍失败，可设置 `WECHATIP_GITHUB_TOKEN`（读取 Releases 权限）走 Release API，或检查 `WECHATIP_GHCR_REPOSITORY` 是否与本仓库一致。
- **`0.1.0` 容器里打开页面 404 / 显示「前端尚未构建」**：`0.1.1` 已修复（Dockerfile 显式设置 `WECHATIP_STATIC_DIR=/app/web/dist`，且默认路径解析在 pip 安装布局下会兜底 `/app/web/dist` 与 `/app/data`），升级镜像即可。
- **飞牛 NAS 的 Compose「构建」很慢 / 不想本地构建**：默认 `docker-compose.yml` 已不含 `build:`，只拉 GHCR 镜像；需要本地构建时才叠加 `-f docker-compose.build.yml`。
- **想换端口**：修改 `docker-compose.yml` 中 `ports` 左侧端口即可（如 `"18723:8723"`）。
- **查看容器日志**：`docker compose logs -f wechatip`（只有运行日志，不含 Cookie/Secret）。
- **`docker compose pull` 拉不到镜像（unauthorized / denied / 超时）**：GHCR package 首次发布后默认可能是私有的——在 GitHub 仓库的 Packages 设置里把 `wechat-ip` 设为 Public，或在 NAS 上先 `docker login ghcr.io`。国内访问 GHCR 慢或失败时，把 `docker-compose.yml` 里的 `image:` 行直接改成可用的 GHCR 镜像源地址（例如 `image: ghcr.nju.edu.cn/nikoyomi/wechat-ip:latest`，以镜像源实际路径为准），再 `docker compose pull && docker compose up -d`；也可以本地构建（见下一条）。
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
│   ├── notify.py  version.py           # 企业微信通知 / 版本检查
│   ├── callback.py  wecom_crypto.py    # 企业微信回调处理 / 回调加解密与签名（纯标准库 AES-256）
├── web/                       # React + TypeScript + Vite + Tailwind CSS v4 前端
│   ├── index.html  vite.config.ts  tsconfig.json  package.json
│   ├── public/{logo.svg,favicon-32.png,apple-touch-icon.png}   # 自绘矢量 Logo 与 favicon（构建时复制到 dist 根目录）
│   └── src/{main.tsx,App.tsx,styles.css,api.ts,hooks.ts,format.ts,version.ts,authValidation.ts,notifyValidation.ts,icons.tsx,types.ts}
│       ├── components/{AppShell,LoginPage,LoginModal,Toast,EventRow,UpdateNotice,ui}.tsx
│       └── pages/{Dashboard,AppsPage,EventsPage,SettingsPage}.tsx
├── 测试/                      # 测试、假站点/假 API、演示/Logo 渲染脚本与截图（见“测试”一节）
├── docs/superpowers/          # 设计文档与实施计划
└── .claude/skills/            # 开发使用的技能（superpowers / ui-ux-pro-max）
```

## 界面截图

截图均由 `uv run python 测试/scripts/ui_smoke.py` 用真实浏览器驱动本地演示服务生成，保存在 `测试/screenshots/`：

| 页面 | 截图 |
|---|---|
| Logo（矢量源文件 / 真实 favicon.ico / 预览拼图：深色 + 浅色背景与多尺寸） | `web/public/logo.svg` · `web/public/favicon.ico` · `测试/screenshots/logo-preview.png` · `测试/screenshots/logo.svg` |
| 登录页（暗色 / 错误提示 / 亮色 / 会话过期回登录 / 移动端） | `00a-login-dark.png` · `00b-login-error.png` · `00c-login-light.png` · `00e-login-session-expired.png` · `00d-mobile-login.png` |
| 总览（暗色 / 亮色；行式应用状态列表 + 应用名称） | `01-dashboard-dark.png` · `02-dashboard-light.png` |
| 应用管理（两列扁平卡片 + 应用名称 / 批量添加结果 / 手动改名） | `03-apps.png` · `03b-apps-batch-add.png` |
| 事件日志 / 自动清理设置弹窗 / 清理日志确认弹窗 / 清理结果 | `04-events.png` · `04a-events-auto-cleanup.png` · `04c-events-cleanup-confirm.png` · `04b-events-cleanup.png` |
| 设置：账号与安全 / IP 检测与更新（行式设置项，操作按钮右对齐） / 企业微信通知（折叠态） / 展开配置 + 回调地址 / 关于与版本 / 修改密码 | `05-settings.png` · `05a-settings-ip.png` · `05b-settings-notify.png` · `05e-settings-callback.png` · `05c-settings-about.png` · `05d-settings-password.png` |
| 扫码登录弹窗（二维码 / 短信验证码 / 错误 / 成功 / 过期） | `07-login-qr.png` · `12-login-captcha.png` · `13-login-captcha-error.png` · `14-login-success.png` · `15-login-expired.png` |
| 登录失效告警（已启用通知 → 自动推送二维码） | `16-dashboard-session-expired.png` |
| 发现新版本提示 / 关于页检查更新 | `17-update-banner.png` · `18-settings-about-update.png` |
| 私有仓库回退 GHCR 标签（无 Release 说明） | `19-update-ghcr-no-notes.png` · `20-settings-about-ghcr.png` |
| 移动端（总览 / 登录弹窗 / 应用管理 / 事件日志 / 设置标签页） | `08-mobile-dashboard.png` · `09-mobile-login.png` · `10-mobile-apps.png` · `11-mobile-events.png` · `11b-mobile-settings.png` |
| 更新 IP 后的总览 | `06-dashboard-after-update.png` |
| 前端重设计预览（暗色/亮色 × 桌面/移动，全部主要页面） | `测试/screenshots/redesign/`（如 `dashboard-dark.png` · `dashboard-light.png` · `mobile-dashboard-dark.png` · `settings-notify-light.png` · `login-modal-dark.png` 等） |

<p>
  <img src="测试/screenshots/03-apps.png" alt="应用管理" width="49%" />
  <img src="测试/screenshots/07-login-qr.png" alt="扫码登录" width="26%" />
</p>
<p>
  <img src="测试/screenshots/16-dashboard-session-expired.png" alt="登录失效（自动推送二维码）" width="49%" />
  <img src="测试/screenshots/17-update-banner.png" alt="发现新版本" width="49%" />
</p>
<p>
  <img src="测试/screenshots/05e-settings-callback.png" alt="企业微信通知展开配置（回调地址 / Token / EncodingAESKey / 回调状态）" width="100%" />
</p>
<p>
  <img src="测试/screenshots/05-settings.png" alt="设置 · 账号与安全（横向 tab / 用户名编辑 / 修改密码 / 退出当前登录）" width="49%" />
  <img src="测试/screenshots/05a-settings-ip.png" alt="设置 · IP 检测与更新（行式设置项）" width="49%" />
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
- **为什么这样设计登录鉴权**：用户名环境变量只作初始值、首次初始化写入数据库，之后可在设置页修改（当前会话保持、已有会话同步更新用户名——避免历史实例一改 env 就被锁在门外，同时满足页面自助改名）；密码用 PBKDF2-HMAC-SHA256+随机盐只存哈希（不引入额外依赖、J1900 可接受）；会话 token 随机 256 位、库里只存 SHA-256 哈希；Cookie 用 HttpOnly+SameSite=Lax 且 HTTP 不强制 Secure（否则内网 http 无法登录）；改密码保留当前会话、踢掉其它会话（体验与安全折中）；限流同时按 IP 与账号计数（防单 IP 爆破也防撞库），计数在内存中（单进程足够，重启清零可接受）；初始密码在首次启动时哈希落库，之后环境变量不再生效（避免“删掉 env 又变回默认密码”）。
- **为什么页面判定不只靠选择器、超时要可配且带诊断**：弱性能 NAS 上 SPA 渲染可能超过 10 秒且选择器可能改版——用「URL 非 loginpage + 轮询关键选择器/正文关键字」尽快继续，预算默认 45 秒并重试一次（重试用 `reload`，因为同 URL 仅改 hash 的 `goto` 不会重新加载页面）；失败时把去掉 query 的 URL/标题/正文摘要写进应用状态，下一轮无需盲猜。
- **为什么批量添加逐项报告**：一次粘贴多个 ID 时，坏项/重复项不应拖累其它有效项；后端 `POST /api/apps/batch` 返回 `added`/`skipped`/`invalid` 三类明细与中文汇总（前端另有输入预览）。
- **为什么回调加解密用纯标准库 AES**：项目原本没有加密依赖，为回调引入 `cryptography`/`pycryptodomex` 会增加原生依赖与镜像体积（NAS 多架构还要赌 wheel）；回调消息只有几百字节、频率极低，纯 Python AES-256 每次只需毫秒级，配合 FIPS-197 / NIST SP 800-38A 已知答案向量和企业微信官方示例向量做单元测试，可靠性可验证且零额外依赖。
- **为什么回调要「立即 200 + 后台提交」**：企业微信要求 5 秒内响应，否则重试；而真实验证码提交可能等待页面跳转数秒。回调里只做验签/解密/过滤/去重，验证码提交与回复发送都放到后台任务（单条串行锁），既满足 5 秒限制，也能在提交失败时再回复提示；按 `MsgId` 去重避免重试导致重复提交。
- **为什么回调与通知共用一套配置**：回调配置（Token / EncodingAESKey / 复用 corpid）就在「企业微信通知」卡片里，回复消息与二维码推送共用同一个应用/Secret/接收人，无需重复配置；接收人列表直接作为「谁可以回复验证码」的白名单，避免任意可见范围内成员都能提交验证码。

## 致谢

- 参考了 MoviePilot 插件 [DynamicWeChat](https://github.com/RamenRa/MoviePilot-Plugins) 的页面入口与选择器经验（重新实现了全部代码与架构）。
- 版本检查交互参考了 [Mook](https://github.com/NikoYomi/mook) 的「发现新版本」提示与关于页设计。
- 开发流程使用 [superpowers](https://github.com/obra/superpowers) 的技能；界面设计系统由 [ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) 生成（Swiss minimalism、暗色 shield 调色板、Lexend 字体）。

## 许可证

[MIT](LICENSE) © 2026 NikoYomi

- **为什么回调改成命令交互 + `#` 验证码**：原生「只认裸数字」的验证码回复容易把聊天里的任意数字误当验证码，也很难扩展更多能力；v0.1.5 用 `#` 前缀把验证码与普通聊天明确区分（错发裸数字会提示加 # 而不是提交），并把「登录」「查看IP」做成命令，未知文本统一回复带 emoji 的引导。命令识别先做规范化（去空白/标点、统一大小写与「登陆」→「登录」、全角 `＃`→`#`），再按词表或「包含关键词且较短」匹配，简单可预期且容易在 README 讲清楚。
- **为什么「登录」命令要频控 + 定向推送**：连续发「登录」如果每次都跑浏览器校验/生成二维码会刷屏也会互相顶掉登录流程；因此 10 秒内重复命令直接忽略、已有未过期二维码直接复用、检查与提交共用调度器锁；确认失效后用通知协调器把二维码/提示只发给发消息的用户（`_target_touser` 覆盖本次推送目标）；已有未过期二维码时只重发不重新生成，二维码过期重发、短信验证提醒、登录成功提醒全部复用现有逻辑，只是收件人变成发起命令的人。
- **为什么 IP 变更通知要「变化 + 至少一个成功 + 去重标记」**：只在确实需要告诉主人「IP 换了且已处理」时发送；部分失败仍发（把 ❌ 失败项带上是关键信息）；同一新 IP 用 `notify_last_ip_notified` 标记，避免重复检测/重试或自动+手动多次更新刷屏；通知开关独立于通知总开关，默认开启但可单独关闭。
- **为什么应用名称多策略 + 可诊断 + 手动兜底**：企业微信管理后台是未公开的内部 SPA，路由（`#/apps`、`#/apps/modApiApp/<id>`）与 DOM 都可能随版本变化；因此先走应用管理页自身使用的应用清单接口（一次拿到全部名称、不渲染页面），失败再捕获列表页自身发出的 XHR，最后才逐个打开详情页按候选选择器 / 「应用名称」标签 / 页面标题读取。失败时把简短中文原因写到 `apps.name_message` 并在条目展示（未登录 / 登录失效 / 超时 / 页面已改版 / 无权限），同类失败合并为一条事件且原因不变不重复记录；超时或找不到名称不判定登录失效。已有未命名应用在启动/登录后自动串行回填，并提供「获取名称 / 重新获取 / 获取全部名称」手动入口；手动命名标记 `manual`，自动获取永不覆盖，任何情况下都有可用兜底。
- **为什么用户名入库、环境变量只作初始值**：首次初始化（与密码哈希同策略）把 `WECHATIP_USERNAME` 写入 SQLite `auth_username`，之后以数据库为准；这样页面改名后重启/升级保持、环境变量不会把用户名改回去，同时老实例升级时无缝沿用原来的 `WECHATIP_USERNAME`。
- **为什么自绘 Logo 并同时输出 SVG + PNG favicon**：SVG 体积小、任意尺寸清晰、不依赖外链字体/图片，与现有绿色盾牌 + 深蓝品牌色一致；同时用 `测试/scripts/render_logo.py` 从同一份 SVG 渲染 32×32 PNG 与 180×180 apple-touch-icon，兼顾不支持 SVG favicon 的浏览器与 iOS 主屏图标；页面品牌位统一引用 `/logo.svg`，不再使用旧的内联盾牌图标。

