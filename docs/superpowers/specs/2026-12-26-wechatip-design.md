# WeChatIP —— 企业微信可信 IP 自动维护工具 设计文档

日期：2026-12-26
状态：已定稿（本任务为自主开发，需求已由协调者与主人给定，无法逐轮交互确认；以下"取舍"均为开发者决策，风险与理由一并记录）

## 1. 目标与背景

把家里动态公网 IP 自动写进企业微信自建应用的「企业可信IP」白名单，替代 MoviePilot 插件 DynamicWeChat。旧插件用 Playwright 打开管理后台扫码拿 cookie，再用 cookie 去改可信 IP，但 cookie 很快失效、保活不可靠、失败无感知，导致主人要反复人工扫码。

### 目标
1. 扫码登录一次后，后台持续保活并把每次响应更新后的 cookie 落盘。
2. 定期检测本机公网出口 IP，IP 变化时自动把新 IP 合并进所有已配置应用的可信 IP 列表（去重、保留旧 IP、超上限时优雅淘汰最旧）。
3. 完善的中文前端：展示状态、管理多个应用、扫码登录（含短信验证码）、查看事件日志。
4. Docker Compose 单容器部署，尽量轻量；静态资源全部本地化。

### 非目标
- 不做多租户、不做账号体系、不做远程通知（原插件的微信/Server酱通知不在本次范围；状态在页面上可见）。
- 不支持多 WAN 口浏览器抓取（仅通过 HTTP 查询源返回的多个 IP，用 `;` 连接）。
- 不自动处理企业微信的二次验证之外的登录风控。

### 反目标（失败判据）
- 把 cookie / storage_state 暴露给前端、写进日志或提交进仓库。
- 每次任务冷启动浏览器导致 NAS 资源占用高。
- 只"点了保存按钮"就宣称成功而不确认保存结果。
- 保存时覆盖掉已有可信 IP。

## 2. 技术选型（取舍）

| 选择 | 方案 | 理由 / 代价 |
|---|---|---|
| 登录与改 IP | Playwright（无头 Chromium headless shell） | 企业微信管理后台是扫码登录 + 前端渲染，纯 HTTP 需要复刻未知的内部接口与风控签名，无法在开发阶段验证；Playwright 与参考插件同路且可复用其已验证的选择器。代价：镜像约 400–600MB。仅安装 `chromium-headless-shell`，比完整 chromium 小。 |
| 后端 | Python 3.12+ / FastAPI / uvicorn / httpx / 标准库 sqlite3 | 轻量，无 ORM；async 与 Playwright async API、定时任务天然一体。 |
| 前端 | Vite + React + TypeScript + Tailwind CSS v4 | 构建为纯静态文件由 FastAPI 托管；无运行时 CDN 依赖；图标为内联 SVG；拉丁字体本地打包（@fontsource Lexend，latin 子集），中文走系统字体栈。 |
| 存储 | SQLite（data/wechatip.db）+ 会话文件（data/session.json，0600） | 会话（含 cookie）单独放文件，绝不进 DB 响应/前端/日志；其它状态与事件进 DB。 |
| 定时 | 进程内 asyncio 循环（非 APScheduler） | 依赖更少；下次运行时间可精确展示在 UI。 |
| 浏览器复用 | 单 Chromium 实例懒启动、全局复用，每次任务开独立 BrowserContext | 避免每次任务冷启动；任务用 asyncio.Lock 串行（保活/更新/检测互斥），登录流程独立 context 可并行。 |

## 3. 架构

```
浏览器 (React SPA)
      │  /api/*  (JSON，无 cookie 内容)
FastAPI (uvicorn)
  ├── api.py         路由：status / apps / login / ip / events / settings
  ├── scheduler.py   三个循环：IP 检测(默认180s)、Cookie 保活(默认300s)、登录轮询在 LoginManager 内
  ├── ip_service.py  纯逻辑：IPv4 解析/校验、可信 IP 合并与淘汰、多源交叉验证
  ├── wecom.py       WeComAutomation（Playwright）：扫码登录/验证码、保活、更新可信 IP
  ├── browser.py     BrowserManager：单 Chromium 实例，懒启动
  ├── session.py     SessionStore：data/session.json 原子写 + 0600 + 状态
  └── db.py          SQLite：kv / apps / events
```

### 数据模型
- `kv(key, value)`：json 值。键：`last_ip`、`last_ip_source`、`last_ip_agreement`、`last_ip_check_at`、`last_ip_check_ok`、`last_synced_ip`、`last_update_at`、`last_update_ok`、`session_status`、`session_updated_at`、`session_checked_at`、`session_keepalive_at`、设置覆盖 `settings`。
- `apps(id, app_id UNIQUE, enabled, last_status[never|success|failed], last_message, last_run_at, last_success_at, created_at)`。
- `events(id, ts, level[info|success|warning|error], category[login|ip|update|system], message)`，保留最近 500 条，接口默认返回最近 100 条。

