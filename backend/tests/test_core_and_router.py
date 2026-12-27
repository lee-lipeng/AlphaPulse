"""微内核基础设施与多源数据路由熔断降级单元测试。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from app.core.calendar import CN_TZ, MarketSession, TradingCalendar
from app.core.crypto import SecretCipher
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import Exchange, MarketBoard, get_limit_pct, normalize_symbol
from app.providers.base import BaseDataProvider, DataCapability, QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.lake import MarketDataLake


def test_symbol_normalization_and_board_rules() -> None:
    """验证多格式代码标准化、交易所推断与涨跌幅限制计算。"""
    s1 = normalize_symbol("600519")
    assert s1.standard == "600519.SH"
    assert s1.tencent_code == "sh600519"
    assert s1.baostock_code == "sh.600519"
    assert s1.eastmoney_secid == "1.600519"
    assert s1.board == MarketBoard.MAIN
    assert get_limit_pct("600519.SH", "贵州茅台") == 0.10
    assert get_limit_pct("600519.SH", "*ST示例", trade_date=date(2026, 7, 3)) == 0.05
    assert get_limit_pct("600519.SH", "*ST示例", trade_date=date(2026, 7, 6)) == 0.10

    s2 = normalize_symbol("sz300750")
    assert s2.standard == "300750.SZ"
    assert s2.board == MarketBoard.CHINEXT
    assert get_limit_pct(s2.standard) == 0.20

    s3 = normalize_symbol("688981.sh")
    assert s3.standard == "688981.SH"
    assert s3.board == MarketBoard.STAR
    assert get_limit_pct(s3.standard) == 0.20

    s4 = normalize_symbol("830799.BJ")
    assert s4.exchange == Exchange.BJ
    assert s4.board == MarketBoard.BSE
    assert get_limit_pct(s4.standard) == 0.30

    idx = normalize_symbol("000001.SH", is_index=True)
    assert idx.is_index is True
    assert idx.board == MarketBoard.INDEX


def test_trading_calendar_sessions() -> None:
    """验证两阶段集合竞价、连续竞价、午休与休市时段判定。"""
    cal = TradingCalendar(holidays={date(2026, 10, 1)})
    # 2026-11-23 为周一交易日
    assert cal.is_trading_day(date(2026, 11, 23)) is True
    assert cal.is_trading_day(date(2026, 11, 22)) is False  # 周日
    assert cal.is_trading_day(date(2026, 10, 1)) is False   # 国庆休市

    assert cal.get_session(datetime(2026, 11, 23, 9, 17, tzinfo=CN_TZ)) == MarketSession.AUCTION_CANCEL
    assert cal.get_session(datetime(2026, 11, 23, 9, 22, tzinfo=CN_TZ)) == MarketSession.AUCTION_LOCKED
    assert cal.get_session(datetime(2026, 11, 23, 10, 30, tzinfo=CN_TZ)) == MarketSession.MORNING
    assert cal.get_session(datetime(2026, 11, 23, 12, 0, tzinfo=CN_TZ)) == MarketSession.LUNCH_BREAK
    assert cal.get_session(datetime(2026, 11, 23, 14, 0, tzinfo=CN_TZ)) == MarketSession.AFTERNOON
    assert cal.get_session(datetime(2026, 11, 23, 16, 0, tzinfo=CN_TZ)) == MarketSession.POST_MARKET


def test_secret_cipher_roundtrip_and_mask(tmp_path: Path) -> None:
    """验证 AES-256-GCM 凭据加密落盘、解密还原与前端脱敏掩码。"""
    cipher = SecretCipher(tmp_path / ".master.key")
    plain = "sk-fuyao-secret-key-1234567890"
    enc = cipher.encrypt(plain)
    assert enc.startswith("enc:v1:")
    assert enc != plain
    assert cipher.decrypt(enc) == plain
    assert cipher.decrypt("plain-compat-token") == "plain-compat-token"
    assert SecretCipher.mask(plain).startswith("sk-f")
    assert SecretCipher.mask(plain).endswith("7890")
    assert "*" in SecretCipher.mask(plain)


class _FailingPrimaryProvider(BaseDataProvider):
    provider_id = "mock_primary"
    display_name = "Mock Primary"
    priority = 10
    capabilities = {DataCapability.SPOT_QUOTE}

    def __init__(self) -> None:
        self.calls = 0

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        self.calls += 1
        raise RuntimeError("模拟主源超时/限流")


class _HealthyFallbackProvider(BaseDataProvider):
    provider_id = "mock_fallback"
    display_name = "Mock Fallback"
    priority = 20
    capabilities = {DataCapability.SPOT_QUOTE}

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        return [
            QuoteSnapshot(
                symbol=s,
                name="测试标的",
                price=100.0,
                prev_close=98.0,
                change=2.0,
                pct_chg=2.04,
                source=self.provider_id,
            )
            for s in symbols
        ]


@pytest.mark.asyncio
async def test_data_router_failover_and_circuit_breaker() -> None:
    """验证主源连续失败 3 次后触发熔断，后续请求直接走备源不再阻塞。"""
    pm = PluginManager()
    primary = _FailingPrimaryProvider()
    fallback = _HealthyFallbackProvider()

    pm.register(PluginDescriptor(plugin_id="mock_primary", name="P1", category=PluginCategory.PROVIDER, instance=primary))
    pm.register(PluginDescriptor(plugin_id="mock_fallback", name="P2", category=PluginCategory.PROVIDER, instance=fallback))

    router = DataRouter(pm)

    # 前 3 次调用：主源失败 -> 自动降级至备源成功
    for _ in range(3):
        quotes, src = await router.fetch_spot_quotes(["600519.SH"])
        assert src == "mock_fallback"
        assert len(quotes) == 1
        assert quotes[0].price == 100.0

    assert primary.calls == 3

    # 第 4 次调用：主源已进入 OPEN 熔断态，路由直接跳过主源，calls 仍为 3
    quotes, src = await router.fetch_spot_quotes(["600519.SH"])
    assert src == "mock_fallback"
    assert primary.calls == 3

    health = {item["provider_id"]: item for item in router.get_health_snapshot()}
    assert health["mock_primary"]["health"]["state"] == "open"
    assert health["mock_fallback"]["health"]["state"] == "closed"


def test_market_data_lake_upsert_and_query(tmp_path: Path) -> None:
    """验证 DuckDB 量化数据湖日 K 线幂等写入与查询（无需 pyarrow 桥接）。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        written = lake.upsert_daily_bars(
            [
                {
                    "symbol": "600519.SH",
                    "trade_date": date(2026, 11, 19),
                    "open": 1440.0,
                    "high": 1460.0,
                    "low": 1435.0,
                    "close": 1455.0,
                    "volume": 3200000.0,
                    "amount": 4650000000.0,
                    "pct_chg": 1.12,
                    "turnover_rate": 0.25,
                    "adj_factor": 1.0,
                },
                {
                    "symbol": "600519.SH",
                    "trade_date": date(2026, 11, 20),
                    "open": 1456.0,
                    "high": 1468.0,
                    "low": 1442.0,
                    "close": 1444.84,
                    "volume": 3774400.0,
                    "amount": 5458564486.0,
                    "pct_chg": -0.70,
                    "turnover_rate": 0.30,
                    "adj_factor": 1.0,
                },
            ]
        )
        assert written == 2
        df = lake.get_daily_bars("600519.SH", limit=10, adjust="none")
        assert len(df) == 2
        assert float(df["close"][-1]) == pytest.approx(1444.84)
        assert lake.get_latest_trade_date("600519.SH") == date(2026, 11, 20)
        stats = lake.get_stats()
        assert stats["daily_bar_rows"] == 2
        assert stats["covered_symbols"] == 1

        # 回归测试：前 115 行 pct_chg/turnover_rate 为 None，第 116 行出现浮点数，显式 Schema 必须稳定读取
        from datetime import timedelta

        base_dt = date(2026, 1, 1)
        null_then_float = [
            {
                "symbol": "510050.SH",
                "trade_date": base_dt + timedelta(days=i),
                "open": 3.0,
                "high": 3.1,
                "low": 2.95,
                "close": 3.05,
                "volume": 100000.0,
                "amount": 305000.0,
                "pct_chg": None if i < 115 else 3.47,
                "turnover_rate": None if i < 115 else 1.25,
                "adj_factor": 1.0,
            }
            for i in range(118)
        ]
        lake.upsert_daily_bars(null_then_float)
        df_etf = lake.get_daily_bars("510050.SH", limit=150, adjust="none")
        assert len(df_etf) == 118
        assert float(df_etf["pct_chg"][-1]) == pytest.approx(3.47)
    finally:
        lake.close()


