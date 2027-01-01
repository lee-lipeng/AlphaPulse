"""在 GitHub Windows 运行器上以普通桌面应用的中等完整性启动已安装客户端。"""

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path


def drop_to_medium_integrity():
    # 运行器以高完整性执行安装。WebView2 不接受高完整性宿主提供的调试环境变量。
    # 仅降低这个一次性子进程的完整性，安装与卸载进程、系统策略和注册表保持不变。
    class MandatoryLabel(ctypes.Structure):
        _fields_ = [("sid", wintypes.LPVOID), ("attributes", wintypes.DWORD)]

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    token_adjust_default = 0x0080
    token_integrity_level = 25
    se_group_integrity = 0x20
    token = wintypes.HANDLE()
    sid = wintypes.LPVOID()
    if not security.OpenProcessToken(
        wintypes.HANDLE(-1), token_adjust_default, ctypes.byref(token)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not security.ConvertStringSidToSidW("S-1-16-8192", ctypes.byref(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        label = MandatoryLabel(sid, se_group_integrity)
        size = ctypes.sizeof(label) + security.GetLengthSid(sid)
        if not security.SetTokenInformation(
            token, token_integrity_level, ctypes.byref(label), size
        ):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if sid:
            kernel.LocalFree(sid)
        kernel.CloseHandle(token)


if __name__ == "__main__":
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit("仅限 GitHub Actions")
    drop_to_medium_integrity()
    exe = Path(sys.argv[1]).resolve(strict=True)
    if exe.name != "alphapulse-desktop.exe":
        raise SystemExit("只允许启动 AlphaPulse 桌面端")
    sys.exit(subprocess.call([exe], cwd=exe.parent))
