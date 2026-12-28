"""运行配置（环境变量驱动，带合理默认值）。"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .ip_service import DEFAULT_IP_SOURCES
from .wecom_crypto import validate_callback_aes_key, validate_callback_token

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Docker 运行时的工作目录（Dockerfile: WORKDIR /app；前端与数据都放在 /app 下）
APP_DIR = Path("/app")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def looks_like_checkout(root: Path) -> bool:
    """判断目录是否为源码仓库根目录（而不是 pip 安装后的 site-packages 上级目录）。"""
    return (root / "pyproject.toml").is_file() or (root / "web").is_dir()


def default_static_dir(
    project_root: Path | None = None,
    *,
    app_dir: Path = APP_DIR,
    cwd: Path | None = None,
) -> Path:
    """解析默认前端静态目录，不依赖包被安装到哪里。

    依次尝试：源码仓库 `<root>/web/dist`、容器 `/app/web/dist`、当前工作目录
    `web/dist`。优先选真正存在 `index.html` 的目录，其次第一个存在的目录，
    都不存在时返回第一个候选。

    这样无论应用是从源码运行（editable/直接 python -m）还是 pip 安装进
    site-packages 后在容器里运行，都能找到构建好的前端。
    """
    roots: list[Path] = []
    for raw in (
        project_root if project_root is not None else PROJECT_ROOT,
        app_dir,
        cwd if cwd is not None else Path.cwd(),
    ):
        root = Path(raw)
        if root not in roots:
            roots.append(root)
    candidates = [root / "web" / "dist" for root in roots]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def default_data_dir(
    project_root: Path | None = None,
    *,
    app_dir: Path = APP_DIR,
) -> Path:
    """解析默认数据目录，不依赖包被安装到哪里。

    - 源码仓库：`<root>/data`；
    - 通过 pip 安装（`PROJECT_ROOT` 变成 site-packages 的上级目录）且存在 `/app`：
      `/app/data`（容器里的挂载卷）；
    - 其它情况退回 `<PROJECT_ROOT>/data`。
    """
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    if looks_like_checkout(root):
        return root / "data"
    app = Path(app_dir)
    if app.is_dir():
        return app / "data"
    return root / "data"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


def _parse_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是整数，当前值：{raw!r}") from exc


def _parse_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是数字，当前值：{raw!r}") from exc


def _parse_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    text = str(raw).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"环境变量 {name} 必须是布尔值（1/0/true/false），当前值：{raw!r}")


def _parse_separator(env: Mapping[str, str], name: str, default: str) -> str:
    raw = env.get(name)
    if raw is None:
        return default
    text = raw.replace("\\n", "\n").replace("\\t", "\t")
    if text == "":
        raise ValueError(f"环境变量 {name} 不能为空")
    return text


@dataclass
class Settings:
    data_dir: Path = field(default_factory=default_data_dir)
    host: str = "0.0.0.0"
    port: int = 8723
    # 企业微信回调专用端口（None=未启用，主端口继续处理 /api/wecom/callback）
    callback_port: int | None = None
    ip_check_interval: int = 180
    keepalive_interval: int = 300
    trusted_ip_limit: int = 3
    auto_update: bool = True
    ip_sources: list[str] = field(default_factory=lambda: list(DEFAULT_IP_SOURCES))
    source_timeout: float = 6.0
    trusted_ip_separator: str = ";"
    headless: bool = True
    wecom_origin: str = "https://work.weixin.qq.com"
    user_agent: str = DEFAULT_USER_AGENT
    login_qr_ttl: int = 115
    static_dir: Path = field(default_factory=default_static_dir)
    scheduler_enabled: bool = True
    browser_executable: str | None = None
    # 企业微信通知（应用消息 API）
    wecom_api_origin: str = "https://qyapi.weixin.qq.com"
    notify_enabled: bool = False
    notify_corpid: str = ""
    notify_agent_id: int = 0
    notify_secret: str = ""
    notify_touser: str = "@all"
    notify_base_url: str = ""
    # IP 变化并更新成功后是否推送企业微信通知（页面可覆盖）
    notify_on_ip_update: bool = True
    # 企业微信「接收消息」回调（可选；仅配置后启用 /api/wecom/callback 交互）
    notify_callback_token: str = ""
    notify_callback_aes_key: str = ""
    notify_max_qr_pushes: int = 5
    notify_min_interval: int = 30
    # 版本检查（GitHub Releases / 私有仓库回退 GHCR 镜像标签）；空表示使用默认仓库
    update_url: str = ""
    github_token: str = ""  # 只用于请求 GitHub API，绝不返回给前端或写入日志/事件
    ghcr_api_origin: str = "https://ghcr.io"
    ghcr_repository: str = "nikoyomi/wechat-ip"
    # 浏览器页面加载等待（秒）：弱性能 NAS（如 J1900）上企业微信 SPA 渲染很慢
    page_timeout: float = 45.0  # 打开页面 + 等待进入后台/应用页就绪的总预算（超时后重试一次）
    action_timeout: float = 15.0  # 单个页面动作（等配置入口/编辑框/保存后弹窗关闭）的等待预算
    confirm_timeout: float = 20.0  # 点击「确定」后等待弹窗关闭/接口响应（含二次确认）的预算，至少 action_timeout
    # 应用名称自动获取：逐个打开应用详情页之间的间隔（秒，串行限速，避免弱性能 NAS 卡顿）
    app_name_delay: float = 1.0
    # 网页登录鉴权：用户名以此环境变量作为「初始用户名」（首次初始化写入数据库，之后可在页面修改）；
    # 密码只存加盐哈希（首次用初始密码初始化，之后可在页面修改）
    username: str = "admin"  # WECHATIP_USERNAME（仅首次初始化作为初始用户名）
    initial_password: str = "admin123456"  # WECHATIP_PASSWORD（仅在还没有自定义密码时用于首次初始化）
    session_ttl: int = 7 * 24 * 3600  # 登录会话有效期（秒，默认 7 天）
    auth_max_fails: int = 5  # 连续失败次数上限，达到后锁定
    auth_lock_seconds: int = 300  # 锁定时长（秒）
    pbkdf2_iterations: int = 300_000  # 密码哈希 PBKDF2-HMAC-SHA256 迭代次数

    @property
    def db_path(self) -> Path:
        return self.data_dir / "wechatip.db"

    @property
    def session_path(self) -> Path:
        return self.data_dir / "session.json"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        data_dir = Path(env.get("WECHATIP_DATA_DIR") or default_data_dir()).expanduser()
        static_dir = Path(env.get("WECHATIP_STATIC_DIR") or default_static_dir())
        sources_raw = env.get("WECHATIP_IP_SOURCES")
        if sources_raw is not None and sources_raw.strip() != "":
            ip_sources = [s.strip() for s in sources_raw.split(",") if s.strip()]
        else:
            ip_sources = list(DEFAULT_IP_SOURCES)

        trusted_ip_limit = _parse_int(env, "WECHATIP_TRUSTED_IP_LIMIT", 3)
        if trusted_ip_limit <= 0:
            raise ValueError("WECHATIP_TRUSTED_IP_LIMIT 必须为正整数")

        ip_check_interval = _parse_int(env, "WECHATIP_IP_CHECK_INTERVAL", 180)
        keepalive_interval = _parse_int(env, "WECHATIP_KEEPALIVE_INTERVAL", 300)
        login_qr_ttl = _parse_int(env, "WECHATIP_LOGIN_QR_TTL", 115)
        port = _parse_int(env, "WECHATIP_PORT", 8723)
        if not 1 <= port <= 65535:
            raise ValueError(f"WECHATIP_PORT 需在 1–65535 之间，当前值：{port}")
        raw_callback_port = env.get("WECHATIP_CALLBACK_PORT")
        callback_port: int | None = None
        if raw_callback_port is not None and str(raw_callback_port).strip() != "":
            callback_port = _parse_int(env, "WECHATIP_CALLBACK_PORT", 0)
            if not 1 <= callback_port <= 65535:
                raise ValueError(
                    f"WECHATIP_CALLBACK_PORT 需在 1–65535 之间，当前值：{callback_port}"
                )
            if callback_port == port:
                raise ValueError(
                    f"WECHATIP_CALLBACK_PORT（{callback_port}）不能与主端口 "
                    f"WECHATIP_PORT（{port}）相同，请换一个端口"
                )
        if ip_check_interval < 30:
            raise ValueError("WECHATIP_IP_CHECK_INTERVAL 不能小于 30 秒")
        if keepalive_interval < 30:
            raise ValueError("WECHATIP_KEEPALIVE_INTERVAL 不能小于 30 秒")
        if login_qr_ttl < 30:
            raise ValueError("WECHATIP_LOGIN_QR_TTL 不能小于 30 秒")

        notify_agent_id = _parse_int(env, "WECHATIP_NOTIFY_AGENT_ID", 0)
        if notify_agent_id < 0:
            raise ValueError("WECHATIP_NOTIFY_AGENT_ID 不能为负数")
        notify_max_pushes = _parse_int(env, "WECHATIP_NOTIFY_MAX_PUSHES", 5)
        if not 1 <= notify_max_pushes <= 20:
            raise ValueError("WECHATIP_NOTIFY_MAX_PUSHES 需在 1–20 之间")
        notify_min_interval = _parse_int(env, "WECHATIP_NOTIFY_MIN_INTERVAL", 30)
        if not 0 <= notify_min_interval <= 3600:
            raise ValueError("WECHATIP_NOTIFY_MIN_INTERVAL 需在 0–3600 秒之间")
        notify_callback_token = (env.get("WECHATIP_NOTIFY_CALLBACK_TOKEN") or "").strip()
        if notify_callback_token and not validate_callback_token(notify_callback_token):
            raise ValueError(
                "WECHATIP_NOTIFY_CALLBACK_TOKEN 格式不正确：只能包含字母和数字，长度 1–64 位"
            )
        notify_callback_aes_key = (env.get("WECHATIP_NOTIFY_CALLBACK_AES_KEY") or "").strip()
        if notify_callback_aes_key and not validate_callback_aes_key(notify_callback_aes_key):
            raise ValueError(
                "WECHATIP_NOTIFY_CALLBACK_AES_KEY 格式不正确：必须为 43 位 Base64 字符（A–Z、a–z、0–9、+、/）"
            )

        ghcr_repository = (env.get("WECHATIP_GHCR_REPOSITORY") or "nikoyomi/wechat-ip").strip().strip("/")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", ghcr_repository):
            raise ValueError(
                "WECHATIP_GHCR_REPOSITORY 需为 owner/name 形式（如 nikoyomi/wechat-ip）"
            )

        page_timeout = _parse_float(env, "WECHATIP_PAGE_TIMEOUT", 45.0)
        if not 3.0 <= page_timeout <= 600.0:
            raise ValueError("WECHATIP_PAGE_TIMEOUT 需在 3–600 秒之间")
        action_timeout = _parse_float(env, "WECHATIP_ACTION_TIMEOUT", 15.0)
        if not 1.0 <= action_timeout <= 300.0:
            raise ValueError("WECHATIP_ACTION_TIMEOUT 需在 1–300 秒之间")
        confirm_timeout = _parse_float(env, "WECHATIP_CONFIRM_TIMEOUT", 20.0)
        if not 3.0 <= confirm_timeout <= 120.0:
            raise ValueError("WECHATIP_CONFIRM_TIMEOUT 需在 3–120 秒之间")
        app_name_delay = _parse_float(env, "WECHATIP_APP_NAME_DELAY", 1.0)
        if not 0.0 <= app_name_delay <= 30.0:
            raise ValueError("WECHATIP_APP_NAME_DELAY 需在 0–30 秒之间")

        username = (env.get("WECHATIP_USERNAME") or "admin").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", username):
            raise ValueError(
                "WECHATIP_USERNAME 只能包含字母、数字及 _ . @ -，长度 1–64（默认 admin）"
            )
        raw_initial_password = env.get("WECHATIP_PASSWORD")
        if raw_initial_password is None or raw_initial_password == "":
            initial_password = "admin123456"
        else:
            initial_password = raw_initial_password
            if not 8 <= len(initial_password) <= 128:
                raise ValueError("WECHATIP_PASSWORD 长度需在 8–128 位之间")
        session_ttl = _parse_int(env, "WECHATIP_SESSION_TTL", 7 * 24 * 3600)
        if not 300 <= session_ttl <= 7_776_000:
            raise ValueError("WECHATIP_SESSION_TTL 需在 300–7776000 秒之间（5 分钟–90 天）")
        auth_max_fails = _parse_int(env, "WECHATIP_AUTH_MAX_FAILS", 5)
        if not 2 <= auth_max_fails <= 50:
            raise ValueError("WECHATIP_AUTH_MAX_FAILS 需在 2–50 之间")
        auth_lock_seconds = _parse_int(env, "WECHATIP_AUTH_LOCK_SECONDS", 300)
        if not 10 <= auth_lock_seconds <= 86400:
            raise ValueError("WECHATIP_AUTH_LOCK_SECONDS 需在 10–86400 秒之间")
        pbkdf2_iterations = _parse_int(env, "WECHATIP_PBKDF2_ITERATIONS", 300_000)
        if not 1000 <= pbkdf2_iterations <= 2_000_000:
            raise ValueError("WECHATIP_PBKDF2_ITERATIONS 需在 1000–2000000 之间")

        return cls(
            data_dir=data_dir,
            host=env.get("WECHATIP_HOST", "0.0.0.0"),
            port=port,
            callback_port=callback_port,
            ip_check_interval=ip_check_interval,
            keepalive_interval=keepalive_interval,
            trusted_ip_limit=trusted_ip_limit,
            auto_update=_parse_bool(env, "WECHATIP_AUTO_UPDATE", True),
            ip_sources=ip_sources,
            source_timeout=_parse_float(env, "WECHATIP_SOURCE_TIMEOUT", 6.0),
            trusted_ip_separator=_parse_separator(env, "WECHATIP_TRUSTED_IP_SEPARATOR", ";"),
            headless=_parse_bool(env, "WECHATIP_HEADLESS", True),
            wecom_origin=(env.get("WECHATIP_WECOM_ORIGIN") or "https://work.weixin.qq.com").rstrip("/"),
            user_agent=env.get("WECHATIP_USER_AGENT") or DEFAULT_USER_AGENT,
            login_qr_ttl=login_qr_ttl,
            static_dir=static_dir,
            scheduler_enabled=_parse_bool(env, "WECHATIP_SCHEDULER_ENABLED", True),
            browser_executable=(env.get("WECHATIP_BROWSER_EXECUTABLE") or None),
            wecom_api_origin=(env.get("WECHATIP_WECOM_API_ORIGIN") or "https://qyapi.weixin.qq.com").rstrip("/"),
            notify_enabled=_parse_bool(env, "WECHATIP_NOTIFY_ENABLED", False),
            notify_corpid=(env.get("WECHATIP_NOTIFY_CORPID") or "").strip(),
            notify_agent_id=notify_agent_id,
            notify_secret=(env.get("WECHATIP_NOTIFY_SECRET") or "").strip(),
            notify_touser=(env.get("WECHATIP_NOTIFY_TOUSER") or "@all").strip() or "@all",
            notify_base_url=(env.get("WECHATIP_NOTIFY_BASE_URL") or "").strip().rstrip("/"),
            notify_on_ip_update=_parse_bool(env, "WECHATIP_NOTIFY_ON_IP_UPDATE", True),
            notify_callback_token=notify_callback_token,
            notify_callback_aes_key=notify_callback_aes_key,
            notify_max_qr_pushes=notify_max_pushes,
            notify_min_interval=notify_min_interval,
            update_url=(env.get("WECHATIP_UPDATE_URL") or "").strip(),
            github_token=(env.get("WECHATIP_GITHUB_TOKEN") or "").strip(),
            ghcr_api_origin=(env.get("WECHATIP_GHCR_API_ORIGIN") or "https://ghcr.io").rstrip("/"),
            ghcr_repository=ghcr_repository,
            page_timeout=page_timeout,
            action_timeout=action_timeout,
            confirm_timeout=confirm_timeout,
            app_name_delay=app_name_delay,
            username=username,
            initial_password=initial_password,
            session_ttl=session_ttl,
            auth_max_fails=auth_max_fails,
            auth_lock_seconds=auth_lock_seconds,
            pbkdf2_iterations=pbkdf2_iterations,
        )
