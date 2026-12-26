# WeChatIP · 企业微信可信 IP 自动维护工具

把家里动态公网 IP 自动写进企业微信自建应用的「企业可信 IP」白名单。

**扫码登录一次，后台自动保活 Cookie；公网 IP 变化时，自动把新 IP 合并进所有已配置应用，并确认保存成功。**

> 替代 MoviePilot 插件 DynamicWeChat：不再需要反复人工扫码，登录失效会在页面上显著提示；所有静态资源本地化，单容器部署。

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
- **多应用管理**：支持粘贴完整应用管理页地址（`...#apps/modApiApp/1000002`）或纯应用 ID（`1000002`）自动规范化；可添加、启用/停用、删除。
- **手动操作**：「立即检测 IP」「立即更新可信 IP」「刷新二维码」「退出登录」；手动与定时任务互斥，冲突返回 409，不会并发打架。
- **事件日志**：记录登录、IP 检测、可信 IP 更新、系统设置等事件（保留最近 500 条），前端可按级别筛选。
- **精致前端**：深色（默认）/亮色双主题、响应式（手机 / 平板 / 桌面）、键盘可达、可见焦点环、`prefers-reduced-motion` 降级、无任何外部 CDN（图标内联 SVG，拉丁字体本地打包，中文走系统字体栈）。
- **轻量部署**：单个 Docker 容器，后端 FastAPI + SQLite（标准库 sqlite3）+ 单个复用的无头 Chromium（仅 `chromium-headless-shell`），前端构建为 400KB 左右的静态资源由后端托管。

---

## 工作原理

```
浏览器（React SPA，/api/* 与静态资源同源）
        │  JSON（绝不含 Cookie）
FastAPI（uvicorn，端口 8723）
  ├── api.py          路由：status / apps / login / ip / events / settings
  ├── scheduler.py    后台循环：IP 检测（默认 180s）、Cookie 保活（默认 300s）
  ├── login.py        扫码登录状态机：qr_pending → need_captcha ↔ … → success / expired
  ├── wecom.py        Playwright 自动化：校验会话、保活、更新并回读确认可信 IP
  ├── browser.py      单个 Chromium 实例懒启动、跨任务复用，任务间用独立 BrowserContext 隔离
  ├── ip_service.py   纯逻辑：IPv4 解析、可信 IP 合并/淘汰、多源交叉验证
  ├── session.py      会话文件原子写（0600），cookie 只存在这里
  └── db.py           SQLite：kv 状态 / apps / events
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

### IP 来源与交叉验证

默认并发查询：`myip.ipip.net`、`ddns.oray.com/checkip`、`ip.3322.net`、`4.ipw.cn`（以上来自旧插件）、`api.ipify.org`、`icanhazip.com`（备选）。所有源都查，不随机跳过；按结果集合分组投票，≥2 票一致优先，票数并列时取配置顺序靠前的来源；全部失败则本次检测失败并保留上次 IP。可用 `WECHATIP_IP_SOURCES` 自定义。

---

## 快速开始（Docker Compose）

> 需要 NAS/服务器上有 Docker 与 Docker Compose v2。

```bash
# 在项目目录下
docker compose up -d --build

# 查看日志（确认启动成功）
docker compose logs -f wechatip
```

启动后访问：**`http://<NAS_IP>:8723`**

- 端口：`8723`（可在 `docker-compose.yml` 的 `ports` 中改左侧宿主端口；容器内始终监听 8723）
- 持久化：`./data:/app/data`（SQLite 数据库 `wechatip.db` 与会话文件 `session.json` 都在这里，升级/重启不会丢登录）
- 健康检查：`GET /api/health`

首次使用流程：

1. 打开页面 → 点击「扫码登录」→ 用企业微信 App 扫码并在手机上确认（若提示短信验证，在弹窗里输入短信验证码）。
2. 进入「应用管理」，把自建应用的管理页地址（如 `https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002`）或应用 ID（`1000002`）粘贴到输入框 → 「添加应用」；多个应用重复添加即可。
3. 回到「总览」：当前公网 IP、来源一致性、上次/下次检测、登录会话心跳一目了然；IP 变化时会在下一次检测自动更新所有已启用应用的可信 IP。也可以点「立即更新可信 IP」手动触发。
4. 在「事件日志」查看每次登录、检测、更新结果。

停止 / 更新：

```bash
docker compose down           # 停止（data/ 保留）
docker compose up -d --build  # 重新构建并启动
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
| `WECHATIP_USER_AGENT` | 桌面版 Chrome UA | 浏览器 User-Agent |
| `WECHATIP_WECOM_ORIGIN` | `https://work.weixin.qq.com` | 企业微信管理后台源地址（测试时可指向本地假站点） |
| `WECHATIP_BROWSER_EXECUTABLE` | 空 | 指定使用系统 Chrome/Chromium 可执行文件（否则用 Playwright 下载的 headless shell） |
| `WECHATIP_STATIC_DIR` | `<项目>/web/dist` | 前端构建产物目录 |
| `TZ` | `Asia/Shanghai` | 容器时区（事件时间在前端按浏览器本地时区显示） |

