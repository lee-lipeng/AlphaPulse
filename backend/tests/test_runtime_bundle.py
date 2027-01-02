"""桌面运行时的独立分发检查及 Windows 连接关闭保护。"""

import runpy
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_runtime_rejects_stale_backend_and_bundled_plugins(tmp_path, monkeypatch):
    bundle = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "bundle-backend.py"))
    verify = bundle["_verify_runtime_sources"]
    backend, plugins = tmp_path / "backend", tmp_path / "plugins"
    monkeypatch.setitem(verify.__globals__, "BACKEND_DIR", backend)
    monkeypatch.setitem(verify.__globals__, "PLUGINS_DIR", plugins)
    (backend / "app").mkdir(parents=True)
    plugins.mkdir()
    (backend / "app" / "main.py").write_bytes(b"new")
    (plugins / "demo.py").write_bytes(b"new")
    app = tmp_path / "runtime" / "app"
    (app / "_bundled_plugins").mkdir(parents=True)
    (app / "main.py").write_bytes(b"new")
    with pytest.raises(RuntimeError, match="清单不一致.*demo"):
        verify(app)
    plugin = app / "_bundled_plugins" / "demo.py"
    plugin.write_bytes(b"old")
    with pytest.raises(RuntimeError, match="内容不一致.*demo"):
        verify(app)
    plugin.write_bytes(b"new")
    verify(app)
    (app / "obsolete.py").write_bytes(b"old")
    with pytest.raises(RuntimeError, match="清单不一致.*obsolete"):
        verify(app)


@pytest.mark.parametrize("name", ["compileall.pyc", "direct_url.json"])
def test_runtime_archive_rejects_build_paths(tmp_path, name):
    bundle = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "bundle-backend.py"))
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    source = runtime / name
    source.write_bytes(str(runtime).encode() if name.endswith(".pyc") else b'{"url":"file:///build/app.whl"}')
    archive = tmp_path / "backend-runtime.tar.gz"
    archive.write_bytes(b"previous")
    with pytest.raises(RuntimeError, match="构建机路径"):
        bundle["_pack_archive"](runtime, archive, 1)
    assert archive.read_bytes() == b"previous"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_staged_server_closes_and_detaches_even_after_peer_reset(tmp_path, newline):
    bundle = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "bundle-backend.py"))
    guard = bundle["_guard_windows_socket_shutdown"]
    module = tmp_path / "Lib" / "asyncio" / "proactor_events.py"
    module.parent.mkdir(parents=True)
    # 单独复现 CPython 3.12 的关闭顺序，非 Windows 环境也可验证阶段和异常范围。
    source = tmp_path / "original.py"
    source.write_text(
        """import socket
class Transport:
    def close(self):
        try:
            self._protocol.connection_lost(None)
        finally:
            if hasattr(self._sock, 'shutdown') and self._sock.fileno() != -1:
                self._sock.shutdown(socket.SHUT_RDWR)
            self._sock.close()
            self._server._detach()
""", encoding="utf-8", newline=newline,
    )
    module.hardlink_to(source)
    original = source.read_bytes()
    guard(tmp_path / "Lib")
    staged = module.read_bytes()
    assert original == source.read_bytes() and staged != original
    assert staged.count(b"\r\n") == (staged.count(b"\n") if newline == "\r\n" else 0)
    guard(tmp_path / "Lib")
    assert module.read_bytes() == staged
    close = runpy.run_path(str(module))["Transport"].close
    transport = SimpleNamespace(_sock=Mock(), _server=Mock(), _protocol=Mock())
    transport._sock.shutdown.side_effect = ConnectionResetError()
    close(transport)
    transport._sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
    transport._sock.close.assert_called_once_with()
    transport._server._detach.assert_called_once_with()
    transport._sock.shutdown.side_effect = OSError("其他错误")
    with pytest.raises(OSError, match="其他错误"):
        close(transport)
    transport._sock.shutdown.side_effect = None
    transport._protocol.connection_lost.side_effect = ConnectionResetError("协议错误")
    with pytest.raises(ConnectionResetError, match="协议错误"):
        close(transport)
