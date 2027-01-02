#!/usr/bin/env python3
"""AlphaPulse 全量一体桌面端后端打包脚本。

将独立的 python-build-standalone (CPython 3.12) 运行时、纯生产依赖（按 backend/uv.lock 锁定）
以及非 editable 形态的 alphapulse-backend（内置官方插件）组装为完全可重定位、
零目录联接（Junction/Symlink）、零系统 Python 依赖的单归档资源：
  - desktop/src-tauri/resources/backend-runtime.tar.gz
  - desktop/src-tauri/resources/backend-runtime.manifest.json

内置输入指纹缓存：若后端代码、插件与锁文件均未变化则自动跳过重打（可传 --force 强制重建）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
PLUGINS_DIR = REPO_ROOT / "plugins"
DESKTOP_TAURI_DIR = REPO_ROOT / "desktop" / "src-tauri"
RESOURCES_DIR = DESKTOP_TAURI_DIR / "resources"
STAGE_ROOT = DESKTOP_TAURI_DIR / "target" / "backend-runtime-stage"

ARCHIVE_NAME = "backend-runtime.tar.gz"
MANIFEST_NAME = "backend-runtime.manifest.json"
MANIFEST_SCHEMA_VERSION = 1

# 便携 CPython 顶层无运行时需求的目录（安全裁剪以缩减体积）
_PRUNE_PYTHON_TOP_DIRS: frozenset[str] = frozenset(
    {"tcl", "include", "libs", "Scripts", "Tools", "Doc", "share"}
)
# 标准库中后端与投研插件无需使用的 GUI/测试/安装辅助模块
_PRUNE_STDLIB_DIRS: frozenset[str] = frozenset(
    {"test", "tests", "tkinter", "idlelib", "turtledemo", "ensurepip", "pydoc_data", "venv"}
)
# site-packages 中可安全移除的构建期/调试期/静态类型桩文件后缀（运行时永不读取）
_PRUNE_SITE_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo", ".pdb", ".lib", ".a", ".pyi")
# site-packages 第三方包中可安全删除的测试目录（显著减少小文件数与杀软扫描耗时）
_PRUNE_THIRD_PARTY_TEST_DIRS: frozenset[str] = frozenset({"test", "tests", "testing"})
# 启动必经核心包：打包期预编译 .pyc 字节码以加速每次冷启动（运行时 PYTHONDONTWRITEBYTECODE=1 仍可读取）
_PRECOMPILE_CORE_PACKAGES: tuple[str, ...] = (
    "app",
    "fastapi",
    "starlette",
    "pydantic",
    "pydantic_core",
    "pydantic_settings",
    "uvicorn",
    "websockets",
    "httptools",
    "anyio",
    "sniffio",
    "h11",
    "click",
    "sqlalchemy",
    "aiosqlite",
    "greenlet",
    "httpx",
    "httpcore",
    "certifi",
    "idna",
    "charset_normalizer",
    "loguru",
    "apscheduler",
    "tzlocal",
    "cryptography",
    "watchfiles",
    "duckdb",
)


def _is_windows() -> bool:
    return os.name == "nt"


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    """执行外部命令并在失败时抛出可读异常。"""
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        capture_output=True,
        check=False,  # 下方汇总退出码和标准错误，给出具体失败命令。
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"命令执行失败 (exit={proc.returncode}): {' '.join(cmd)}\n{detail}")
    return proc.stdout.strip()


def _read_backend_version() -> str:
    pyproject = BACKEND_DIR / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    return str(data.get("project", {}).get("version", "0.0.0"))


def _resolve_standalone_python_home() -> Path:
    """解析真实实体 CPython 3.12 目录（自动解开 uv 的目录联接 Junction/Symlink）。"""
    candidates: list[Path] = []

    # 优先通过 uv 查找受管 python-build-standalone 发行版（自带 vcruntime 与完整可重定位标准库）
    uv_bin = shutil.which("uv")
    if uv_bin:
        for extra in (["--managed-python"], []):
            try:
                found = _run([uv_bin, "python", "find", "3.12", *extra], cwd=BACKEND_DIR)
                if found:
                    exe_path = Path(found.splitlines()[0].strip()).resolve()
                    candidates.append(exe_path.parent if _is_windows() else exe_path.parent.parent)
            except RuntimeError:
                continue

    # 兜底：当前解释器的真实 base_prefix
    candidates.append(Path(sys.base_prefix).resolve())

    for root in candidates:
        if not root.is_dir():
            continue
        if _is_windows():
            if (root / "python.exe").is_file() and (root / "Lib").is_dir():
                return root
        else:
            if (root / "bin" / "python3").exists() and (root / "lib").is_dir():
                return root

    raise RuntimeError(
        "未找到可用的 Python 3.12 独立运行时。请先执行 `uv python install 3.12` 后重试。"
    )


def _runtime_sources() -> dict[Path, Path]:
    """映射运行时 app 内的相对路径与当前后端、官方插件源码。"""
    return {
        prefix / path.relative_to(root): path
        for root, prefix in ((BACKEND_DIR / "app", Path(".")), (PLUGINS_DIR, Path("_bundled_plugins")))
        for path in sorted(root.rglob("*.py"))
        if "__pycache__" not in path.parts
    }


def _verify_runtime_sources(app_dir: Path) -> None:
    """同版本重打也必须使用当次源码，拒绝遗漏、残留或内容过期的模块。"""
    sources = _runtime_sources()
    installed = {path.relative_to(app_dir) for path in app_dir.rglob("*.py")}
    mismatch = installed ^ sources.keys()
    if mismatch:
        raise RuntimeError(f"运行时源码清单不一致: {sorted(mismatch)[:5]}")
    for relative, source in sources.items():
        if source.read_bytes() != (app_dir / relative).read_bytes():
            raise RuntimeError(f"运行时源码内容不一致: {relative}")


def _compute_source_fingerprint(python_home: Path, backend_version: str) -> str:
    """计算影响后端运行时产物的全部输入指纹，用于增量构建复用。"""
    h = hashlib.sha256()
    h.update(f"schema={MANIFEST_SCHEMA_VERSION}\n".encode())
    h.update(f"os={platform.system().lower()} arch={platform.machine().lower()}\n".encode())
    h.update(f"python_home={python_home.name}\n".encode())
    h.update(f"version={backend_version}\n".encode())

    files_to_hash: list[Path] = [
        Path(__file__).resolve(),
        BACKEND_DIR / "pyproject.toml",
        BACKEND_DIR / "uv.lock",
        *_runtime_sources().values(),
    ]

    for path in files_to_hash:
        if not path.is_file():
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")

    return h.hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _is_cached_bundle_valid(fingerprint: str) -> bool:
    archive_path = RESOURCES_DIR / ARCHIVE_NAME
    manifest_path = RESOURCES_DIR / MANIFEST_NAME
    if not archive_path.is_file() or not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        return False
    if manifest.get("source_fingerprint") != fingerprint:
        return False
    expected_sha = manifest.get("sha256")
    if not isinstance(expected_sha, str) or len(expected_sha) != 64:
        return False
    return _sha256_file(archive_path) == expected_sha


def _guard_windows_socket_shutdown(lib_dir: Path) -> None:
    """仅在随包的 Windows 标准库副本中补回 CPython gh-160429 的关闭保护。

    对端在关闭过程中重置连接会中断后续 close 和服务器解绑，使服务没有在途任务仍等待超时。
    上游已保护的版本不匹配旧代码，保持原样。保留其余异常和实际请求失败。
    https://github.com/python/cpython/pull/160909
    """
    module = lib_dir / "asyncio" / "proactor_events.py"
    raw = module.read_bytes()
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    shutdown = b"                self._sock.shutdown(socket.SHUT_RDWR)"
    before = newline.join((
        b"            if hasattr(self._sock, 'shutdown') and self._sock.fileno() != -1:",
        shutdown,
        b"            self._sock.close()",
    ))
    if before not in raw:
        return
    if raw.count(before) != 1:
        raise RuntimeError("随包 Python 关闭逻辑出现多个匹配点，请检查运行时版本")
    guarded = newline.join((
        b"                try:",
        b"    " + shutdown,
        b"                except ConnectionResetError:",
        b"                    pass",
    ))
    updated = raw.replace(before, before.replace(shutdown, guarded))
    compile(updated, str(module), "exec")
    # 替换暂存文件，避免原地写入可能存在的硬链接。
    with tempfile.NamedTemporaryFile(dir=module.parent, delete=False) as temp:
        temp.write(updated)
    Path(temp.name).replace(module)
    print("[bundle-backend] 已为 Windows 运行时应用 CPython gh-160429 关闭保护", flush=True)


def _copy_pruned_python(python_home: Path, dst_runtime: Path) -> Path:
    """将独立 Python 运行时拷贝至 staging 目录并剔除无用 GUI/开发头文件。"""
    dst_runtime.mkdir(parents=True, exist_ok=True)

    for item in python_home.iterdir():
        name = item.name
        if name in _PRUNE_PYTHON_TOP_DIRS or name == "__pycache__":
            continue
        target = dst_runtime / name
        if item.is_dir():
            shutil.copytree(
                item,
                target,
                symlinks=False,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.pdb"),
            )
        elif item.is_file():
            shutil.copy2(item, target)

    if _is_windows():
        lib_dir = dst_runtime / "Lib"
        dlls_dir = dst_runtime / "DLLs"
        if dlls_dir.is_dir():
            for p in dlls_dir.iterdir():
                lower = p.name.lower()
                if lower.startswith(("tcl", "tk", "_tkinter")):
                    if p.is_dir():
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink(missing_ok=True)
        _guard_windows_socket_shutdown(lib_dir)
        python_exe = dst_runtime / "python.exe"
    else:
        py_lib_candidates = sorted((dst_runtime / "lib").glob("python3.*"))
        if not py_lib_candidates:
            raise RuntimeError(f"未在 {dst_runtime / 'lib'} 下找到 python3.* 标准库目录")
        lib_dir = py_lib_candidates[0]
        python_exe = dst_runtime / "bin" / "python3"

    for prune_name in _PRUNE_STDLIB_DIRS:
        candidate = lib_dir / prune_name
        if candidate.is_dir():
            shutil.rmtree(candidate, ignore_errors=True)

    # 移除从 uv 受管 Python 复制来的 EXTERNALLY-MANAGED 标记（仅作用于本次打包的私有副本）
    (lib_dir / "EXTERNALLY-MANAGED").unlink(missing_ok=True)

    # 重置干净的 site-packages，避免混入宿主机全局/开发包
    site_packages = lib_dir / "site-packages"
    if site_packages.exists():
        shutil.rmtree(site_packages)
    site_packages.mkdir(parents=True, exist_ok=True)

    if not python_exe.is_file():
        raise RuntimeError(f"便携 Python 入口缺失: {python_exe}")
    return python_exe


def _install_backend_into_runtime(uv_bin: str, python_exe: Path, work_dir: Path) -> None:
    """按 uv.lock 安装纯生产依赖，并以正式 wheel 形态安装 alphapulse-backend（含内置插件）。"""
    req_file = work_dir / "requirements.prod.txt"
    wheel_dir = work_dir / "wheels"
    wheel_dir.mkdir(parents=True, exist_ok=True)

    print("[bundle-backend] 导出锁定生产依赖清单（不含开发依赖）...", flush=True)
    _run(
        [
            uv_bin,
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            "--output-file",
            str(req_file),
        ],
        cwd=BACKEND_DIR,
    )

    print("[bundle-backend] 安装生产依赖至独立 Python 运行时...", flush=True)
    _run(
        [
            uv_bin,
            "pip",
            "install",
            "--system",
            "--break-system-packages",
            "--python",
            str(python_exe),
            "--no-compile",
            "--require-hashes",
            "-r",
            str(req_file),
        ],
        cwd=BACKEND_DIR,
    )

    print("[bundle-backend] 构建并安装 alphapulse-backend 正式 wheel（含经清单核验的官方插件）...", flush=True)
    _run(
        [uv_bin, "build", "--wheel", "--out-dir", str(wheel_dir)],
        cwd=BACKEND_DIR,
    )
    if not any(wheel_dir.glob("alphapulse_backend-*.whl")):
        raise RuntimeError(f"未找到构建生成的 alphapulse_backend wheel（目录：{wheel_dir}）")

    _run(
        [
            uv_bin,
            "pip",
            "install",
            "--system",
            "--break-system-packages",
            "--python",
            str(python_exe),
            "--no-deps",
            "--no-compile",
            # 固定路径下的同版本 wheel 可能命中上次构建缓存，仅对项目包禁用复用。
            "--no-cache",
            # 仅从本次构建目录解析版本，避免把本地 wheel 路径写入 direct_url.json。
            "--no-index",
            "--find-links",
            str(wheel_dir),
            f"alphapulse-backend=={_read_backend_version()}",
        ],
        cwd=BACKEND_DIR,
    )


def _normalize_tokenizer_tables(site_packages: Path) -> None:
    """仅在暂存运行时将 LiteLLM 附带的 BPE 词表还原为原始 LF，避免首次请求联网重取。"""
    cache = site_packages / "litellm" / "litellm_core_utils" / "tokenizers"
    for table in cache.iterdir():
        if not table.is_file() or len(table.name) != 40 or not all(c in "0123456789abcdef" for c in table.name):
            continue
        raw = table.read_bytes()
        if b"\r\n" not in raw:
            continue
        # uv 可能将运行时文件与安装缓存硬链接。替换目录项，不在原文件上重写。
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temp:
            temp.write(raw.replace(b"\r\n", b"\n"))
        Path(temp.name).replace(table)


def _prune_and_verify_relocatability(runtime_dir: Path, python_exe: Path) -> None:
    """清理不可重定位脚本、静态桩与第三方测试目录，断言无 editable 钩子，并预编译启动核心包字节码。"""
    # 移除 pip 安装生成的 Scripts/alphapulse.exe（桌面端直接调用 python -m app.cli，避免硬编码路径）
    scripts_dir = runtime_dir / "Scripts"
    if scripts_dir.is_dir():
        shutil.rmtree(scripts_dir, ignore_errors=True)

    site_packages = (
        runtime_dir / "Lib" / "site-packages"
        if _is_windows()
        else next((runtime_dir / "lib").glob("python3.*")) / "site-packages"
    )

    _verify_runtime_sources(site_packages / "app")
    _normalize_tokenizer_tables(site_packages)
    repo_str = str(REPO_ROOT).lower()
    for root, dirs, files in os.walk(runtime_dir, topdown=True):
        root_path = Path(root)
        # 剔除所有 __pycache__（稍后仅对启动核心包精准预编译）
        if "__pycache__" in dirs:
            shutil.rmtree(root_path / "__pycache__", ignore_errors=True)
            dirs.remove("__pycache__")

        # 剔除第三方库中的 test/tests/testing 测试目录（跳过 app 自身）
        if root_path.is_relative_to(site_packages):
            rel_parts = root_path.relative_to(site_packages).parts
            in_app = bool(rel_parts and rel_parts[0] == "app")
            if not in_app:
                for d in list(dirs):
                    if d.lower() in _PRUNE_THIRD_PARTY_TEST_DIRS:
                        shutil.rmtree(root_path / d, ignore_errors=True)
                        dirs.remove(d)

        for fname in files:
            fpath = root_path / fname
            lower = fname.lower()
            if lower.endswith(_PRUNE_SITE_SUFFIXES):
                fpath.unlink(missing_ok=True)
                continue
            if lower.endswith(".pth"):
                content = fpath.read_text(encoding="utf-8", errors="ignore").lower()
                if repo_str in content or "_editable_" in lower:
                    raise RuntimeError(f"检测到不可重定位的 editable 钩子文件: {fpath}")

    # 预编译启动高频核心包 .pyc（降低每次冷启动 AST 解析耗时，同时保持压缩包体积克制）
    print("[bundle-backend] 预编译启动核心模块字节码 (.pyc)...", flush=True)
    targets = [
        str((site_packages / pkg).relative_to(runtime_dir))
        for pkg in _PRECOMPILE_CORE_PACKAGES
        if (site_packages / pkg).exists()
    ]
    if targets:
        compile_code = (
            "import compileall, sys\n"
            "for p in sys.argv[1:]:\n"
            "    if not compileall.compile_dir(p, quiet=1, optimize=0, force=True):\n"
            "        raise SystemExit(1)\n"
        )
        # 只创建显式指定的相对路径字节码。编译器自身加载标准库时不能留下含构建机路径的缓存。
        _run([str(python_exe), "-B", "-c", compile_code, *targets], cwd=runtime_dir)


def _smoke_test_runtime(python_exe: Path, runtime_dir: Path) -> None:
    """在完全隔离环境中对打包后的独立运行时执行关键模块、应用装配与插件冒烟验证。"""
    print("[bundle-backend] 执行隔离环境冒烟自检...", flush=True)
    with tempfile.TemporaryDirectory(prefix="alphapulse-smoke-") as tmp_home:
        smoke_env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith("ALPHAPULSE_") and k.upper() not in {
                "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV",
                "CUSTOM_TIKTOKEN_CACHE_DIR", "TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR",
            }
        }
        smoke_env.update(
            {
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUTF8": "1",
                "LITELLM_LOCAL_MODEL_COST_MAP": "True",
                "ALPHAPULSE_AUTO_SYNC_ENABLED": "false",
                "ALPHAPULSE_V1_HOME_DIR": tmp_home,
                "ALPHAPULSE_V1_DATA_DIR": str(Path(tmp_home) / "data"),
                "ALPHAPULSE_V1_PLUGINS_DIR": str(Path(tmp_home) / "plugins"),
            }
        )
        check_code = r"""
