"""系统配置与本地目录管理模块。

遵循 Local-First 设计原则：
- 用户级敏感凭据、主密钥及 Magpie 协同配置文件默认存放于 ~/.alphapulse-v1/；
- 项目级数据湖 (DuckDB/Parquet) 与业务数据库 (SQLite) 默认存放于仓库根目录下的 data-v1/ 目录，
  均支持通过环境变量覆盖，便于 Docker 或 Tauri Sidecar 部署。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import API_PREFIX, __version__

# 仓库根目录（backend/app/core/config.py 向上四层）；独立安装时自动回退至 ~/.alphapulse-v1 子目录
_APP_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = Path(__file__).resolve().parents[3]
_IS_SOURCE_CHECKOUT = (_REPO_ROOT / "backend" / "pyproject.toml").is_file()
_WHEEL_BUNDLED_PLUGINS_DIR = _APP_DIR / "_bundled_plugins"


def _default_data_dir() -> Path:
    return (_REPO_ROOT / "data-v1") if _IS_SOURCE_CHECKOUT else (Path.home() / ".alphapulse-v1" / "data")


def _default_plugins_dir() -> Path:
    return (Path.home() / ".alphapulse-v1" / "plugins")


def _default_bundled_plugins_dir() -> Path | None:
    """独立 wheel 安装态（如 uv tool install ./backend）返回随包分发的官方插件目录。"""
    if not _IS_SOURCE_CHECKOUT and _WHEEL_BUNDLED_PLUGINS_DIR.is_dir():
        return _WHEEL_BUNDLED_PLUGINS_DIR
    return _REPO_ROOT / "plugins" if _IS_SOURCE_CHECKOUT else None


class Settings(BaseSettings):
    """AlphaPulse 全局运行配置。"""

    model_config = SettingsConfigDict(
        env_prefix="ALPHAPULSE_",
        env_file=".env.v1",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=False,
    )

    def __init__(self, **values):
        # 按字段名传参只用于进程内显式构造。开启 populate_by_name 会同时拾取旧环境变量。
        for name, field in type(self).model_fields.items():
            alias = field.validation_alias
            if isinstance(alias, str) and name in values:
                values.setdefault(alias, values.pop(name))
        super().__init__(**values)

    app_name: str = "AlphaPulse"
    app_version: str = __version__
    # 独立安装默认隐藏服务端异常明细，避免桌面提示直接展示 SQL 和业务参数。
    env: str = "development" if _IS_SOURCE_CHECKOUT else "production"
    debug: bool = False
    enable_docs: bool = True

    # 可选：单容器/自托管场景下由 FastAPI 直接托管前端构建产物目录（如 frontend/dist）
    static_dir: Path | None = None

    # HTTP 服务监听地址（默认本机环回 18000 端口，避免与常见 8000 开发端口冲突）
    host: str = "127.0.0.1"
    port: int = 18000
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:15173",
            "http://127.0.0.1:15173",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:1420",     # Tauri 2.x 默认开发端口
            "tauri://localhost",         # Tauri macOS/Linux 桌面端协议源
            "http://tauri.localhost",    # Tauri Windows WebView2 桌面端源
            "https://tauri.localhost",   # Tauri Windows WebView2 HTTPS 源
        ]
    )

    # 本地数据与配置目录
    home_dir: Path = Field(default_factory=lambda: Path.home() / ".alphapulse-v1", validation_alias="ALPHAPULSE_V1_HOME_DIR")
    data_dir: Path = Field(default_factory=_default_data_dir, validation_alias="ALPHAPULSE_V1_DATA_DIR")
    plugins_dir: Path = Field(default_factory=_default_plugins_dir, validation_alias="ALPHAPULSE_V1_PLUGINS_DIR")
    bundled_plugins_dir: Path | None = Field(default_factory=_default_bundled_plugins_dir, validation_alias="ALPHAPULSE_V1_BUNDLED_PLUGINS_DIR")

    # 数据库连接串（默认零依赖 SQLite，可通过环境变量无痛切换 PostgreSQL）
    database_url: str | None = Field(default=None, validation_alias="ALPHAPULSE_V1_DATABASE_URL")

    # 同花顺“扶摇”免费开发者 API Key（可选，亦可在 Web 看板加密落库）
    fuyao_api_key: str | None = None
    fuyao_base_url: str = "https://fuyao.aicubes.cn/api"

    # Magpie 本地网关默认探测地址
    magpie_default_url: str = "http://127.0.0.1:3425"

    # Web 看板外链基址（用于飞书卡片“查看详情”跳转按钮）
    web_base_url: str = "http://127.0.0.1:15173"

    # 国内行情源直连网络策略：默认不继承系统 HTTP_PROXY/HTTPS_PROXY，防止代理劫持国内财经/券商节点引发超时或 403
    http_trust_env: bool = False

    # 全球宏观海外官方源（FRED / NY Fed / US Treasury / BIS / ECB）可选独立代理与免费 FRED Key：
    # 留空时严格优先无代理直连；仅当直连失败且配置了独立代理时才自动切走该海外通道，绝不影响国内行情源。
    global_macro_proxy: str | None = None
    fred_api_key: str | None = None

    # 是否在后端启动与盘后自动静默执行全市场行情/宽度/情绪/ETF/期权数据入库（测试环境自动抑制）
    auto_sync_enabled: bool = True

    # 可选：对外开放 MCP (/api/v1/mcp/rpc) 与 Open Tool Gateway (/api/v1/extensions/*) 的访问密钥
    # 留空时默认允许本机无感直连；配置后外部调用需携带 Authorization: Bearer <key> 或 X-API-Key: <key>
    external_api_key: str | None = None
    ui_key: str | None = None
    trusted_plugin_hashes: tuple[str, ...] = ()

    @property
    def local_api_url(self) -> str:
        """将服务监听地址转换为本机客户端可访问的地址。"""
        host = self.host.strip("[]")
        if host in {"", "0.0.0.0"}:
            host = "127.0.0.1"
        elif host == "::":
            host = "::1"
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self.port}"

    @property
    def mcp_rpc_url(self) -> str:
        return f"{self.local_api_url}{API_PREFIX}/mcp/rpc"

    @property
    def sqlite_url(self) -> str:
        """返回最终生效的 SQLAlchemy 异步连接串。"""
        if self.database_url:
            return self.database_url
        db_path = (self.data_dir / "alphapulse-v1.db").resolve()
        return f"sqlite+aiosqlite:///{db_path.as_posix()}"

    @property
    def duckdb_path(self) -> Path:
        """DuckDB 量化数据湖文件路径。"""
        return (self.data_dir / "lake-v1" / "alphapulse.duckdb").resolve()

    @property
    def parquet_dir(self) -> Path:
        """Parquet 归档目录。"""
        return (self.data_dir / "lake-v1" / "parquet").resolve()

    @property
    def llm_config_path(self) -> Path:
        """声明式 LLM 配置文件路径（兼容 Magpie 生态插件原子写入与热重载）。"""
        return (self.home_dir / "llm-v1.json").resolve()

    @property
    def master_key_path(self) -> Path:
        """本地凭据加密主密钥文件路径。"""
        return (self.home_dir / ".master-v1.key").resolve()

    def ensure_directories(self) -> None:
        """启动时确保所有必需目录存在。"""
        for path in (
            self.home_dir,
            self.data_dir,
            self.duckdb_path.parent,
            self.parquet_dir,
            self.plugins_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取全局单例配置对象。"""
    settings = Settings()
    settings.ensure_directories()
    return settings
