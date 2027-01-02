# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""从仓库根目录的 VERSION 同步应用版本，保留依赖版本和文件原有格式。"""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _render(path: Path, text: str, version: str) -> bytes:
    if path.suffix == ".json":
        parse = json.loads
        expected = parse(text)
        targets = [expected]
        if path.name == "package-lock.json":
            targets.append(expected["packages"][""])
        pattern = r'("version"\s*:\s*")[^"]+"'
    else:
        parse = tomllib.loads
        expected = parse(text)
        # 锁文件包含所有依赖，只匹配对应清单声明的项目包。
        if path.suffix == ".lock":
            manifest = path.with_name("pyproject.toml" if path.name == "uv.lock" else "Cargo.toml")
            project = parse(manifest.read_text(encoding="utf-8"))
            name = project["project" if path.name == "uv.lock" else "package"]["name"]
            targets = [p for p in expected["package"] if p["name"] == name]
            if len(targets) != 1:
                raise ValueError(f"{path} 中找不到唯一的 {name} 项目包")
        else:
            targets = [expected["project" if path.name == "pyproject.toml" else "package"]]
            name = targets[0]["name"]
        pattern = rf'(?m)(^name\s*=\s*"{re.escape(name)}"\s+version\s*=\s*")[^"]+"'

    for target in targets:
        target["version"] = version
    # 保留原缩进和换行。解析后对比整个文档，格式变化时拒绝误改依赖。
    updated = re.sub(pattern, rf'\g<1>{version}"', text, count=len(targets))
    if parse(updated) != expected:
        raise ValueError(f"{path} 的清单格式已改变，无法安全更新应用版本")
    return updated.encode("utf-8")


def sync(root: Path, *, check: bool = False) -> tuple[str, list[Path]]:
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError("VERSION 应为三段数字，例如 1.0.1，不带 v 前缀")
    files = [
        "backend/pyproject.toml", "backend/uv.lock",
        "desktop/src-tauri/Cargo.toml", "desktop/src-tauri/Cargo.lock",
        "desktop/src-tauri/tauri.conf.json",
        "desktop/package.json", "desktop/package-lock.json",
        "frontend/package.json", "frontend/package-lock.json",
    ]
    # 先检查全部清单，任一文件缺失或格式不符时不写入其他文件。
    changes = {}
    for filename in files:
        path = root / filename
        original = path.read_bytes()
        data = _render(path, original.decode("utf-8"), version)
        if data != original:
            changes[path] = data
    if not check:
        for path, data in changes.items():
            path.write_bytes(data)
    return version, list(changes)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查版本一致性，不修改文件")
    args = parser.parse_args()
    try:
        version, changed = sync(ROOT, check=args.check)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"版本同步失败：{exc}", file=sys.stderr)
        return 1
    if args.check and changed:
        print("请运行 uv run --python 3.12 scripts/sync-version.py 同步以下文件：", file=sys.stderr)
        for path in changed:
            print(path.relative_to(ROOT), file=sys.stderr)
        return 1
    print(f"AlphaPulse {version}，版本一致" if not changed else f"AlphaPulse {version}，已同步 {len(changed)} 个文件")
    return 0


if __name__ == "__main__":
    # Windows 英文环境的管道默认使用 CP1252，输出中文时也要让构建工具收到完整结果。
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
