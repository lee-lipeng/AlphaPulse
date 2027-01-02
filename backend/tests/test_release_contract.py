"""以工作区清单验证发布版本，防止桌面更新、服务版本和界面标识各自漂移。"""

import json
import os
import runpy
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from app import API_PREFIX, SCHEMA_EPOCH, WS_MARKET_PATH, __version__
from app.core.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]


def test_version_matches_manifests_locks_and_runtime():
    assert (ROOT / "VERSION").read_text(encoding="utf-8").strip() == __version__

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


def test_single_version_change_updates_only_project_metadata(tmp_path):
    sync = runpy.run_path(str(ROOT / "scripts/sync-version.py"))["sync"]
    files = [
        "backend/pyproject.toml", "backend/uv.lock", "desktop/src-tauri/Cargo.toml",
        "desktop/src-tauri/Cargo.lock", "desktop/src-tauri/tauri.conf.json",
        "desktop/package.json", "desktop/package-lock.json", "frontend/package.json", "frontend/package-lock.json",
    ]
    for filename in files:
        (tmp_path / filename).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / filename, tmp_path / filename)
    lock = tmp_path / "frontend/package-lock.json"
    lock.write_bytes(lock.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    sources = {tmp_path / file: (tmp_path / file).read_bytes() for file in files}
    version = tmp_path / "VERSION"
    updated = "2.15.103" if __version__ != "2.15.103" else "2.15.104"
    version.write_text(updated, encoding="utf-8")
    assert set(sync(tmp_path, check=True)[1]) == set(sources)
    assert all(path.read_bytes() == data for path, data in sources.items())
    assert set(sync(tmp_path)[1]) == set(sources)
    assert sync(tmp_path) == (updated, [])
    for path, original in sources.items():
        old, new = original.splitlines(keepends=True), path.read_bytes().splitlines(keepends=True)
        changed = [(a, b) for a, b in zip(old, new, strict=True) if a != b]
        assert len(changed) == (2 if path.name == "package-lock.json" else 1)
        for before, after in changed:
            assert before.replace(__version__.encode(), updated.encode()) == after
            assert b"version" in before
    version.write_text(__version__, encoding="utf-8")
    sync(tmp_path)
    assert all(path.read_bytes() == data for path, data in sources.items())

    # 最后一个文件异常时也不能把其他清单留在半升级状态。
    version.write_text(updated, encoding="utf-8")
    lock.write_bytes(b"{}")
    with pytest.raises(KeyError):
        sync(tmp_path)
    assert all(path.read_bytes() == data for path, data in sources.items() if path != lock)


@pytest.mark.parametrize("invalid", ["", "v1.2.3", "1.2", "1.2.3-beta", "01.02.03", "1.2.3\n2.0.0"])
def test_invalid_release_version_rejected_before_writing(tmp_path, invalid):
    (tmp_path / "VERSION").write_text(invalid, encoding="utf-8")
    sync = runpy.run_path(str(ROOT / "scripts/sync-version.py"))["sync"]
    with pytest.raises(ValueError, match="VERSION"):
        sync(tmp_path)


def test_version_check_can_report_to_english_windows_pipe(tmp_path):
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/sync-version.py"), "--check"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252:strict"},
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    assert __version__ in result.stdout and "版本一致" in result.stdout


def test_business_routes_use_current_epoch():
    app = create_app()
    paths = app.openapi()["paths"]
    assert f"{API_PREFIX}/system/health" in paths
    assert all(path.startswith(f"/api/v{SCHEMA_EPOCH}/") for path in paths)
    assert app.url_path_for("market_websocket") == WS_MARKET_PATH