def test_tdx_binary_protocol_and_sina_auction_parsers() -> None:
    """验证通达信 7709 二进制协议解包精度、ETF 3位小数修正、多节点轮换与新浪竞价回退解析。"""
    import struct

    from app.core.http import MultiHostRotator
    from app.providers.builtin.sina import SinaQuoteProvider
    from app.providers.builtin.tdx import TdxNativeProvider, tdx_get_price, tdx_get_volume

    # 1. 验证通达信官方测试向量压缩量额解码 (b'xD\x9eI\xbe\xf7\nR' -> 1296527, 149215477760.0)
    raw_vec = b"xD\x9eI\xbe\xf7\nR"
    v_raw, amt_raw = struct.unpack("<II", raw_vec)
    assert round(tdx_get_volume(v_raw)) == 1296527
    assert tdx_get_volume(amt_raw) == pytest.approx(149215477760.0, rel=1e-5)

    # 2. 验证通达信变长有符号差分整数解码
    sample = bytes.fromhex("a208ce03")
    v1, pos = tdx_get_price(sample, 0)
    v2, pos = tdx_get_price(sample, pos)
    assert v1 == 546
    assert v2 == -206
    assert pos == 4

    # 3. 验证 ETF 3位小数缩放系数与普通股票 2位小数区分
    assert TdxNativeProvider._price_scale(normalize_symbol("510300.SH")) == 1000.0
    assert TdxNativeProvider._price_scale(normalize_symbol("159915.SZ")) == 1000.0
    assert TdxNativeProvider._price_scale(normalize_symbol("600519.SH")) == 100.0

    # 4. 验证新浪行情解析：连续竞价五档盘口 + 09:20 集合竞价最新价为 0 时回退买一匹配参考价
    sina = SinaQuoteProvider()
    norm_map = {
        "sh600519": normalize_symbol("600519.SH"),
        "sz300750": normalize_symbol("300750.SZ"),
    }
    raw_sina_txt = (
        'var hq_str_sh600519="贵州茅台,1456.00,1450.00,1465.00,1470.00,1452.00,1464.98,1465.00,'
        "350000,512000000.00,400,1464.98,300,1464.50,200,1464.00,100,1463.50,100,1463.00,"
        '200,1465.00,300,1465.50,100,1466.00,100,1466.50,100,1467.00,2026-11-27,10:00:00,00";\n'
        'var hq_str_sz300750="宁德时代,0.00,250.00,0.00,0.00,0.00,255.00,255.00,'
        '0,0.00,15000,255.00,0,0,0,0,0,0,0,0,8000,255.00,0,0,0,0,0,0,0,0,2026-11-27,09:21:00,00";'
    )
    snaps = {q.symbol: q for q in sina._parse_hq_lines(raw_sina_txt, norm_map)}
    assert snaps["600519.SH"].price == 1465.0
    assert len(snaps["600519.SH"].bids) == 5
    assert snaps["600519.SH"].bids[0].volume_lots == 4.0
    # 集合竞价未撮合时 price 从 fields[6] 竞买匹配价恢复为 255.0 (+2.0%)
    assert snaps["300750.SZ"].price == 255.0
    assert snaps["300750.SZ"].pct_chg == 2.0

    # 5. 验证新浪公募/ETF 混合基金实时估值解析与多 CDN 子域名健康轮换器
    raw_fund_txt = (
        'var hq_str_fu_161725="招商中证白酒指数A,10:20:00,0.5604,0.5656,2.2817,-0.0713,-0.92,2026-11-27,0.5596,-1.06";\n'
        'var hq_str_s_sh510300="300ETF,3.960,0.012,0.30,1854433,73536";'
    )
    fund_est = SinaQuoteProvider._parse_fund_hq_lines(raw_fund_txt, ["161725", "510300"])
    assert fund_est["161725"]["gsz"] == 0.5604
    assert fund_est["161725"]["gszzl"] == -0.92
    assert fund_est["510300"]["gsz"] == 3.960

    rot = MultiHostRotator(["https://a.example.com", "https://b.example.com"])
    rot.mark_failure("https://a.example.com")
    assert rot.ordered_hosts()[0] == "https://b.example.com"
    rot.mark_success("https://a.example.com")
    assert rot.ordered_hosts()[0] == "https://a.example.com"


