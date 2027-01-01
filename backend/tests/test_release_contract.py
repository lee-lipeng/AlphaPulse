"""以工作区清单验证发布版本，防止桌面更新、服务版本和界面标识各自漂移。"""

import json
import tomllib
from pathlib import Path

from app import API_PREFIX, SCHEMA_EPOCH, WS_MARKET_PATH, __version__
from app.core.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]


def test_version_matches_manifests_locks_and_runtime():
    def read(path):
        file = ROOT / path
        if file.suffix == ".json":
            return json.loads(file.read_text(encoding="utf-8"))
        return tomllib.loads(file.read_text(encoding="utf-8"))

    def check_package(package, lock):
        entry = next(item for item in read(lock)["package"] if item["name"] == package["name"])
        assert entry["version"] == package["version"] == __version__, lock

    check_package(read("backend/pyproject.toml")["project"], "backend/uv.lock")
    check_package(read("desktop/src-tauri/Cargo.toml")["package"], "desktop/src-tauri/Cargo.lock")
    assert read("desktop/src-tauri/tauri.conf.json")["version"] == __version__
    for project in ("desktop", "frontend"):
        manifest = read(f"{project}/package.json")
        lock = read(f"{project}/package-lock.json")
        assert lock["version"] == lock["packages"][""]["version"] == manifest["version"] == __version__
    assert Settings.model_fields["app_version"].default == create_app().version == __version__


def test_business_routes_use_current_epoch():
    app = create_app()
    paths = app.openapi()["paths"]
    assert f"{API_PREFIX}/system/health" in paths
    assert all(path.startswith(f"/api/v{SCHEMA_EPOCH}/") for path in paths)
    assert app.url_path_for("market_websocket") == WS_MARKET_PATH
