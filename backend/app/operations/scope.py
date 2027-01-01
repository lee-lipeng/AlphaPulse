"""观察性查询不产生业务记录。"""

from contextvars import ContextVar

observing = ContextVar("observing", default=False)


# 仅在已批准的本地事务中复用同一个数据库会话。
unit_of_work = ContextVar("unit_of_work", default=None)

public_only = ContextVar("public_only", default=False)
assistant_job = ContextVar("assistant_job", default=False)


def lake_write(fn):
    """对写入做最后一道检查，即便入口绕过业务层的同步判断也不能落库。"""
    from functools import wraps

    @wraps(fn)
    def write(*args, **kwargs):
        if observing.get():
            raise RuntimeError("查询不能写入数据湖")
        return fn(*args, **kwargs)

    return write
