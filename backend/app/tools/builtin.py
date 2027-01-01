"""只从领域操作目录装配内置工具。"""


def register_builtin_tools(registry):
    from app.operations import discover

    for spec in discover().values():
        registry.register(spec.tool())