### 会话状态机
- `none`：从未登录或已退出。
- `valid`：最近一次校验/保活/登录确认有效。
- `expired`：检测到需要重新登录（跳转登录页 / 出现二维码）。
- `unknown`：有会话文件但尚未校验。
- 保活：每 `keepalive_interval` 秒，用 storage_state 开 context → 打开 `{origin}/wework_admin/frame` → 判断登录有效 → 有效则 `context.storage_state()` 覆盖落盘（包含整个域、所有 cookie 的更新，规避旧插件 `context.cookies(current_url)` 丢失其它 cookie 的问题），并刷新 `session_keepalive_at`；无效则置 `expired`、记录一次事件（状态变化才记，避免刷屏）。

### 登录流程状态机（LoginManager）
`idle → qr_pending → (need_captcha ↔ qr_pending) → success`；`qr_pending → expired`（TTL 115s 到）；任意状态可 `cancel` 回 `idle`；`success` 后短暂保持供前端展示，再回 `idle`。
- `start`：新建 context → 打开登录页 → 等 `iframe` → 在 iframe 里找 `img.qrcode_login_img` → 用 context.request 取图片（带该 context 的 cookie）转 base64 data URL → `expires_at = now + 115`；轮询协程每 2s 检查页面。
- 轮询判断：
  - 已登录：URL 进入 `/wework_admin/frame` 且非 `loginpage`，或命中成功选择器（`.js_show_ipConfig_dialog ... 配置` 链接、`.frame_nav`、`#_hmt_click`、`.index_colLeft`、`.frame_nav_item_title`）。→ 保存 storage_state，状态 `success`，触发一次"检测 IP + 如变更则更新"（若已启用自动更新）。
  - 需短信验证：出现 `.receive_captcha_panel` 或 `.confirm_btn` → 状态 `need_captcha`，暂停判断，等待 `submit_captcha`。
  - 超时：`now > expires_at` → `expired`（页面保持，刷新时重新加载登录页）。
- `submit_captcha(code)`：校验 4–8 位数字；在 `.receive_captcha_panel` 内找输入框（`input`）点击并逐字键入（`keyboard.type` 带延迟），找不到输入框则点击面板后键入；点 `.confirm_btn`；若 5s 内页面仍停在验证码面板且未登录 → 回 `need_captcha` 并带错误消息；否则回到轮询判断。
- `logout`：删除会话文件，状态 `none`，记录事件；若登录流程进行中则取消。

### 更新可信 IP（WeComAutomation.update_app）
1. 带 storage_state 新建 context，打开 `{origin}/wework_admin/frame#apps/modApiApp/{app_id}`。
2. 判断登录失效（跳登录页/出现登录二维码）→ 抛 `SessionExpiredError`。
3. 点击入口（主：`//div[contains(@class,'js_show_ipConfig_dialog')]//a[contains(@class,'_mod_card_operationLink') and text()='配置']`；备：`page.get_by_text('配置', exact=True).first`）。等待 `textarea.js_ipConfig_textarea` 可见。
4. 读原值 → `merge_trusted_ips(existing, new_ips, limit)`：解析所有合法 IPv4（按出现顺序去重），追加不存在的新 IP；超上限时从**最旧（列表最前）**淘汰。若结果与原列表一致 → 视为成功（"已包含当前 IP，无需修改"），不点保存。
5. 用 `separator.join(merged)` 填入（默认 `;`，与参考插件多 WAN 行为一致；`TRUSTED_IP_SEPARATOR` 可配，读取时兼容换行/分号/逗号/空白）。
6. 点 `.js_ipConfig_confirmBtn`，等弹窗关闭（textarea 隐藏）。若超时，尽量读取可见错误文案附在失败消息里。
7. **确认保存**：重新打开配置弹窗，读取 textarea，解析后确认所有新 IP 都在且数量符合预期；否则判失败。重新打开失败则退化为"保存后文本已含新 IP 且无可见错误"判定？不——直接判失败并说明无法确认，避免假阳性。
8. 关闭 context；返回 `{ok, message}`。任何异常转成 `{ok:false, message}`（截断 300 字，不含 cookie）。

### IP 检测
- 默认源：`https://myip.ipip.net`、`https://ddns.oray.com/checkip`、`https://ip.3322.net`、`https://4.ipw.cn`、`https://api.ipify.org`、`https://icanhazip.com`（前 4 个来自旧插件，后 2 个为备选）。`IP_SOURCES` 可覆盖。
- 并发请求所有源（超时 6s，httpx，UA 普通浏览器）；从响应文本按正则提取合法 IPv4（排除前导零等非法格式），去重保序。
- 交叉验证：把结果按 IP 集合分组，取票数最多者（≥2 票优先）；若最高票并列或只有 1 票，取配置顺序中第一个成功源的结果，并记录 `agreement` 票数。全部失败 → 检测失败（保留上次 IP，记录警告事件，10 分钟内的重复失败不刷屏？——简单起见每次失败都记，但 scheduler 在连续失败时指数拉长到 3× 间隔以内）。
- 多出口：单个源返回多个 IPv4 时按响应顺序以 `;` 连接（上限 8 个）。
- 更新触发：`current != last_synced_ip` 或 `last_update_ok == false` 或 `last_synced_ip` 为空，且 `auto_update` 开且存在已启用应用。