页面「设置」中修改的检测/保活间隔与自动更新开关会保存到 SQLite，优先级高于环境变量；`WECHATIP_TRUSTED_IP_LIMIT` 等其余项仅由环境变量控制。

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
# 后端测试（160 项：IP 逻辑、应用 ID 规范化、存储、调度器、API、以及针对本地假企业微信站点的真实 Playwright 端到端测试）
uv run pytest -v

# 若本机没有 Playwright 自带浏览器，可用系统 Chrome 跑浏览器测试（未设该变量且未安装浏览器时，浏览器测试会自动跳过）：
WECHATIP_BROWSER_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" uv run pytest -v

# 界面冒烟测试 + 截图（启动本地演示服务，用真实浏览器走完增删应用/更新 IP/扫码弹窗/验证码/过期刷新/移动端全流程）
uv run python 测试/scripts/ui_smoke.py

# 前端纯函数测试
cd web && npm test

# 类型检查
cd web && npx tsc --noEmit
```

测试与演示相关文件全部在 `测试/` 目录：

- `测试/backend/`：pytest 测试、内存替身（`fakes.py`）、本地假企业微信后台（`mock_wecom.py`，可 `python3 测试/backend/mock_wecom.py 8899` 单独启动）；
- `测试/web/`：Vitest 测试；
- `测试/scripts/`：本地演示服务（`demo_server.py`）与界面冒烟/截图脚本（`ui_smoke.py`），使用假的企业微信自动化与假 IP 检测器，**不会访问真实企业微信**；
- `测试/screenshots/`：界面截图。

`测试/` 内的假数据只使用文档保留地址（`192.0.2.x` / `198.51.100.x` / `203.0.113.x`）与假应用 ID（`1000002` 等）。

---

## 安全与隐私

- **Cookie 只保存在服务端** `data/session.json`（权限 `0600`），不进入 SQLite、不进入事件日志、不出现在任何 API 响应中；页面上只展示会话状态与时间。
- 事件日志与 Python 日志不记录 Cookie/Token；异常消息会截断后再展示。
- `data/` 与测试临时产物已加入 `.gitignore`，不会被提交。
- **页面没有登录鉴权**（定位为内网工具）：请只在家庭内网/可信网络访问，**不要直接把 8723 端口映射到公网**。需要远程访问时，请放在带认证的反向代理（如 Nginx + Basic Auth、Authelia）或 VPN 之后。
- 容器内以 root 运行以便 Chromium 与挂载目录（NAS 上常见 root 属主的 `./data`）正常工作；Chromium 以 `--no-sandbox` 无头模式运行，仅访问企业微信管理后台与你配置的 IP 查询源。

---

## 待真实环境验证清单

开发阶段没有扫码登录真实企业微信（按要求），以下项目用本地假站点做了等价验证，但**首次部署后请按此清单确认**：

1. **登录二维码提取**：真实登录页 `iframe` 内的 `img.qrcode_login_img` 选择器是否仍匹配（如页面改版需更新 `backend/wechatip/login.py` 的 `_find_qr_src`）。
2. **登录成功判定**：扫码确认后页面跳转与成功特征（`.frame_nav`、`#_hmt_click`、`.index_colLeft` 等，见 `wecom.py` 的 `LOGIN_SUCCESS_SELECTORS`）。
3. **短信验证码**：真实页面 `.receive_captcha_panel` / `.confirm_btn` 的输入方式（当前会先找面板内 `input` 聚焦键入，找不到则点击面板后直接键盘输入）。
4. **保存确认**：真实点击 `.js_ipConfig_confirmBtn` 后弹窗关闭方式、是否存在「确定修改」二次确认（已注册自动接受对话框）、重新打开弹窗的按钮是否稳定。若真实页面在保存后刷新整页，回读步骤会自动重新定位「配置」链接。
5. **可信 IP 上限**：默认为 3；若你的应用类型允许更多/更少，请设置 `WECHATIP_TRUSTED_IP_LIMIT`。
6. **多 IP 分隔符**：默认 `;`；若真实文本框只接受换行，请设 `WECHATIP_TRUSTED_IP_SEPARATOR=\n`。
7. **保活效果**：企业微信实际会话时长与保活间隔的匹配情况——观察「上次保活」是否持续推进、会话是否长期保持有效；若仍经常过期，可把保活间隔调小（如 120 秒）。
8. **附加风控**：如果扫码后出现滑块、人脸等无法自动处理的验证，页面会停留在登录中或提示超时，此时请在浏览器中手动完成一次登录（或把 `WECHATIP_HEADLESS=0` 排查）。

