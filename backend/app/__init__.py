"""AlphaPulse 后端核心包。"""

import tomllib
from importlib.metadata import version
from pathlib import Path

# 开发态读取项目清单，独立分发时读取随 wheel 安装的元数据。
_manifest = Path(__file__).resolve().parents[1] / "pyproject.toml"
__version__ = (
    tomllib.loads(_manifest.read_text(encoding="utf-8"))["project"]["version"]
    if _manifest.is_file()
    else version("alphapulse-backend")
)

# 数据库和宿主握手共享同一代际，补丁版本升级不改变数据目录。
SCHEMA_EPOCH = 1
API_PREFIX = f"/api/v{SCHEMA_EPOCH}"
WS_MARKET_PATH = f"/ws/v{SCHEMA_EPOCH}/market"
