"""验证桌面版首次请求不依赖词表下载，也不会在事件循环内导入模型库。"""

import asyncio
import runpy
import threading
from pathlib import Path

import pytest

from app.ai import gateway


@pytest.mark.asyncio
async def test_first_model_load_runs_once_in_worker_and_can_retry(monkeypatch):
    calls = []
    client = object()
    loop_thread = threading.get_ident()

    def load():
        calls.append(threading.get_ident())
        if len(calls) == 1:
            raise RuntimeError("首次初始化失败")
        return client

    monkeypatch.setattr(gateway, "_get_litellm", load)
    service = gateway.LLMGatewayService(None)
    with pytest.raises(RuntimeError, match="首次初始化失败"):
        await service._load_client()
    results = await asyncio.gather(*(service._load_client() for _ in range(10)))
    assert all(x is client for x in results)
    assert len(calls) == 2 and loop_thread not in calls


def test_packaging_normalizes_only_staged_bpe_tables(tmp_path):
    bundle = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts" / "bundle-backend.py"))
    cache = tmp_path / "litellm" / "litellm_core_utils" / "tokenizers"
    cache.mkdir(parents=True)
    source = tmp_path / "wheel"
    source.write_bytes(b"IQ== 0\r\nIg== 1\r\n")
    table = cache / ("a" * 40)
    table.hardlink_to(source)
    extra = cache / "readme.txt"
    extra.write_bytes(source.read_bytes())
    normalize = bundle["_normalize_tokenizer_tables"]
    normalize(tmp_path)
    assert table.read_bytes() == b"IQ== 0\nIg== 1\n"
    assert source.read_bytes() == extra.read_bytes() == b"IQ== 0\r\nIg== 1\r\n"
    unchanged = tmp_path / "snapshot"
    unchanged.hardlink_to(table)
    normalize(tmp_path)
    assert table.samefile(unchanged)