@pytest.mark.asyncio
async def test_router_hedged_failover_granular_breaker_and_swr_cache() -> None:
    """验证对冲并发竞速、细粒度分能力独立熔断、跨源字段富化以及 SWR 单飞热缓存。"""
    import asyncio
    import time

    from app.providers.base import DailyBar, ProviderUnsupportedError
    from app.storage.cache import MemoryTTLCache

    class _SlowPrimaryAndRichQuoteProvider(BaseDataProvider):
        provider_id = "slow_or_partial"
        priority = 10
        capabilities = {DataCapability.SPOT_QUOTE, DataCapability.DAILY_BAR}

        def __init__(self) -> None:
            self.slow_mode = False

        async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
            if self.slow_mode:
                await asyncio.sleep(5.0)
            return [
                QuoteSnapshot(
                    symbol=s,
                    name="贵州茅台",
                    price=1500.0,
                    prev_close=1480.0,
                    pe_ttm=22.5,
                    pb=7.2,
                    total_mv=18800.0,
                    turnover_rate=0.35,
                    source=self.provider_id,
                )
                for s in symbols
            ]

        async def fetch_daily_bars(
            self, symbol: str, start_date: date, end_date: date, is_index: bool = False, adjust: str = "qfq"
        ) -> list[DailyBar]:
            raise RuntimeError("模拟日K接口维护失败")

    class _FastMinimalQuoteProvider(BaseDataProvider):
        provider_id = "fast_tdx_like"
        priority = 20
        capabilities = {DataCapability.SPOT_QUOTE, DataCapability.DAILY_BAR}

        async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
            if any(s.endswith(".BJ") for s in symbols):
                raise ProviderUnsupportedError("不支持北交所移交下游")
            return [
                QuoteSnapshot(
                    symbol=s,
                    name=s,  # 模拟二进制协议仅含代码不含中文名与 PE
                    price=1502.0,
                    prev_close=1480.0,
                    source=self.provider_id,
                )
                for s in symbols
            ]

        async def fetch_daily_bars(
            self, symbol: str, start_date: date, end_date: date, is_index: bool = False, adjust: str = "qfq"
        ) -> list[DailyBar]:
            return [
                DailyBar(
                    symbol=symbol,
                    trade_date=start_date,
                    open=100.0,
                    high=102.0,
                    low=99.0,
                    close=101.0,
                    volume=10000.0,
                    amount=1010000.0,
                )
            ]

    pm = PluginManager()
    p1 = _SlowPrimaryAndRichQuoteProvider()
    p2 = _FastMinimalQuoteProvider()
    pm.register(PluginDescriptor(plugin_id=p1.provider_id, name="P1", category=PluginCategory.PROVIDER, instance=p1))
    pm.register(PluginDescriptor(plugin_id=p2.provider_id, name="P2", category=PluginCategory.PROVIDER, instance=p2))
    router = DataRouter(pm)

    # A. 细粒度熔断验证：P1 的 DAILY_BAR 连续失败 3 次进入 OPEN，但 P1 的 SPOT_QUOTE 必须依然正常放行
    for _ in range(3):
        bars, b_src = await router.fetch_daily_bars("600519.SH", date(2026, 11, 1), date(2026, 11, 20))
        assert b_src == "fast_tdx_like"
        assert len(bars) == 1

    quotes_p1, q_src1 = await router.fetch_spot_quotes(["600519.SH"])
    assert q_src1 == "slow_or_partial"
    assert quotes_p1[0].pe_ttm == 22.5

    # B. 对冲并发竞速 + 跨源字段富化验证：P1 进入慢响应(5s)，路由器在 ~1.1s 自动唤醒 P2 极速返回并补全中文名与 PE/市值
    p1.slow_mode = True
    t0 = time.perf_counter()
    quotes_hedged, q_src2 = await router.fetch_spot_quotes(["600519.SH"])
    elapsed = time.perf_counter() - t0
    assert q_src2 == "fast_tdx_like"
    assert elapsed < 2.2  # 远小于 P1 的 5.0s 挂起时长
    assert quotes_hedged[0].price == 1502.0
    assert quotes_hedged[0].name == "贵州茅台"
    assert quotes_hedged[0].pe_ttm == 22.5
    assert quotes_hedged[0].total_mv == 18800.0

    # C. SWR + Singleflight 缓存验证：并发 6 次请求仅触发 1 次上游计算
    cache = MemoryTTLCache()
    load_calls = 0

    async def _expensive_loader() -> str:
        nonlocal load_calls
        load_calls += 1
        await asyncio.sleep(0.05)
        return f"val-{load_calls}"

    concurrent_res = await asyncio.gather(
        *[cache.get_or_swr("k1", _expensive_loader, ttl_seconds=0.1, stale_ttl_seconds=10.0) for _ in range(6)]
    )
    assert all(x == "val-1" for x in concurrent_res)
    assert load_calls == 1
    await cache.clear()


