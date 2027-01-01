"""在独立的 GitHub Windows 运行器上验收发布附件或同一工作流构建的候选包。"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

SUFFIXES = {"nsis": "x64-setup.exe", "msi": "x64_zh-CN.msi"}
CHECKSUMS = "SHA256SUMS.txt"


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def check_package(folder: Path, name: str, version: str, release: dict | None = None) -> None:
    package = folder / name
    digest = sha256(package)
    if release is not None:
        assets = {asset["name"]: asset for asset in release["assets"]}
        for filename, actual in ((CHECKSUMS, sha256(folder / CHECKSUMS)), (name, digest)):
            asset = assets[filename]
            if (
                asset["state"] != "uploaded"
                or (folder / filename).stat().st_size != asset["size"]
                or asset["digest"] != f"sha256:{actual}"
            ):
                raise ValueError(f"GitHub 附件大小或摘要不符 {filename}")
    checks = (folder / CHECKSUMS).read_text(encoding="utf-8-sig").splitlines()
    hashes = [line.split()[0] for line in checks if line.split()[1:] == [name]]
    if hashes != [digest]:
        raise ValueError("校验文件中需有且仅有一条匹配安装包的 SHA-256")
    report = {
        "source": "release" if release is not None else "build",
        "version": version,
        "package": name,
        "sha256": digest,
        "bytes": package.stat().st_size,
        "workflow_commit": os.environ["GITHUB_SHA"],
    }
    if release is not None:
        report.update(release=release["tag_name"], release_id=release["id"])
    print(f"Verified {name} {digest}")
    (folder / "evidence" / "release.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )


def candidate(folder: Path, kind: str) -> None:
    if sha256(folder / CHECKSUMS) != os.environ["CHECKSUM_DIGEST"].lower():
        raise ValueError("候选包校验清单与构建任务输出不符")
    config = Path(__file__).resolve().parents[2] / "desktop" / "src-tauri" / "tauri.conf.json"
    version = json.loads(config.read_bytes())["version"]
    name = f"AlphaPulse_{version}_{SUFFIXES[kind]}"
    (folder / kind / name).rename(folder / name)
    check_package(folder, name, version)


def download(folder: Path, kind: str, tag: str) -> None:
    repo = os.environ["GITHUB_REPOSITORY"]
    if tag and not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("仅接受正式版标签 vX.Y.Z")
    endpoint = f"tags/{tag}" if tag else "latest"
    release = json.loads(
        subprocess.check_output(["gh", "api", f"repos/{repo}/releases/{endpoint}"])
    )
    version = release["tag_name"]
    if (
        release["draft"]
        or release["prerelease"]
        or (tag and tag != version)
        or not re.fullmatch(r"v\d+\.\d+\.\d+", version)
    ):
        raise ValueError("所选版本不是已发布的正式版")
    name = f"AlphaPulse_{version[1:]}_{SUFFIXES[kind]}"
    subprocess.run(
        [
            "gh",
            "release",
            "download",
            version,
            "--repo",
            repo,
            "--dir",
            str(folder),
            "--pattern",
            name,
            "--pattern",
            CHECKSUMS,
        ],
        check=True,
        timeout=300,
    )

    check_package(folder, name, version[1:], release)


def registered_versions() -> set[str]:
    import winreg

    versions = set()
    uninstall = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view) as root:
                    for index in range(winreg.QueryInfoKey(root)[0]):
                        try:
                            with winreg.OpenKey(root, winreg.EnumKey(root, index)) as entry:
                                if winreg.QueryValueEx(entry, "DisplayName")[0] == "AlphaPulse":
                                    versions.add(winreg.QueryValueEx(entry, "DisplayVersion")[0])
                        except FileNotFoundError:
                            continue
            except FileNotFoundError:
                continue
    return versions


def check_runtime(directory: Path, version: str) -> Path:
    exe = directory / "alphapulse-desktop.exe"
    resources = directory / "resources"
    manifest = json.loads((resources / "backend-runtime.manifest.json").read_bytes())
    runtime = directory / "runtime"
    if (
        not exe.is_file()
        or manifest["app_version"] != version
        or manifest["os"] != "windows"
        or manifest["arch"] != "amd64"
        or not (runtime / "python.exe").is_file()
        or (runtime / ".ready").read_text().strip() != manifest["sha256"]
        or (resources / manifest["archive"]).exists()
    ):
        raise RuntimeError("安装阶段未正确部署并清理内置运行时")
    print(f"Installed runtime {manifest['app_version']} {manifest['sha256']}", flush=True)
    return exe


def verify(folder: Path, kind: str) -> None:
    from webview import exercise

    evidence = folder / "evidence"
    release = json.loads((evidence / "release.json").read_bytes())
    version = release["version"]
    package = folder / f"AlphaPulse_{version}_{SUFFIXES[kind]}"
    if not package.is_file() or package.name != release["package"]:
        raise RuntimeError("安装包与校验记录不匹配")
    base = "ProgramFiles" if kind == "msi" else "LOCALAPPDATA"
    directory = Path(os.environ[base]) / "AlphaPulse"
    if directory.exists() or registered_versions():
        raise RuntimeError("要求使用未安装 AlphaPulse 的全新运行器")
    if kind == "msi":
        install = ["msiexec.exe", "/i", package, "/qn", "/norestart"]
        uninstall = ["msiexec.exe", "/x", package, "/qn", "/norestart"]
    else:
        install = [package, "/S"]
        uninstall = [directory / "uninstall.exe", "/S"]

    results = {}
    start = time.monotonic()

    def record(name, value=True):
        results[name] = value
        print(f"PASS {name} {value}", flush=True)
        (evidence / "results.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print(f"Installing {package.name}", flush=True)
    subprocess.run(install, check=True, timeout=360)
    try:
        if not registered_versions().intersection({version, version + ".0"}):
            raise RuntimeError("Windows 卸载注册项缺失或版本不符")
        exe = check_runtime(directory, version)
        record("install_seconds", round(time.monotonic() - start, 2))
        exercise(exe, version, evidence, record)
    finally:
        # NSIS 会派生临时卸载器，原进程退出后仍须等待文件和注册项实际消失。
        start = time.monotonic()
        subprocess.run(uninstall, check=True, timeout=300)
        while directory.exists() or registered_versions():
            if time.monotonic() - start > 180:
                leftovers = (
                    [item.name for item in directory.iterdir()] if directory.exists() else []
                )
                raise RuntimeError(f"卸载后仍有残留 {leftovers} {registered_versions()}")
            time.sleep(1)
        record("uninstall_seconds", round(time.monotonic() - start, 2))
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as out:
        print(f"### {package.name}\n\nSHA-256 `{release['sha256']}`\n", file=out)
        print("| 验证项 | 实测值 |\n| --- | --- |", file=out)
        for key, value in results.items():
            print(f"| {key} | {value} |", file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["download", "candidate", "verify"])
    parser.add_argument("kind", choices=list(SUFFIXES))
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_OS") != "Windows":
        raise SystemExit("仅支持 GitHub Actions 全新 Windows 运行器")
    folder = Path(os.environ["RUNNER_TEMP"]) / "desktop-release"
    if args.action != "verify":
        (folder / "evidence").mkdir(parents=True)
    if args.action == "download":
        download(folder, args.kind, os.getenv("RELEASE_TAG", "").strip())
    elif args.action == "candidate":
        candidate(folder, args.kind)
    else:
        verify(folder, args.kind)


if __name__ == "__main__":
    main()