如果真实页面与选择器不符，日志事件里会出现「未找到「企业可信IP」的配置入口」或「登录页面未找到二维码」等明确提示，选择器集中在 `backend/wechatip/wecom.py` 与 `login.py` 顶部常量，便于更新。

---

## 已知限制

- 单账号：只维护一个企业微信管理员账号的会话。
- 不做通知推送（旧插件的微信/Server酱通知不在范围内）；状态以页面展示与事件日志为准。
- 不自动处理超出短信验证码之外的风控（滑块、人脸等）。
- 浏览器自动化依赖企业微信管理后台当前页面结构；后台改版可能导致选择器失效（见上节）。
- 每个应用依次串行更新（避免并发触发风控），应用很多时一轮更新时间会相应变长。
- 多出口 IP 仅支持「IP 查询源本身返回多个 IP」的场景，不支持按网卡/出口程序化探测。

## 常见问题

- **页面提示「无法连接到服务」**：确认容器正在运行（`docker compose ps`），或刷新重试；状态栏会保留上次数据并给出提示。
- **「登录已失效，请重新扫码」**：点击横幅里的「重新扫码登录」重新扫码即可；重新登录成功后会自动补一次可信 IP 同步。
- **应用更新失败「保存后配置弹窗未关闭：…」**：括号里通常是企业微信返回的错误（如超出上限、IP 格式不允许）；修正后点「立即更新可信 IP」重试。
- **添加应用时提示无法识别**：请粘贴应用管理页完整地址（含 `#apps/modApiApp/<数字>`）或纯数字应用 ID。
- **想换端口**：修改 `docker-compose.yml` 中 `ports` 左侧端口即可（如 `"18723:8723"`）。
- **查看容器日志**：`docker compose logs -f wechatip`（只有运行日志，不含 Cookie）。
- **`docker compose build` 很慢或下载失败**：构建需要访问 npm、PyPI 与 Playwright 浏览器 CDN（下载约 100MB 的 headless shell）。网络不佳时可为 docker build 配置代理/镜像源，或设置 `PLAYWRIGHT_DOWNLOAD_HOST` 指向可用的 Playwright 镜像；也可使用系统已有的 Chrome（`WECHATIP_BROWSER_EXECUTABLE`），但仍需构建时安装浏览器的步骤——最简单的办法是换网络好的时段构建并复用镜像。

---

## 项目结构

```
WeChatIP/
├── Dockerfile / docker-compose.yml / .dockerignore
├── README.md
├── pyproject.toml / uv.lock
├── backend/wechatip/          # FastAPI 后端
│   ├── main.py  api.py  config.py  db.py  session.py
│   ├── scheduler.py  ip_service.py  app_ids.py
│   ├── browser.py  wecom.py  login.py
├── web/                       # React + TypeScript + Vite + Tailwind CSS v4 前端
│   ├── index.html  vite.config.ts  tsconfig.json  package.json
│   └── src/{main.tsx,App.tsx,styles.css,api.ts,hooks.ts,format.ts,icons.tsx,types.ts}
│       ├── components/{AppShell,LoginModal,Toast,EventRow,ui}.tsx
│       └── pages/{Dashboard,AppsPage,EventsPage,SettingsPage}.tsx
├── 测试/                      # 测试、假站点、演示与截图（见“测试”一节）
├── docs/superpowers/          # 设计文档与实施计划
└── .claude/skills/            # 开发使用的技能（superpowers / ui-ux-pro-max）
```

## 设计说明与取舍

- **为什么用 Playwright 而不是纯 HTTP**：企业微信管理后台是扫码登录 + 前端渲染的单页应用，纯 HTTP 需要复刻未公开的内部接口与签名，风险高且开发阶段无法对真实站点验证；Playwright 可复用已被旧插件验证过的页面入口与选择器，同时通过「回读校验」弥补旧插件“点了就算成功”的缺陷。
- **为什么单实例浏览器 + 串行任务**：NAS 资源有限，避免每次任务冷启动 Chromium；任务间用 `asyncio.Lock` 互斥，手动与定时不会重复操作同一会话。
- **为什么会话单独存文件**：`storage_state` 含 Cookie，放独立文件便于设置 `0600` 权限、独立排除出日志/数据库，且删除即退出登录。
- **为什么用 `;` 作为默认分隔符**：旧插件在多出口场景下把 `;` 连接的 IP 写入文本框，说明后台接受该格式；同时支持配置为换行等。
- **为什么是老实的失败**：保存后必须重新打开弹窗读回并确认所有新 IP 存在，任何一步不满足都判失败并记录原因——宁可提示重试，也不谎报成功。

## 致谢

- 参考了 MoviePilot 插件 [DynamicWeChat](https://github.com/RamenRa/MoviePilot-Plugins) 的页面入口与选择器经验（重新实现了全部代码与架构）。
- 开发流程使用 [superpowers](https://github.com/obra/superpowers) 的技能；界面设计系统由 [ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) 生成（Swiss minimalism、暗色 shield 调色板、Lexend 字体）。