def test_global_v8_lock_reentrant_after_mini_racer_patch() -> None:
    """回归测试：GLOBAL_V8_LOCK 必须可重入，避免外层持锁调用 MiniRacer 时发生同线程死锁。"""
    import threading

    from app.core.http import GLOBAL_V8_LOCK, patch_mini_racer_thread_safety

    patch_mini_racer_thread_safety()

    # 1. 验证跨线程依然保持互斥
    acquired_in_other_thread: list[bool] = []
    with GLOBAL_V8_LOCK:
        def _probe_other_thread() -> None:
            ok = GLOBAL_V8_LOCK.acquire(blocking=False)
            acquired_in_other_thread.append(ok)
            if ok:
                GLOBAL_V8_LOCK.release()

        probe = threading.Thread(target=_probe_other_thread, daemon=True)
        probe.start()
        probe.join(timeout=2.0)
        assert not probe.is_alive()
    assert acquired_in_other_thread == [False]

    # 2. 验证外层持有 GLOBAL_V8_LOCK 时调用补丁后的 MiniRacer.__init__/eval/call 不死锁
    py_mini_racer = pytest.importorskip("py_mini_racer")
    result_box: list[object] = []
    error_box: list[BaseException] = []
    done = threading.Event()

    def _run_reentrant_v8() -> None:
        try:
            with GLOBAL_V8_LOCK:
                ctx = py_mini_racer.MiniRacer()
                ctx.eval("function add(a, b) { return a + b; }")
                result_box.append(ctx.call("add", 19, 23))
        except BaseException as exc:  # noqa: BLE001
            error_box.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=_run_reentrant_v8, daemon=True)
    worker.start()
    assert done.wait(timeout=5.0), "外层持 GLOBAL_V8_LOCK 调用 MiniRacer 发生同线程死锁"
    assert not error_box, f"MiniRacer 调用异常: {error_box[0]!r}"
    assert result_box == [42]