import os, pathlib, sys
import tiktoken, tiktoken.load
from importlib.util import find_spec

# 先验证随包词表。禁止依赖开发机缓存或网络修复坏文件后误判为通过。
def reject_download(*args, **kwargs):
    raise RuntimeError("随包分词表缺失或未通过校验，禁止打包时下载替代文件")

tiktoken.load.read_file = reject_download
cache = pathlib.Path(find_spec("litellm").origin).parent / "litellm_core_utils" / "tokenizers"
assert cache.resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
os.environ["TIKTOKEN_CACHE_DIR"] = str(cache)
for name in ("cl100k_base", "o200k_base", "p50k_base"):
    encoder = tiktoken.get_encoding(name)
    assert encoder.decode(encoder.encode("AlphaPulse 行情")) == "AlphaPulse 行情"
print("TOKENIZERS_OFFLINE_OK")

import app, app.cli, app.main
import duckdb, polars, numpy, pandas, sqlalchemy, aiosqlite, asyncpg, httpx, litellm, akshare, baostock, apscheduler, cryptography, loguru, watchfiles, pypinyin, uvicorn
from app.core.config import get_settings
from app.core.bundled_plugins import BUNDLED
from app.core.plugin_manager import PluginManager

runtime_root = pathlib.Path(sys.argv[1]).resolve()
app_file = pathlib.Path(app.__file__).resolve()
assert app_file.is_relative_to(runtime_root), f"app 未从独立运行时加载: {app_file}"

