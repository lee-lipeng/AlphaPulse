"""校验固定研究输入。仅显式传 --fetch 才访问公开源和已经授权的同花顺数据服务。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os

import httpx
from prepare import PIT_HASH, ROOT, early_benchmark
from valuation import HASH as VALUE_HASH

EARLY_REPO = "feilongfl/stock_tushare_daily"
REVISION = "25f9f4c0ec9413488f772a21e1720ec73aadc21c"
PUBLIC = {
    "ashare_pit.duckdb": (
        "https://github.com/noblechang/a-share-data/releases/download/FREE_DATA_v0/ashare_pit.duckdb",
        PIT_HASH,
    ),
    "valuations.csv": (
        "https://huggingface.co/datasets/ellendan/a-share-prices/resolve/c74a2d70361e8cae2a9093e1e293e31e6c421d62/all-prices.csv",
        VALUE_HASH,
    ),
}
DUMPS = {
    "daily-k": "9c7b1f88e19c930f5814596714a2478efac504a9f708a9784a0d40734b555de0",
    "adjustment-factors": "b9bc5718221b8a183d4467d566002cd53890c4d4ddea06365b4da8c38ba65137",
}
INDEX = {
    "000300.before": ("20041231", "20091231", "cf450bf9c3a9ffd3"),
    "000300.early": ("20091231", "20161230", "3d0355c9148269b2"),
    "000300.csi": ("20161230", "20261231", "f7cfdd07341e12ff"),
    "000905.early": ("20091231", "20161230", "0b32c23d998807c1"),
    "000905.csi": ("20161230", "20261231", "9161db90f24a625c"),
    "000852.early": ("20091231", "20161230", "047f43c0c9db78a1"),
    "000852.csi": ("20161230", "20261231", "81542213eda5093c"),
}


def download_client():
    try:
        return httpx.Client(timeout=90)
    except ImportError:
        # 部分环境同时提供 HTTPS 代理和需要额外依赖的 SOCKS 全局代理。
        # 研究下载只请求 HTTPS，沿用已配置的 HTTPS 代理即可。
        proxy = os.getenv("https_proxy") or os.getenv("HTTPS_PROXY", "")
        if not proxy.startswith(("http://", "https://")):
            raise
        return httpx.Client(timeout=90, proxy=proxy)


def verify(client, path, url, checksum):
    if not path.exists() and client is None:
        raise FileNotFoundError(path)
    download = not path.exists()
    reading = path.with_suffix(path.suffix + ".incoming") if download else path
    if download:
        if not url or not url.startswith("https://"):
            raise ValueError("下载地址无效")
        try:
            with client.stream("GET", url, follow_redirects=True) as response:
                response.raise_for_status()
                with reading.open("wb") as output:
                    for part in response.iter_bytes(chunk_size=1024 * 1024):
                        output.write(part)
        except httpx.HTTPError:
            raise RuntimeError(f"{path.name} 传输失败，可重新执行") from None
    with reading.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != checksum:
            raise ValueError(f"{path.name} 与本轮研究快照不一致，不与原样本混用")
    if download:
        reading.rename(path)


def indices(client):
    for name, (first, last, expected) in INDEX.items():
        path = ROOT / (name + ".json")
        if not path.exists() and client is not None:
            response = client.get(
                "https://www.csindex.com.cn/csindex-home/perf/index-perf",
                params={"indexCode": name[:6], "startDate": first, "endDate": last},
            )
            response.raise_for_status()
            rows = response.json()["data"]
        else:
            rows = json.loads(path.read_text(encoding="utf8"))
        prices = [(i["tradeDate"], i["open"], i["close"]) for i in rows]
        signature = hashlib.sha256(json.dumps(prices, separators=(",", ":")).encode()).hexdigest()
        if not signature.startswith(expected) or any(i["indexCode"] != name[:6] for i in rows):
            raise ValueError(f"{name} 日期、开盘或收盘数据变化")
        if not path.exists():
            path.write_text(json.dumps(rows), encoding="utf8")


def early_files(client):
    manifest = ROOT / "early_meta.json"
    if not manifest.exists() and client is not None:
        r = client.get(
            f"https://huggingface.co/api/datasets/{EARLY_REPO}/revision/{REVISION}",
            params={"blobs": "true"},
        )
        r.raise_for_status()
        m = r.json()
        selected = {
            x["rfilename"]: x
            for x in m["siblings"]
            if "20050104" <= x["rfilename"][:8] <= "20091231"
        }
        if m["sha"] != REVISION or len(selected) != 1215:
            raise ValueError("早期日线索引异常")
        manifest.write_text(json.dumps({"sha": REVISION, "files": selected}), encoding="utf8")
    info = json.loads(manifest.read_text(encoding="utf8"))
    if info["sha"] != REVISION:
        raise ValueError("早期日线索引版本不符")
    out = ROOT / "before_files"
    if client is not None:
        out.mkdir(exist_ok=True)
    for day in early_benchmark()["trade_date"]:
        filename = day.replace("-", "") + ".parquet"
        url = f"https://huggingface.co/datasets/{EARLY_REPO}/resolve/{REVISION}/{filename}"
        verify(client, out / filename, url, info["files"][filename]["lfs"]["sha256"])


def check(client):
    indices(client)
    print("指数日期和开收盘核对完成", flush=True)
    for name, (url, expected) in PUBLIC.items():
        verify(client, ROOT / name, url, expected)
        print(name, "通过", flush=True)
    early_files(client)
    print("早期逐日行情通过", flush=True)
    for kind, digest in DUMPS.items():
        path = ROOT / (kind + ".parquet")
        url = None
        if not path.exists() and client is not None:
            key = os.getenv("HITHINK_FINANCE_API_KEY")
            if not key:
                raise ValueError(f"未配置同花顺数据权限，请提供已有的 {path.name} 快照")
            response = client.get(
                f"https://fuyao.aicubes.cn/api/dump/market-dumps/{kind}/download-url",
                headers={"X-api-key": key},
            )
            response.raise_for_status()
            obj = response.json()
            if obj.get("code") != 0:
                raise ValueError(f"未获得 {kind} 下载地址")
            url = obj["data"]["presigned_url"]
        verify(client, path, url, digest)
        print(kind, "通过", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", help="下载缺失的研究文件，已有文件只校验")
    if parser.parse_args().fetch:
        ROOT.mkdir(exist_ok=True, parents=True)
        with download_client() as client:
            check(client)
    else:
        check(None)