@pytest.mark.asyncio
async def test_verified_alert_quote_falls_back_without_tripping_standard_feed() -> None:
    reference = datetime(2026, 12, 14, 10, 15, tzinfo=CN_TZ)

    class AuthoritativeFallback(_HealthyFallbackProvider):
        provider_id = "verified"
        priority = 30

        async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
            return [
                q.model_copy(update={"exchange_timestamp": reference})
                for q in await super().fetch_spot_quotes(symbols)
            ]

    pm = PluginManager()
    for provider in (_HealthyFallbackProvider(), AuthoritativeFallback()):
        pm.register(PluginDescriptor(
            plugin_id=provider.provider_id, name=provider.display_name,
            category=PluginCategory.PROVIDER, instance=provider,
        ))
    router = DataRouter(pm)
    for _ in range(4):
        quotes, source = await router.fetch_verified_spot_quotes(
            ["600519.SH"], accept=lambda q: q.exchange_timestamp == reference,
        )
        assert source == "verified" and len(quotes) == 1
    _, source = await router.fetch_spot_quotes(["600519.SH"])
    assert source == "mock_fallback"


def test_cninfo_official_parser_and_push2_cooldown_isolation() -> None:
    """验证巨潮资讯官方证券目录解析、东财 push2 限流隔离与 AKShare 禁用高危 55 页快照。"""
    import httpx

    from app.core.http import Push2CooldownGuard, Push2RateLimitedError
    from app.providers.builtin.akshare_provider import AkShareProvider
    from app.providers.builtin.cninfo import CninfoOfficialProvider
    from app.providers.builtin.eastmoney import EastmoneyDirectProvider

    # 1. 巨潮官方列表：覆盖沪/深/北交所，剔除 B 股与重复码，准确标记 ST
    raw_rows = [
        {"code": "600519", "zwjc": "贵州茅台", "category": "A股"},
        {"code": "000001", "zwjc": "平安银行", "category": "A股"},
        {"code": "830799", "zwjc": "艾融软件", "category": "A股"},
        {"code": "600001", "zwjc": "*ST测试", "category": "A股"},
        {"code": "200002", "zwjc": "万科B", "category": "B股"},
        {"code": "900901", "zwjc": "仪电B股", "category": "A股"},
        {"code": "600519", "zwjc": "贵州茅台", "category": "A股"},
    ]
    parsed = CninfoOfficialProvider._parse_stock_list(raw_rows, seen=set())
    by_sym = {x.symbol: x for x in parsed}
    assert set(by_sym.keys()) == {"600519.SH", "000001.SZ", "830799.BJ", "600001.SH"}
    assert by_sym["600001.SH"].is_st is True
    assert CninfoOfficialProvider.capabilities == {DataCapability.SECURITY_LIST}

    # 2. 东财 push2 退出通用行情路由，AKShare 禁用 SPOT_QUOTE
    assert DataCapability.SPOT_QUOTE not in EastmoneyDirectProvider.capabilities
    assert DataCapability.DAILY_BAR not in EastmoneyDirectProvider.capabilities
    assert DataCapability.SECURITY_LIST not in EastmoneyDirectProvider.capabilities
    assert DataCapability.SPOT_QUOTE not in AkShareProvider.capabilities

    # 3. Push2 冷却哨兵：断连即熔断，非断连不误判，重置后恢复
    guard = Push2CooldownGuard(base_cooldown_sec=300.0)
    assert guard.is_cooling() is False
    assert Push2CooldownGuard.is_disconnect_error(
        httpx.RemoteProtocolError("Server disconnected without sending a response.")
    )
    assert not Push2CooldownGuard.is_disconnect_error(ValueError("bad json"))
    guard.mark_disconnected("Server disconnected")
    assert guard.is_cooling() is True
    with pytest.raises(Push2RateLimitedError):
        guard.ensure_ready()
    guard.reset()
    assert guard.is_cooling() is False