settings = get_settings()
assert settings.env == "production" and not settings.debug, "内置后端默认应隐藏服务端异常明细"
assert settings.bundled_plugins_dir is not None and settings.bundled_plugins_dir.is_dir(), "缺少内置官方插件目录"
pm = PluginManager()
loaded = pm.discover_external_plugins(settings.plugins_dir, fallback_roots=(settings.bundled_plugins_dir,))
assert BUNDLED and loaded == len(BUNDLED), f"内置官方插件加载数量异常: {loaded}, errors={pm.get_load_errors()}"
assert not pm.get_load_errors(), f"内置官方插件加载报错: {pm.get_load_errors()}"

fastapi_app = app.main.create_app()
assert app.__version__ == settings.app_version == fastapi_app.version == sys.argv[2], "随包版本不一致"
assert fastapi_app.title == "AlphaPulse API"
print(f"SMOKE_OK app={app_file} version={app.__version__} bundled_plugins={loaded}")
"""
        out = _run(
            [str(python_exe), "-c", check_code, str(runtime_dir), _read_backend_version()],
            cwd=Path(tmp_home),
            env=smoke_env,
        )
        print(f"[bundle-backend] {out}", flush=True)


def _pack_archive(runtime_dir: Path, archive_path: Path, compress_level: int) -> tuple[int, int]:
    """将独立运行时目录打成 PAX 格式 .tar.gz（完整支持长路径与 UTF-8，且无符号链接）。"""
    print(f"[bundle-backend] 正在压缩生成 {archive_path.name} (gzip level={compress_level})...", flush=True)
    tmp_archive = archive_path.with_suffix(".gz.tmp")
    file_count = 0
    uncompressed_bytes = 0
    build_paths = (str(runtime_dir).encode(), runtime_dir.as_posix().encode())

    with tarfile.open(
        tmp_archive,
        mode="w:gz",
        format=tarfile.PAX_FORMAT,
        compresslevel=compress_level,
        dereference=True,
    ) as tf:
        for root, dirs, files in os.walk(runtime_dir):
            dirs.sort()
            files.sort()
            root_path = Path(root)
            for fname in files:
                fpath = root_path / fname
                rel = fpath.relative_to(runtime_dir).as_posix()
                if fpath.suffix == ".pyc" or fname == "direct_url.json":
                    content = fpath.read_bytes()
                    if any(path in content for path in build_paths) or (
                        fname == "direct_url.json" and b"file:" in content
                    ):
                        raise RuntimeError(f"运行时残留构建机路径: {rel}")
                uncompressed_bytes += fpath.stat().st_size
                tf.add(fpath, arcname=rel, recursive=False)
                file_count += 1

    tmp_archive.replace(archive_path)
    return file_count, uncompressed_bytes


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 AlphaPulse 桌面端全量独立后端运行时归档")
    parser.add_argument("--force", action="store_true", help="忽略缓存指纹强制重新打包")
    parser.add_argument(
        "--compress-level",
        type=int,
        default=3,
        choices=range(1, 10),
        help="gzip 压缩级别（1 最快，3 平衡，9 最小，默认 3）",
    )
    args = parser.parse_args()

    uv_bin = shutil.which("uv")
    if not uv_bin:
        raise RuntimeError("未检测到 uv，请先安装 uv 后再打包。")

    python_home = _resolve_standalone_python_home()
    backend_version = _read_backend_version()
    fingerprint = _compute_source_fingerprint(python_home, backend_version)

    RESOURCES_DIR.mkdir(parents=True, exist_ok=True)
    if not args.force and _is_cached_bundle_valid(fingerprint):
        archive_mb = (RESOURCES_DIR / ARCHIVE_NAME).stat().st_size / (1024 * 1024)
        print(
            f"[bundle-backend] 后端源码与依赖未变化，复用已有独立运行时归档 "
            f"({ARCHIVE_NAME}, {archive_mb:.1f} MB)。",
            flush=True,
        )
        return 0

    print(f"[bundle-backend] 基准便携 Python: {python_home}", flush=True)
    if STAGE_ROOT.exists():
        shutil.rmtree(STAGE_ROOT)
    STAGE_ROOT.mkdir(parents=True, exist_ok=True)

    runtime_dir = STAGE_ROOT / "runtime"
    try:
        python_exe = _copy_pruned_python(python_home, runtime_dir)
        _install_backend_into_runtime(uv_bin, python_exe, STAGE_ROOT)
        _prune_and_verify_relocatability(runtime_dir, python_exe)
        _smoke_test_runtime(python_exe, runtime_dir)

        archive_path = RESOURCES_DIR / ARCHIVE_NAME
        file_count, uncompressed_bytes = _pack_archive(
            runtime_dir, archive_path, args.compress_level
        )
        archive_sha256 = _sha256_file(archive_path)
        archive_bytes = archive_path.stat().st_size

        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "app_version": backend_version,
            "os": "windows" if _is_windows() else platform.system().lower(),
            "arch": platform.machine().lower(),
            "archive": ARCHIVE_NAME,
            "python_relpath": "python.exe" if _is_windows() else "bin/python3",
            "sha256": archive_sha256,
            "archive_bytes": archive_bytes,
            "uncompressed_bytes": uncompressed_bytes,
            "file_count": file_count,
            "source_fingerprint": fingerprint,
        }
        manifest_path = RESOURCES_DIR / MANIFEST_NAME
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"[bundle-backend] 打包完成: {archive_path} "
            f"({archive_bytes / (1024 * 1024):.1f} MB / 解压后 {uncompressed_bytes / (1024 * 1024):.1f} MB / {file_count} 文件)",
            flush=True,
        )
    finally:
        # 清理庞大的临时 staging 目录，保持 target 整洁
        shutil.rmtree(STAGE_ROOT, ignore_errors=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
