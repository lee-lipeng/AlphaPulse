"""华尔街投行级全球宏观经济、流动性管道、货币周期与全球股市传导引擎（Phase 1 MVP）。

核心金融方法论（严格确定性计算、零编造、支持国内无代理优雅降级）：
1. **L1 全球流动性管道**：
   - 美联储美元净流动性精准口径 `USD Net Liquidity = WALCL - WDTGAL - RRPONTSYD`（统一 USD Billions，严防前视倒填）；
   - 银行准备金 (`WRBWFRBL`)、常备回购 (`RPONTSYD`) 与贴现窗口 (`WLCFLPCL`) 金融管道压力探针；
   - G4 央行扩表脉冲扩散度（Fed / ECB / BoJ / 中国 M2）+ 中国社融与 M1-M2 剪刀差；
2. **L2 央行货币政策与利率曲线结构**：
   - 全球主要央行政策利率矩阵（BIS + 国内东财双源合并）与净降息扩散指数；
   - 美债 10Y 三因子拆解（名义 = TIPS 实际利率 + 盈亏平衡通胀，叠加 Kim-Wright 期限溢价）；
   - 美中收益率曲线（2Y/5Y/10Y/30Y）与 20 日曲线四象限形态（牛陡/熊陡/牛平/熊平）；
3. **L3 增长-通胀四象限与衰退/信贷雷达**：
   - 桥水四象限动态周期时钟（复苏 Goldilocks / 过热 Reflation / 滞胀 Stagflation / 衰退 Deflation）+ 12 个月移动轨迹；
   - 萨姆规则 (`SAHMREALTIME`)、SLOOS 银行信贷标准 (`DRTSCILM`)、HY/IG/CCC 信用利差、NFCI/STLFSI、美国财政债务付息压力；
   - 美元微笑曲线（Dollar Smile）定量定位；
4. **L4/L5 两级全球股市传导剧本（核心-卫星架构）**：
   - Tier 1：全球 10 大资产（美股科技/美股价值/欧日/新兴市场/港股/A股/黄金/美债/中债/铜油）客观顺逆风打分；
   - Tier 2：AlphaPulse 实盘落地映射（A股风格倾斜 + 国内全天候 ETF 标尺 + 与 A 股五维晴雨表内外共振诊断）；
5. **宏观黑天鹅预警检测**：
   - 6 项确定性黑天鹅/拐点探针（HY OAS 飙升、萨姆规则触发、实际利率冲击、美元净流动性抽水、VIX 恐慌、离岸人民币急贬）。
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.config import Settings, get_settings
from app.core.crypto import SecretCipher
from app.core.http import global_macro_http_pool
from app.providers.macro.base import MACRO_SERIES_CATALOG
from app.providers.macro.domestic_em_provider import DomesticMacroMirrorProvider
from app.providers.macro.overseas_official_provider import OverseasOfficialMacroProvider
from app.providers.macro.phase2_official_provider import (
    Phase2OfficialMacroProvider,
    build_fed_rate_path_snapshots,
)
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import SystemSetting

_NET_CFG_SETTING_KEY = "global_macro_network_config"

_CORE_CB_META: tuple[tuple[str, str, str, str | None], ...] = (
    ("CB_RATE_US", "美联储 (Fed)", "US", "US_CPI_YOY"),
    ("CB_RATE_EU", "欧洲央行 (ECB)", "EU", "DE_CPI_YOY"),
    ("CB_RATE_CN", "中国人民银行 (PBoC · 1Y LPR)", "CN", "CN_CPI_YOY"),
    ("CB_RATE_JP", "日本央行 (BoJ)", "JP", "JP_CPI_YOY"),
    ("CB_RATE_GB", "英国央行 (BoE)", "GB", "UK_CPI_YOY"),
    ("CB_RATE_CH", "瑞士央行 (SNB)", "CH", None),
    ("CB_RATE_AU", "澳洲联储 (RBA)", "AU", None),
    ("CB_RATE_CA", "加拿大央行 (BoC)", "CA", None),
    ("CB_RATE_KR", "韩国央行 (BoK)", "KR", None),
    ("CB_RATE_IN", "印度央行 (RBI)", "IN", None),
    ("CB_RATE_BR", "巴西央行 (BCB)", "BR", None),
)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _latest_val(series: list[dict[str, Any]]) -> tuple[float | None, str | None]:
    if not series:
        return None, None
    last = series[-1]
    return float(last["value"]), str(last["obs_date"])


def _delta_lookback(series: list[dict[str, Any]], steps: int) -> float | None:
    if len(series) <= steps:
        return None
    cur = float(series[-1]["value"])
    prev = float(series[-1 - steps]["value"])
    return round(cur - prev, 4)


def _pct_change_lookback(series: list[dict[str, Any]], steps: int) -> float | None:
    if len(series) <= steps:
        return None
    cur = float(series[-1]["value"])
    prev = float(series[-1 - steps]["value"])
    if abs(prev) < 1e-9:
        return None
    return round((cur - prev) / abs(prev) * 100.0, 2)


def _percentile_rank(series: list[dict[str, Any]], current: float) -> float | None:
    vals = [float(x["value"]) for x in series if x.get("value") is not None]
    if len(vals) < 12:
        return None
    below = sum(1 for v in vals if v <= current)
    return round(below / len(vals) * 100.0, 1)


def _align_ffill_value(series: list[dict[str, Any]], target_date: str) -> float | None:
    """严格前向填充（只取 obs_date <= target_date 的最新已观测值，杜绝前视偏差）。"""
    best: float | None = None
    for row in series:
        if str(row["obs_date"]) <= target_date:
            best = float(row["value"])
        else:
            break
    return best


class GlobalMacroEngine:
    """华尔街级全球宏观经济与资金流向分析引擎。"""

    def __init__(
        self,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        cipher: SecretCipher,
        *,
        macro_timing_engine: Any | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._lake = lake
        self._db = db
        self._cache = cache
        self._cipher = cipher
        self._macro_timing = macro_timing_engine
        self._settings = settings or get_settings()
        self._domestic = DomesticMacroMirrorProvider()
        self._overseas = OverseasOfficialMacroProvider(fred_api_key=self._settings.fred_api_key)
        self._phase2 = Phase2OfficialMacroProvider()
        self._sync_lock = asyncio.Lock()
        self._bg_sync_task: asyncio.Task[Any] | None = None
        self._last_sync_at: str = ""
        self._last_sync_health: dict[str, Any] = {}
        self._proxy_url: str = (self._settings.global_macro_proxy or "").strip()
        self._fred_api_key: str = (self._settings.fred_api_key or "").strip()

    # =========================================================================
    # 1. 可选独立海外代理与 FRED Key 加密治理（默认严格无代理直连）
    # =========================================================================
    async def load_network_config(self) -> None:
        """启动时从 SQLite 恢复加密保存的全球宏观海外代理与可选 FRED Key。"""
        try:
            async with self._db.session() as sess:
                row = await sess.scalar(
                    select(SystemSetting).where(SystemSetting.key == _NET_CFG_SETTING_KEY)
                )
            if row and row.value:
                raw = json.loads(row.value)
                proxy_plain = self._cipher.decrypt(str(raw.get("proxy_url") or "")) if raw.get("proxy_url") else ""
                fred_plain = self._cipher.decrypt(str(raw.get("fred_api_key") or "")) if raw.get("fred_api_key") else ""
                if raw.get("proxy_explicit"):
                    self._proxy_url = proxy_plain.strip()
                else:
                    self._proxy_url = proxy_plain.strip() or (self._settings.global_macro_proxy or "").strip()
                if raw.get("fred_explicit"):
                    self._fred_api_key = fred_plain.strip()
                else:
                    self._fred_api_key = fred_plain.strip() or (self._settings.fred_api_key or "").strip()
                global_macro_http_pool.configure(self._proxy_url, explicit=bool(raw.get("proxy_explicit")))
            else:
                global_macro_http_pool.configure(self._proxy_url)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"恢复全球宏观网络配置跳过: {exc}")
            global_macro_http_pool.configure(self._proxy_url)

        self._overseas.configure(fred_api_key=self._fred_api_key)

    @staticmethod
    def _mask_proxy_url(url: str) -> str:
        """安全脱敏代理 URL（优先隐藏账密 user:pass 避免凭据泄露）。"""
        from urllib.parse import urlparse

        if not url:
            return ""
        try:
            parsed = urlparse(url)
            host_port = parsed.hostname or ""
            if parsed.port:
                host_port = f"{host_port}:{parsed.port}"
            if parsed.username or parsed.password:
                return f"{parsed.scheme}://***:***@{host_port}"
            return f"{parsed.scheme}://{host_port}" if host_port else SecretCipher.mask(url)
        except Exception:  # noqa: BLE001
            return SecretCipher.mask(url)

    @staticmethod
    def _sanitize_error(err: Any) -> str:
        """脱敏异常文本中的 api_key 与代理账密，杜绝凭据进入日志或健康快照。"""
        import re

        txt = str(err or "")
        txt = re.sub(r"(api_key=)[^&\s'\"]+", r"\1***", txt, flags=re.IGNORECASE)
        txt = re.sub(r"(://)[^/@\s]+@", r"\1***:***@", txt)
        return txt[:120]

    def get_network_config_masked(self) -> dict[str, Any]:
        """返回脱敏后的全球宏观网络配置与各上游通道健康快照。"""
        return {
            "direct_first": True,
            "has_proxy": bool(self._proxy_url),
            "proxy_url_masked": self._mask_proxy_url(self._proxy_url) if self._proxy_url else "",
            "has_fred_api_key": bool(self._fred_api_key),
            "fred_api_key_masked": SecretCipher.mask(self._fred_api_key) if self._fred_api_key else "",
            "last_sync_at": self._last_sync_at,
            "source_health": self._last_sync_health,
        }

    async def update_network_config(
        self,
        *,
        proxy_url: str | None = None,
        fred_api_key: str | None = None,
    ) -> dict[str, Any]:
        """加密保存独立的海外宏观代理/FRED Key 并热生效（含 SSRF 元数据地址拦截与 SOCKS5 依赖自检）。"""
        import importlib.util
        from urllib.parse import urlparse

        proxy_explicit = proxy_url is not None
        fred_explicit = fred_api_key is not None

        if proxy_url is not None:
            stripped = proxy_url.strip()
            if stripped == "":
                self._proxy_url = ""
            elif "*" not in stripped:
                parsed = urlparse(stripped)
                if parsed.scheme not in ("http", "https", "socks5", "socks5h") or not parsed.hostname:
                    raise ValueError("海外代理地址须为合法的 http://、https:// 或 socks5:// 主机地址")
                host_l = parsed.hostname.lower()
                if host_l in {"169.254.169.254", "metadata.google.internal", "metadata.goog"}:
                    raise ValueError("禁止将云元数据地址配置为代理主机")
                if parsed.scheme in ("socks5", "socks5h") and importlib.util.find_spec("socksio") is None:
                    raise ValueError("当前环境未安装 socksio，暂仅支持 http:// 或 https:// 代理协议")
                self._proxy_url = stripped

        if fred_api_key is not None:
            stripped_k = fred_api_key.strip()
            if stripped_k == "":
                self._fred_api_key = ""
            elif "*" not in stripped_k:
                self._fred_api_key = stripped_k

        payload = {
            "proxy_url": self._cipher.encrypt(self._proxy_url) if self._proxy_url else "",
            "fred_api_key": self._cipher.encrypt(self._fred_api_key) if self._fred_api_key else "",
            "proxy_explicit": proxy_explicit or (self._proxy_url == ""),
            "fred_explicit": fred_explicit or (self._fred_api_key == ""),
        }
        async with self._db.session() as sess:
            row = await sess.scalar(
                select(SystemSetting).where(SystemSetting.key == _NET_CFG_SETTING_KEY)
            )
            serialized = json.dumps(payload, ensure_ascii=False)
            if row is None:
                sess.add(SystemSetting(key=_NET_CFG_SETTING_KEY, value=serialized, updated_at=datetime.now(UTC)))
            else:
                row.value = serialized
                row.updated_at = datetime.now(UTC)

        global_macro_http_pool.configure(self._proxy_url, explicit=True)
        self._overseas.configure(fred_api_key=self._fred_api_key)
        await self._cache.delete("global_macro:overview_v1")
        return self.get_network_config_masked()

    # =========================================================================
    # 2. 分层异步同步编排（国内免代理优先 + 海外官方按需补全）
    # =========================================================================
    async def sync_data(
        self,
        *,
        scope: str = "all",
        lookback_years: int = 5,
    ) -> dict[str, Any]:
        """执行全球宏观数据同步并幂等写入 DuckDB 数据湖。"""
        async with self._sync_lock:
            written_series = 0
            written_cal = 0
            written_cot = 0
            written_rp = 0
            health: dict[str, Any] = dict(self._last_sync_health)

            existing_stats = await self._lake.run_async(self._lake.get_global_macro_stats)
            existing_latest = await self._lake.run_async(
                self._lake.get_global_macro_latest, ["OECD_CLI_US", "IMF_GDP_US"]
            )

            tasks: list[Any] = []
            task_keys: list[str] = []
            if scope in ("all", "domestic"):
                tasks.append(self._domestic.sync_all_series())
                task_keys.append("domestic")
                tasks.append(self._domestic.fetch_economic_calendar())
                task_keys.append("calendar")
            if scope in ("all", "overseas"):
                existing_cot_rows = int(existing_stats.get("cot_rows") or 0)
                existing_cot_hist: list[dict[str, Any]] = []
                if existing_cot_rows >= 500:
                    try:
                        # 增量同步前读取各合约近 160 周已有持仓，确保 52W/156W 统计不断裂
                        latest_cot_map = await self._lake.run_async(self._lake.get_cftc_cot_latest)
                        for m_code in latest_cot_map:
                            h_rows = await self._lake.run_async(self._lake.get_cftc_cot_history, m_code, 160)
                            existing_cot_hist.extend(h_rows)
                    except Exception:  # noqa: BLE001
                        existing_cot_hist = []
                tasks.append(self._overseas.sync_all_series(lookback_years=lookback_years))
                task_keys.append("overseas")
                tasks.append(
                    self._phase2.sync_phase2_data(
                        existing_cot_rows=existing_cot_rows,
                        existing_cot_history=existing_cot_hist,
                        existing_oecd_rows=1 if "OECD_CLI_US" in existing_latest else 0,
                        existing_imf_rows=1 if "IMF_GDP_US" in existing_latest else 0,
                    )
                )
                task_keys.append("phase2")

            results = await asyncio.gather(*tasks, return_exceptions=True)
            all_series_rows: list[dict[str, Any]] = []
            cal_rows: list[dict[str, Any]] = []
            cot_rows: list[dict[str, Any]] = []

            for key, res in zip(task_keys, results, strict=False):
                if isinstance(res, Exception):
                    health[key] = {"ok": False, "error": self._sanitize_error(res)}
                    continue
                if key == "domestic":
                    rows, sub_h = res
                    all_series_rows.extend(rows)
                    health["domestic"] = sub_h
                elif key == "overseas":
                    rows, sub_h = res
                    all_series_rows.extend(rows)
                    health["overseas"] = sub_h
                elif key == "phase2":
                    all_series_rows.extend(res.get("series_rows") or [])
                    cot_rows.extend(res.get("cot_rows") or [])
                    health["phase2"] = res.get("health") or {}
                elif key == "calendar":
                    cal_rows.extend(res)
                    health["calendar"] = {"ok": len(res) > 0, "events": len(res), "transport": "direct"}

            if all_series_rows:
                written_series = await self._lake.run_async(
                    self._lake.upsert_global_macro_series, all_series_rows
                )
            if cal_rows:
                written_cal = await self._lake.run_async(
                    self._lake.upsert_global_economic_calendar, cal_rows
                )
            if cot_rows:
                written_cot = await self._lake.run_async(
                    self._lake.upsert_cftc_cot_weekly, cot_rows
                )

            # 基于落湖后的官方美债短端收益率曲线与 EFFR 自动生成 T-0 / T-7D / T-30D 隐含利率路径快照
            short_ids = ["US_1M", "US_2M", "US_3M", "US_4M", "US_6M", "US_1Y", "US_2Y", "US_EFFR", "CB_RATE_US"]
            short_map = await self._lake.run_async(self._lake.get_global_macro_series_batch, short_ids, 90)
            rp_rows = build_fed_rate_path_snapshots(short_map)
            if rp_rows:
                written_rp = await self._lake.run_async(
                    self._lake.upsert_global_rate_path_snapshots, rp_rows
                )
                health["fedwatch_bootstrap"] = {"ok": True, "rows": written_rp, "source": "ust_forward_bootstrap"}

            self._last_sync_at = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
            self._last_sync_health = health
            await self._cache.delete("global_macro:overview_v1")
            stats = await self._lake.run_async(self._lake.get_global_macro_stats)
            return {
                "ok": True,
                "scope": scope,
                "synced_at": self._last_sync_at,
                "written_series_rows": written_series,
                "written_calendar_events": written_cal,
                "written_cot_rows": written_cot,
                "written_rate_path_rows": written_rp,
                "lake_stats": stats,
                "source_health": health,
            }

    def trigger_background_sync_if_needed(self) -> bool:
        """若当前无后台同步任务，启动一次非阻塞后台全量同步。"""
        if self._bg_sync_task is not None and not self._bg_sync_task.done():
            return False

        async def _runner() -> None:
            try:
                await self.sync_data(scope="all")
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"全球宏观后台静默同步异常: {exc}")

        self._bg_sync_task = asyncio.create_task(_runner())
        return True

    async def close(self) -> None:
        if self._bg_sync_task is not None and not self._bg_sync_task.done():
            self._bg_sync_task.cancel()
            try:
                await self._bg_sync_task
            except asyncio.CancelledError:
                pass
            self._bg_sync_task = None

    # =========================================================================
    # 3. 全球宏观分析全景主入口（亚秒级读取本地数据湖 + 实时跨资产锚点）
    # =========================================================================
    async def get_overview(
        self,
        *,
        include_live_anchors: bool = True,
        auto_bootstrap: bool = True,
    ) -> dict[str, Any]:
        """构建完整华尔街五层全球宏观分析驾驶舱数据（读取本地湖为主，绝不阻塞慢拉外网）。"""
        cache_key = "global_macro:overview_v1"
        if include_live_anchors:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                return cached

        stats = await self._lake.run_async(self._lake.get_global_macro_stats)
        sync_in_progress = self._bg_sync_task is not None and not self._bg_sync_task.done()

        # 首次冷启动本地湖为空时，先快拉一次国内免代理底座并异步拉海外源，确保首屏即有真实数据
        if stats["row_count"] == 0 and auto_bootstrap:
            try:
                await asyncio.wait_for(self.sync_data(scope="domestic"), timeout=8.0)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"全球宏观首次国内快速同步跳过: {exc}")
            self.trigger_background_sync_if_needed()
            sync_in_progress = True
            stats = await self._lake.run_async(self._lake.get_global_macro_stats)

        all_ids = list(MACRO_SERIES_CATALOG.keys())
        series_task = self._lake.run_async(self._lake.get_global_macro_series_batch, all_ids, 280)
        latest_task = self._lake.run_async(self._lake.get_global_macro_latest, all_ids)
        cot_task = self._lake.run_async(self._lake.get_cftc_cot_latest)
        rp_task = self._lake.run_async(self._lake.get_global_rate_path_snapshots, "FED")
        now_cn = datetime.now(CN_TZ)
        cal_start = (now_cn - timedelta(days=2)).strftime("%Y-%m-%d 00:00")
        cal_end = (now_cn + timedelta(days=7)).strftime("%Y-%m-%d 23:59")
        cal_task = self._lake.run_async(
            self._lake.get_global_economic_calendar,
            start_iso=cal_start,
            end_iso=cal_end,
            limit=60,
        )
        anchors_task = (
            self._domestic.fetch_live_cross_asset_anchors()
            if include_live_anchors
            else asyncio.sleep(0, result=[])
        )
        a_res_task = (
            self._macro_timing.get_five_dim_cycle_resonance()
            if self._macro_timing is not None
            else asyncio.sleep(0, result=None)
        )

        series_map, latest_map, cot_latest, rp_raw, cal_items, live_anchors, a_share_res = await asyncio.gather(
            series_task, latest_task, cot_task, rp_task, cal_task, anchors_task, a_res_task, return_exceptions=True
        )
        s_map: dict[str, list[dict[str, Any]]] = series_map if isinstance(series_map, dict) else {}
        l_map: dict[str, dict[str, Any]] = latest_map if isinstance(latest_map, dict) else {}
        cot_rows: list[dict[str, Any]] = cot_latest if isinstance(cot_latest, list) else []
        rate_path_snaps: dict[str, Any] = rp_raw if isinstance(rp_raw, dict) else {}
        calendar: list[dict[str, Any]] = cal_items if isinstance(cal_items, list) else []
        anchors: list[dict[str, Any]] = live_anchors if isinstance(live_anchors, list) else []
        a_res: dict[str, Any] | None = a_share_res if isinstance(a_share_res, dict) else None

        # 若尚未有持久化的利率路径快照但库内已有美债短端序列，即时自举并回读
        if not rate_path_snaps.get("latest") and s_map.get("US_3M"):
            boot_rows = build_fed_rate_path_snapshots(s_map)
            if boot_rows:
                await self._lake.run_async(self._lake.upsert_global_rate_path_snapshots, boot_rows)
                rate_path_snaps = await self._lake.run_async(self._lake.get_global_rate_path_snapshots, "FED")

        liquidity = self._build_liquidity_panel(s_map, l_map)
        rates = self._build_rates_panel(s_map, l_map, rate_path_snaps)
        cycle_risk = self._build_cycle_and_risk_panel(s_map, l_map, anchors, rates)
        flows_positioning = self._build_flows_positioning_panel(s_map, l_map, cot_rows, anchors, rates, cycle_risk)
        playbook = self._build_two_tier_equity_playbook(liquidity, rates, cycle_risk, anchors, a_res)

        has_fred = any(
            k in l_map for k in ("US_HY_OAS", "US_NFCI", "US_SAHM_RULE", "US_SLOOS_CI")
        )
        has_official_direct = any(
            k in l_map for k in ("US_TGA_BALANCE", "US_ON_RRP", "US_DEBT_TOTAL", "CB_RATE_EU")
        )
        has_phase2_direct = bool(cot_rows) or any(
            k in l_map for k in ("OECD_CLI_US", "IMF_GDP_US", "US_10Y_REAL_TIPS", "GLOBAL_VIX")
        )
        has_domestic = any(
            k in l_map for k in ("CN_10Y", "US_10Y", "CN_PMI_MFG", "CN_M2_YOY")
        )
        if has_fred and has_domestic:
            data_mode = "full_global"
            data_mode_label = "全量全球模式（国内底座 + 全部海外官方源含 FRED 信用/衰退雷达）"
        elif has_official_direct and has_phase2_direct and has_domestic:
            data_mode = "hybrid_direct"
            data_mode_label = "全维免代理直连模式（国内 + NY Fed / 财政部TIPS / CBOE / ECB / BIS / OECD / IMF / CFTC 已直连 · FRED 信用/萨姆可选海外通道）"
        elif has_official_direct and has_domestic:
            data_mode = "hybrid_direct"
            data_mode_label = "混合免代理直连模式（国内底座 + NY Fed / 美国财政部 / BIS 已直连 · FRED 需海外通道）"
        elif has_domestic:
            data_mode = "domestic_direct"
            data_mode_label = "无代理国内直连模式（已就绪，可选配独立海外通道解锁联储/信用利差）"
        elif has_fred or has_official_direct:
            data_mode = "overseas_only"
            data_mode_label = "海外官方源模式"
        else:
            data_mode = "empty"
            data_mode_label = "等待首次同步"

        open_rai = cycle_risk.get("open_rai") or {}
        fedwatch = rates.get("fedwatch") or {}
        yen_carry = flows_positioning.get("yen_carry_fragility") or {}

        banner = {
            "liquidity_regime": liquidity["regime"],
            "liquidity_signal": liquidity["signal"],
            "cycle_quadrant": cycle_risk["quadrant"]["code"],
            "cycle_quadrant_label": cycle_risk["quadrant"]["label"],
            "dollar_smile_zone": cycle_risk["dollar_smile"]["zone"],
            "dollar_smile_label": cycle_risk["dollar_smile"]["label"],
            "risk_temperature": cycle_risk["risk_temperature"],
            "risk_regime_label": cycle_risk["risk_regime_label"],
            "open_rai_score": open_rai.get("score"),
            "open_rai_label": open_rai.get("regime_label", "待同步"),
            "fedwatch_12m_bp": fedwatch.get("cum_12m_change_bp"),
            "yen_carry_score": yen_carry.get("score"),
            "cio_headline": playbook["cio_headline"],
        }

        payload = {
            "as_of": now_cn.strftime("%Y-%m-%d %H:%M:%S"),
            "data_mode": data_mode,
            "data_mode_label": data_mode_label,
            "sync_in_progress": sync_in_progress,
            "last_sync_at": self._last_sync_at,
            "lake_stats": stats,
            "network": self.get_network_config_masked(),
            "banner": banner,
            "liquidity": liquidity,
            "rates": rates,
            "cycle_risk": cycle_risk,
            "flows_positioning": flows_positioning,
            "cross_asset_anchors": anchors,
            "playbook": playbook,
            "calendar": calendar,
            "black_swan_alerts": self.evaluate_black_swan_alerts(
                liquidity=liquidity,
                rates=rates,
                cycle_risk=cycle_risk,
                anchors=anchors,
                flows_positioning=flows_positioning,
            ),
        }

        if include_live_anchors and stats["row_count"] > 0:
            await self._cache.set(cache_key, payload, ttl_seconds=60.0)
        return payload

    async def get_series_history(self, series_id: str, limit: int = 500) -> dict[str, Any]:
        """返回指定宏观序列元数据及历史点位（供图表交互钻取）。"""
        spec = MACRO_SERIES_CATALOG.get(series_id)
        rows = await self._lake.run_async(self._lake.get_global_macro_series, series_id, limit)
        return {
            "series_id": series_id,
            "name": spec.name if spec else series_id,
            "region": spec.region if spec else "GLOBAL",
            "category": spec.category if spec else "macro",
            "frequency": spec.frequency if spec else "daily",
            "unit": spec.unit if spec else "",
            "description": spec.description if spec else "",
            "points": rows,
        }

    # =========================================================================
    # 4. L1 全球流动性管道量化模型
    # =========================================================================
    def _build_liquidity_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        fed_s_raw = s_map.get("US_FED_ASSETS", [])
        # 同源口径防阶跃：若存在 FRED WALCL 主源，则剔除 nyfed_soma 仅组合口径避免周间虚假 350B 跳变
        fred_fed = [r for r in fed_s_raw if str(r.get("source") or "").startswith("fred")]
        fed_s = fred_fed if len(fred_fed) >= 10 else fed_s_raw
        tga_s = s_map.get("US_TGA_BALANCE", [])
        rrp_s = s_map.get("US_ON_RRP", [])
        res_s = s_map.get("US_BANK_RESERVES", [])

        # 精确对齐周三美联储总资产日期计算 USD Net Liquidity = WALCL - WDTGAL - RRP（全量单位：USD Billions）
        net_liq_series: list[dict[str, Any]] = []
        for row in fed_s:
            d = str(row["obs_date"])
            walcl = float(row["value"])
            tga_v = _align_ffill_value(tga_s, d)
            rrp_v = _align_ffill_value(rrp_s, d)
            # TGA 为净流动性主项，缺失时跳过该历史点避免以 0 代替制造阶梯断崖
            if tga_v is None:
                continue
            rrp_use = rrp_v if rrp_v is not None else 0.0
            net_v = round(walcl - tga_v - rrp_use, 2)
            net_liq_series.append(
                {
                    "date": d,
                    "net_liquidity_b": net_v,
                    "fed_assets_b": round(walcl, 2),
                    "tga_b": round(tga_v, 2),
                    "rrp_b": round(rrp_use, 2),
                }
            )

        net_latest = net_liq_series[-1]["net_liquidity_b"] if net_liq_series else None
        net_as_of = net_liq_series[-1]["date"] if net_liq_series else None
        delta_4w = (
            round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-5]["net_liquidity_b"], 2)
            if len(net_liq_series) >= 5
            else None
        )
        delta_13w = (
            round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-14]["net_liquidity_b"], 2)
            if len(net_liq_series) >= 14
            else None
        )
        yoy_pct = (
            round(
                (net_liq_series[-1]["net_liquidity_b"] / net_liq_series[-53]["net_liquidity_b"] - 1.0) * 100.0,
                2,
            )
            if len(net_liq_series) >= 53 and net_liq_series[-53]["net_liquidity_b"] > 0
            else None
        )

        # 金融管道压力探针（银行准备金 + 常备回购 + 贴现窗口）
        reserves_b, reserves_dt = _latest_val(res_s)
        srf_b, _ = _latest_val(s_map.get("US_SRF_USAGE", []))
        dw_b, _ = _latest_val(s_map.get("US_DISCOUNT_WINDOW", []))
        plumbing_flags: list[str] = []
        plumbing_level = "normal"
        if reserves_b is not None and reserves_b < 2900.0:
            plumbing_flags.append(f"商业银行准备金降至 {reserves_b:.0f}B，逼近稀缺警戒线 (<2900B)")
            plumbing_level = "elevated"
        if dw_b is not None and dw_b >= 15.0:
            plumbing_flags.append(f"美联储贴现窗口借款脉冲至 {dw_b:.1f}B，警惕中小银行流动性挤兑")
            plumbing_level = "critical"
        if srf_b is not None and srf_b >= 20.0:
            plumbing_flags.append(f"常备回购工具 SRF 用量升至 {srf_b:.1f}B，货币市场资金偏紧")
            plumbing_level = "critical" if plumbing_level == "critical" else "elevated"

        # G5 央行资产负债表/广义流动性扩散追踪（Fed / ECB / BoJ / PBoC / BoE）
        cb_pulses: list[dict[str, Any]] = []
        expanding_cnt = 0
        tracked_cnt = 0
        for sid, label, steps, unit_lbl in (
            ("US_FED_ASSETS", "美联储总资产", 13, "十亿美元"),
            ("EU_ECB_ASSETS", "欧洲央行总资产", 13, "十亿欧元"),
            ("JP_BOJ_ASSETS", "日本央行总资产", 3, "万亿日元"),
            ("CN_PBOC_ASSETS", "中国央行总资产 (BIS)", 3, "十亿美元"),
            ("GB_BOE_ASSETS", "英国央行总资产 (BIS)", 3, "十亿美元"),
            ("CN_M2_YOY", "中国 M2 同比", 3, "%"),
        ):
            seq = s_map.get(sid, [])
            val, dt = _latest_val(seq)
            if val is None:
                continue
            tracked_cnt += 1
            chg = _delta_lookback(seq, steps) if sid == "CN_M2_YOY" else _pct_change_lookback(seq, steps)
            is_exp = (chg is not None and chg > 0.15) if sid != "CN_M2_YOY" else (val >= 7.5 and (chg is None or chg >= -0.3))
            if is_exp:
                expanding_cnt += 1
            cb_pulses.append(
                {
                    "series_id": sid,
                    "label": label,
                    "value": round(val, 2),
                    "unit": unit_lbl,
                    "obs_date": dt,
                    "momentum_3m": chg,
                    "stance": "扩表/宽松" if is_exp else "缩表/偏紧",
                }
            )

        # BIS 全球离岸美元跨境信贷周期 (WS_GLI)
        gli_seq = s_map.get("BIS_GLI_USD_NONUS", [])
        gli_val, gli_dt = _latest_val(gli_seq)
        gli_yoy = _pct_change_lookback(gli_seq, 4) if len(gli_seq) > 4 else None
        bis_cross_border = {
            "available": gli_val is not None,
            "usd_nonus_credit_b": round(gli_val, 1) if gli_val is not None else None,
            "as_of": gli_dt,
            "yoy_pct": gli_yoy,
            "history": [
                {"date": str(r["obs_date"])[:7], "value_b": round(float(r["value"]), 1)}
                for r in gli_seq[-16:]
            ],
        }

        # 中国内生货币与信用脉冲（100% 国内无代理底座）
        m2_yoy, m2_dt = _latest_val(s_map.get("CN_M2_YOY", []))
        m1_yoy, _ = _latest_val(s_map.get("CN_M1_YOY", []))
        m1_m2_scissors = round(m1_yoy - m2_yoy, 2) if (m1_yoy is not None and m2_yoy is not None) else None
        sf_latest, sf_dt = _latest_val(s_map.get("CN_SOCIAL_FIN_FLOW", []))
        sf_3m_sum = (
            round(sum(float(x["value"]) for x in s_map["CN_SOCIAL_FIN_FLOW"][-3:]), 1)
            if len(s_map.get("CN_SOCIAL_FIN_FLOW", [])) >= 3
            else None
        )
        lpr1y, _ = _latest_val(s_map.get("CN_LPR_1Y", []))
        lpr5y, _ = _latest_val(s_map.get("CN_LPR_5Y", []))
        rrr, _ = _latest_val(s_map.get("CN_RRR_LARGE", []))
        fx_res, _ = _latest_val(s_map.get("CN_FX_RESERVES", []))
        gold_res, _ = _latest_val(s_map.get("CN_GOLD_RESERVES", []))

        # 合并中国 M1/M2 月度历史图序列（最近 36 个月）
        m1_by_dt = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("CN_M1_YOY", [])}
        china_money_chart = [
            {
                "date": str(r["obs_date"])[:7],
                "m2_yoy": round(float(r["value"]), 2),
                "m1_yoy": round(m1_by_dt[str(r["obs_date"])], 2) if str(r["obs_date"]) in m1_by_dt else None,
                "scissors": (
                    round(m1_by_dt[str(r["obs_date"])] - float(r["value"]), 2)
                    if str(r["obs_date"]) in m1_by_dt
                    else None
                ),
            }
            for r in s_map.get("CN_M2_YOY", [])[-36:]
        ]

        # 综合流动性周期定性
        if net_latest is not None and delta_13w is not None:
            if delta_13w >= 180.0 and plumbing_level == "normal":
                regime, signal = "expanding", "美元流动性扩张顺风"
            elif delta_13w <= -180.0 or plumbing_level == "critical":
                regime, signal = "tightening", "美元流动性收缩逆风"
            elif delta_4w is not None and delta_4w <= -150.0:
                regime, signal = "draining", "短期 TGA/逆回购抽水承压"
            else:
                regime, signal = "neutral", "全球流动性存量震荡"
        elif m2_yoy is not None:
            if m1_m2_scissors is not None and m1_m2_scissors > -4.0 and m2_yoy >= 7.5:
                regime, signal = "cn_easing", "国内宽货币向实体传导改善（海外联储源待同步）"
            else:
                regime, signal = "domestic_neutral", "国内流动性平稳（海外联储源待同步）"
        else:
            regime, signal = "unavailable", "待同步流动性数据"

        return {
            "regime": regime,
            "signal": signal,
            "usd_net_liquidity": {
                "available": net_latest is not None,
                "as_of": net_as_of,
                "fed_assets_source": str(l_map["US_FED_ASSETS"]["source"]) if "US_FED_ASSETS" in l_map else "",
                "net_liquidity_b": net_latest,
                "fed_assets_b": net_liq_series[-1]["fed_assets_b"] if net_liq_series else None,
                "tga_b": (
                    round(float(l_map["US_TGA_BALANCE"]["value"]), 2)
                    if "US_TGA_BALANCE" in l_map
                    else (net_liq_series[-1]["tga_b"] if net_liq_series else None)
                ),
                "rrp_b": (
                    round(float(l_map["US_ON_RRP"]["value"]), 2)
                    if "US_ON_RRP" in l_map
                    else (net_liq_series[-1]["rrp_b"] if net_liq_series else None)
                ),
                "bank_reserves_b": round(reserves_b, 2) if reserves_b is not None else None,
                "bank_reserves_date": reserves_dt,
                "srf_usage_b": round(srf_b, 2) if srf_b is not None else None,
                "discount_window_b": round(dw_b, 2) if dw_b is not None else None,
                "delta_4w_b": delta_4w,
                "delta_13w_b": delta_13w,
                "yoy_pct": yoy_pct,
                "plumbing_stress_level": plumbing_level,
                "plumbing_flags": plumbing_flags,
                "history": net_liq_series[-104:],
            },
            "cb_balance_pulses": cb_pulses,
            "cb_expanding_count": expanding_cnt,
            "cb_tracked_count": tracked_cnt,
            "bis_cross_border_usd": bis_cross_border,
            "china_credit_pulse": {
                "as_of": m2_dt or sf_dt,
                "m2_yoy": round(m2_yoy, 2) if m2_yoy is not None else None,
                "m1_yoy": round(m1_yoy, 2) if m1_yoy is not None else None,
                "m1_m2_scissors": m1_m2_scissors,
                "social_fin_latest_yi": round(sf_latest, 1) if sf_latest is not None else None,
                "social_fin_3m_yi": sf_3m_sum,
                "lpr_1y": round(lpr1y, 2) if lpr1y is not None else None,
                "lpr_5y": round(lpr5y, 2) if lpr5y is not None else None,
                "rrr_large": round(rrr, 2) if rrr is not None else None,
                "fx_reserves_usd_yi": round(fx_res, 1) if fx_res is not None else None,
                "gold_reserves_wan_oz": round(gold_res, 1) if gold_res is not None else None,
                "history": china_money_chart,
            },
        }

    # =========================================================================
    # 5. L2 全球央行利率矩阵与美中收益率曲线拆解
    # =========================================================================
    def _build_rates_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
        rate_path_snaps: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # 1. 美/中收益率曲线点位
        def _v(sid: str) -> float | None:
            return round(float(l_map[sid]["value"]), 3) if sid in l_map else None

        us_3m, us_2y, us_5y, us_10y, us_30y = _v("US_3M"), _v("US_2Y"), _v("US_5Y"), _v("US_10Y"), _v("US_30Y")
        cn_2y, cn_5y, cn_10y, cn_30y = _v("CN_2Y"), _v("CN_5Y"), _v("CN_10Y"), _v("CN_30Y")
        eu_10y = _v("EU_10Y")
        us_2s10s_bp = round((us_10y - us_2y) * 100.0, 1) if (us_10y is not None and us_2y is not None) else None
        us_3m10y_bp = round((us_10y - us_3m) * 100.0, 1) if (us_10y is not None and us_3m is not None) else None
        cn_2s10s_bp = round((cn_10y - cn_2y) * 100.0, 1) if (cn_10y is not None and cn_2y is not None) else None
        cn_us_10y_bp = round((cn_10y - us_10y) * 100.0, 1) if (cn_10y is not None and us_10y is not None) else None

        # 2. 收益率曲线 20 日四象限形态判定（Bull/Bear Steepening & Flattening）
        us2y_chg20 = _delta_lookback(s_map.get("US_2Y", []), 20)
        us10y_chg20 = _delta_lookback(s_map.get("US_10Y", []), 20)
        curve_regime = "neutral"
        curve_label = "曲线平稳震荡"
        curve_implication = "短长端利率变动温和，估值定价以盈利与基本面为主"
        if us2y_chg20 is not None and us10y_chg20 is not None:
            d2_bp = round(us2y_chg20 * 100.0, 1)
            d10_bp = round(us10y_chg20 * 100.0, 1)
            slope_chg = d10_bp - d2_bp
            if d2_bp <= -8.0 and slope_chg >= 5.0:
                curve_regime = "bull_steepening"
                curve_label = "牛陡（短端快降）"
                curve_implication = "市场加速定价降息；若信用利差保持低位利好成长股与黄金，若利差飙升则警惕衰退式降息"
            elif d10_bp >= 8.0 and slope_chg >= 5.0:
                curve_regime = "bear_steepening"
                curve_label = "熊陡（长端急升）"
                curve_implication = "再通胀或美债供给/赤字担忧推升长端，压制高估值科技股与长债，相对利好能源资源与金融"
            elif d10_bp <= -8.0 and slope_chg <= -5.0:
                curve_regime = "bull_flattening"
                curve_label = "牛平（长端下行）"
                curve_implication = "通胀降温与增长放缓共振，利好主权长债、优质红利与低负债核心成长"
            elif d2_bp >= 8.0 and slope_chg <= -5.0:
                curve_regime = "bear_flattening"
                curve_label = "熊平（短端紧缩）"
                curve_implication = "美联储鹰派再定价推高短端利率，现金与美元占优，全面压制风险资产估值"
        else:
            d2_bp, d10_bp = None, None

        # 3. 美债 10Y 三因子结构拆解（名义 = TIPS 实际利率 + 盈亏平衡通胀，叠加期限溢价）
        real_10y = _v("US_10Y_REAL_TIPS")
        be_10y = _v("US_10Y_BREAKEVEN")
        fwd_5y5y = _v("US_5Y5Y_INFLATION")
        tp_10y = _v("US_10Y_TERM_PREMIUM")
        real_chg20_bp = (
            round(float(_delta_lookback(s_map.get("US_10Y_REAL_TIPS", []), 20) or 0.0) * 100.0, 1)
            if len(s_map.get("US_10Y_REAL_TIPS", [])) > 20
            else None
        )
        be_chg20_bp = (
            round(float(_delta_lookback(s_map.get("US_10Y_BREAKEVEN", []), 20) or 0.0) * 100.0, 1)
            if len(s_map.get("US_10Y_BREAKEVEN", [])) > 20
            else None
        )

        # 对齐最近 180 天美债三因子历史曲线
        real_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("US_10Y_REAL_TIPS", [])}
        be_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("US_10Y_BREAKEVEN", [])}
        tp_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("US_10Y_TERM_PREMIUM", [])}
        cn10_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("CN_10Y", [])}
        decomp_history: list[dict[str, Any]] = []
        for row in s_map.get("US_10Y", [])[-180:]:
            d = str(row["obs_date"])
            decomp_history.append(
                {
                    "date": d,
                    "us10y": round(float(row["value"]), 3),
                    "real_tips": round(real_map[d], 3) if d in real_map else None,
                    "breakeven": round(be_map[d], 3) if d in be_map else None,
                    "term_premium": round(tp_map[d], 3) if d in tp_map else None,
                    "cn10y": round(cn10_map[d], 3) if d in cn10_map else None,
                }
            )

        # 4. 全球主要央行政策利率矩阵与加降息扩散指数
        cb_rows: list[dict[str, Any]] = []
        cut_cnt = 0
        hike_cnt = 0
        hold_cnt = 0
        for sid, cb_name, reg, cpi_sid in _CORE_CB_META:
            seq = s_map.get(sid, [])
            # 若 BIS CB_RATE_US 暂未落库，则诚实以官方 US_EFFR 作为美国政策基准代理
            used_sid = sid
            if not seq and sid == "CB_RATE_US" and s_map.get("US_EFFR"):
                seq = s_map["US_EFFR"]
                used_sid = "US_EFFR"
            if not seq:
                continue
            rate_now = float(seq[-1]["value"])
            obs_dt = str(seq[-1]["obs_date"])
            # 按约 6 个月回溯判断加息/降息/维持周期（月频取 6 步，日频取 120 步）
            lb_steps = 120 if used_sid == "US_EFFR" else 6
            prev_idx = max(0, len(seq) - 1 - lb_steps)
            chg_6m_bp = round((rate_now - float(seq[prev_idx]["value"])) * 100.0, 1) if len(seq) > 1 else 0.0
            if chg_6m_bp <= -15.0:
                stance = "降息周期"
                cut_cnt += 1
            elif chg_6m_bp >= 15.0:
                stance = "加息周期"
                hike_cnt += 1
            else:
                stance = "高位/维持" if rate_now >= 3.5 else "温和维持"
                hold_cnt += 1

            cpi_val = _v(cpi_sid) if cpi_sid else None
            real_policy_rate = round(rate_now - cpi_val, 2) if cpi_val is not None else None
            cb_rows.append(
                {
                    "series_id": used_sid,
                    "name": cb_name,
                    "region": reg,
                    "rate_pct": round(rate_now, 2),
                    "obs_date": obs_dt,
                    "chg_6m_bp": chg_6m_bp,
                    "stance": stance,
                    "cpi_yoy": cpi_val,
                    "real_policy_rate": real_policy_rate,
                }
            )

        net_cutting_diffusion = cut_cnt - hike_cnt
        if net_cutting_diffusion >= 2:
            cb_cycle_label = f"全球央行同步宽松期（降息 {cut_cnt} 家 vs 加息 {hike_cnt} 家）"
        elif net_cutting_diffusion <= -2:
            cb_cycle_label = f"全球央行紧缩逆风期（加息 {hike_cnt} 家 vs 降息 {cut_cnt} 家）"
        elif cb_rows:
            cb_cycle_label = f"全球货币政策异步分化期（降息 {cut_cnt} / 维持 {hold_cnt} / 加息 {hike_cnt}）"
        else:
            cb_cycle_label = "央行利率矩阵待同步"

        # 5. 自研免密 FedWatch 隐含利率路径与 7D/30D 鹰鸽再定价偏移
        fedwatch = self._build_fedwatch_panel(rate_path_snaps or {})

        return {
            "us_curve": {
                "3M": us_3m, "2Y": us_2y, "5Y": us_5y, "10Y": us_10y, "30Y": us_30y,
                "as_of": l_map["US_10Y"]["obs_date"] if "US_10Y" in l_map else None,
            },
            "cn_curve": {
                "2Y": cn_2y, "5Y": cn_5y, "10Y": cn_10y, "30Y": cn_30y,
                "as_of": l_map["CN_10Y"]["obs_date"] if "CN_10Y" in l_map else None,
            },
            "spreads": {
                "us_2s10s_bp": us_2s10s_bp,
                "us_3m10y_bp": us_3m10y_bp,
                "cn_2s10s_bp": cn_2s10s_bp,
                "cn_us_10y_spread_bp": cn_us_10y_bp,
                "eu_10y": eu_10y,
                "us_effr": _v("US_EFFR"),
                "us_sofr": _v("US_SOFR"),
            },
            "curve_regime": {
                "code": curve_regime,
                "label": curve_label,
                "us2y_chg_20d_bp": d2_bp,
                "us10y_chg_20d_bp": d10_bp,
                "implication": curve_implication,
            },
            "us10y_decomposition": {
                "nominal_10y": us_10y,
                "real_10y_tips": real_10y,
                "breakeven_10y": be_10y,
                "forward_5y5y": fwd_5y5y,
                "term_premium_10y": tp_10y,
                "real_chg_20d_bp": real_chg20_bp,
                "breakeven_chg_20d_bp": be_chg20_bp,
                "history": decomp_history,
            },
            "fedwatch": fedwatch,
            "central_banks": cb_rows,
            "cb_diffusion": {
                "cut_count": cut_cnt,
                "hike_count": hike_cnt,
                "hold_count": hold_cnt,
                "net_cutting": net_cutting_diffusion,
                "label": cb_cycle_label,
            },
        }

    @staticmethod
    def _build_fedwatch_panel(snaps: dict[str, Any]) -> dict[str, Any]:
        """整理美联储隐含利率路径与 T-7D / T-30D 鹰鸽再定价偏移（bp）。"""
        latest: list[dict[str, Any]] = list(snaps.get("latest") or [])
        if not latest:
            return {
                "available": False,
                "source": "",
                "snapshot_date": None,
                "date_7d": None,
                "date_30d": None,
                "current_rate": None,
                "terminal_rate": None,
                "cum_12m_change_bp": None,
                "repricing_7d_bp": None,
                "repricing_30d_bp": None,
                "repricing_label": "待同步短端曲线",
                "next_meeting": None,
                "meetings": [],
            }
        map_7d = {str(r["meeting_date"]): float(r["implied_rate"]) for r in (snaps.get("snap_7d") or []) if r.get("implied_rate") is not None}
        map_30d = {str(r["meeting_date"]): float(r["implied_rate"]) for r in (snaps.get("snap_30d") or []) if r.get("implied_rate") is not None}

        meetings: list[dict[str, Any]] = []
        for r in latest[:8]:
            mdate = str(r["meeting_date"])
            impl = float(r["implied_rate"]) if r.get("implied_rate") is not None else None
            i7 = map_7d.get(mdate)
            i30 = map_30d.get(mdate)
            meetings.append(
                {
                    "meeting_date": mdate,
                    "implied_rate": round(impl, 3) if impl is not None else None,
                    "implied_7d": round(i7, 3) if i7 is not None else None,
                    "implied_30d": round(i30, 3) if i30 is not None else None,
                    "repricing_7d_bp": round((impl - i7) * 100.0, 1) if (impl is not None and i7 is not None) else None,
                    "repricing_30d_bp": round((impl - i30) * 100.0, 1) if (impl is not None and i30 is not None) else None,
                    "prob_cut_50bp": float(r.get("prob_cut_50bp") or 0.0),
                    "prob_cut_25bp": float(r.get("prob_cut_25bp") or 0.0),
                    "prob_hold": float(r.get("prob_hold") or 0.0),
                    "prob_hike_25bp": float(r.get("prob_hike_25bp") or 0.0),
                    "cum_change_bp": float(r.get("cum_change_bp") or 0.0),
                }
            )

        last_m = meetings[-1]
        rep_7d = next((m["repricing_7d_bp"] for m in reversed(meetings) if m["repricing_7d_bp"] is not None), None)
        rep_30d = next((m["repricing_30d_bp"] for m in reversed(meetings) if m["repricing_30d_bp"] is not None), None)
        if rep_7d is not None and rep_7d >= 15.0:
            rep_lbl = f"鹰派再定价升温（7日上移 {rep_7d:+.0f}bp）"
        elif rep_7d is not None and rep_7d <= -15.0:
            rep_lbl = f"鸽派降息预期强化（7日下移 {rep_7d:+.0f}bp）"
        elif rep_30d is not None and rep_30d >= 20.0:
            rep_lbl = f"月度偏鹰重定价（30日 {rep_30d:+.0f}bp）"
        elif rep_30d is not None and rep_30d <= -20.0:
            rep_lbl = f"月度偏鸽重定价（30日 {rep_30d:+.0f}bp）"
        else:
            rep_lbl = "市场利率路径预期相对平稳"

        return {
            "available": True,
            "source": str(latest[0].get("source") or "ust_forward_bootstrap"),
            "snapshot_date": snaps.get("latest_date"),
            "date_7d": snaps.get("date_7d"),
            "date_30d": snaps.get("date_30d"),
            "current_rate": float(latest[0]["current_rate"]) if latest[0].get("current_rate") is not None else None,
            "terminal_rate": last_m["implied_rate"],
            "cum_12m_change_bp": last_m["cum_change_bp"],
            "repricing_7d_bp": rep_7d,
            "repricing_30d_bp": rep_30d,
            "repricing_label": rep_lbl,
            "next_meeting": meetings[0] if meetings else None,
            "meetings": meetings,
        }

    # =========================================================================
    # 6. L3 增长-通胀四象限、衰退/信用雷达与美元微笑曲线
    # =========================================================================
    def _build_cycle_and_risk_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
        anchors: list[dict[str, Any]],
        rates: dict[str, Any],
    ) -> dict[str, Any]:
        def _v(sid: str) -> float | None:
            return round(float(l_map[sid]["value"]), 3) if sid in l_map else None

        # --- A. 增长动量轴 [-100, +100]（严格可审计因子明细，融合 OECD CLI 领先指标） ---
        g_signals: list[dict[str, Any]] = []
        cli_us = _v("OECD_CLI_US")
        if cli_us is not None:
            sc = _clamp((cli_us - 100.0) * 26.0, -45.0, 45.0)
            g_signals.append({"name": "OECD美国领先指标CLI", "value": cli_us, "score": round(sc, 1)})
        cli_cn = _v("OECD_CLI_CN")
        if cli_cn is not None:
            sc = _clamp((cli_cn - 100.0) * 16.0, -40.0, 40.0)
            g_signals.append({"name": "OECD中国领先指标CLI", "value": cli_cn, "score": round(sc, 1)})
        cn_pmi = _v("CN_PMI_MFG")
        if cn_pmi is not None:
            sc = _clamp((cn_pmi - 50.0) * 18.0, -45.0, 45.0)
            g_signals.append({"name": "中国制造业PMI", "value": cn_pmi, "score": round(sc, 1)})
        de_ifo = _v("DE_IFO")
        if de_ifo is not None:
            sc = _clamp((de_ifo - 90.0) * 3.5, -35.0, 35.0)
            g_signals.append({"name": "德国IFO景气", "value": de_ifo, "score": round(sc, 1)})
        sahm = _v("US_SAHM_RULE")
        if sahm is not None:
            sc = _clamp((0.25 - sahm) * 120.0, -60.0, 30.0)
            g_signals.append({"name": "美国萨姆规则(反向)", "value": sahm, "score": round(sc, 1)})
        sloos = _v("US_SLOOS_CI")
        if sloos is not None:
            sc = _clamp((10.0 - sloos) * 1.4, -45.0, 35.0)
            g_signals.append({"name": "SLOOS银行信贷(反向)", "value": sloos, "score": round(sc, 1)})
        hy_oas = _v("US_HY_OAS")
        if hy_oas is not None:
            sc = _clamp((4.0 - hy_oas) * 24.0, -60.0, 40.0)
            g_signals.append({"name": "美国高收益债利差(反向)", "value": hy_oas, "score": round(sc, 1)})
        us_2s10s = rates["spreads"]["us_2s10s_bp"]
        if us_2s10s is not None:
            sc = _clamp(us_2s10s * 0.35, -30.0, 30.0)
            g_signals.append({"name": "美债2s10s斜率", "value": us_2s10s, "score": round(sc, 1)})

        growth_score = (
            round(_clamp(sum(x["score"] for x in g_signals) / max(1, len(g_signals)) * 1.8, -100.0, 100.0), 1)
            if g_signals
            else 0.0
        )

        # --- B. 通胀动量轴 [-100, +100]（以全球央行 2.3%-2.5% 为中性锚） ---
        i_signals: list[dict[str, Any]] = []
        us_cpi = _v("US_CPI_YOY")
        if us_cpi is not None:
            sc = _clamp((us_cpi - 2.5) * 28.0, -55.0, 65.0)
            i_signals.append({"name": "美国CPI同比", "value": us_cpi, "score": round(sc, 1)})
        us_pce = _v("US_CORE_PCE_YOY")
        if us_pce is not None:
            sc = _clamp((us_pce - 2.4) * 32.0, -55.0, 65.0)
            i_signals.append({"name": "美国核心PCE", "value": us_pce, "score": round(sc, 1)})
        be10 = _v("US_10Y_BREAKEVEN")
        if be10 is not None:
            sc = _clamp((be10 - 2.30) * 75.0, -45.0, 55.0)
            i_signals.append({"name": "美债10Y通胀预期", "value": be10, "score": round(sc, 1)})
        cn_cpi = _v("CN_CPI_YOY")
        if cn_cpi is not None:
            sc = _clamp((cn_cpi - 1.5) * 18.0, -35.0, 35.0)
            i_signals.append({"name": "中国CPI同比", "value": cn_cpi, "score": round(sc, 1)})
        cn_ppi = _v("CN_PPI_YOY")
        if cn_ppi is not None:
            sc = _clamp(cn_ppi * 8.0, -35.0, 35.0)
            i_signals.append({"name": "中国PPI同比", "value": cn_ppi, "score": round(sc, 1)})

        inflation_score = (
            round(_clamp(sum(x["score"] for x in i_signals) / max(1, len(i_signals)) * 1.6, -100.0, 100.0), 1)
            if i_signals
            else 0.0
        )

        # 桥水四象限判定
        if growth_score >= 0 and inflation_score < 12.0:
            q_code = "goldilocks"
            q_label = "复苏 / 金发姑娘（增长韧性 · 通胀温和）"
            q_desc = "全球股票与成长风格黄金窗口，信用债与新兴市场顺风"
            q_winners = ["美股科技成长", "新兴市场与港A核心资产", "高收益信用债"]
        elif growth_score >= 0 and inflation_score >= 12.0:
            q_code = "reflation"
            q_label = "过热 / 再通胀（增长偏强 · 通胀粘性）"
            q_desc = "大宗商品、能源资源与顺周期价值占优，长久期债券与高估值受折现率压制"
            q_winners = ["能源与工业金属", "顺周期/资源价值股", "黄金与抗通胀资产"]
        elif growth_score < 0 and inflation_score >= 12.0:
            q_code = "stagflation"
            q_label = "滞胀警戒（增长放缓 · 通胀顽固）"
            q_desc = "经典股债双杀高危象限，现金美元、黄金、能源与高股息红利相对抗跌"
            q_winners = ["黄金与美元现金", "能源供给链", "高股息红利防御"]
        else:
            q_code = "deflation"
            q_label = "衰退 / 通缩压力（增长走弱 · 通胀回落）"
            q_desc = "主权长债、黄金与防御性必需消费占优，严控权益 Beta 与高负债周期股"
            q_winners = ["中债/美债主权长债", "黄金避险", "高股息公用事业"]

        # 构造过去 12 个月四象限移动轨迹（基于月度 PMI / CPI 真实历史序列）
        trajectory: list[dict[str, Any]] = []
        pmi_hist = s_map.get("CN_PMI_MFG", [])[-12:]
        uscpi_hist = s_map.get("US_CPI_YOY", [])
        cncpi_hist = s_map.get("CN_CPI_YOY", [])
        for row in pmi_hist:
            ym = str(row["obs_date"])[:7]
            d_end = f"{ym}-28"
            g_pt = round(_clamp((float(row["value"]) - 50.0) * 20.0, -85.0, 85.0), 1)
            uc_v = _align_ffill_value(uscpi_hist, d_end)
            cc_v = _align_ffill_value(cncpi_hist, d_end)
            if uc_v is not None and cc_v is not None:
                i_pt = round(_clamp(((uc_v - 2.5) * 28.0 + (cc_v - 1.5) * 14.0) * 0.7, -85.0, 85.0), 1)
            elif uc_v is not None:
                i_pt = round(_clamp((uc_v - 2.5) * 28.0, -85.0, 85.0), 1)
            elif cc_v is not None:
                i_pt = round(_clamp((cc_v - 1.5) * 22.0, -85.0, 85.0), 1)
            else:
                i_pt = 0.0
            trajectory.append({"month": ym, "growth": g_pt, "inflation": i_pt})

        # --- C. 衰退与信用风险温度计 (0=极度安全, 100=系统性危局) ---
        nfci = _v("US_NFCI")
        stlfsi = _v("US_STLFSI")
        vix = _v("GLOBAL_VIX")
        ig_oas = _v("US_IG_OAS")
        ccc_oas = _v("US_CCC_OAS")
        claims_4w = _v("US_INITIAL_CLAIMS_4W")
        debt_t = _v("US_DEBT_TOTAL")
        debt_rate = _v("US_DEBT_AVG_RATE")

        risk_parts: list[float] = []
        if hy_oas is not None:
            # HY OAS 2.8% -> 15; 4.0% -> 45; 5.5% -> 82; >=7% -> 100
            risk_parts.append(_clamp((hy_oas - 2.2) / 4.5 * 100.0, 5.0, 100.0))
        if sahm is not None:
            risk_parts.append(_clamp(sahm / 0.65 * 100.0, 5.0, 100.0))
        if nfci is not None:
            # NFCI -0.5 -> 20; 0.0 -> 55; +0.8 -> 95
            risk_parts.append(_clamp(55.0 + nfci * 55.0, 5.0, 100.0))
        if vix is not None:
            risk_parts.append(_clamp((vix - 11.0) / 24.0 * 100.0, 5.0, 100.0))
        if sloos is not None:
            risk_parts.append(_clamp(35.0 + sloos * 1.1, 5.0, 100.0))
        if cn_pmi is not None and not risk_parts:
            risk_parts.append(_clamp(50.0 + (50.0 - cn_pmi) * 12.0, 15.0, 85.0))

        risk_temp = round(sum(risk_parts) / len(risk_parts), 1) if risk_parts else 45.0
        if risk_temp <= 32.0:
            risk_label = "低风险顺风区（信用与金融条件健康）"
        elif risk_temp <= 55.0:
            risk_label = "中性可控区（结构分化、局部扰动）"
        elif risk_temp <= 75.0:
            risk_label = "风险升温警戒区（警惕信用收紧与盈利下修）"
        else:
            risk_label = "系统性压力高危区（严控风险资产敞口）"

        # --- D. 美元微笑曲线（Dollar Smile）定量定位 ---
        dxy_anchor = next((a for a in anchors if a.get("code") == "DINIW"), None)
        dxy_live_price = float(dxy_anchor["price"]) if dxy_anchor else None
        dxy_price = dxy_live_price if dxy_live_price is not None else _v("USD_BROAD_INDEX")
        dxy_pct = float(dxy_anchor["pct_chg"]) if dxy_anchor else None
        # 优先使用 ETF_UUP 20D 动量；仅在存在真实 DXY(DINIW) 时才应用 103.5/99.5 绝对阈值，杜绝 USD_BROAD_INDEX(~122) 量纲误判
        usd_20d_chg = _pct_change_lookback(s_map.get("ETF_UUP", []), 20)
        if usd_20d_chg is None:
            usd_20d_chg = _pct_change_lookback(s_map.get("USD_BROAD_INDEX", []), 20)
        usd_strong = (
            (usd_20d_chg is not None and usd_20d_chg >= 0.8)
            or (dxy_live_price is not None and dxy_live_price >= 103.5)
            or (dxy_pct is not None and dxy_pct >= 0.45)
        )
        usd_weak = (
            (usd_20d_chg is not None and usd_20d_chg <= -0.8)
            or (dxy_live_price is not None and dxy_live_price <= 99.5)
            or (dxy_pct is not None and dxy_pct <= -0.45)
        )

        if usd_strong and (risk_temp >= 58.0 or (vix is not None and vix >= 23.0)):
            ds_zone = "left_stress"
            ds_label = "微笑左侧 · 避险美元走强"
            ds_desc = "全球避险情绪与美元融资需求推高美元，对新兴市场、港A股及大宗商品构成显著抽血与估值压制"
        elif usd_strong:
            ds_zone = "right_exceptionalism"
            ds_label = "微笑右侧 · 美国例外论强美元"
            ds_desc = "美国相对高利率/增长优势吸引全球资本单边流入美股，非美市场面临汇率与资金外流逆风"
        elif usd_weak and risk_temp < 62.0:
            ds_zone = "bottom_recovery"
            ds_label = "微笑底部 · 弱美元全球复苏"
            ds_desc = "美元温和走弱释放全球非美流动性，新兴市场、港股、A股核心资产与贵金属/铜迎来戴维斯双击"
        else:
            ds_zone = "neutral_range"
            ds_label = "中枢震荡 · 无单边美元挤压"
            ds_desc = "美元指数处于中枢区间，全球股市表现由各区域盈利周期与本土政策主导"

        # --- E. Phase 2 增强：Open-RAI 风险偏好、OECD CLI 多国曲线、IMF WEO 前瞻与 BIS 债务雷达 ---
        open_rai = self._build_open_rai(s_map)
        oecd_cli = self._build_oecd_cli_panel(s_map)
        imf_weo = self._build_imf_weo_panel(s_map)
        bis_debt_radar = self._build_bis_debt_radar(l_map)

        return {
            "quadrant": {
                "code": q_code,
                "label": q_label,
                "description": q_desc,
                "growth_score": growth_score,
                "inflation_score": inflation_score,
                "growth_signals": g_signals,
                "inflation_signals": i_signals,
                "favored_assets": q_winners,
                "trajectory": trajectory,
            },
            "risk_temperature": risk_temp,
            "risk_regime_label": risk_label,
            "open_rai": open_rai,
            "oecd_cli": oecd_cli,
            "imf_weo": imf_weo,
            "bis_debt_radar": bis_debt_radar,
            "recession_credit_radar": {
                "sahm_rule": sahm,
                "sloos_ci_tightening": sloos,
                "hy_oas_pct": hy_oas,
                "hy_oas_pctile": _percentile_rank(s_map.get("US_HY_OAS", []), hy_oas) if hy_oas is not None else None,
                "hy_oas_5d_chg_bp": (
                    round(float(_delta_lookback(s_map.get("US_HY_OAS", []), 5) or 0.0) * 100.0, 1)
                    if len(s_map.get("US_HY_OAS", [])) > 5
                    else None
                ),
                "ig_oas_pct": ig_oas,
                "ccc_oas_pct": ccc_oas,
                "nfci": nfci,
                "stlfsi": stlfsi,
                "vix": vix,
                "initial_claims_4w_k": claims_4w,
                "us_debt_trillions": debt_t,
                "us_debt_avg_rate_pct": debt_rate,
                "cn_gdp_yoy": _v("CN_GDP_YOY"),
                "cn_pmi_mfg": cn_pmi,
                "cn_cpi_yoy": cn_cpi,
                "cn_ppi_yoy": cn_ppi,
                "us_cpi_yoy": us_cpi,
                "us_core_pce_yoy": us_pce,
                "us_unrate": _v("US_UNRATE"),
                "de_ifo": de_ifo,
                "jp_cpi_yoy": _v("JP_CPI_YOY"),
            },
            "dollar_smile": {
                "zone": ds_zone,
                "label": ds_label,
                "description": ds_desc,
                "dxy_price": round(dxy_price, 2) if dxy_price is not None else None,
                "dxy_pct_chg": dxy_pct,
                "usd_broad_20d_chg_pct": usd_20d_chg,
            },
        }

    # =========================================================================
    # 6B. Phase 2 量化子引擎：Open-RAI / OECD CLI / IMF WEO / BIS 债务 / 资金流与 COT
    # =========================================================================
    @staticmethod
    def _build_open_rai(s_map: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """开源复刻版「高盛风险偏好指数 Open-RAI」（252日滚动 Z-Score 等权合成，[-3, +3]）。

        采用 8 组全球核心跨资产风险偏好代理（前 7 组 100% 国内/CBOE 免代理直连）：
        1. EEM/SPY（新兴 vs 发达股市）  2. IWM/SPY（小盘周期 vs 大盘）
        3. HYG/TLT（高收益信用 vs 美债）  4. HYG/LQD（垃圾债 vs 投资级压缩）
        5. QQQ/TLT（长久期科技 vs 美债）  6. SPY/GLD（权益 vs 避险黄金）
        7. -GLOBAL_VIX（恐慌波动率反向）  8. -US_HY_OAS（可选 FRED 高收益利差反向）
        """
        # 构造每个代理变量的日频字典 {date: value}
        def _to_map(sid: str) -> dict[str, float]:
            return {str(r["obs_date"]): float(r["value"]) for r in s_map.get(sid, []) if r.get("value") is not None}

        def _ratio_map(num_sid: str, den_sid: str) -> dict[str, float]:
            nm = _to_map(num_sid)
            dm = _to_map(den_sid)
            out: dict[str, float] = {}
            for d, nv in nm.items():
                dv = dm.get(d)
                if dv is not None and dv > 1e-9:
                    out[d] = nv / dv
            return out

        def _inv_map(sid: str) -> dict[str, float]:
            return {d: -v for d, v in _to_map(sid).items()}

        factor_defs: list[tuple[str, str, dict[str, float]]] = [
            ("eem_spy", "新兴/发达股市 (EEM/SPY)", _ratio_map("ETF_EEM", "ETF_SPY")),
            ("iwm_spy", "小盘/大盘风格 (IWM/SPY)", _ratio_map("ETF_IWM", "ETF_SPY")),
            ("hyg_tlt", "高收益信用/美债 (HYG/TLT)", _ratio_map("ETF_HYG", "ETF_TLT")),
            ("hyg_lqd", "信用压缩 (HYG/LQD)", _ratio_map("ETF_HYG", "ETF_LQD")),
            ("qqq_tlt", "科技成长/美债 (QQQ/TLT)", _ratio_map("ETF_QQQ", "ETF_TLT")),
            ("spy_gld", "权益/黄金避险 (SPY/GLD)", _ratio_map("ETF_SPY", "ETF_GLD")),
            ("neg_vix", "恐慌指数反向 (-VIX)", _inv_map("GLOBAL_VIX")),
            ("neg_hy_oas", "高收益债利差反向 (-HY OAS)", _inv_map("US_HY_OAS")),
        ]
        active_factors = [(k, lbl, m) for k, lbl, m in factor_defs if len(m) >= 20]
        if not active_factors:
            return {
                "available": False,
                "score": None,
                "momentum_20d": None,
                "regime_label": "待同步 ETF/VIX 日线",
                "as_of": None,
                "components": [],
                "history": [],
            }

        # 对齐公共交易日并计算单因子滚动 Z-Score（最长 252 日窗口，最少 20 日）
        all_dates = sorted({d for _, _, m in active_factors for d in m.keys()})[-260:]
        per_factor_z: dict[str, dict[str, float]] = {}
        latest_components: list[dict[str, Any]] = []

        for key, lbl, fmap in active_factors:
            fdates = sorted(fmap.keys())
            fvals = [fmap[d] for d in fdates]
            zmap: dict[str, float] = {}
            for idx, d in enumerate(fdates):
                win = fvals[max(0, idx - 251) : idx + 1]
                if len(win) < 20:
                    continue
                mean_v = sum(win) / len(win)
                var_v = sum((x - mean_v) ** 2 for x in win) / len(win)
                std_v = math.sqrt(var_v)
                z = _clamp((fvals[idx] - mean_v) / std_v, -3.0, 3.0) if std_v > 1e-9 else 0.0
                zmap[d] = round(z, 3)
            if zmap:
                per_factor_z[key] = zmap
                last_d = max(zmap.keys())
                latest_components.append(
                    {
                        "key": key,
                        "name": lbl,
                        "zscore": round(zmap[last_d], 2),
                        "as_of": last_d,
                    }
                )

        history: list[dict[str, Any]] = []
        for d in all_dates:
            zs = [zm[d] for zm in per_factor_z.values() if d in zm]
            if len(zs) >= max(2, len(per_factor_z) // 2):
                history.append({"date": d, "score": round(_clamp(sum(zs) / len(zs), -3.0, 3.0), 2)})

        if not history:
            return {
                "available": False,
                "score": None,
                "momentum_20d": None,
                "regime_label": "历史窗口样本不足",
                "as_of": None,
                "components": latest_components,
                "history": [],
            }

        latest_score = history[-1]["score"]
        mom_20d = round(latest_score - history[-21]["score"], 2) if len(history) > 20 else None
        if latest_score <= -1.5:
            reg_lbl = "极度恐慌区 (<-1.5 · 关注左侧赔率)"
        elif latest_score <= -0.5:
            reg_lbl = "风险偏好偏谨慎"
        elif latest_score >= 1.2:
            reg_lbl = "拥挤过热警戒区 (>+1.2 · 谨防回调)"
        elif latest_score >= 0.4:
            reg_lbl = "风险偏好顺风偏乐观"
        else:
            reg_lbl = "风险偏好中性均衡"

        return {
            "available": True,
            "score": latest_score,
            "momentum_20d": mom_20d,
            "regime_label": reg_lbl,
            "as_of": history[-1]["date"],
            "components": latest_components,
            "history": history[-180:],
        }

    @staticmethod
    def _build_oecd_cli_panel(s_map: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """整理 OECD 综合领先指标（USA/CHN/DEU/JPN/GBR，100 荣枯线与近 24 月对比曲线）。"""
        specs = (
            ("US", "美国", "OECD_CLI_US"),
            ("CN", "中国", "OECD_CLI_CN"),
            ("DE", "德国", "OECD_CLI_DE"),
            ("JP", "日本", "OECD_CLI_JP"),
            ("GB", "英国", "OECD_CLI_GB"),
        )
        summary: list[dict[str, Any]] = []
        by_month: dict[str, dict[str, Any]] = {}
        for code, name, sid in specs:
            seq = s_map.get(sid, [])
            val, dt = _latest_val(seq)
            if val is None:
                continue
            chg_3m = _delta_lookback(seq, 3)
            stance = (
                "扩张加速" if (val >= 100.0 and (chg_3m is None or chg_3m >= 0))
                else ("复苏爬坡" if (val < 100.0 and chg_3m is not None and chg_3m > 0.05)
                      else ("高位放缓" if val >= 100.0 else "收缩探底"))
            )
            summary.append(
                {
                    "region": code,
                    "name": name,
                    "value": round(val, 2),
                    "chg_3m": round(chg_3m, 2) if chg_3m is not None else None,
                    "obs_date": dt,
                    "stance": stance,
                }
            )
            for r in seq[-24:]:
                ym = str(r["obs_date"])[:7]
                by_month.setdefault(ym, {"month": ym})[code] = round(float(r["value"]), 2)

        history = [by_month[k] for k in sorted(by_month.keys())[-24:]]
        return {"available": len(summary) > 0, "summary": summary, "history": history}

    @staticmethod
    def _build_imf_weo_panel(s_map: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """整理 IMF WEO 官方中长期宏观预测对比矩阵与 US - RoW 增长差。"""
        cur_yr = datetime.now(CN_TZ).year
        yrs = (cur_yr, cur_yr + 1, cur_yr + 2)
        economies = (
            ("US", "美国"),
            ("CN", "中国"),
            ("DE", "德国"),
            ("JP", "日本"),
            ("GB", "英国"),
            ("IN", "印度"),
        )
        rows: list[dict[str, Any]] = []
        us_gdp_cur: float | None = None
        row_gdps_cur: list[float] = []

        for code, name in economies:
            gdp_map = {str(r["obs_date"])[:4]: round(float(r["value"]), 2) for r in s_map.get(f"IMF_GDP_{code}", [])}
            cpi_map = {str(r["obs_date"])[:4]: round(float(r["value"]), 2) for r in s_map.get(f"IMF_CPI_{code}", [])}
            debt_map = {str(r["obs_date"])[:4]: round(float(r["value"]), 1) for r in s_map.get(f"IMF_DEBT_{code}", [])}
            if not gdp_map and not cpi_map and not debt_map:
                continue
            g0 = gdp_map.get(str(yrs[0]))
            if code == "US":
                us_gdp_cur = g0
            elif g0 is not None:
                row_gdps_cur.append(g0)
            rows.append(
                {
                    "region": code,
                    "name": name,
                    "gdp_y0": g0,
                    "gdp_y1": gdp_map.get(str(yrs[1])),
                    "gdp_y2": gdp_map.get(str(yrs[2])),
                    "cpi_y0": cpi_map.get(str(yrs[0])),
                    "cpi_y1": cpi_map.get(str(yrs[1])),
                    "debt_gdp_y0": debt_map.get(str(yrs[0])),
                    "debt_gdp_y1": debt_map.get(str(yrs[1])),
                }
            )

        us_row_diff = (
            round(us_gdp_cur - (sum(row_gdps_cur) / len(row_gdps_cur)), 2)
            if (us_gdp_cur is not None and row_gdps_cur)
            else None
        )
        return {
            "available": len(rows) > 0,
            "years": list(yrs),
            "us_minus_row_gdp_y0": us_row_diff,
            "rows": rows,
        }

    @staticmethod
    def _build_bis_debt_radar(l_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """整理 BIS 私营信贷/GDP 缺口与偿债率（达利欧债务周期脆弱度雷达）。"""
        out: list[dict[str, Any]] = []
        for code, name in (("US", "美国"), ("CN", "中国"), ("JP", "日本"), ("DE", "德国"), ("GB", "英国")):
            cg = l_map.get(f"BIS_CGAP_{code}")
            dsr = l_map.get(f"BIS_DSR_{code}")
            if not cg and not dsr:
                continue
            cg_val = round(float(cg["value"]), 1) if cg else None
            dsr_val = round(float(dsr["value"]), 1) if dsr else None
            risk_tag = (
                "信贷过热警示 (>10%)" if (cg_val is not None and cg_val >= 10.0)
                else ("去杠杆修复" if (cg_val is not None and cg_val <= -5.0) else "杠杆温和")
            )
            out.append(
                {
                    "region": code,
                    "name": name,
                    "credit_gap_pct": cg_val,
                    "dsr_pct": dsr_val,
                    "as_of": (cg or dsr or {}).get("obs_date"),
                    "status": risk_tag,
                }
            )
        return out

    def _build_flows_positioning_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
        cot_rows: list[dict[str, Any]],
        anchors: list[dict[str, Any]],
        rates: dict[str, Any],
        cycle_risk: dict[str, Any],
    ) -> dict[str, Any]:
        """构建 L4 华尔街聪明钱 CFTC COT 持仓雷达、日元套息脆弱度仪表与全球 ETF 资金流向矩阵。"""
        # 1. CFTC COT 持仓与拥挤度标签
        cot_items: list[dict[str, Any]] = []
        jpy_cot: dict[str, Any] | None = None
        for r in cot_rows:
            rtype = str(r.get("report_type") or "")
            pct52 = r.get("cot_pctile_52w")
            z156 = r.get("cot_zscore_156w")
            am_net = r.get("asset_mgr_net")
            lv_net = r.get("lev_funds_net")
            mm_net = r.get("managed_money_net")
            primary_net = lv_net if rtype == "tff" else mm_net

            if pct52 is None:
                crowd = "样本积累中"
            elif pct52 >= 90.0:
                crowd = "极端拥挤多头"
            elif pct52 <= 10.0:
                crowd = "极端拥挤空头"
            elif pct52 >= 78.0:
                crowd = "偏多拥挤"
            elif pct52 <= 22.0:
                crowd = "偏空拥挤"
            else:
                crowd = "中性区间"

            # 识别长线机构（Asset Manager）与对冲基金（Leveraged Funds）的显著多空分歧
            divergence = bool(
                rtype == "tff"
                and am_net is not None
                and lv_net is not None
                and (am_net * lv_net < 0)
                and abs(am_net) > 15000
                and abs(lv_net) > 15000
            )
            item = {
                "report_type": rtype,
                "market_code": str(r.get("market_code") or ""),
                "market_name": str(r.get("market_name") or ""),
                "asset_class": str(r.get("asset_class") or ""),
                "report_date": str(r.get("report_date") or ""),
                "open_interest": float(r.get("open_interest") or 0.0),
                "asset_mgr_net": am_net,
                "lev_funds_net": lv_net,
                "dealer_net": r.get("dealer_net"),
                "managed_money_net": mm_net,
                "primary_net": primary_net,
                "net_chg_1w": r.get("net_chg_1w"),
                "cot_pctile_52w": pct52,
                "cot_zscore_156w": z156,
                "crowding_tag": crowd,
                "divergence_flag": divergence,
            }
            cot_items.append(item)
            if item["market_code"] == "097741":
                jpy_cot = item

        # 2. 日元套息交易（Yen Carry Trade）脆弱度仪表盘 (0-100)
        usdjpy_anchor = next((a for a in anchors if a.get("code") == "fx_susdjpy"), None)
        usdjpy_px = float(usdjpy_anchor["price"]) if usdjpy_anchor else None
        usdjpy_pct = float(usdjpy_anchor["pct_chg"]) if usdjpy_anchor else None
        us_rate = float(l_map["CB_RATE_US"]["value"]) if "CB_RATE_US" in l_map else (rates["spreads"].get("us_effr"))
        jp_rate = float(l_map["CB_RATE_JP"]["value"]) if "CB_RATE_JP" in l_map else None
        us_jp_spread_bp = round((us_rate - jp_rate) * 100.0, 0) if (us_rate is not None and jp_rate is not None) else None
        vix = cycle_risk["recession_credit_radar"].get("vix")

        yc_score = 22.0
        yc_factors: list[str] = []
        if usdjpy_px is not None:
            if usdjpy_px >= 158.0:
                yc_score += 24.0
                yc_factors.append(f"USD/JPY 达 {usdjpy_px:.2f} 处于财务省干预与平仓高敏感带")
            elif usdjpy_px >= 150.0:
                yc_score += 14.0
                yc_factors.append(f"USD/JPY {usdjpy_px:.2f} 偏高，积累套息多头脆弱性")
        if usdjpy_pct is not None and usdjpy_pct <= -0.85:
            yc_score += 22.0
            yc_factors.append(f"日元单日急升（USD/JPY {usdjpy_pct:+.2f}%），疑似触发套息止损盘")
        if jpy_cot is not None and jpy_cot.get("cot_pctile_52w") is not None:
            jp_pct = float(jpy_cot["cot_pctile_52w"])
            if jp_pct <= 12.0:
                yc_score += 28.0
                yc_factors.append(f"CFTC 杠杆基金日元净空头极端拥挤（52W 分位仅 {jp_pct:.1f}%）")
            elif jp_pct <= 28.0:
                yc_score += 14.0
                yc_factors.append(f"CFTC 日元杠杆空头偏拥挤（52W 分位 {jp_pct:.1f}%）")
            elif jp_pct >= 80.0:
                yc_score -= 10.0
                yc_factors.append(f"CFTC 杠杆基金已转向日元净多头（52W 分位 {jp_pct:.1f}%），空头踩踏风险缓和")
        if vix is not None and vix >= 22.0:
            yc_score += _clamp((vix - 18.0) * 1.6, 5.0, 24.0)
            yc_factors.append(f"CBOE VIX 升至 {vix:.1f}，压迫套息策略波动率目标强平")
        if jp_rate is not None and jp_rate >= 0.50:
            yc_score += 8.0
            yc_factors.append(f"日本央行利率升至 {jp_rate:.2f}%，融资端成本持续抬升")

        yc_score = round(_clamp(yc_score, 5.0, 100.0), 1)
        if yc_score >= 75.0:
            yc_lvl, yc_lbl = "critical", "高危平仓预警区"
            yc_diag = "日元套息拥挤度与波动/汇率催化共振，警惕纳指、日经、黄金等风险资产遭遇跨市场流动性抽血。"
        elif yc_score >= 55.0:
            yc_lvl, yc_lbl = "high", "脆弱度升温警戒"
            yc_diag = "日元汇率与套息仓位已具较高敏感度，密切盯防日本央行鹰派表态或美国疲软数据引发急跌。"
        elif yc_score >= 35.0:
            yc_lvl, yc_lbl = "elevated", "中等关注区间"
            yc_diag = "套息交易维持运转，但需持续跟踪美日利差变化与 CFTC 日元持仓拥挤度。"
        else:
            yc_lvl, yc_lbl = "low", "低脆弱度平稳区"
            yc_diag = "日元套息平仓系统性冲击风险较低，跨市场杠杆传导平稳。"

        yen_carry = {
            "score": yc_score,
            "level": yc_lvl,
            "label": yc_lbl,
            "usdjpy_price": round(usdjpy_px, 2) if usdjpy_px is not None else None,
            "usdjpy_pct_chg": usdjpy_pct,
            "jpy_cot_pctile_52w": jpy_cot.get("cot_pctile_52w") if jpy_cot else None,
            "jpy_lev_net": jpy_cot.get("lev_funds_net") if jpy_cot else None,
            "us_jp_policy_spread_bp": us_jp_spread_bp,
            "vix": vix,
            "factors": yc_factors or ["暂无显著套息极端拥挤信号"],
            "diagnosis": yc_diag,
        }

        # 3. 全球 13 只核心 ETF 相对强弱与动量矩阵（100% 国内新浪直连）
        etf_defs: tuple[tuple[str, str, str], ...] = (
            ("SPY", "标普500", "美股大盘"),
            ("QQQ", "纳斯达克100", "美股科技"),
            ("IWM", "罗素2000", "美股小盘"),
            ("VGK", "欧洲股市", "发达非美"),
            ("EWJ", "日本股市", "发达非美"),
            ("EEM", "新兴市场", "新兴市场"),
            ("FXI", "中国大盘", "中国离岸"),
            ("KWEB", "中概互联", "中国离岸"),
            ("TLT", "20Y+美债", "利率债券"),
            ("HYG", "高收益信用债", "信用债"),
            ("LQD", "投资级公司债", "信用债"),
            ("GLD", "黄金现货", "贵金属"),
            ("UUP", "美元指数多头", "汇率"),
        )
        etf_rows: list[dict[str, Any]] = []
        for sym, name, grp in etf_defs:
            seq = s_map.get(f"ETF_{sym}", [])
            close_v, dt = _latest_val(seq)
            if close_v is None:
                continue
            r5 = _pct_change_lookback(seq, 5)
            r20 = _pct_change_lookback(seq, 20)
            r60 = _pct_change_lookback(seq, 60)
            trend = (
                "强势领涨" if (r20 is not None and r20 >= 3.5)
                else ("温和走强" if (r20 is not None and r20 >= 0.8)
                      else ("显著走弱" if (r20 is not None and r20 <= -3.5)
                            else ("偏弱承压" if (r20 is not None and r20 <= -0.8) else "震荡整理")))
            )
            etf_rows.append(
                {
                    "symbol": sym,
                    "name": name,
                    "group": grp,
                    "close": round(close_v, 2),
                    "as_of": dt,
                    "ret_5d": r5,
                    "ret_20d": r20,
                    "ret_60d": r60,
                    "trend_label": trend,
                }
            )
        etf_rows.sort(key=lambda x: x["ret_20d"] if x["ret_20d"] is not None else -999.0, reverse=True)

        # 4. 5 大华尔街跨资产资金流比率（EM/DM、成长/小盘、信用/国债、股/金）
        ratio_defs = (
            ("EEM/SPY", "新兴 / 美股 (资金外溢度)", "ETF_EEM", "ETF_SPY", "资金向非美新兴外溢", "资金单边回流美股"),
            ("QQQ/IWM", "科技巨头 / 小盘周期", "ETF_QQQ", "ETF_IWM", "长久期大盘科技占优", "周期小盘广度扩散"),
            ("HYG/TLT", "高收益债 / 长久期美债", "ETF_HYG", "ETF_TLT", "风险偏好扩张 (Risk-On)", "避险转入主权长债"),
            ("HYG/LQD", "高收益 / 投资级 (信用压缩)", "ETF_HYG", "ETF_LQD", "低评级信用利差收敛", "信用分层避险升温"),
            ("SPY/GLD", "标普权益 / 黄金避险", "ETF_SPY", "ETF_GLD", "权益风险资产跑赢黄金", "避险/抗滞胀黄金占优"),
        )
        cross_ratios: list[dict[str, Any]] = []
        for pair, lbl, n_sid, d_sid, up_sig, dn_sig in ratio_defs:
            nm = {str(r["obs_date"]): float(r["value"]) for r in s_map.get(n_sid, [])}
            dm = {str(r["obs_date"]): float(r["value"]) for r in s_map.get(d_sid, [])}
            common = sorted(d for d in nm if d in dm and dm[d] > 1e-9)
            if len(common) < 22:
                continue
            vals = [nm[d] / dm[d] for d in common]
            cur = vals[-1]
            c20 = round((cur / vals[-21] - 1.0) * 100.0, 2)
            c60 = round((cur / vals[-61] - 1.0) * 100.0, 2) if len(vals) > 60 else None
            win = vals[-252:]
            mean_v = sum(win) / len(win)
            std_v = math.sqrt(sum((x - mean_v) ** 2 for x in win) / len(win))
            z252 = round((cur - mean_v) / std_v, 2) if std_v > 1e-9 else 0.0
            cross_ratios.append(
                {
                    "pair": pair,
                    "label": lbl,
                    "latest_ratio": round(cur, 4),
                    "chg_20d_pct": c20,
                    "chg_60d_pct": c60,
                    "zscore_252d": z252,
                    "signal": up_sig if c20 >= 0.8 else (dn_sig if c20 <= -0.8 else "相对均衡震荡"),
                }
            )

        return {
            "cot_available": len(cot_items) > 0,
            "cot_as_of": cot_items[0]["report_date"] if cot_items else None,
            "cot_positioning": cot_items,
            "yen_carry_fragility": yen_carry,
            "global_etf_flows": etf_rows,
            "cross_asset_ratios": cross_ratios,
        }

    async def get_cot_detail(self, market_code: str, limit: int = 156) -> dict[str, Any]:
        """查询单个期货品种近 3 年 CFTC COT 持仓历史（供前端钻取与 MCP 工具调用）。"""
        rows = await self._lake.run_async(self._lake.get_cftc_cot_history, market_code, limit)
        return {
            "market_code": market_code,
            "market_name": rows[-1]["market_name"] if rows else market_code,
            "count": len(rows),
            "history": rows,
        }

    # =========================================================================
    # 7. L4/L5 两级全球股市与大类资产传导剧本（全球定价锚 + 港A/ETF实盘落地）
    # =========================================================================
    def _build_two_tier_equity_playbook(
        self,
        liquidity: dict[str, Any],
        rates: dict[str, Any],
        cycle_risk: dict[str, Any],
        anchors: list[dict[str, Any]],
        a_share_res: dict[str, Any] | None,
    ) -> dict[str, Any]:
        liq_reg = liquidity["regime"]
        q_code = cycle_risk["quadrant"]["code"]
        ds_zone = cycle_risk["dollar_smile"]["zone"]
        risk_temp = float(cycle_risk["risk_temperature"])
        real_10y = rates["us10y_decomposition"]["real_10y_tips"]
        real_chg20 = rates["us10y_decomposition"]["real_chg_20d_bp"]
        cn_us_bp = rates["spreads"]["cn_us_10y_spread_bp"]
        m1_m2 = liquidity["china_credit_pulse"]["m1_m2_scissors"]
        cn_pmi = cycle_risk["recession_credit_radar"]["cn_pmi_mfg"]
        net_cut = rates["cb_diffusion"]["net_cutting"]

        liq_bias = 28 if liq_reg == "expanding" else (-32 if liq_reg in ("tightening", "draining") else (10 if liq_reg == "cn_easing" else 0))
        real_rate_drag = (
            -25 if (real_10y is not None and real_10y >= 2.2) else (18 if (real_10y is not None and real_10y <= 1.5) else 0)
        )
        if real_chg20 is not None and real_chg20 >= 20.0:
            real_rate_drag -= 15
        elif real_chg20 is not None and real_chg20 <= -20.0:
            real_rate_drag += 15

        def _stance(score: float) -> str:
            if score >= 30:
                return "顺风偏多"
            if score >= 10:
                return "温和偏多"
            if score <= -30:
                return "逆风防御"
            if score <= -10:
                return "温和承压"
            return "中性分化"

        # Tier 1：全球 10 大资产客观定价矩阵
        us_tech_sc = _clamp(
            liq_bias + real_rate_drag
            + (24 if q_code == "goldilocks" else (-22 if q_code == "stagflation" else (-15 if q_code == "deflation" else 4)))
            + (14 if ds_zone == "right_exceptionalism" else (-20 if ds_zone == "left_stress" else 8))
            + (10 if net_cut >= 2 else 0),
            -95, 95,
        )
        us_broad_sc = _clamp(
            liq_bias * 0.8 + real_rate_drag * 0.45
            + (22 if q_code == "goldilocks" else (12 if q_code == "reflation" else -22))
            + (15 if ds_zone == "right_exceptionalism" else (-22 if ds_zone == "left_stress" else 6)),
            -95, 95,
        )
        eu_jp_sc = _clamp(
            liq_bias * 0.6
            + (18 if q_code in ("goldilocks", "reflation") else -20)
            + (15 if ds_zone == "bottom_recovery" else (-18 if ds_zone == "left_stress" else -5))
            + (8 if net_cut >= 2 else 0),
            -95, 95,
        )
        em_sc = _clamp(
            liq_bias * 0.85
            + (28 if ds_zone == "bottom_recovery" else (-35 if ds_zone == "left_stress" else (-18 if ds_zone == "right_exceptionalism" else 0)))
            + (18 if q_code == "goldilocks" else (12 if q_code == "reflation" else -20)),
            -95, 95,
        )
        hk_sc = _clamp(
            em_sc * 0.55 + real_rate_drag * 0.65
            + (16 if (cn_pmi is not None and cn_pmi >= 50.0) else -8)
            + (10 if (m1_m2 is not None and m1_m2 > -4.0) else -4),
            -95, 95,
        )
        cn_a_sc = _clamp(
            (18 if (cn_pmi is not None and cn_pmi >= 50.0) else -8)
            + (14 if (m1_m2 is not None and m1_m2 > -4.0) else -6)
            + (16 if ds_zone == "bottom_recovery" else (-20 if ds_zone == "left_stress" else -6 if ds_zone == "right_exceptionalism" else 4))
            + (12 if (cn_us_bp is not None and cn_us_bp > -160) else -8)
            + liq_bias * 0.35,
            -95, 95,
        )
        gold_sc = _clamp(
            -real_rate_drag * 0.9
            + (24 if q_code in ("stagflation", "deflation") else (10 if q_code == "reflation" else 0))
            + (18 if ds_zone == "bottom_recovery" else (12 if risk_temp >= 60 else -6))
            + (10 if liq_reg == "expanding" else 0),
            -95, 95,
        )
        us_bond_sc = _clamp(
            (32 if q_code == "deflation" else (-28 if q_code in ("reflation", "stagflation") else 8))
            + (18 if risk_temp >= 62 else -5)
            + (12 if net_cut >= 2 else 0),
            -95, 95,
        )
        cn_bond_sc = _clamp(
            (24 if (cn_pmi is not None and cn_pmi < 50.0) else -6)
            + (14 if q_code == "deflation" else -6)
            + (10 if (liquidity["china_credit_pulse"]["lpr_1y"] is not None and liquidity["china_credit_pulse"]["lpr_1y"] <= 3.5) else 0),
            -95, 95,
        )
        comm_sc = _clamp(
            (32 if q_code == "reflation" else (12 if q_code == "goldilocks" else (8 if q_code == "stagflation" else -32)))
            + (20 if ds_zone == "bottom_recovery" else (-22 if ds_zone == "left_stress" else -6))
            + (14 if (cn_pmi is not None and cn_pmi >= 50.0) else -8),
            -95, 95,
        )

        q_short = str(cycle_risk["quadrant"]["label"]).split("（")[0]
        ds_short = str(cycle_risk["dollar_smile"]["label"])
        tier1_global_matrix = [
            {
                "asset_id": "us_tech", "name": "美股成长科技（纳指/费半）", "group": "海外股市",
                "score": round(us_tech_sc, 1), "stance": _stance(us_tech_sc),
                "etf_proxy": "513100.SH", "driver": f"{liquidity['signal']} · 实际利率{'高压' if real_rate_drag < 0 else '温和'}",
            },
            {
                "asset_id": "us_broad", "name": "美股宽基价值（标普500）", "group": "海外股市",
                "score": round(us_broad_sc, 1), "stance": _stance(us_broad_sc),
                "etf_proxy": "513500.SH", "driver": f"经济周期[{q_short}] · {ds_short}",
            },
            {
                "asset_id": "eu_jp", "name": "欧洲与日本股市（DAX/日经）", "group": "海外股市",
                "score": round(eu_jp_sc, 1), "stance": _stance(eu_jp_sc),
                "etf_proxy": "", "driver": f"全球央行扩散度 {net_cut:+d} · 欧日制造业周期",
            },
            {
                "asset_id": "em_equity", "name": "新兴市场股市（EM）", "group": "海外股市",
                "score": round(em_sc, 1), "stance": _stance(em_sc),
                "etf_proxy": "", "driver": f"{ds_short}主导跨境美元外溢/回流效应",
            },
            {
                "asset_id": "hk_equity", "name": "港股离岸市场（恒生/恒科）", "group": "中国资产",
                "score": round(hk_sc, 1), "stance": _stance(hk_sc),
                "etf_proxy": "513330.SH", "driver": "对美债实际利率与外资风险偏好双敏感",
            },
            {
                "asset_id": "cn_a_share", "name": "中国 A 股核心资产（沪深300）", "group": "中国资产",
                "score": round(cn_a_sc, 1), "stance": _stance(cn_a_sc),
                "etf_proxy": "510300.SH", "driver": "内生信用/PMI为主锚，中美利差与汇率决定外资边际",
            },
            {
                "asset_id": "gold", "name": "黄金（COMEX Gold）", "group": "避险与大宗",
                "score": round(gold_sc, 1), "stance": _stance(gold_sc),
                "etf_proxy": "518880.SH", "driver": "实际利率反向 + 财政赤字与滞胀/避险对冲",
            },
            {
                "asset_id": "us_bond", "name": "美债长端（US10Y/TLT）", "group": "主权利率债",
                "score": round(us_bond_sc, 1), "stance": _stance(us_bond_sc),
                "etf_proxy": "", "driver": f"收益率曲线[{rates['curve_regime']['label']}]",
            },
            {
                "asset_id": "cn_bond", "name": "中债长端（CN10Y/30Y）", "group": "主权利率债",
                "score": round(cn_bond_sc, 1), "stance": _stance(cn_bond_sc),
                "etf_proxy": "511090.SH", "driver": "国内降息周期与名义增长节奏主导",
            },
            {
                "asset_id": "commodities", "name": "工业金属与能源（伦铜/原油）", "group": "避险与大宗",
                "score": round(comm_sc, 1), "stance": _stance(comm_sc),
                "etf_proxy": "", "driver": "中国信用周期 + 全球再通胀预期 + 美元方向",
            },
        ]

        # Tier 2：AlphaPulse A股风格落地映射 + 与现有五维晴雨表内外共振诊断
        a_style_tilts = [
            {
                "style": "红利低波与央国企价值",
                "etf": "510880.SH / 512890.SH",
                "bias": "超配防御" if (risk_temp >= 55 or q_code in ("stagflation", "deflation") or real_rate_drag < 0) else "底仓配置",
                "rationale": "高实际利率或全球避险升温期具备类债防御与现金流优势",
            },
            {
                "style": "科技成长 / 半导体 / AI 硬件",
                "etf": "512480.SH / 588000.SH",
                "bias": "顺风进攻" if (us_tech_sc >= 15 and risk_temp < 55) else ("精选结构" if us_tech_sc >= -10 else "严控估值"),
                "rationale": "高度联动纳指/费城半导体映射与美债 10Y 实际利率折现率",
            },
            {
                "style": "黄金有色与上游周期资源",
                "etf": "518880.SH",
                "bias": "重点受益" if (gold_sc >= 15 or comm_sc >= 15) else "中性观察",
                "rationale": "受益于再通胀/滞胀对冲、弱美元外溢或中国信用脉冲修复",
            },
            {
                "style": "跨境全球全天候分散",
                "etf": "513100.SH / 513500.SH / 511090.SH",
                "bias": "均衡对冲" if ds_zone in ("right_exceptionalism", "left_stress") else "按动量轮动",
                "rationale": "强美元阶段利用美股/黄金/国债分散单一市场汇率与估值风险（注意场内溢价率）",
            },
        ]

        resonance_note = "A 股五维晴雨表待同步，暂仅输出全球宏观单边视角"
        a_temp: float | None = None
        if a_share_res and a_share_res.get("temperature_score") is not None:
            a_temp = float(a_share_res["temperature_score"])
            if cn_a_sc >= 10 and a_temp <= 40:
                resonance_note = f"【内外共振黄金布局窗口】全球宏观对港A温和顺风 ({cn_a_sc:+.0f}) + A股五维温度偏冷 ({a_temp:.1f}°)，高赔率左侧/右侧共振"
            elif cn_a_sc <= -15 and a_temp >= 70:
                resonance_note = f"【内外双重过热警示】全球宏观逆风 ({cn_a_sc:+.0f}) + A股五维拥挤偏热 ({a_temp:.1f}°)，建议严格防御控仓"
            elif cn_a_sc <= -10 and a_temp <= 35:
                resonance_note = f"【外压内托结构市】外部美元/利率施压 ({cn_a_sc:+.0f})，但A股内部已近冰点 ({a_temp:.1f}°)，下行有国家队/ERP托底，宜守红利等外部拐点"
            else:
                resonance_note = f"【内外均衡结构分化】全球宏观总分 {cn_a_sc:+.0f} × A股五维温度 {a_temp:.1f}° ({a_share_res.get('regime_label', '')})，遵循主线与风险预算"

        # 生成 Top 3 机会与 Top 3 尾部风险（带差异化量化证伪红线）
        sorted_assets = sorted(tier1_global_matrix, key=lambda x: x["score"], reverse=True)
        _asset_falsification: dict[str, str] = {
            "cn_bond": "若国内宽信用超预期带动社融/PMI 连续回升且中债 10Y 突破上行趋势则止盈",
            "gold": "若美债 10Y 实际利率飙升超 +25bp 或美元指数大幅破位上行则逻辑削弱",
            "us_tech": "若 US10Y 实际利率突破 2.4% 或美元净流动性连续 4 周大幅抽水则降仓",
            "us_broad": "若 US HY OAS 突破 4.5% 或萨姆规则触发 >=0.50pp 衰退警报则切换防御",
            "commodities": "若中国制造业 PMI 持续萎缩或美元转入避险单边走强则顺周期逻辑失效",
            "cn_a_share": "若离岸人民币急贬叠加北向/社融走弱则收缩弹性仓位",
            "hk_equity": "若美债长端急升且恒生科技跌破 20 日趋势线则等待流动性拐点",
            "us_bond": "若美国核心通胀反弹引发美债熊陡及期限溢价跳升则缩短久期",
        }
        opportunities = [
            {
                "title": (
                    f"{item['name']}（{item['stance']} · 评分 {item['score']:+.0f}）"
                    if item["score"] > 0
                    else f"{item['name']}（相对抗跌/对冲观察 · 评分 {item['score']:+.0f}）"
                ),
                "logic": item["driver"],
                "falsification": _asset_falsification.get(
                    item["asset_id"],
                    "若高收益债利差 HY OAS 突破 4.5% 或央行转向超预期鹰派则逻辑削弱",
                ),
            }
            for item in sorted_assets[:3]
        ]

        risks: list[dict[str, str]] = []
        rc = cycle_risk["recession_credit_radar"]
        if rc["hy_oas_pct"] is not None and rc["hy_oas_pct"] >= 4.0:
            risks.append({
                "title": f"高收益债信用利差抬头（HY OAS {rc['hy_oas_pct']:.2f}%）",
                "logic": "企业融资成本上行通常领先股市盈利下修与估值收缩",
                "falsification": "HY OAS 回落至 3.6% 以下则信用警报解除",
            })
        if real_10y is not None and real_10y >= 2.1:
            risks.append({
                "title": f"美债实际利率高位压制（10Y TIPS {real_10y:.2f}%）",
                "logic": "长久期科技股、纳指高估值板块与港股成长面临折现率抽水压力",
                "falsification": "10Y TIPS 回落至 1.85% 下方则释放成长股估值弹性",
            })
        if rc["sahm_rule"] is not None and rc["sahm_rule"] >= 0.35:
            risks.append({
                "title": f"美国劳动力市场降温逼近萨姆阈值（{rc['sahm_rule']:.2f}pp）",
                "logic": "若触发 >=0.50pp 衰退规则，市场将从“交易降息”切换为“交易盈利衰退”",
                "falsification": "初请失业金回落且萨姆规则重回 0.30pp 下方",
            })
        if liq_reg in ("tightening", "draining"):
            risks.append({
                "title": f"美元流动性边际收缩（{liquidity['signal']}）",
                "logic": "TGA 回补或缩表抽水导致风险资产边际增量资金减少，波动率放大",
                "falsification": "USD 净流动性 4 周变动重新转正且准备金企稳 >3000B",
            })
        if len(risks) < 3:
            risks.append({
                "title": "全球货币政策异步与汇率剧烈波动风险",
                "logic": f"当前美元处于「{cycle_risk['dollar_smile']['label']}」，警惕套息交易平仓与跨境资金切换引发的短期踩踏",
                "falsification": "DXY 稳定在 99–103 区间且 USD/JPY 日波动收窄",
            })
        if len(risks) < 3:
            risks.append({
                "title": "宏观数据修正与再通胀二次抬头风险",
                "logic": "若能源价格或核心服务通胀反弹迫使央行延后宽松，收益率曲线熊陡将引发股债双杀",
                "falsification": "美国核心 PCE 与 5Y5Y 远期通胀预期维持在 2.4% 附近温和锚定",
            })
        if len(risks) < 3:
            risks.append({
                "title": "主权财政赤字扩张与期限溢价上行风险",
                "logic": "美债高赤字供给或地缘冲击可能推高期限溢价与无风险折现率，压制全球长久期权益估值",
                "falsification": "10Y 期限溢价稳定在 0.80% 下方且国债拍卖需求平稳",
            })

        top_pick = sorted_assets[0]["name"]
        weak_pick = sorted_assets[-1]["name"]
        cio_headline = (
            f"当前处于「{cycle_risk['quadrant']['label'].split('（')[0]}」×「{liquidity['signal']}」×「{cycle_risk['dollar_smile']['label']}」，"
            f"风险温度 {risk_temp:.0f}/100；相对顺风：{top_pick}，相对承压：{weak_pick}。"
        )

        return {
            "cio_headline": cio_headline,
            "tier1_global_matrix": tier1_global_matrix,
            "tier2_a_share_styles": a_style_tilts,
            "a_share_cross_verification": {
                "a_share_temperature": a_temp,
                "a_share_regime": a_share_res.get("regime_label") if a_share_res else None,
                "diagnosis": resonance_note,
            },
            "opportunities": opportunities[:3],
            "risks": risks[:3],
        }

    # =========================================================================
    # 8. 宏观黑天鹅预警检测（供前端告警条与 AutomationAlertEngine 推送调用）
    # =========================================================================
    def evaluate_black_swan_alerts(
        self,
        *,
        liquidity: dict[str, Any],
        rates: dict[str, Any],
        cycle_risk: dict[str, Any],
        anchors: list[dict[str, Any]],
        flows_positioning: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """基于确定性华尔街风控红线检测 9 类全球宏观黑天鹅/拐点预警信号。"""
        alerts: list[dict[str, Any]] = []
        rc = cycle_risk["recession_credit_radar"]
        liq = liquidity["usd_net_liquidity"]
        decomp = rates["us10y_decomposition"]

        # 1. 美国高收益债信用利差急扩（信用危机金丝雀）
        hy_oas = rc.get("hy_oas_pct")
        hy_5d = rc.get("hy_oas_5d_chg_bp")
        if (hy_oas is not None and hy_oas >= 5.0) or (hy_5d is not None and hy_5d >= 45.0):
            alerts.append({
                "rule_type": "macro_hy_oas_surge",
                "severity": "P0" if (hy_oas is not None and hy_oas >= 5.5) else "P1",
                "title": "全球信用风险警报：美国高收益债 HY OAS 急扩",
                "metric": f"HY OAS {hy_oas:.2f}% (5日 {hy_5d:+.0f}bp)" if (hy_oas is not None and hy_5d is not None) else f"HY OAS {hy_oas}",
                "threshold": "HY OAS >= 5.0% 或 5日骤升 >= 45bp",
                "impact": "企业再融资趋紧、信用违约预期升温，历史上往往伴随全球股市显著回撤，建议压降高 Beta 与垃圾债敞口。",
            })

        # 2. 萨姆规则衰退触发
        sahm = rc.get("sahm_rule")
        if sahm is not None and sahm >= 0.50:
            alerts.append({
                "rule_type": "macro_sahm_recession",
                "severity": "P0",
                "title": "美国经济衰退警报：萨姆规则 (Sahm Rule) 触发",
                "metric": f"Sahm Rule = {sahm:.2f}pp",
                "threshold": ">= 0.50pp",
                "impact": "劳动力市场出现非线性恶化信号，市场大概率切换至“衰退交易”，主权长债与黄金相对股市占优。",
            })

        # 3. 美债实际利率高位压制或飙升杀估值
        real_10y = decomp.get("real_10y_tips")
        real_20d = decomp.get("real_chg_20d_bp")
        if (real_10y is not None and real_10y >= 2.40) or (real_20d is not None and real_20d >= 28.0):
            is_surge = real_20d is not None and real_20d >= 28.0
            alerts.append({
                "rule_type": "macro_real_yield_shock",
                "severity": "P1",
                "title": "折现率冲击预警：美债 10Y 实际利率急升" if is_surge else "折现率高位预警：美债 10Y 实际利率高企压制估值",
                "metric": f"10Y TIPS {real_10y:.2f}% (20日 {real_20d:+.0f}bp)" if (real_10y is not None and real_20d is not None) else f"10Y TIPS {real_10y}",
                "threshold": "DFII10 >= 2.40% 或 20日飙升 >= 28bp",
                "impact": "无风险实际折现率处于高位区间，持续压制纳指高估值成长、恒生科技、A 股高估值科技及长久期资产估值。",
            })

        # 4. 美元净流动性骤降或联储紧急管道脉冲
        d4w = liq.get("delta_4w_b")
        if (d4w is not None and d4w <= -250.0) or liq.get("plumbing_stress_level") == "critical":
            alerts.append({
                "rule_type": "macro_liquidity_drain",
                "severity": "P0" if liq.get("plumbing_stress_level") == "critical" else "P1",
                "title": "美元流动性管道预警：净流动性抽水或联储紧急救助放量",
                "metric": f"4周变动 {d4w:+.0f}B · 管道状态 {liq.get('plumbing_stress_level')}" if d4w is not None else f"管道状态 {liq.get('plumbing_stress_level')}",
                "threshold": "4周骤降 >= 250B 或 贴现窗口/SRF 异常脉冲",
                "impact": "美元基础流动性收紧易引发跨资产无差别去杠杆，需警惕流动性冲击波。",
            })

        # 5. VIX 恐慌飙升
        vix = rc.get("vix")
        if vix is not None and vix >= 28.0:
            alerts.append({
                "rule_type": "macro_vix_stress",
                "severity": "P0" if vix >= 35.0 else "P1",
                "title": "全球波动率黑天鹅预警：CBOE VIX 进入恐慌区",
                "metric": f"VIX = {vix:.2f}",
                "threshold": "VIX >= 28.0",
                "impact": "期权隐含波动率飙升触发 CTA 与风险平价基金被动降仓，短线谨防连锁踩踏（极值后亦孕育左侧赔率）。",
            })

        # 6. 离岸人民币急贬或外汇大幅波动
        cnh = next((a for a in anchors if a.get("code") == "whUSDCNH"), None)
        if cnh is not None and float(cnh.get("pct_chg") or 0.0) >= 0.80:
            alerts.append({
                "rule_type": "macro_cnh_stress",
                "severity": "P1",
                "title": "跨境汇率波动预警：离岸人民币 USD/CNH 单日急贬",
                "metric": f"USD/CNH {cnh['price']:.4f} ({cnh['pct_chg']:+.2f}%)",
                "threshold": "单日贬值幅度 >= +0.80%",
                "impact": "离岸汇率剧烈波动压制外资风险偏好，关注港股与 A 股权重核心资产承压节奏。",
            })

        # 7. 日元套息交易极端拥挤平仓警报（Phase 2）
        yc = (flows_positioning or {}).get("yen_carry_fragility") or {}
        yc_score = yc.get("score")
        if yc_score is not None and float(yc_score) >= 75.0:
            usdjpy_p = yc.get("usdjpy_price")
            jpy_pct = yc.get("jpy_cot_pctile_52w")
            alerts.append({
                "rule_type": "macro_yen_carry_unwind",
                "severity": "P0" if float(yc_score) >= 85.0 else "P1",
                "title": "跨市场去杠杆警报：日元套息交易脆弱度进入高危区",
                "metric": (
                    f"脆弱度 {float(yc_score):.1f}/100 · USD/JPY "
                    f"{usdjpy_p if usdjpy_p is not None else '—'} · 日元 COT 52W "
                    f"{f'{float(jpy_pct):.0f}%' if jpy_pct is not None else '—'}"
                ),
                "threshold": "日元套息脆弱度 >= 75",
                "impact": "日元套息仓位极端拥挤遇汇率/波动冲击，历史上易触发美股科技、日经与贵金属无差别流动去杠杆。",
            })

        # 8. 自研 FedWatch 7 日鹰鸽再定价突变（Phase 2）
        fw = rates.get("fedwatch") or {}
        rep_7d = fw.get("repricing_7d_bp")
        if rep_7d is not None and abs(float(rep_7d)) >= 25.0:
            direction = "鹰派上移" if float(rep_7d) > 0 else "鸽派下移"
            alerts.append({
                "rule_type": "macro_fedwatch_repricing",
                "severity": "P1",
                "title": f"货币政策路径突变：FedWatch 12M 利率预期 7 日大幅{direction}",
                "metric": f"7日再定价 {float(rep_7d):+.0f}bp（终端预期 {fw.get('terminal_rate') or '—'}%）",
                "threshold": "7 日隐含利率路径偏移 >= ±25bp",
                "impact": "短端利率预期剧烈重定价将直接重塑美债收益率、美元指数及纳指/恒生科技折现估值中枢。",
            })

        # 9. Open-RAI 跨资产风险偏好极值警报（Phase 2）
        rai = cycle_risk.get("open_rai") or {}
        rai_sc = rai.get("score")
        rai_mom = rai.get("momentum_20d")
        if rai_sc is not None and float(rai_sc) <= -1.5:
            alerts.append({
                "rule_type": "macro_open_rai_extreme",
                "severity": "P1",
                "title": "风险偏好极值机会提示：Open-RAI 跌入极度恐慌区",
                "metric": f"Open-RAI = {float(rai_sc):+.2f}（20日动量 {rai_mom if rai_mom is not None else '—'}）",
                "threshold": "Open-RAI <= -1.50（左侧赔率窗口）",
                "impact": "跨资产风险偏好进入历史极度悲观分位，若未伴随深度衰退，未来 6–12 个月权益资产常呈正偏赔率。",
            })
        elif rai_sc is not None and float(rai_sc) >= 1.5 and (rai_mom is not None and float(rai_mom) <= -0.25):
            alerts.append({
                "rule_type": "macro_open_rai_extreme",
                "severity": "P1",
                "title": "风险偏好过热回落警报：Open-RAI 高位拐头",
                "metric": f"Open-RAI = {float(rai_sc):+.2f}（20日动量 {float(rai_mom):+.2f}）",
                "threshold": "Open-RAI >= +1.50 且 20 日动量转负",
                "impact": "跨资产风险偏好处于极度拥挤高位且动量走弱，警惕高 Beta 板块获利了结与波动放大。",
            })

        return alerts