@pytest.mark.asyncio
async def test_router_empty_consensus_no_breaker_penalty_and_period_singleflight() -> None:
    """验证停牌/无行情标的连续双源返回空时不误杀健康源熔断器，且多周期 K 线具备并发单飞与短缓存。"""
    import asyncio

    class _EmptySpotProvider(BaseDataProvider):
        capabilities = {DataCapability.SPOT_QUOTE}

        def __init__(self, pid: str, prio: int) -> None:
            self.provider_id = pid
            self.display_name = pid
            self.priority = prio
            self.calls = 0

        async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
            self.calls += 1
            return []

    class _CountingPeriodProvider(BaseDataProvider):
        provider_id = "period_fast"
        display_name = "Period Fast"
        priority = 10
        capabilities = {DataCapability.PERIOD_BAR}

        def __init__(self) -> None:
            self.calls = 0

        async def fetch_period_bars(
            self,
            symbol: str,
            period: str = "5m",
            count: int = 240,
            is_index: bool = False,
            adjust: str = "qfq",
        ) -> list[dict[str, object]]:
            self.calls += 1
            await asyncio.sleep(0.05)
            return [
                {"time": f"2026-12-25 09:{30 + i:02d}", "open": 10.0, "high": 10.1, "low": 9.9, "close": 10.05, "volume": 1000.0, "amount": 10050.0}
                for i in range(20)
            ]

    pm = PluginManager()
    p1 = _EmptySpotProvider("src_a", 10)
    p2 = _EmptySpotProvider("src_b", 20)
    p3 = _EmptySpotProvider("src_c", 30)
    p_bar = _CountingPeriodProvider()
    for p in (p1, p2, p3, p_bar):
        pm.register(PluginDescriptor(plugin_id=p.provider_id, name=p.display_name, category=PluginCategory.PROVIDER, instance=p))

    router = DataRouter(pm)
    # 连续两个健康源返回空 -> 判定标的暂无行情并短路，绝不穿透第 3 个源，且零失败扣分
    quotes, src = await router.fetch_spot_quotes(["999999.SH"])
    assert quotes == []
    assert src == "empty_verified"
    assert p1.calls == 1
    assert p2.calls == 1
    assert p3.calls == 0
    health = {h["provider_id"]: h["health"] for h in router.get_health_snapshot()}
    assert health["src_a"]["failure_calls"] == 0
    assert health["src_b"]["failure_calls"] == 0

    # 多协程同时请求同一只票 1m 分时 -> Singleflight 合并为 1 次上游调用 + 短 TTL 缓存命中
    res_list = await asyncio.gather(*[router.fetch_period_bars("600519.SH", period="1m") for _ in range(5)])
    assert all(len(r[0]) == 20 and r[1] == "period_fast" for r in res_list)
    assert p_bar.calls == 1
    res_cached, src_cached = await router.fetch_period_bars("600519.SH", period="1m")
    assert len(res_cached) == 20 and src_cached == "period_fast"
    assert p_bar.calls == 1


