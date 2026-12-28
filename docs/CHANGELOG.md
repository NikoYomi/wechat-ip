# 更新记录（CHANGELOG）

> 当前版本以 `pyproject.toml` 的 `version` 为唯一来源；发布说明见 [GitHub Releases](https://github.com/NikoYomi/wechat-ip/releases)。

## v0.1.14 更新说明

- **新增独立回调专用端口 `WECHATIP_CALLBACK_PORT`（可选，默认空=关闭）**：设置后在同一进程/事件循环内额外启动一个独立 HTTP 监听（uvicorn Server，由主应用 lifespan 统一启动并在退出时优雅关停，不重复启动调度器 / 通知等后台任务）；该端口**只服务 `GET/POST /api/wecom/callback`**（复用现有签名验证 / 加解密 / 去重 / 快速 200 / 后台命令处理逻辑），其它任何路径（`/`、`/api/*`、静态资源、登录页、文档页等）一律 404，不提供 Web UI / API。
- **主端口策略**：开启专用端口后，主端口（`WECHATIP_PORT`，默认 8723）的 `/api/wecom/callback` 返回 404，只保留 Web 管理界面与 API；未设置 `WECHATIP_CALLBACK_PORT` 时一切行为与旧版本完全一致（向后兼容）。
- **配置校验**：`WECHATIP_PORT` 与 `WECHATIP_CALLBACK_PORT` 均校验为 1–65535 的整数；回调端口与主端口相同、非法值时启动失败并输出明确中文错误日志（`启动配置错误：…`）；回调端口绑定失败（被占用等）也会记录明确错误日志并中止启动。
- **设置页回调地址推导**：经公网反代访问时照旧显示 `https://<域名>/api/wecom/callback`；内网直连主端口访问且开启回调专用端口时自动显示 `http://<当前主机>:<回调端口>/api/wecom/callback`，不再显示主端口上会 404 的地址（`/api/settings` 新增 `server: { port, callback_port }` 供前端推导）。
- **测试**：新增 `测试/backend/test_callback_port.py`（21 项：配置校验、专用端口 GET 验证 / POST 消息与去重、其余路径全部 404、开启后主端口回调 404、关闭时行为不变、回调应用不重复启动后台任务、优雅关停释放端口、端口占用报错）与前端 `buildCallbackUrl` 回调端口推导用例；全量后端 `pytest`、前端 `npm test` / `npm run build` 通过。
- 版本号升至 0.1.14（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；README / 公网回调接入 / 企业微信通知与回调 / 开发与测试 / CHANGELOG 同步，docker-compose.yml 增加可选端口注释示例。

---

## v0.1.13 更新说明

- **企微回调命令回复只显示应用名称**：发送「IP」「查看IP」「更新IP」等命令时，回复里凡是列出应用的地方——「查看IP」的应用列表、「更新IP」的 `✅ 已更新` / `✅ 已是最新` / `❌ 失败` 项与配置指引——不再附带应用编号（ID），只显示应用名称（由 `callback.app_reply_label` 统一生成）；名称为空的应用回退显示 `未命名应用（<应用ID>）`，多个未命名应用仍可区分。登录相关回复不列出应用，未改动。
- **主动推送保持不变**：「IP 变化并更新成功通知」与「需要手动配置的失败提醒」仍带应用名称+ID，本次只改命令回复。
- 测试：更新回调回复格式断言并新增未命名应用回退用例（「查看IP」与「更新IP」各一条），验证回复不含应用 ID 且未命名应用可区分；全量后端 `pytest` 通过。
- 版本号升至 0.1.13（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；README / 企业微信通知与回调 / 版本检查与更新 / CHANGELOG 同步。

---

## v0.1.12 更新说明

- **需要手动配置的失败提醒（企业微信通知）**：应用因未配置「接收消息 → 设置 API 接收」导致保存可信 IP 失败时，除页面与事件提示外，额外通过企业微信通知给接收人推送一条文本消息——说明失败应用的名称+ID、原因，并提示在企业微信管理后台该应用「接收消息 → 设置 API 接收」填写 URL / Token / EncodingAESKey，配好后在网页点「立即更新可信 IP」或直接在企业微信里发送「更新IP」。复用现有通知配置与开关：通知未启用/配置不完整或关闭「开启更新IP通知」时不发；同一应用同一类别只提醒一次（标记存 kv `notify_user_config_notified`），该应用更新成功或失败原因变化（原因消失）后重置；发送失败只记事件、先记标记避免每轮刷屏。失败原因做成可判断的类别：`UpdateResult.category`，新增 `FAILURE_NEED_RECEIVE_CONFIG = "need_receive_config"`、`USER_CONFIG_FAILURE_CATEGORIES`、`is_user_config_failure()` 与 `classify_update_failure()`（按失败消息归类「接收消息 / 设置 API 接收」等），便于以后扩展其它「需要用户手动配置」类别。
- **回调新增「更新IP」命令**：发送「更新IP」及同义写法（更新 / 更新可信IP / 更新可信IP地址 / 立即更新 / 立即更新可信IP / 刷新IP / 刷新可信IP / 同步可信IP / 重新更新 / 强制更新 / 更新ip / update / refresh 等；规范化后忽略大小写、空格与标点）时，后台立即执行一次公网 IP 检测 + 对所有已启用应用执行可信 IP 更新（与网页「立即更新可信 IP」等效，走同一个 `Scheduler.run_update_all`，与定时任务/保活共用互斥锁，忙时回复「⏳ 正在更新中，请稍候～」），并把结果回复给发消息的用户：当前 IP、已更新/已是最新的应用（名称+ID）、失败项及原因（未配置接收消息时追加配置指引）。**IP 与上次一致也会逐应用真实检查并回复**（如「🌐 当前公网 IP：203.0.113.5（与上次一致）/ ✅ 已检查 2 个应用，可信 IP 均为最新」；若发现某应用缺少该 IP 会补上并说明）。回调仍立即返回 200、重活都在后台任务；未知消息引导与帮助文案加上「更新IP」；事件日志不泄露 Secret / Token / EncodingAESKey。
- **更新结果补充字段**：`Scheduler` 每个应用的结果新增 `changed`（本次是否真的写入/补上 IP）与 `category`；`run_update_all` / `_run_update_locked` 返回值新增 `ip_text` / `previous_ip` / `changed`；新增 `Scheduler.on_user_config_required` 钩子（每轮更新后回调，通知模块据此发送提醒并在成功/原因变化后重置节流标记）。
- **测试**：新增「更新IP」命令（IP 变化更新成功、IP 一致仍逐应用检查并回复、IP 一致但某应用缺 IP 被补上、部分失败含配置指引、忙时互斥回复、慢更新仍快速 200、关键词变体、无启用应用、检测失败、未登录、未授权发送者）、通知节流（同应用同类只提醒一次、成功后重置、原因变化重置、多应用/新增应用分别提醒、自动更新路径、通知未启用/未配置/开关关闭不发、开启后补发、发送失败记事件并记标记）与类别归类等测试；全量后端 `pytest` 通过。
- 版本号升至 0.1.12（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；README / 企业微信通知与回调 / 工作原理 / 排障 / 已知限制与待验证 / 开发与测试同步更新。

---

## v0.1.11 更新说明

- **确认根因：新自建应用需先配置「接收消息 → 设置 API 接收」才能保存可信 IP**（2026-12-28 线上实测）：首次使用的新应用若未在管理后台配置接收消息服务器（URL / Token / EncodingAESKey），在可信 IP 弹窗点击「确定」后编辑框会变为 `disabled`、不发出任何保存请求、弹窗不关闭——0.1.9/0.1.10 日志里的 `网络=未捕获到任何请求` 即由此引起。
- **明确提示与诊断**：点击确定后没有任何请求而超时时，失败消息直接追加 `提示=点击确定后未发出任何保存请求：若该应用是新添加的自建应用，请先在管理后台为该应用配置「接收消息 → 设置 API 接收」（URL / Token / EncodingAESKey），未配置时企业微信不允许保存可信 IP；配置后再点「立即更新可信 IP」重试`；诊断新增 `接收消息=`（页面可见的「接收消息 / 设置API接收 / EncodingAESKey」附近文案前 60 字）。
- 假站点新增「接收消息未配置」页面提示场景测试；README / 工作原理 / 排障 / 已知限制与待验证清单同步补充。
- 版本号升至 0.1.11（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；后端 `pytest` 全部通过。

---

## v0.1.10 更新说明

- **查清「点击确定后没有请求」的诊断**：点击「确定」后改用 `page.on("request")` 全量记录所有请求（不再只记 XHR/fetch）——`method`、`host+path`（去掉 query）、`resource_type`、状态、`requestfailed`；同时监听 `websocket`（只记 host+path）、`context.on("page")` 新开窗口/弹窗、`page.frames` 与 `iframe` 摘要；原生 JS `confirm()/alert()` 的 type 与消息前 40 字也会记进诊断（并自动接受，不卡住、不重复）。
- **点击前后行为探测**：点击前记录确定按钮是否 disabled/aria-disabled、文字、class 与位置；点击后在按钮中心做 `document.elementFromPoint` 判断是否被遮挡/点歪（`点击命中=`）；页面 DOM 摘要收集 class/id 含 ipConfig/dialog/captcha/verify/slider/tip/toast/error 的元素（最多 10 个，tag+class+可见性+inner_text 前 80 字）。
- **无请求时的多策略兜底触发**：点击确定后 1.5 秒内没有任何请求时，依次尝试「再次点击确定」「按 Enter」「聚焦编辑框退格并重输最后一个字符（`press_sequentially`，触发 input）后再点确定」，动作写入 `探测=` 诊断；一旦出现请求立即停止探测，不会重复保存。编辑框若已 `disabled` 则跳过键盘编辑并注明。
- **安全验证明确提示**：检测到 `.receive_captcha_panel` / `.confirm_btn` / captcha/slider/verify 类可见元素或验证类 iframe 时，立即失败并返回「企业微信要求安全验证，请在管理后台手动保存一次该应用的可信 IP」；诊断新增 `安全验证=` 字段。
- **弹窗容器兜底**：真实页面弹窗类名不匹配 `DIALOG_SELECTORS` 时，从编辑框向上找最近的 dialog/popup 容器读取 `弹窗文字=` 与 `弹窗文案=`（0.1.9 线上日志里这两个字段为空正是容器选择器未命中）。
- **假站点测试**：新增无请求（0.1.9 线上场景）、重试点击生效、Enter 生效、键盘编辑后点击生效、原生 confirm、验证码面板+iframe、遮罩遮挡命中检测等场景，并验证网络诊断脱敏（去 query、不含 headers/Cookie/请求体）；后端 `pytest` 全部通过。
- 版本号升至 0.1.10（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；README / 工作原理 / 排障 / 已知限制与待验证清单同步更新。

---

## v0.1.9 更新说明

- **点击「确定」后的等待与二次确认**：确认等待预算改为 `max(WECHATIP_CONFIRM_TIMEOUT（默认 20 秒，可配 3–120）, WECHATIP_ACTION_TIMEOUT)`；等待期间若出现配置弹窗之外的可见 dialog/modal（`.weui_desktop_dialog`、`[role='dialog']`、class 含 dialog/modal/popup/confirm 等）并带「确定/确认/确认修改/继续」按钮，自动点击一次（同一弹窗不重复点）。
- **保存接口响应捕获与判定**：点击「确定」后监听页面 XHR/fetch 响应，只记录 method、host+path（去掉 query）、HTTP 状态与响应 JSON 的 `errcode`/`errmsg`（兼容 `errCode`/`result.errCode`/`ok`/`success`），绝不记录 headers、Cookie、请求体或正文。出现 errcode≠0 / `ok: false` / HTTP 5xx 立即判失败并写入消息；接口返回成功（2xx 且 errcode=0 / `ok: true`）但弹窗不关时，宽限约 2 秒后收起弹窗重新打开回读校验——IP 已生效即算成功，未生效报「回读校验失败」；一直无响应且编辑框 `disabled` 时按确认等待预算超时结束并给诊断，不会无限等。
- **失败诊断增强**：`确定按钮=可见/不可见/未找到[/disabled]`；`写入校验=一致/不一致(期望N字/实际M字)`（点击确定前回读编辑框是否等于写入值，只记长度）；`弹窗文字=`（弹窗 inner_text 压缩空白前 200 字）；`弹窗文案=`（弹窗内可见按钮/链接文字）；`页面提示=`（可见 toast/tip/message/notice/verify/captcha 等元素文字 ~120 字）；`网络=POST host/path→状态,errcode=…,errmsg=…`；仍附 `URL=/标题=/正文=`。所有文案截断，不含 Cookie/Token/请求头/整页 HTML。
- **假站点测试**：新增二次确认弹窗、慢保存、接口 ok 但弹窗不关（回读成功）、接口 errcode 失败、toast 提示、保存挂起超时（含诊断字段）与网络诊断脱敏等场景；`test_fails_when_dialog_stays_open` 语义调整为「接口回 ok 但未落库 → 回读校验失败」。
- 版本号升至 0.1.9（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；README / 工作原理 / 排障 / 已知限制与待验证清单同步更新；后端 `pytest` 全部通过。

---

## v0.1.8 更新说明

- **可信 IP 为空/未配置的新应用更新更稳**：打开弹窗后不再只看 textarea 可见，而是等待其真正可编辑（`is_editable()`）；弹窗未出现、闪现后关闭或长时间不可编辑时自动重新点击「配置」入口再试一次。线上新加的第 5 个应用（可信 IP 为空）在 `Locator.fill` 处 10 秒超时的场景由此与写入兜底一起覆盖。
- **写入与按钮多方式兜底**：`fill` 超时/失败时依次尝试「点击聚焦 + 全选清空 + 键盘输入」「JS 原生 setter 赋值并触发 `input`/`change` 事件」（绕过动画、遮挡、readonly/disabled 与受控组件），每次写入后回读确认；textarea 与「确定 / 取消」按钮支持多选择器（`textarea.js_ipConfig_textarea` → `.ip_config_dialog textarea` 等，`.js_ipConfig_confirmBtn` → 弹窗内「确定」按钮等），点击失败时退回 JS 点击。保存后仍走「等弹窗关闭 → 重新打开弹窗回读校验」。
- **失败诊断可定位**：写入、点击「确定」、保存后弹窗未关闭、页面操作超时等失败信息都会附上简短诊断——`弹窗=打开/未找到或已关闭`、`编辑框[选择器]=可见可编辑/不可见/disabled/readonly`、弹窗内少量可见按钮与提示文字（如「配置企业可信IP、确定、取消」）、以及 `URL=/标题=/正文=` 页面摘要；不包含 Cookie/Token 或整页 HTML。
- **测试与验证**：假站点新增可信 IP 为空的新应用、非标准类名 selectors、编辑框 readonly/先禁用后启用、弹窗打开后关闭重开、写入全失败诊断、缺少「确定」按钮诊断等场景（`测试/backend/test_wecom_fake_site.py` 的 `TestUpdateAppRobustness`）；README / 工作原理 / 排障 / 已知限制与待验证清单同步更新。
- 版本号升至 0.1.8（`pyproject.toml` / `uv.lock` / `version.py` 默认值 / README / 测试与演示脚本同步更新）；后端 `pytest` 全部通过。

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
- **docker-compose.yml 精简**：与线上部署保持一致，只保留 GHCR 镜像、端口/数据卷、`TZ`、初始用户名（`WECHATIP_USERNAME`，默认 `admin`）、可选回调凭据环境变量、`shm_size` 与 healthcheck；其余可选变量见[配置项（环境变量）](../README.md#配置项环境变量)。
- **README 不再使用 `.env`**：需要调整镜像、用户名、密码或其它可选变量时，直接编辑 `docker-compose.yml` 的 `image:` / `environment:`（按「变量名: 值」一行一项）。

---

## 更早版本（摘要）

- **v0.1.5**：企业微信回调升级为命令交互（登录 / 查看IP / `#验证码` / 兜底引导）；IP 变化并更新成功通知（`notify_on_ip_update`）；用户名可改并持久化；应用名称自动获取与手动命名；设置页改版；新增自绘 Logo 与 favicon。
- **v0.1.4**：接入企业微信「接收消息」回调（`/api/wecom/callback`），支持在企业微信里回复短信验证码；纯标准库 AES-256 加解密；compose 传入回调 Token / EncodingAESKey。
- **v0.1.3**：内置网页登录鉴权（登录页、PBKDF2 密码哈希、会话 Cookie、登录限流、改密码）。
- **v0.1.2**：弱性能 NAS 适配（页面等待默认 45 秒并可配、超时重试一次、失败诊断）；批量添加应用。
- **v0.1.1**：修复容器静态资源路径；私有仓库版本检查回退 GHCR 镜像标签；拆分 `docker-compose.build.yml`。
- **v0.1.0**：首个版本：扫码登录、Cookie 保活、多源 IP 交叉验证、可信 IP 自动更新与回读校验、企业微信登录失效通知、版本检查、GHCR 自动构建。
