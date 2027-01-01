"""在本机隔离实例核验行情原文、页面结果引用和真实模型回读。会消耗已配置的模型额度。"""

import argparse
import asyncio
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx

CN = timezone(timedelta(hours=8))
LIVE_SESSIONS = {"morning", "afternoon", "closing_auction"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def tencent_values(response, symbol):
    response.raise_for_status()
    fields = response.content.decode("gbk").split('"')[1].split("~")
    require(fields[2] == symbol[:6], "行情原文返回了其他证券")
    stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=CN)
    return stamp, tuple(Decimal(fields[i]) for i in (3, 4, 5))


async def matched_quote(api, symbol, require_live):
    # 上游与页面可能相差一个刷新周期，只有同一证券同一秒才能逐项比值。
    raw_url = "https://qt.gtimg.cn/q=" + symbol[-2:].lower() + symbol[:6]
    history = {}
    async with httpx.AsyncClient(trust_env=False, timeout=10) as external:
        for attempt in range(8):
            if attempt:
                await asyncio.sleep(1)
            local, raw = await asyncio.gather(
                api.get("/api/v1/market/quotes", params={"symbols": symbol}),
                external.get(raw_url),
            )
            local.raise_for_status()
            stamp, values = tencent_values(raw, symbol)
            history[stamp] = values
            data = local.json()
            ref = local.headers.get("x-ap-result")
            require(ref and len(data["items"]) == 1, "页面结果引用或行情缺失")
            item = data["items"][0]
            require(item["symbol"] == symbol, "本机返回证券不匹配")
            observed = datetime.fromisoformat(item["exchange_timestamp"])
            if require_live:
                require(data["session"] in LIVE_SESSIONS, "不处于连续交易或收盘集合竞价时段")
                age = (datetime.now(CN) - observed).total_seconds()
                require(-5 <= age <= 30, f"行情时钟超出范围，时差 {age:.1f} 秒")
            if observed in history:
                actual = tuple(Decimal(str(item[k])) for k in ("price", "prev_close", "open"))
                require(
                    min(actual) > 0 and actual == history[observed], "同秒现价、昨收或开盘价不符"
                )
                return item, ref, data["session"]
    raise ValueError("没有取到可与公开行情同秒比对的页面快照")


async def check_model(api, tier, panels):
    items = {item["symbol"]: item for item, _, _ in panels}
    refs = {ref for _, ref, _ in panels}
    require(len(refs) == len(items), "面板引用重复")
    multi = len(items) > 1
    payload = {
        "tier": tier,
        "page_context": "markets",
        "page_state": {"view_id": "markets", "page_id": "markets", "result_refs": sorted(refs)},
        "focus_symbol": next(iter(items)),
        "question": (
            "仅调用 view_result 读取当前页面授权的行情快照，不要再请求其他工具。"
            + (f"逐个读取全部 {len(items)} 个不同引用，输出 JSON 数组，每个面板给一个对象。"
               if multi else "原样输出一个 JSON 对象。")
            + "字段为 symbol（含交易所后缀）、price、prev_close、"
            "exchange_timestamp（含日期和时区的完整原文），不要分析。"
        ),
    }
    calls, passed, content, seen = set(), set(), [], set()
    model, run_id, finished = None, None, False
    async with api.stream("POST", "/api/v1/agents/copilot/stream", json=payload) as stream:
        stream.raise_for_status()
        async for line in stream.aiter_lines():
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:])
            kind = event["type"]
            if kind in ("action.pending", "error"):
                raise ValueError(f"意外助手事件 {kind}")
            if kind == "meta":
                model, run_id = event["model"], event["run_id"]
            elif kind == "tool_start":
                require(event["tool"] == "view_result", "模型另行调用了其他工具")
                ref = event["arguments"].get("ref")
                require(ref in refs, "模型没有读取本次授权引用")
                seen.add(ref)
                require(event.get("call_id") and event["call_id"] not in calls, "工具调用标识缺失或重复")
                calls.add(event["call_id"])
            elif kind == "tool_result":
                require(
                    event["ok"] and event["tool"] == "view_result"
                    and event.get("call_id") in calls - passed,
                    "工具回执失败、重复或无法对应",
                )
                passed.add(event["call_id"])
            elif kind == "delta":
                content.append(event["content"])
            elif kind == "done":
                finished = (
                    event.get("run_id") == run_id
                    and event.get("mode") == "function_call"
                    and event.get("finish_reason") == "stop"
                    and not event.get("stopped")
                )
    require(model and run_id and finished and passed and passed == calls, "模型调用链不完整")
    require(seen == refs, f"模型只读取了 {len(seen)}/{len(refs)} 个授权面板")
    text = "".join(content)
    start = text.find("[" if multi else "{")
    require(start >= 0, "模型缺少 JSON 回读结果")
    answer, _ = json.JSONDecoder(parse_float=Decimal).raw_decode(text[start:])
    rows = answer if multi else [answer]
    require(isinstance(rows, list) and len(rows) == len(items), "模型回读行数不匹配")
    for row in rows:
        symbol = row.get("symbol")
        require(symbol in items, "模型回读证券重复或错配")
        item = items.pop(symbol)
        require(row.get("exchange_timestamp") == item["exchange_timestamp"], f"{symbol} 回读时间不匹配")
        for key in ("price", "prev_close"):
            require(Decimal(str(row[key])) == Decimal(str(item[key])), f"{symbol} 模型回读 {key} 不匹配")
    return model


async def run(args):
    symbols = [args.symbol, *args.additional_symbols]
    require(len(symbols) == len(set(symbols)) <= 8, "请指定一至八个不同的行情面板")
    for symbol in symbols:
        require(re.fullmatch(r"[0-9]{6}\.(SH|SZ)", symbol), "请用沪深股票或 ETF 标准代码")
    origin = f"http://127.0.0.1:{args.port}"
    headers = {"Origin": origin, "X-AP-Session": secrets.token_hex(24)}
    for name, env in (
        ("X-API-Key", "ALPHAPULSE_EXTERNAL_API_KEY"),
        ("X-AP-UI-Key", "ALPHAPULSE_UI_KEY"),
    ):
        if value := os.getenv(env):
            headers[name] = value
    async with httpx.AsyncClient(
        base_url=origin, headers=headers, trust_env=False, timeout=httpx.Timeout(180, connect=5)
    ) as api:
        panels = [await matched_quote(api, symbol, args.require_live) for symbol in symbols]
        model = await check_model(api, args.tier, panels)
        for item, _, session in panels:
            print(model, session, item["source"], item["symbol"], item["exchange_timestamp"], "行情与回读一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18000)
    parser.add_argument("--symbol", default="600519.SH")
    parser.add_argument("--additional-symbols", nargs="+", default=[], help="同屏回读其他行情，含主标的最多 8 只")
    parser.add_argument("--tier", choices=["default", "fast"], default="default")
    parser.add_argument("--require-live", action="store_true")
    asyncio.run(run(parser.parse_args()))
