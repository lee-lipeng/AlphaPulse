"""进程退出时由操作系统释放数据目录占用，保留锁文件避免并发替换。"""

import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def primary_instance(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".primary.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("无法独占数据目录，请检查权限或正在运行的主服务") from exc
        yield
