"""在专用进程中复用 Baostock 同步会话。SDK 自带的全局连接和阻塞接收不能跨请求并发。"""

from __future__ import annotations

import json
import sys
from contextlib import redirect_stdout
from typing import Any, BinaryIO


def serve(client: Any, requests: BinaryIO, responses: BinaryIO) -> None:
    """管道只传日线查询参数和原始行情行。父进程关闭写端后正常登出。"""
    logged_in = False
    access_denied = False
    try:
        for line in requests:
            try:
                if not logged_in:
                    status = client.login()
                    if status.error_code != "0":
                        from baostock.common.contants import (
                            BSERR_ACCESS_INSUFFICIENCE,
                            BSERR_BLACKLIST_USER,
                        )

                        access_denied = status.error_code in (
                            BSERR_BLACKLIST_USER, BSERR_ACCESS_INSUFFICIENCE,
                        )
                        raise RuntimeError(f"Baostock 登录失败 ({status.error_code}): {status.error_msg}")
                    logged_in = True
                result = client.query_history_k_data_plus(**json.loads(line))
                if result.error_code != "0":
                    raise RuntimeError(f"Baostock 查询失败: {result.error_msg}")
                rows = []
                while result.next():
                    rows.append(result.get_row_data())
                if result.error_code != "0":
                    raise RuntimeError(f"Baostock 分页失败: {result.error_msg}")
                payload = {"rows": rows}
            except Exception as exc:
                # 异常后不再复用游标，账号被拒时由父进程暂停后续登录。
                error = {"error": str(exc), "access_denied": access_denied}
                responses.write(json.dumps(error).encode() + b"\n")
                responses.flush()
                return
            responses.write(json.dumps(payload).encode() + b"\n")
            responses.flush()
    finally:
        if logged_in:
            client.logout()


if __name__ == "__main__":
    output = sys.stdout.buffer
    # SDK 的登录提示等打印不能混入管道返回值。
    with redirect_stdout(sys.stderr):
        import baostock

        serve(baostock, sys.stdin.buffer, output)