def test_market_data_lake_vectorized_bulk_upsert(tmp_path: Path) -> None:
    """验证 DuckDB >=300 行向量化批量写入路径正确处理混合 None 与幂等替换。"""
    from datetime import timedelta

    lake = MarketDataLake(tmp_path / "vec_lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        base_dt = date(2025, 1, 1)
        rows = [
            {
                "symbol": f"{600000 + s:06d}.SH",
                "trade_date": base_dt + timedelta(days=i),
                "open": 10.0,
                "high": 10.5,
                "low": 9.8,
                "close": 10.2,
                "volume": 100_000.0,
                "amount": 1_020_000.0 if i % 2 == 0 else None,
                "pct_chg": None if i < 50 else 1.25,
                "turnover_rate": None,
                "adj_factor": 1.0,
            }
            for s in range(5)
            for i in range(80)
        ]
        written = lake.upsert_daily_bars(rows)
        assert written == 400
        # keep_existing=True 二次幂等写入应为 0 行
        skipped = lake.upsert_daily_bars(rows, keep_existing=True)
        assert skipped == 0
        df = lake.get_daily_bars("600000.SH", limit=100, adjust="none")
        assert len(df) == 80
        assert float(df["pct_chg"][-1]) == pytest.approx(1.25)
    finally:
        lake.close()