### API 约定（全部 `/api`，JSON）
- `GET /api/status` — 完整状态：ip{}、session{}、login{state, qr_image, expires_at, ttl, message}、scheduler{ip_check_interval, keepalive_interval, auto_update, next_ip_check_at, next_keepalive_at}、apps_summary{}、server_time。**不含任何 cookie**。
- `GET /api/apps`；`POST /api/apps {input}`；`PATCH /api/apps/{app_id} {enabled}`；`DELETE /api/apps/{app_id}`。
- `POST /api/ip/check`（仅检测）；`POST /api/ip/update`（必要时先检测，再更新全部启用应用）；返回 `{ok, message, ...}`；并发时 409。
- `POST /api/login/start`、`POST /api/login/refresh`、`POST /api/login/captcha {code}`、`POST /api/login/cancel`、`POST /api/logout`。
- `GET /api/events?limit=100`；`GET /api/settings`、`PATCH /api/settings {ip_check_interval?, keepalive_interval?, auto_update?}`（区间校验：60–3600 / 60–3600）。
- 错误统一 `{detail: "..."}`（FastAPI 默认）中文文案。

### 应用地址规范化
- 纯数字（4–20 位）→ 原样 app_id。
- URL/片段含 `modApiApp/<digits>` → 提取 `<digits>`（支持 `https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002`、带查询参数、尾斜杠）。
- 其它 → 400 "无法识别的应用地址..."。

## 4. 安全与隐私
- `session.json` 存 storage_state（含 cookie），文件权限 0600，原子写（tmp + os.replace）。
- 前端/日志/事件绝不出现 cookie 值；异常消息过滤 `cookie`/`token` 值（简单截断 + 不打印 storage_state；Playwright 异常文本不含 cookie 值）。
- 数据目录 `./data` 进 `.gitignore`；仓库与测试只用假数据（192.0.2.x 等保留地址、假 app_id）。
- 页面无鉴权（内网使用）；README 明确提示不要把端口暴露公网，建议反代加认证。

## 5. 前端设计（ui-ux-pro-max 设计系统）
- 风格：Minimalism & Swiss Style（干净、网格化、高对比、克制）。
- 配色（暗色为主，支持亮色切换）：背景 `#0F172A`，卡片 `#192134`，主色 `#1E3A5F` 系，强调/成功 `#22C55E`，错误 `#DC2626`，弱文本 `#94A3B8`，边框 `rgba(255,255,255,.08)`；亮色主题用同 token 映射到浅色值。
- 字体：标题/数字/IP 用打包的 Lexend（latin 子集）+ 系统中文回退；正文系统字体栈；数字 `tabular-nums`。
- 图标：统一内联 SVG（1.75 描边、圆角），不用 emoji。
- 页面：侧边栏（桌面）/ 顶部+底部导航（移动）——总览、应用管理、事件日志、设置；扫码登录模态、验证码输入、二维码倒计时进度条；IP 变化与保存结果 toast。
- 响应式：375 / 768 / 1024 / 1440；触控目标 ≥ 44px；可见 focus ring；`prefers-reduced-motion` 降级；所有动态状态文字 + 图标（不只靠颜色）。

## 6. 部署
- 单容器：构建阶段 node 构建前端；运行阶段 `python:3.12-slim` + 依赖 + `playwright install --with-deps chromium-headless-shell`。非 root 用户运行？—— Chromium 与 /app/data 权限需注意；用内置 `nobody` 并 chown /app/data，compose 挂载 `./data:/app/data`（宿主目录需对 uid 可写，README 说明 `chmod`/`chown` 或用 root 运行？）取舍：容器内以 root 运行、指定 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright，避免 NAS bind mount 权限摩擦（NAS 上常见 root 属主）。README 说明。
- 端口 8723（容器内 8723）。
- 环境变量：`WECHATIP_DATA_DIR`、`WECHATIP_IP_CHECK_INTERVAL`(180)、`WECHATIP_KEEPALIVE_INTERVAL`(300)、`WECHATIP_TRUSTED_IP_LIMIT`(3)、`WECHATIP_IP_SOURCES`、`WECHATIP_TRUSTED_IP_SEPARATOR`(;)、`WECHATIP_HEADLESS`(1)、`WECHATIP_WECOM_ORIGIN`(https://work.weixin.qq.com)、`WECHATIP_AUTO_UPDATE`(1)、`WECHATIP_USER_AGENT`、`TZ`(Asia/Shanghai)。

## 7. 验证策略
- 本地（无 docker）：pytest 单元/集成测试 + vite build + tsc + 本地真实启动 uvicorn + 本地 Playwright（若浏览器可装）对本地假企业微信站点做冒烟（扫码/验证码/保活/更新/上限淘汰）。
- 无法本地验证（必须真实环境确认）：真实企业微信登录页 DOM/选择器是否仍匹配、真实保存成功后的确认弹窗行为、被扫码端风控/二次验证的具体呈现。全部列出在 README「待真实环境验证」。
