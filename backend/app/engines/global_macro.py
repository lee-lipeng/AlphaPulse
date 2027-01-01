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
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.config import Settings, get_settings
from app.core.config_center import RuntimeConfigCenter, runtime_config_center
from app.core.crypto import SecretCipher
from app.core.http import global_macro_http_pool
from app.operations.scope import observing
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
from app.storage.lake_macro import rate_path_from_rows
from app.storage.models import SystemSetting

from .global_macro_alerts import GlobalMacroEngineAlertsMixin
from .global_macro_common import _CORE_CB_META as _CORE_CB_META
from .global_macro_common import _NET_CFG_SETTING_KEY as _NET_CFG_SETTING_KEY
from .global_macro_common import _align_ffill_value as _align_ffill_value
from .global_macro_common import _clamp as _clamp
from .global_macro_common import _delta_lookback as _delta_lookback
from .global_macro_common import _latest_val as _latest_val
from .global_macro_common import _pct_change_lookback as _pct_change_lookback
from .global_macro_common import _percentile_rank as _percentile_rank
from .global_macro_cycle import GlobalMacroEngineCycleMixin
from .global_macro_flows import GlobalMacroEngineFlowsMixin
from .global_macro_liquidity import GlobalMacroEngineLiquidityMixin


def _incomplete_sources(health: dict[str, Any]) -> list[str]:
    """只统计本轮已执行来源，未请求的范围和命中缓存的慢频数据不计为失败。"""
    missing = []
    for group, reports in health.items():
        if "ok" in reports:
            if not reports["ok"]:
                missing.append(group)
            continue
        for name, report in reports.items():
            if isinstance(report, dict) and report.get("ok") is False:
                missing.append(f"{group}.{name}")
    return sorted(missing)


class GlobalMacroEngine(
    GlobalMacroEngineLiquidityMixin,
    GlobalMacroEngineCycleMixin,
    GlobalMacroEngineFlowsMixin,
    GlobalMacroEngineAlertsMixin,
):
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
        runtime_config: RuntimeConfigCenter | None = None,
    ) -> None:
        self._runtime_config = runtime_config or runtime_config_center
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
            health: dict[str, Any] = {}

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

            if not (all_series_rows or cal_rows or cot_rows):
                self._last_sync_health.update(health)
                raise RuntimeError("本轮宏观数据源均未返回有效记录，已保留原有数据")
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
            self._last_sync_health.update(health)
            failed = _incomplete_sources(health)
            await self._cache.delete("global_macro:overview_v1")
            stats = await self._lake.run_async(self._lake.get_global_macro_stats)
            return {
                "ok": not failed,
                "unavailable_sources": failed,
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
                return {**cached, "black_swan_alerts": self.evaluate_black_swan_alerts(
                    liquidity=cached["liquidity"], rates=cached["rates"], cycle_risk=cached["cycle_risk"],
                    anchors=cached["cross_asset_anchors"], flows_positioning=cached["flows_positioning"],
                )}

        stats = await self._lake.run_async(self._lake.get_global_macro_stats)
        sync_in_progress = self._bg_sync_task is not None and not self._bg_sync_task.done()

        # 首次冷启动本地湖为空时，先快拉一次国内免代理底座并异步拉海外源，确保首屏即有真实数据
        if stats["row_count"] == 0 and auto_bootstrap and not observing.get():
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

        # 冷库只有短端曲线时，查询只在内存里自举，持久化留给同步路径。
        if not rate_path_snaps.get("latest") and s_map.get("US_3M"):
            boot_rows = build_fed_rate_path_snapshots(s_map)
            if boot_rows:
                if observing.get():
                    rate_path_snaps = rate_path_from_rows(boot_rows)
                else:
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
