"""多策略选股工厂、扩展因子库与 A 股 T+1 真实摩擦回测引擎（OPT-16 & OPT-17）。

核心升级（v2.1）：
1. OPT-16 因子库扩容至 22 项核心高胜率因子：
   - 新增横截面欧奈尔 RPS(20/60)、换手率、总市值、动态市盈率 PE-TTM、市净率 PB、口袋支点(Pocket Pivot)、筹码90%集中度、获利盘比例；
   - 新增标准选股前置过滤开关（剔除 ST/*ST、剔除北交所、剔除低流动性股、剔除红灯排雷股），全数据湖扫描放开至 5500+ 容量。
2. OPT-17 A 股真实交易规则回测验证：
   - 采用 T+1 开盘价入场（自动识别并剔除 T+1 一字涨停无法买入信号）；
   - 严格执行 T+1 锁定期，出场日若一字跌停封死无法卖出则顺延至首个开板日收盘成交；
   - 扣除真实交易摩擦（股票卖出印花税 0.05% + 双向佣金 0.04% + 滑点 0.10% = 0.19%；ETF 自动豁免印花税）；
   - 输出扣费净收益、毛收益、相对沪深300超额 Alpha、盈亏比及大盘行情环境三切片表现。
"""

from __future__ import annotations

import asyncio
import json
import math
import uuid
from bisect import bisect_right
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP
from app.engines.technical import TechnicalEngine
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import CustomStrategy, Security, WatchlistItem
from app.strategies.base import BaseStrategy

if TYPE_CHECKING:
    from app.engines.universe import MarketUniverseEngine

# OPT-16 扩容后的 22 项可视化条件因子目录
DSL_FIELD_CATALOG: list[dict[str, Any]] = [
    {"field": "pct_chg", "label": "当日涨跌幅 (%)", "unit": "%"},
    {"field": "ret_5d", "label": "5日累计涨跌幅 (%)", "unit": "%"},
    {"field": "ret_20d", "label": "20日累计涨跌幅 (%)", "unit": "%"},
    {"field": "rps20", "label": "欧奈尔 RPS20 相对强弱 (0-100)", "unit": ""},
    {"field": "rps60", "label": "欧奈尔 RPS60 相对强弱 (0-100)", "unit": ""},
    {"field": "drawdown_60d", "label": "60日最高回撤 (%)", "unit": "%"},
    {"field": "volume_ratio", "label": "今日量比 (vs 20日均量)", "unit": "x"},
    {"field": "turnover_rate", "label": "换手率 (%)", "unit": "%"},
    {"field": "pocket_pivot", "label": "口袋支点放量信号 (1=是, 0=否)", "unit": ""},
    {"field": "rsi14", "label": "RSI(14)", "unit": ""},
    {"field": "bias20", "label": "20日乖离率 BIAS20 (%)", "unit": "%"},
    {"field": "macd_hist", "label": "MACD 柱状值", "unit": ""},
    {"field": "above_ma20", "label": "站上20日线 (1=是, 0=否)", "unit": ""},
    {"field": "above_ma60", "label": "站上60日线 (1=是, 0=否)", "unit": ""},
    {"field": "ma_bullish", "label": "MA5>MA10>MA20多头 (1=是, 0=否)", "unit": ""},
    {"field": "dist_high20_pct", "label": "距20日高点距离 (%)", "unit": "%"},
    {"field": "chip_conc90", "label": "90%筹码集中度 (%)", "unit": "%"},
    {"field": "profit_ratio", "label": "当前获利盘比例 (%)", "unit": "%"},
    {"field": "overhead_supply_pct", "label": "上方套牢盘占比 (+3%~15%)", "unit": "%"},
    {"field": "vcp_score", "label": "VCP 波动收缩评分 (0-100)", "unit": ""},
    {"field": "squeeze_on", "label": "TTM Squeeze 波动挤压 (1=是, 0=否)", "unit": ""},
    {"field": "rs_excess_20d", "label": "相对沪深300的20日超额收益 (%)", "unit": "%"},
    {"field": "main_net_5d_wan", "label": "近5日主力净流入 (万元)", "unit": "万"},
    {"field": "main_net_ratio", "label": "最新主力净流占比 (%)", "unit": "%"},
    {"field": "amount_yi", "label": "当日成交额 (亿元)", "unit": "亿"},
    {"field": "total_mv_yi", "label": "总市值 (亿元)", "unit": "亿"},
    {"field": "pe_ttm", "label": "市盈率 PE-TTM", "unit": "x"},
    {"field": "pb", "label": "市净率 PB", "unit": "x"},
]

BUILTIN_STRATEGIES: list[dict[str, Any]] = [
    {
        "strategy_id": "builtin_right_ma_bull",
        "name": "均线多头 + MACD零轴强势",
        "category": "右侧趋势",
        "description": "MA5>MA10>MA20 多头排列、价格站稳 60 日生命线且 MACD 红柱扩张，适合右侧波段主升跟踪。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "ma_bullish", "op": "==", "value": 1},
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "macd_hist", "op": ">", "value": 0},
            ],
        },
    },
    {
        "strategy_id": "builtin_rps_pocket_pivot",
        "name": "欧奈尔高 RPS + 口袋支点突破",
        "category": "右侧趋势",
        "description": "RPS20 >= 80 领跑横截面且触发口袋支点（当日阳线成交量超越过去10日最大阴线量），捕捉主升起爆点。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "rps20", "op": ">=", "value": 80},
                {"field": "pocket_pivot", "op": "==", "value": 1},
                {"field": "above_ma20", "op": "==", "value": 1},
            ],
        },
    },
    {
        "strategy_id": "builtin_right_breakout20",
        "name": "放量逼近/突破20日新高",
        "category": "右侧趋势",
        "description": "价格位于 20 日高点 3.5% 范围内、量比 >= 1.1 且 20 日动量为正，捕捉平台突破启动点。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "dist_high20_pct", "op": ">=", "value": -3.5},
                {"field": "volume_ratio", "op": ">=", "value": 1.1},
                {"field": "ret_20d", "op": ">", "value": 0},
            ],
        },
    },
    {
        "strategy_id": "builtin_short_pullback_ma20",
        "name": "多头趋势缩量回踩承接",
        "category": "短线波段",
        "description": "站稳 60 日线上升通道中，乖离率回到 -2.5% ~ +4% 合理区且 RSI 保持强势，买在分歧低吸点。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "bias20", "op": ">=", "value": -2.5},
                {"field": "bias20", "op": "<=", "value": 4.0},
                {"field": "rsi14", "op": ">=", "value": 42},
            ],
        },
    },
    {
        "strategy_id": "builtin_short_momentum_burst",
        "name": "放量脉冲强势领涨",
        "category": "短线波段",
        "description": "单日涨幅 >= 1.5%、量比放大且成交额超过 15 亿元的高流动性容量先锋。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "pct_chg", "op": ">=", "value": 1.5},
                {"field": "volume_ratio", "op": ">=", "value": 1.15},
                {"field": "amount_yi", "op": ">=", "value": 15.0},
            ],
        },
    },
    {
        "strategy_id": "builtin_left_oversold_shrink",
        "name": "左侧深跌缩量企稳 (防飞刀)",
        "category": "左侧潜伏",
        "description": "60日回撤超过 12%、RSI 偏低且量能萎缩、当日止跌回稳，剔除放量杀跌飞刀股。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "drawdown_60d", "op": "<=", "value": -12.0},
                {"field": "rsi14", "op": "<=", "value": 45.0},
                {"field": "volume_ratio", "op": "<=", "value": 1.05},
                {"field": "pct_chg", "op": ">=", "value": -1.5},
            ],
        },
    },
    {
        "strategy_id": "builtin_value_low_pe",
        "name": "低估值高安全边际蓝筹",
        "category": "左侧潜伏",
        "description": "0 < PE-TTM <= 22、PB <= 2.5 且站上 20 日均线企稳，兼顾估值保护垫与右侧止跌确认。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "pe_ttm", "op": ">", "value": 0},
                {"field": "pe_ttm", "op": "<=", "value": 22.0},
                {"field": "pb", "op": "<=", "value": 2.5},
                {"field": "above_ma20", "op": "==", "value": 1},
            ],
        },
    },
    {
        "strategy_id": "builtin_capital_capacity_core",
        "name": "大资金容量核心趋势",
        "category": "资金动量",
        "description": "日成交额 >= 25 亿元、筹码集中且站上 20 日均线的大容量机构主升标的。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "amount_yi", "op": ">=", "value": 25.0},
                {"field": "above_ma20", "op": "==", "value": 1},
                {"field": "ret_20d", "op": ">=", "value": 2.0},
            ],
        },
    },
    {
        "strategy_id": "builtin_vcp_squeeze_breakout",
        "name": "VCP 波动收缩 + 挤压蓄势",
        "category": "右侧趋势",
        "description": "捕捉振幅逐级收敛（VCP>=60）且站在 60 日线上方的低抛压蓄势临界点，适合潜伏起爆。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "vcp_score", "op": ">=", "value": 60.0},
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "overhead_supply_pct", "op": "<=", "value": 20.0},
            ],
        },
    },
    {
        "strategy_id": "builtin_low_overhead_rs_leader",
        "name": "低套牢阻力 + RS 领跑主升",
        "category": "右侧趋势",
        "description": "相对沪深300 20日超额收益 >= 6%、RPS20 >= 80 且上方套牢筹码 <= 15%，轻装上阵。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "rs_excess_20d", "op": ">=", "value": 6.0},
                {"field": "rps20", "op": ">=", "value": 80.0},
                {"field": "overhead_supply_pct", "op": "<=", "value": 15.0},
                {"field": "above_ma20", "op": "==", "value": 1},
            ],
        },
    },
    {
        "strategy_id": "builtin_main_accumulation_pullback",
        "name": "主力吸筹 + 均线缩量回踩",
        "category": "资金动量",
        "description": "近5日主力净流入为正、站稳60日线且乖离率回到 -3%~+4% 的机构承接低吸区。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "main_net_5d_wan", "op": ">", "value": 500.0},
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "bias20", "op": ">=", "value": -3.0},
                {"field": "bias20", "op": "<=", "value": 4.0},
            ],
        },
    },
]

# P1-3：多因子加权综合打分预设模型（替代单一硬阈值一票否决，支持 Rank/Z-Score + 行业中性化）
MULTIFACTOR_PRESETS: list[dict[str, Any]] = [
    {
        "preset_id": "mf_trend_balanced",
        "name": "全天候趋势成长均衡",
        "description": "兼顾中线相对强弱(RPS60)、对沪深300超额、VCP 收缩蓄势、主力资金与低套牢阻力。",
        "standardize": "rank",
        "industry_neutral": True,
        "factors": [
            {"field": "rps60", "weight": 30, "direction": "desc"},
            {"field": "rs_excess_20d", "weight": 20, "direction": "desc"},
            {"field": "vcp_score", "weight": 20, "direction": "desc"},
            {"field": "main_net_5d_wan", "weight": 15, "direction": "desc"},
            {"field": "overhead_supply_pct", "weight": 15, "direction": "asc"},
        ],
    },
    {
        "preset_id": "mf_rs_low_resistance",
        "name": "强势动量轻阻力领跑",
        "description": "聚焦短期横截面最强 RPS20、超额收益与低上方套牢筹码，适合主升进攻环境。",
        "standardize": "rank",
        "industry_neutral": False,
        "factors": [
            {"field": "rps20", "weight": 35, "direction": "desc"},
            {"field": "rs_excess_20d", "weight": 25, "direction": "desc"},
            {"field": "overhead_supply_pct", "weight": 20, "direction": "asc"},
            {"field": "profit_ratio", "weight": 10, "direction": "desc"},
            {"field": "volume_ratio", "weight": 10, "direction": "desc"},
        ],
    },
    {
        "preset_id": "mf_left_value_margin",
        "name": "低估安全边际左侧潜伏",
        "description": "筛选低 PE/PB、筹码集中且经历充分回撤缩量的价值修复标的，适合防御/震荡局。",
        "standardize": "rank",
        "industry_neutral": True,
        "factors": [
            {"field": "pe_ttm", "weight": 30, "direction": "asc"},
            {"field": "pb", "weight": 20, "direction": "asc"},
            {"field": "drawdown_60d", "weight": 20, "direction": "asc"},
            {"field": "chip_conc90", "weight": 15, "direction": "asc"},
            {"field": "volume_ratio", "weight": 15, "direction": "asc"},
        ],
    },
]


class ScreenerEngine:
    """多策略选股工厂、可视化 DSL 编排与 A 股 T+1 真实摩擦验证引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        market_sync: MarketSyncService,
        technical_engine: TechnicalEngine,
        plugin_manager: PluginManager,
        cache: MemoryTTLCache,
        universe_engine: MarketUniverseEngine | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._market_sync = market_sync
        self._technical = technical_engine
        self._plugins = plugin_manager
        self._cache = cache
        self._universe = universe_engine
        self._fusion: Any | None = None
        self._screen_lock = asyncio.Lock()

    async def list_strategies(self) -> dict[str, Any]:
        """列出全部内置策略、自定义 DSL 策略及 Python 外部策略插件。"""
        items: list[dict[str, Any]] = [{**s, "source": "builtin"} for s in BUILTIN_STRATEGIES]

        for desc in self._plugins.list_by_category(PluginCategory.STRATEGY, enabled_only=True):
            if isinstance(desc.instance, BaseStrategy):
                items.append(
                    {
                        "strategy_id": desc.instance.strategy_id,
                        "name": desc.instance.name,
                        "category": desc.instance.category,
                        "description": desc.instance.description or desc.description,
                        "dsl": None,
                        "source": "plugin",
                    }
                )

        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(CustomStrategy).order_by(CustomStrategy.updated_at.desc())
                )
            ).scalars().all()
        for r in rows:
            items.append(
                {
                    "strategy_id": r.strategy_id,
                    "name": r.name,
                    "category": r.category,
                    "description": r.description,
                    "dsl": json.loads(r.dsl_json or "{}"),
                    "source": "custom",
                }
            )

        lake_stats = self._lake.get_stats()
        hyd = self._lake.get_hydration_stats(min_bars=25)
        cov = max(hyd["covered_count"], hyd["mature_count"], 1)
        return {
            "strategies": items,
            "field_catalog": DSL_FIELD_CATALOG,
            "multifactor_presets": MULTIFACTOR_PRESETS,
            "universe_size": max(len(ACTIVE_UNIVERSE), lake_stats.get("covered_symbols", 0)),
            "lake_hydration": {
                "mature_count": hyd["mature_count"],
                "covered_count": hyd["covered_count"],
                "progress_pct": round(hyd["mature_count"] / cov * 100.0, 1) if hyd["covered_count"] > 0 else 0.0,
            },
        }

    async def save_custom_strategy(self, payload: dict[str, Any]) -> dict[str, Any]:
        sid = str(payload.get("strategy_id") or f"custom_{uuid.uuid4().hex[:8]}").strip()
        name = str(payload.get("name") or "未命名策略").strip()
        category = str(payload.get("category") or "自定义策略").strip()
        description = str(payload.get("description") or "").strip()
        dsl = payload.get("dsl") or {"logic": "AND", "rules": []}
        self._validate_dsl(dsl)

        async with self._db.session() as sess:
            row = await sess.get(CustomStrategy, sid)
            if row is None:
                row = CustomStrategy(
                    strategy_id=sid,
                    name=name,
                    category=category,
                    description=description,
                    dsl_json=json.dumps(dsl, ensure_ascii=False),
                    updated_at=datetime.now(UTC),
                )
                sess.add(row)
            else:
                row.name = name
                row.category = category
                row.description = description
                row.dsl_json = json.dumps(dsl, ensure_ascii=False)
                row.updated_at = datetime.now(UTC)

        return {"strategy_id": sid, "name": name, "saved": True}

    async def delete_custom_strategy(self, strategy_id: str) -> bool:
        async with self._db.session() as sess:
            res = await sess.execute(
                delete(CustomStrategy).where(CustomStrategy.strategy_id == strategy_id)
            )
            return (res.rowcount or 0) > 0

    async def run_screen(
        self,
        strategy_id: str | None = None,
        custom_dsl: dict[str, Any] | None = None,
        run_backtest: bool = False,
        universe_scope: str = "core",
        exclude_st: bool = True,
        exclude_bse: bool = False,
    ) -> dict[str, Any]:
        """执行多股票池策略扫描与 A 股 T+1 摩擦成本历史验证（OPT-16 & OPT-17）。"""
        async with self._screen_lock:
            return await self._run_screen_impl(
                strategy_id, custom_dsl, run_backtest, universe_scope, exclude_st, exclude_bse
            )

    async def _run_screen_impl(
        self,
        strategy_id: str | None,
        custom_dsl: dict[str, Any] | None,
        run_backtest: bool,
        universe_scope: str,
        exclude_st: bool,
        exclude_bse: bool,
    ) -> dict[str, Any]:
        dsl: dict[str, Any] | None = None
        plugin_strategy: BaseStrategy | None = None
        strategy_name = "自定义条件组合"
        strategy_desc = ""

        if custom_dsl is not None:
            self._validate_dsl(custom_dsl)
            dsl = custom_dsl
        elif strategy_id:
            builtin = next(
                (s for s in BUILTIN_STRATEGIES if s["strategy_id"] == strategy_id), None
            )
            if builtin:
                dsl = builtin["dsl"]
                strategy_name = builtin["name"]
                strategy_desc = builtin["description"]
            else:
                for desc in self._plugins.list_by_category(
                    PluginCategory.STRATEGY, enabled_only=True
                ):
                    if (
                        isinstance(desc.instance, BaseStrategy)
                        and desc.instance.strategy_id == strategy_id
                    ):
                        plugin_strategy = desc.instance
                        strategy_name = desc.instance.name
                        strategy_desc = desc.instance.description
                        break
                if plugin_strategy is None:
                    async with self._db.session() as sess:
                        row = await sess.get(CustomStrategy, strategy_id)
                        if row is not None:
                            dsl = json.loads(row.dsl_json or "{}")
                            strategy_name = row.name
                            strategy_desc = row.description

        if dsl is None and plugin_strategy is None:
            raise ValueError(f"未找到指定策略: {strategy_id}")

        universe = await self._resolve_universe(
            universe_scope, exclude_st=exclude_st, exclude_bse=exclude_bse
        )
        syms = [s for s, _, _ in universe]
        if not syms:
            return {
                "as_of": trading_calendar.last_trading_day().isoformat(),
                "source": "none",
                "universe_scope": universe_scope,
                "strategy_id": strategy_id or "adhoc_dsl",
                "strategy_name": strategy_name,
                "strategy_description": strategy_desc,
                "dsl": dsl,
                "scanned_count": 0,
                "matched_count": 0,
                "matches": [],
                "validation": None,
            }

        # 大池通过一次 DuckDB 列式查询加载日线，并复用全市场快照。
        if len(syms) > 80:
            async def _fetch_fast_quotes() -> tuple[list[Any], str]:
                if self._universe is not None:
                    snaps, src = await self._universe.get_market_snapshot()
                    if snaps:
                        return snaps, src
                return [], "local_duckdb"

            (quotes, source), batch_bars, bench_df = await asyncio.gather(
                _fetch_fast_quotes(),
                asyncio.to_thread(self._lake.get_daily_bars_batch, syms, 220),
                self._load_benchmark_bars(),
            )
            qmap = {q.symbol: q for q in quotes}
            empty = pl.DataFrame()
            dfs = [batch_bars.get(s, empty) for s in syms]
        else:
            sem = asyncio.Semaphore(16)

            async def _guarded_bars(sym: str) -> pl.DataFrame:
                async with sem:
                    return await self._load_bars(sym, sync_if_missing=True)

            quotes_tuple, dfs, bench_df = await asyncio.gather(
                self._router.fetch_spot_quotes(syms),
                asyncio.gather(*[_guarded_bars(s) for s in syms]),
                self._load_benchmark_bars(),
            )
            quotes, source = quotes_tuple
            qmap = {q.symbol: q for q in quotes}

        raw_snaps = await asyncio.to_thread(
            self._scan_factor_rows, universe, dfs, qmap, exclude_st
        )

        # V4 批量注入相对沪深300的 20 日超额收益（RS）与本地 5 日主力净流入
        bench_ret_20d = 0.0
        if not bench_df.is_empty() and len(bench_df) >= 21:
            b_closes = bench_df["close"].to_list()
            if b_closes[-21] and float(b_closes[-21]) > 0:
                bench_ret_20d = (float(b_closes[-1]) / float(b_closes[-21]) - 1.0) * 100.0
        cap_map = await asyncio.to_thread(
            self._lake.get_latest_capital_flows_batch,
            [x[0] for x in raw_snaps],
            5,
        )
        matched_rows = await asyncio.to_thread(
            self._match_rows, raw_snaps, bench_ret_20d, cap_map, dsl, plugin_strategy
        )

        validation = None
        if run_backtest:
            validation = await asyncio.to_thread(
                self._validate_sampled_bundles, raw_snaps, dsl, plugin_strategy, bench_df
            )

        return {
            "as_of": trading_calendar.effective_data_trading_day().isoformat(),
            "source": source,
            "universe_scope": universe_scope,
            "strategy_id": strategy_id or "adhoc_dsl",
            "strategy_name": strategy_name,
            "strategy_description": strategy_desc,
            "dsl": dsl,
            "scanned_count": len(raw_snaps),
            "matched_count": len(matched_rows),
            "matches": matched_rows[:120],
            "validation": validation,
        }

    def _scan_factor_rows(
        self,
        universe: list[tuple[str, str, str]],
        dfs: list[pl.DataFrame],
        qmap: dict[str, Any],
        exclude_st: bool,
    ) -> list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]]:
        raw_snaps: list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]] = []
        for (sym, name, theme), df in zip(universe, dfs, strict=False):
            if df.is_empty() or len(df) < 25:
                continue
            spot = qmap.get(sym)
            if exclude_st and ("ST" in name.upper() or (spot and "ST" in spot.name.upper())):
                continue
            # 过滤面值退市红灯股（股价 < 1.5 元）
            cur_px = spot.price if (spot and spot.price > 0) else float(df["close"][-1])
            if cur_px < 1.5 and normalize_symbol(sym).board != MarketBoard.ETF:
                continue
            snap = self._extract_factor_snapshot(sym, name, theme, df, spot)
            raw_snaps.append((sym, name, theme, df, snap))

        self._assign_cross_sectional_rps([x[4] for x in raw_snaps])
        return raw_snaps

    def _match_rows(
        self,
        raw_snaps: list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]],
        bench_ret_20d: float,
        cap_map: dict[str, dict[str, Any]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
    ) -> list[dict[str, Any]]:
        for sym, _, _, _, snap in raw_snaps:
            snap["rs_excess_20d"] = round(float(snap.get("ret_20d") or 0.0) - bench_ret_20d, 2)
            cf = cap_map.get(sym)
            if cf:
                snap["main_net_5d_wan"] = cf["main_net_5d_wan"]
                snap["main_net_ratio"] = cf["main_net_ratio"]

        matched_rows: list[dict[str, Any]] = []

        for sym, _, theme, _, snap in raw_snaps:
            if plugin_strategy is not None:
                ok, score, reasons = plugin_strategy.evaluate(snap)
            else:
                assert dsl is not None
                ok, score, reasons = self.evaluate_dsl(snap, dsl)

            if ok:
                matched_rows.append(
                    {
                        "symbol": sym,
                        "name": snap["name"],
                        "theme": theme,
                        "price": snap["price"],
                        "pct_chg": snap["pct_chg"],
                        "ret_5d": snap["ret_5d"],
                        "ret_20d": snap["ret_20d"],
                        "rps20": snap["rps20"],
                        "rps60": snap["rps60"],
                        "drawdown_60d": snap["drawdown_60d"],
                        "volume_ratio": snap["volume_ratio"],
                        "turnover_rate": snap["turnover_rate"],
                        "rsi14": snap["rsi14"],
                        "bias20": snap["bias20"],
                        "amount_yi": snap["amount_yi"],
                        "pe_ttm": snap["pe_ttm"],
                        "pb": snap["pb"],
                        "score": round(score, 1),
                        "reasons": reasons,
                    }
                )

        matched_rows.sort(key=lambda x: (x["score"], x["rps20"], x["ret_20d"]), reverse=True)
        return matched_rows

    def _validate_sampled_bundles(
        self,
        raw_snaps: list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
        bench_df: pl.DataFrame,
    ) -> dict[str, Any]:
        sampled_bundles = self.select_stratified_bundles(
            [(sym, name, theme, df) for sym, name, theme, df, _ in raw_snaps], target_size=640
        )
        return self._run_realistic_t1_validation(sampled_bundles, dsl, plugin_strategy, bench_df)

    # =========================================================================
    # P1-3：多因子复合打分选股（Rank 百分位 / 去极值 Z-Score + 申万行业中性化）
    # =========================================================================
    @staticmethod
    def score_snapshots_multifactor(
        snaps: list[dict[str, Any]],
        factors: list[dict[str, Any]],
        *,
        standardize: Literal["rank", "zscore"] = "rank",
        industry_neutral: bool = False,
        min_amount_yi: float = 0.0,
        top_n: int = 30,
    ) -> list[dict[str, Any]]:
        """纯函数版横截面多因子加权复合打分排名引擎（便于单元测试与实时选股复用）。"""
        allowed_fields = {f["field"]: f["label"] for f in DSL_FIELD_CATALOG}
        clean_factors: list[dict[str, Any]] = []
        for f in factors:
            field = str(f.get("field") or "").strip()
            weight = float(f.get("weight") or 0.0)
            direction = str(f.get("direction") or "desc").strip().lower()
            if field not in allowed_fields:
                raise ValueError(f"不支持的多因子字段: {field}")
            if weight <= 0:
                continue
            if direction not in ("asc", "desc"):
                raise ValueError(f"不支持的因子方向: {direction}")
            clean_factors.append(
                {
                    "field": field,
                    "label": allowed_fields[field],
                    "weight": weight,
                    "direction": direction,
                }
            )
        if not clean_factors:
            raise ValueError("请至少配置 1 项权重 > 0 的有效因子")

        filtered = [
            s
            for s in snaps
            if float(s.get("amount_yi") or 0.0) >= max(0.0, float(min_amount_yi))
        ]
        if not filtered:
            return []

        def _standardize_group(
            items: list[tuple[int, float]], direction: str
        ) -> dict[int, float]:
            """将一组 (idx, raw_val) 映射至 0~100 统一得分（越高越优）。"""
            n = len(items)
            if n == 0:
                return {}
            if n == 1:
                return {items[0][0]: 50.0}
            if standardize == "zscore":
                vals = [v for _, v in items]
                mean_v = sum(vals) / n
                var_v = sum((v - mean_v) ** 2 for v in vals) / n
                std_v = math.sqrt(var_v)
                out: dict[int, float] = {}
                for idx_i, val in items:
                    if std_v <= 1e-10:
                        z = 0.0
                    else:
                        z = max(-3.0, min(3.0, (val - mean_v) / std_v))
                    if direction == "asc":
                        z = -z
                    out[idx_i] = round(max(0.0, min(100.0, 50.0 + z * 16.6667)), 2)
                return out
            # 默认横截面百分位 Rank 标准化（对极端值天然稳健）
            return ScreenerEngine._average_rank_scores(items, lower_is_better=direction == "asc")

        # 按因子执行全局或行业内中性化标准化
        factor_scores: list[dict[int, float]] = []
        for f in clean_factors:
            field = f["field"]
            direction = f["direction"]
            valid_all: list[tuple[int, float]] = []
            for idx_i, s in enumerate(filtered):
                raw = s.get(field)
                if raw is None:
                    continue
                val = float(raw)
                # PE/PB 选低估时过滤负值亏损股，避免亏损股排到“最低PE”第一名
                if not math.isfinite(val):
                    continue
                if field in ("pe_ttm", "pb") and direction == "asc" and val <= 0:
                    continue
                valid_all.append((idx_i, val))

            global_map = _standardize_group(valid_all, direction)
            if not industry_neutral:
                factor_scores.append(global_map)
                continue

            by_theme: dict[str, list[tuple[int, float]]] = defaultdict(list)
            for idx_i, val in valid_all:
                th = str(filtered[idx_i].get("theme") or "其他")
                by_theme[th].append((idx_i, val))

            neutral_map: dict[int, float] = {}
            for group in by_theme.values():
                if len(group) >= 2:
                    neutral_map.update(_standardize_group(group, direction))
                else:
                    idx_only = group[0][0]
                    neutral_map[idx_only] = global_map.get(idx_only, 50.0)
            factor_scores.append(neutral_map)

        total_w = sum(f["weight"] for f in clean_factors)
        ranked_out: list[dict[str, Any]] = []
        for idx_i, s in enumerate(filtered):
            covered_w = 0.0
            weighted_sum = 0.0
            contribs: list[dict[str, Any]] = []
            for f_idx, f in enumerate(clean_factors):
                sc = factor_scores[f_idx].get(idx_i)
                if sc is None:
                    continue
                w = f["weight"]
                covered_w += w
                weighted_sum += sc * w
                contribs.append(
                    {
                        "field": f["field"],
                        "label": f["label"],
                        "raw_value": s.get(f["field"]),
                        "std_score": round(sc, 1),
                        "weight_pct": round(w / total_w * 100.0, 1),
                    }
                )
            if covered_w < total_w * 0.5:
                continue
            comp_score = round(weighted_sum / covered_w, 1)
            contribs.sort(key=lambda c: c["std_score"] * c["weight_pct"], reverse=True)
            reasons = [
                f"{c['label'].split(' ')[0]}={c['raw_value']}({c['std_score']:.0f}分)"
                for c in contribs[:3]
            ]
            ranked_out.append(
                {
                    "symbol": s["symbol"],
                    "name": s["name"],
                    "theme": s.get("theme") or "",
                    "price": s["price"],
                    "pct_chg": s["pct_chg"],
                    "ret_5d": s["ret_5d"],
                    "ret_20d": s["ret_20d"],
                    "rps20": s["rps20"],
                    "rps60": s["rps60"],
                    "drawdown_60d": s["drawdown_60d"],
                    "volume_ratio": s["volume_ratio"],
                    "turnover_rate": s["turnover_rate"],
                    "rsi14": s["rsi14"],
                    "bias20": s["bias20"],
                    "amount_yi": s["amount_yi"],
                    "pe_ttm": s.get("pe_ttm"),
                    "pb": s.get("pb"),
                    "score": comp_score,
                    "reasons": reasons,
                    "factor_contributions": contribs,
                }
            )

        ranked_out.sort(key=lambda x: (x["score"], x["rps20"], x["ret_20d"]), reverse=True)
        return ranked_out[: max(1, min(int(top_n), 120))]

    async def run_multifactor_score(
        self,
        *,
        factors: list[dict[str, Any]],
        standardize: Literal["rank", "zscore"] = "rank",
        industry_neutral: bool = False,
        universe_scope: str = "core",
        exclude_st: bool = True,
        exclude_bse: bool = False,
        min_amount_yi: float = 0.0,
        top_n: int = 30,
        preset_name: str = "自定义多因子打分",
        exclude_red_risk: bool = False,
        only_rrg_strong: bool = False,
        macro_tailwind_boost: bool = False,
    ) -> dict[str, Any]:
        """执行横截面多因子加权复合打分选股，并支持叠加排雷红灯剔除、RRG 强行业过滤与全球宏观顺风加权（P3）。"""
        async with self._screen_lock:
            return await self._run_multifactor_score_impl(
                factors=factors,
                standardize=standardize,
                industry_neutral=industry_neutral,
                universe_scope=universe_scope,
                exclude_st=exclude_st,
                exclude_bse=exclude_bse,
                min_amount_yi=min_amount_yi,
                top_n=top_n,
                preset_name=preset_name,
                exclude_red_risk=exclude_red_risk,
                only_rrg_strong=only_rrg_strong,
                macro_tailwind_boost=macro_tailwind_boost,
            )

    async def _run_multifactor_score_impl(
        self,
        *,
        factors: list[dict[str, Any]],
        standardize: Literal["rank", "zscore"],
        industry_neutral: bool,
        universe_scope: str,
        exclude_st: bool,
        exclude_bse: bool,
        min_amount_yi: float,
        top_n: int,
        preset_name: str,
        exclude_red_risk: bool = False,
        only_rrg_strong: bool = False,
        macro_tailwind_boost: bool = False,
    ) -> dict[str, Any]:
        universe = await self._resolve_universe(
            universe_scope, exclude_st=exclude_st, exclude_bse=exclude_bse
        )
        syms = [s for s, _, _ in universe]
        if not syms:
            return {
                "as_of": trading_calendar.last_trading_day().isoformat(),
                "source": "none",
                "preset_name": preset_name,
                "standardize": standardize,
                "industry_neutral": industry_neutral,
                "scanned_count": 0,
                "matched_count": 0,
                "matches": [],
            }

        if len(syms) > 80:
            async def _fetch_fast_quotes() -> tuple[list[Any], str]:
                if self._universe is not None:
                    snaps_q, src = await self._universe.get_market_snapshot()
                    if snaps_q:
                        return snaps_q, src
                return [], "local_duckdb"

            (quotes, source), batch_bars, bench_df = await asyncio.gather(
                _fetch_fast_quotes(),
                asyncio.to_thread(self._lake.get_daily_bars_batch, syms, 220),
                self._load_benchmark_bars(),
            )
            qmap = {q.symbol: q for q in quotes}
            empty = pl.DataFrame()
            dfs = [batch_bars.get(s, empty) for s in syms]
        else:
            sem = asyncio.Semaphore(16)

            async def _guarded_bars(sym: str) -> pl.DataFrame:
                async with sem:
                    return await self._load_bars(sym, sync_if_missing=True)

            quotes_tuple, dfs, bench_df = await asyncio.gather(
                self._router.fetch_spot_quotes(syms),
                asyncio.gather(*[_guarded_bars(s) for s in syms]),
                self._load_benchmark_bars(),
            )
            quotes, source = quotes_tuple
            qmap = {q.symbol: q for q in quotes}

        raw_snaps = await asyncio.to_thread(
            self._scan_factor_rows, universe, dfs, qmap, exclude_st
        )
        snaps = [snap for *_, snap in raw_snaps]
        bench_ret_20d = 0.0
        if not bench_df.is_empty() and len(bench_df) >= 21:
            b_closes = bench_df["close"].to_list()
            if b_closes[-21] and float(b_closes[-21]) > 0:
                bench_ret_20d = (float(b_closes[-1]) / float(b_closes[-21]) - 1.0) * 100.0
        cap_map = await asyncio.to_thread(
            self._lake.get_latest_capital_flows_batch,
            [s["symbol"] for s in snaps],
            5,
        )
        for snap in snaps:
            snap["rs_excess_20d"] = round(float(snap.get("ret_20d") or 0.0) - bench_ret_20d, 2)
            cf = cap_map.get(snap["symbol"])
            if cf:
                snap["main_net_5d_wan"] = cf["main_net_5d_wan"]
                snap["main_net_ratio"] = cf["main_net_ratio"]

        # P3 跨模块复合过滤：排雷红灯剔除 + RRG 强行业过滤 + 全球宏观顺风加权
        red_excluded = 0
        rrg_filtered = 0
        rrg_quad_map: dict[str, str] = {}
        if exclude_red_risk:
            try:
                from datetime import timedelta

                from app.storage.models import CorporateAnnouncement

                cutoff_30 = (trading_calendar.last_trading_day() - timedelta(days=30)).isoformat()
                async with self._db.read_session() as sess:
                    red_syms = set(
                        (
                            await sess.execute(
                                select(CorporateAnnouncement.symbol).where(
                                    CorporateAnnouncement.risk_level == "red",
                                    CorporateAnnouncement.publish_date >= cutoff_30,
                                )
                            )
                        ).scalars().all()
                    )
                if red_syms:
                    before_n = len(snaps)
                    snaps = [s for s in snaps if s["symbol"] not in red_syms]
                    red_excluded = before_n - len(snaps)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"多因子选股红灯排雷过滤降级: {exc}")

        rrg_applied = False
        rrg_note = ""
        if only_rrg_strong or macro_tailwind_boost:
            cached_rrg = await self._cache.get("trend_sides:industry_rrg")
            if not isinstance(cached_rrg, list) and only_rrg_strong and self._fusion is not None:
                ts_eng = getattr(self._fusion, "_trend_sides", None)
                if ts_eng is not None:
                    try:
                        cached_rrg = await asyncio.wait_for(
                            ts_eng.compute_industry_rrg_and_breadth(), timeout=4.5
                        )
                    except Exception:  # noqa: BLE001
                        cached_rrg = None
            if isinstance(cached_rrg, list):
                rrg_quad_map = {
                    str(r.get("industry") or "").strip(): str(r.get("quadrant") or "").strip().lower()
                    for r in cached_rrg
                    if r.get("industry")
                }
            if only_rrg_strong:
                if rrg_quad_map:
                    before_n = len(snaps)
                    strong_set = {k for k, q in rrg_quad_map.items() if q in {"leading", "improving"}}
                    filtered = [s for s in snaps if str(s.get("theme") or "").strip() in strong_set]
                    snaps = filtered
                    rrg_filtered = before_n - len(snaps)
                    rrg_applied = True
                    if not snaps:
                        rrg_note = "当前样本池中暂无命中 RRG 领先/改善象限行业的标的"
                else:
                    rrg_note = "行业 RRG 数据尚未同步，本次未执行强行业收窄"

        max_out = max(1, min(int(top_n), 120))
        matches = await asyncio.to_thread(
            self.score_snapshots_multifactor,
            snaps,
            factors,
            standardize=standardize,
            industry_neutral=industry_neutral,
            min_amount_yi=min_amount_yi,
            top_n=max_out if not macro_tailwind_boost else min(120, max_out * 2),
        )

        # 为匹配标的叠加 RRG 象限标签与宏观顺逆风评分校准
        gm_quad_label = ""
        if macro_tailwind_boost and self._fusion is not None and matches:
            try:
                gm_snap = await self._fusion.get_global_macro_snapshot_fast()
                gm_banner = (gm_snap or {}).get("banner") or {}
                gm_quad = str(gm_banner.get("cycle_quadrant") or "").lower()
                gm_quad_label = str(gm_banner.get("cycle_quadrant_label") or "")
                real_tips = (((gm_snap or {}).get("rates") or {}).get("us10y_decomposition") or {}).get("real_10y_tips")
                for m in matches:
                    prof = self._fusion.classify_stock_macro_sensitivity(
                        symbol=m["symbol"],
                        name=m["name"],
                        industry=m.get("theme") or "",
                    )
                    bkt = prof["bucket"]
                    adj = 0.0
                    tag = "宏观中性"
                    if any(k in gm_quad for k in ("stagflation", "deflation", "recession")) or (real_tips is not None and float(real_tips) >= 2.4):
                        if bkt in {"value_dividend", "gold_hedge", "rate_bond"}:
                            adj = 5.5
                            tag = "宏观防御顺风"
                        elif bkt == "high_beta_growth":
                            adj = -4.5
                            tag = "高利率估值逆风"
                    elif "goldilocks" in gm_quad or "recovery" in gm_quad:
                        if bkt in {"high_beta_growth", "cyclical_commodity"}:
                            adj = 5.0
                            tag = "宏观顺风主线"
                    elif "reflation" in gm_quad or "overheat" in gm_quad:
                        if bkt == "cyclical_commodity":
                            adj = 5.5
                            tag = "再通胀资源顺风"
                    m["score"] = round(max(0.0, min(100.0, float(m["score"]) + adj)), 1)
                    m["macro_alignment"] = tag
                    if adj > 0:
                        m["reasons"] = [f"{tag}(+{adj:.1f})", *(m.get("reasons") or [])][:4]
                matches.sort(key=lambda x: (x["score"], x["rps20"], x["ret_20d"]), reverse=True)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"多因子宏观顺风加权降级: {exc}")

        # 无论是否发生异常或 fusion 未装配，始终确保最终截断至用户请求的 top_n
        matches = matches[:max_out]

        for m in matches:
            ind_k = str(m.get("theme") or "").strip()
            if ind_k in rrg_quad_map:
                m["rrg_quadrant"] = rrg_quad_map[ind_k]

        return {
            "as_of": trading_calendar.effective_data_trading_day().isoformat(),
            "source": source,
            "preset_name": preset_name,
            "standardize": standardize,
            "industry_neutral": industry_neutral,
            "universe_scope": universe_scope,
            "scanned_count": len(snaps),
            "matched_count": len(matches),
            "cross_module_filters": {
                "exclude_red_risk": exclude_red_risk,
                "red_risk_excluded_count": red_excluded,
                "only_rrg_strong": only_rrg_strong,
                "rrg_applied": rrg_applied,
                "rrg_filtered_count": rrg_filtered,
                "rrg_note": rrg_note,
                "macro_tailwind_boost": macro_tailwind_boost,
                "global_quadrant": gm_quad_label,
            },
            "matches": matches,
        }

    @staticmethod
    def select_stratified_bundles(
        bundles: list[tuple[str, str, str, pl.DataFrame]], target_size: int = 640
    ) -> list[tuple[str, str, str, pl.DataFrame]]:
        """按沪主板(60)/深主板(00)/创业板(300)/科创板(688)真实占比执行确定性分层抽样，消除字母序偏差（FIX-08）。"""
        if len(bundles) <= target_size:
            return list(bundles)

        buckets: dict[str, list[tuple[str, str, str, pl.DataFrame]]] = {
            "sh_main": [],
            "sz_main": [],
            "chinext": [],
            "star": [],
            "other": [],
        }
        for item in bundles:
            sym = item[0].upper()
            if sym.startswith("60"):
                buckets["sh_main"].append(item)
            elif sym.startswith(("000", "001", "002", "003")):
                buckets["sz_main"].append(item)
            elif sym.startswith(("300", "301")):
                buckets["chinext"].append(item)
            elif sym.startswith("688"):
                buckets["star"].append(item)
            else:
                buckets["other"].append(item)

        total = len(bundles)
        quotas: dict[str, int] = {}
        core_keys = ("sh_main", "sz_main", "chinext", "star")
        min_core = max(1, target_size // 12)
        for k, items in buckets.items():
            if not items:
                quotas[k] = 0
                continue
            raw_q = round(target_size * (len(items) / total))
            if k in core_keys:
                raw_q = max(min(len(items), min_core), raw_q)
            quotas[k] = min(len(items), max(1, raw_q))

        # 精确回补或微调配额至 target_size
        diff = target_size - sum(quotas.values())
        if diff > 0:
            for k in sorted(buckets.keys(), key=lambda x: len(buckets[x]) - quotas[x], reverse=True):
                avail = len(buckets[k]) - quotas[k]
                if avail <= 0 or diff <= 0:
                    continue
                add = min(avail, diff)
                quotas[k] += add
                diff -= add
        elif diff < 0:
            excess = -diff
            for k in sorted(buckets.keys(), key=lambda x: quotas[x], reverse=True):
                floor = min(len(buckets[k]), min_core) if k in core_keys else 0
                reducible = max(0, quotas[k] - floor)
                if reducible <= 0 or excess <= 0:
                    continue
                sub = min(reducible, excess)
                quotas[k] -= sub
                excess -= sub

        selected: list[tuple[str, str, str, pl.DataFrame]] = []
        for k in ("sh_main", "sz_main", "chinext", "star", "other"):
            items = buckets[k]
            q = quotas.get(k, 0)
            if q <= 0 or not items:
                continue
            if q >= len(items):
                selected.extend(items)
            else:
                step = len(items) / q
                for idx in range(q):
                    selected.append(items[min(len(items) - 1, int(idx * step))])
        return selected

    @classmethod
    def select_stratified_symbols(cls, symbols: list[str], target_size: int) -> list[str]:
        """Stable allocation across covered exchanges, not the alphabetically first lot."""
        empty = pl.DataFrame()
        bundles = [(symbol, "", "", empty) for symbol in sorted(set(symbols))]
        return [symbol for symbol, *_ in cls.select_stratified_bundles(bundles, target_size=target_size)]

    @staticmethod
    def historical_limit_prices(
        prev_close: float, symbol: str, name: str, td: str, scale: float = 1.0
    ) -> tuple[float, float]:
        """Round to the market tick in raw price units, then put on the replay series scale."""
        up, down = calc_limit_prices(prev_close / scale, symbol, name, trade_date=date.fromisoformat(td))
        return round(up * scale, 4), round(down * scale, 4)

    @staticmethod
    def historical_price_scales(df: pl.DataFrame) -> list[float]:
        """Batch market lake bars use qfq on read and retain the applied source factors."""
        if "adj_factor" not in df.columns:
            return [1.0] * len(df)
        factors = [float(f) if f is not None and f > 0 else 1.0 for f in df["adj_factor"].to_list()]
        return [f / factors[-1] for f in factors] if factors else []

    @staticmethod
    def _average_rank_scores(
        items: list[tuple[Any, float]], *, lower_is_better: bool = False, rps: bool = False
    ) -> dict[Any, float]:
        """Shared, permutation-invariant ranking for current and historical snapshots."""
        if len(items) < 2:
            return {key: 50.0 for key, _ in items}
        ordered = sorted(items, key=lambda item: item[1], reverse=lower_is_better)
        scores: dict[Any, float] = {}
        i, n = 0, len(ordered)
        while i < n:
            j = i + 1
            while j < n and ordered[j][1] == ordered[i][1]:
                j += 1
            rank = (i + j - 1) / 2.0
            score = round((rank + 1) / n * 100.0, 1) if rps else round(rank / (n - 1) * 100.0, 2)
            for key, _ in ordered[i:j]:
                scores[key] = score
            i = j
        return scores

    @staticmethod
    def _assign_cross_sectional_rps(snaps: list[dict[str, Any]]) -> None:
        """为当前横截面有效股票统一计算同值同秩的 RPS20 / RPS60。"""
        for key_ret, key_rps in (("ret_20d", "rps20"), ("ret_60d", "rps60")):
            items = [(idx, float(snap[key_ret])) for idx, snap in enumerate(snaps) if snap.get(key_ret) is not None]
            for idx, rank in ScreenerEngine._average_rank_scores(items, rps=True).items():
                snaps[idx][key_rps] = rank

    async def _resolve_universe(
        self, scope: str, exclude_st: bool = True, exclude_bse: bool = False
    ) -> list[tuple[str, str, str]]:
        """解析选股股票池：core（核心龙头）/ watchlist（自选池）/ lake（DuckDB 全市场已落湖池，上限放开至 5500）。"""
        if scope == "watchlist":
            async with self._db.session() as sess:
                rows = (await sess.execute(select(WatchlistItem))).scalars().all()
            seen: set[str] = set()
            out: list[tuple[str, str, str]] = []
            for r in rows:
                if r.symbol in seen:
                    continue
                seen.add(r.symbol)
                name = r.name or UNIVERSE_NAME_MAP.get(r.symbol, r.symbol)
                theme = UNIVERSE_THEME_MAP.get(r.symbol, r.group_name or "自选池")
                out.append((r.symbol, name, theme))
            return out

        if scope == "lake":
            lake_syms = await asyncio.to_thread(self._lake.list_mature_symbols, min_bars=25, limit=5500)
            if not lake_syms:
                lake_syms = await asyncio.to_thread(self._lake.list_covered_symbols, limit=5500)
            async with self._db.session() as sess:
                sec_rows = (
                    (await sess.execute(select(Security).where(Security.symbol.in_(lake_syms))))
                    .scalars()
                    .all()
                    if lake_syms
                    else []
                )
            sec_map = {s.symbol: s for s in sec_rows}
            out_lake: list[tuple[str, str, str]] = []
            for sym in lake_syms:
                if exclude_bse and sym.endswith(".BJ"):
                    continue
                sec = sec_map.get(sym)
                if sec and sec.is_index:
                    continue
                name = (sec.name if sec and sec.name else "") or UNIVERSE_NAME_MAP.get(sym, sym)
                if exclude_st and "ST" in name.upper():
                    continue
                theme = (
                    (sec.industry if sec and sec.industry else "")
                    or UNIVERSE_THEME_MAP.get(sym, "全市场池")
                )
                out_lake.append((sym, name, theme))
            return out_lake or list(ACTIVE_UNIVERSE)

        return list(ACTIVE_UNIVERSE)

    # =========================================================================
    # DSL 求值与 OPT-17 A 股真实 T+1 摩擦成本回测
    # =========================================================================
    @staticmethod
    def _validate_dsl(dsl: dict[str, Any]) -> None:
        if not isinstance(dsl, dict):
            raise ValueError("策略 DSL 必须为 JSON 对象")
        logic = str(dsl.get("logic") or "AND").upper()
        if logic not in ("AND", "OR"):
            raise ValueError("策略逻辑运算符仅支持 AND 或 OR")
        rules = dsl.get("rules")
        if not isinstance(rules, list) or len(rules) == 0:
            raise ValueError("策略至少需要包含 1 条筛选条件")
        valid_ops = {">", ">=", "<", "<=", "==", "!="}
        valid_fields = {f["field"] for f in DSL_FIELD_CATALOG}
        for r in rules:
            if r.get("field") not in valid_fields:
                raise ValueError(f"不支持的因子字段: {r.get('field')}")
            if r.get("op") not in valid_ops:
                raise ValueError(f"不支持的比较运算符: {r.get('op')}")
            float(r.get("value"))

    @staticmethod
    def evaluate_dsl(snap: dict[str, Any], dsl: dict[str, Any]) -> tuple[bool, float, list[str]]:
        logic = str(dsl.get("logic") or "AND").upper()
        rules = dsl.get("rules") or []
        label_map = {f["field"]: f["label"] for f in DSL_FIELD_CATALOG}

        results: list[bool] = []
        reasons: list[str] = []
        for rule in rules:
            field = str(rule["field"])
            op = str(rule["op"])
            target = float(rule["value"])
            raw_val = snap.get(field)
            if raw_val is None:
                results.append(False)
                continue
            val = float(raw_val)

            passed = False
            if op == ">":
                passed = val > target
            elif op == ">=":
                passed = val >= target
            elif op == "<":
                passed = val < target
            elif op == "<=":
                passed = val <= target
            elif op == "==":
                passed = abs(val - target) < 1e-6
            elif op == "!=":
                passed = abs(val - target) >= 1e-6

            results.append(passed)
            if passed:
                reasons.append(f"{label_map.get(field, field)}={val:.2f} ({op} {target:g})")

        matched = all(results) if logic == "AND" else any(results)
        if not matched:
            return False, 0.0, []

        hit_ratio = sum(1 for x in results if x) / max(1, len(results))
        score = min(
            99.0,
            max(
                40.0,
                hit_ratio * 60.0
                + float(snap.get("rps20", 50.0)) * 0.22
                + min(15.0, float(snap.get("volume_ratio", 1.0)) * 4.5),
            ),
        )
        return True, score, reasons

    def _load_validation_histories(
        self, bundles: list[tuple[str, str, str, pl.DataFrame]],
        dsl: dict[str, Any] | None, plugin_strategy: BaseStrategy | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        symbols = [sym for sym, *_ in bundles]
        fields = {r.get("field") for r in (dsl or {}).get("rules", [])}
        valuations = getattr(self._lake, "get_valuations_history_batch", None)
        flows = getattr(self._lake, "get_capital_flows_history_batch", None)
        return (
            valuations(symbols) if valuations and (plugin_strategy or fields & {"pe_ttm", "pb", "total_mv_yi"}) else {},
            flows(symbols) if flows and (plugin_strategy or fields & {"main_net_5d_wan", "main_net_ratio"}) else {},
        )

    def _run_realistic_t1_validation(
        self,
        bundles: list[tuple[str, str, str, pl.DataFrame]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
        bench_df: pl.DataFrame,
        *,
        valuation_history: dict[str, Any] | None = None,
        capital_flow_history: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行 A 股真实撮合与摩擦成本历史回测验证（OPT-17）：
        - T 日收盘出信号 → T+1 日开盘价买入（若 T+1 一字涨停封死买不进则自动剔除并计数）；
        - 持仓 h 个交易日后收盘卖出（若当日一字跌停封死卖不出则顺延至首个开板日收盘成交）；
        - 扣除交易摩擦：A股股票 0.19%（卖出印花税 0.05% + 双向佣金 0.04% + 滑点 0.10%），场内 ETF 0.14%（免印花税）；
        - 对照同期沪深300指数精确核算超额收益 Alpha 与分行情环境表现。
        """
        horizons = (1, 3, 5, 10)
        net_rets: dict[int, list[float]] = {h: [] for h in horizons}
        gross_rets: dict[int, list[float]] = {h: [] for h in horizons}
        alphas: dict[int, list[float]] = {h: [] for h in horizons}
        drawdowns: dict[int, list[float]] = {h: [] for h in horizons}
        regime_rets5: dict[str, list[float]] = {"上升趋势期": [], "震荡分化期": [], "下跌退潮期": []}

        bench_map: dict[str, tuple[float, float, str]] = {}
        bench_ret20_map: dict[str, float] = {}
        if not bench_df.is_empty():
            b_dates = [str(x) for x in bench_df["trade_date"].to_list()]
            b_opens = [float(x) for x in bench_df["open"].to_list()]
            b_closes = [float(x) for x in bench_df["close"].to_list()]
            for bi, d_str in enumerate(b_dates):
                ma20 = sum(b_closes[max(0, bi - 19) : bi + 1]) / max(1, min(20, bi + 1))
                ma60 = sum(b_closes[max(0, bi - 59) : bi + 1]) / max(1, min(60, bi + 1))
                reg = (
                    "上升趋势期"
                    if b_closes[bi] >= ma20 and ma20 >= ma60
                    else "下跌退潮期"
                    if b_closes[bi] < ma20 and ma20 < ma60
                    else "震荡分化期"
                )
                bench_map[d_str] = (b_opens[bi], b_closes[bi], reg)
                if bi >= 20 and b_closes[bi - 20] > 0 and b_closes[bi] > 0:
                    bench_ret20_map[d_str] = round((b_closes[bi] / b_closes[bi - 20] - 1.0) * 100.0, 2)

        if valuation_history is None and capital_flow_history is None and hasattr(self, "_lake"):
            valuation_history, capital_flow_history = self._load_validation_histories(bundles, dsl, plugin_strategy)
        valuation_history = valuation_history or {}
        capital_flow_history = capital_flow_history or {}
        val_dates = {sym: [item[0] for item in history] for sym, history in valuation_history.items()}
        flow_dates = {sym: [item[0] for item in history] for sym, history in capital_flow_history.items()}
        # Build historical ranks before evaluating individual conditions. Using bars dated
        # after the signal to construct a return would change the strategy being verified.
        cross_secs: dict[str, tuple[list[tuple[str, float]], list[tuple[str, float]]]] = {}
        for sym, _, _, df in bundles:
            if df.is_empty():
                continue
            prev = df["close"].to_list()
            for idx, td in enumerate(df["trade_date"].to_list()):
                if idx < 20 or prev[idx - 20] <= 0:
                    continue
                short, long = cross_secs.setdefault(str(td), ([], []))
                r20 = (prev[idx] / prev[idx - 20] - 1.0) * 100.0
                r60 = (prev[idx] / prev[idx - 60] - 1.0) * 100.0 if idx >= 60 and prev[idx - 60] > 0 else r20
                short.append((sym, round(r20, 2)))
                long.append((sym, round(r60, 2)))
        ranks = {
            d: (self._average_rank_scores(short, rps=True), self._average_rank_scores(long, rps=True))
            for d, (short, long) in cross_secs.items()
        }
        sample_signals = 0
        skipped_unbuyable = 0
        unclosed: dict[int, int] = dict.fromkeys(horizons, 0)

        for sym, name, theme, df in bundles:
            if len(df) < 75:
                continue
            is_etf = normalize_symbol(sym).board == MarketBoard.ETF
            friction_pct = 0.14 if is_etf else 0.19

            dates = [str(x) for x in df["trade_date"].to_list()]
            opens = [float(x) for x in df["open"].to_list()]
            closes = [float(x) for x in df["close"].to_list()]
            highs = [float(x) for x in df["high"].to_list()]
            lows = [float(x) for x in df["low"].to_list()]
            vols = [float(x) for x in df["volume"].to_list()]
            amounts = [float(x or 0.0) for x in df["amount"].to_list()]
            turns = (
                [float(x) if x is not None else 0.0 for x in df["turnover_rate"].to_list()]
                if "turnover_rate" in df.columns
                else [0.0] * len(closes)
            )
            n = len(closes)
            scales = self.historical_price_scales(df)

            start_i = max(60, n - 180)
            end_i = n - 13
            last_hit = -10
            for i in range(start_i, end_i):
                if i - last_hit < 5 or closes[i] <= 0:
                    continue
                snap = self._fast_historical_snapshot(
                    sym,
                    name,
                    theme,
                    opens,
                    closes,
                    highs,
                    lows,
                    vols,
                    amounts,
                    turns,
                    i,
                    bench_ret20=bench_ret20_map.get(dates[i], 0.0),
                )
                td = dates[i]
                rank20, rank60 = ranks.get(td, ({}, {}))
                snap["rps20"] = rank20.get(sym)
                snap["rps60"] = rank60.get(sym)
                snap["rs_excess_20d"] = (
                    round(snap["ret_20d"] - bench_ret20_map[td], 2) if td in bench_ret20_map else None
                )
                val_idx = bisect_right(val_dates.get(sym, []), td) - 1
                st_name = name
                if val_idx >= 0:
                    val = valuation_history[sym][val_idx][1]
                    snap.update({f: val.get(f) for f in ("pe_ttm", "pb", "total_mv_yi")})
                    st_name = "ST" if val.get("is_st") else ""
                flow_idx = bisect_right(flow_dates.get(sym, []), td) - 1
                if flow_idx >= 0:
                    recent = capital_flow_history[sym][max(0, flow_idx - 4): flow_idx + 1]
                    snap["main_net_5d_wan"] = round(sum(x[1] for x in recent) / 1e4, 2)
                    snap["main_net_ratio"] = recent[-1][2]
                if plugin_strategy is not None:
                    ok, _, _ = plugin_strategy.evaluate(snap)
                else:
                    assert dsl is not None
                    ok, _, _ = self.evaluate_dsl(snap, dsl)
                if not ok:
                    continue

                # 日线不含开盘排队信息，开盘涨停保守跳过，不能使用当日最低价反推开盘可买性。
                entry_idx = i + 1
                entry_open = opens[entry_idx]
                up_lim_t1, _ = self.historical_limit_prices(closes[i], sym, st_name, dates[entry_idx], scales[entry_idx])
                if entry_open <= 0 or (up_lim_t1 > 0 and entry_open >= up_lim_t1 - 1e-8):
                    skipped_unbuyable += 1
                    continue

                last_hit = i
                sample_signals += 1
                entry_dt = dates[entry_idx]
                b_entry = bench_map.get(entry_dt)
                signal_index = bench_map.get(td)
                entry_regime = signal_index[2] if signal_index else "未知行情"

                for h in horizons:
                    raw_exit_idx = entry_idx + h
                    if raw_exit_idx >= n:
                        continue
                    # T+1 锁定期后只在可执行的收盘价平仓，末日仍封跌停则单列未平仓。
                    exit_idx = raw_exit_idx
                    while exit_idx < n:
                        hist_idx = bisect_right(val_dates.get(sym, []), dates[exit_idx - 1]) - 1
                        exit_st = st_name
                        if hist_idx >= 0:
                            exit_st = "ST" if valuation_history[sym][hist_idx][1].get("is_st") else ""
                        _, dn_lim = self.historical_limit_prices(
                            closes[exit_idx - 1], sym, exit_st, dates[exit_idx], scales[exit_idx]
                        )
                        # Closing execution unavailable if the closing print is pinned at limit-down.
                        if dn_lim > 0 and closes[exit_idx] <= dn_lim + 1e-8:
                            exit_idx += 1
                        else:
                            break
                    if exit_idx >= n:
                        unclosed[h] += 1
                        continue

                    exit_p = closes[exit_idx]
                    gross_r = (exit_p / entry_open - 1.0) * 100.0
                    net_r = gross_r - friction_pct
                    peak, dd = entry_open, 0.0
                    for close in closes[entry_idx: exit_idx + 1]:
                        peak = max(peak, close)
                        dd = min(dd, (close / peak - 1.0) * 100.0)

                    b_exit = bench_map.get(dates[exit_idx])
                    if b_entry and b_exit and b_entry[0] > 0 and b_exit[1] > 0:
                        alphas[h].append(net_r - (b_exit[1] / b_entry[0] - 1.0) * 100.0)

                    gross_rets[h].append(gross_r)
                    net_rets[h].append(net_r)
                    drawdowns[h].append(dd)
                    if h == 5:
                        regime_rets5.setdefault(entry_regime, []).append(net_r)

        horizon_stats: list[dict[str, Any]] = []
        for h in horizons:
            rets = net_rets[h]
            grets = gross_rets[h]
            alps = alphas[h]
            dds = drawdowns[h]
            cnt = len(rets)
            if cnt == 0:
                horizon_stats.append(
                    {
                        "horizon": f"T+{h}",
                        "days": h,
                        "samples": 0,
                        "win_rate": 0.0,
                        "avg_return": 0.0,
                        "gross_return": 0.0,
                        "alpha_vs_hs300": None,
                        "benchmark_samples": 0,
                        "unclosed_samples": unclosed[h],
                        "profit_loss_ratio": None,
                        "max_drawdown": 0.0,
                    }
                )
            else:
                wins = [r for r in rets if r > 0]
                losses = [abs(r) for r in rets if r < 0]
                avg_win = sum(wins) / len(wins) if wins else 0.0
                avg_loss = sum(losses) / len(losses) if losses else None
                plr = round(avg_win / avg_loss, 2) if avg_loss else None
                horizon_stats.append(
                    {
                        "horizon": f"T+{h}",
                        "days": h,
                        "samples": cnt,
                        "win_rate": round(len(wins) / cnt * 100.0, 1),
                        "avg_return": round(sum(rets) / cnt, 2),
                        "gross_return": round(sum(grets) / cnt, 2),
                        "alpha_vs_hs300": round(sum(alps) / len(alps), 2) if alps else None,
                        "benchmark_samples": len(alps),
                        "unclosed_samples": unclosed[h],
                        "profit_loss_ratio": plr,
                        "max_drawdown": round(min(dds), 2),
                    }
                )

        regime_breakdown = [
            {
                "regime": reg_name,
                "samples": len(vals),
                "win_rate": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 1) if vals else 0.0,
                "avg_net_return_t5": round(sum(vals) / len(vals), 2) if vals else 0.0,
            }
            for reg_name, vals in regime_rets5.items()
        ]

        return {
            "lookback_window": "近 180 交易日（T+1开盘入场 · 5日冷却去重）",
            "total_signals": sample_signals,
            "skipped_unbuyable_limit_up": skipped_unbuyable,
            "horizons": horizon_stats,
            "regime_slices": regime_breakdown,
            "note": (
                f"保守撮合：T+1开盘买入（跳过 {skipped_unbuyable} 次开盘涨停或无开盘价信号）；收盘跌停顺延，期末未平仓单列。回撤为收盘权益峰谷跌幅。横截面来自回测样本，不代表当日全市场。"
                " 已实扣卖出印花税 0.05%(ETF免) + 双向佣金 0.04% + 滑点 0.10%。"
            ),
        }

    async def _load_benchmark_bars(self) -> pl.DataFrame:
        try:
            df, _ = await self._market_sync.ensure_daily_bars(
                "000300.SH", lookback_days=380, limit=240
            )
            return df
        except Exception:  # noqa: BLE001
            return await asyncio.to_thread(self._lake.get_daily_bars, "000300.SH", limit=240, is_index=True)

    async def _load_bars(self, symbol: str, sync_if_missing: bool = True) -> pl.DataFrame:
        local_df = await asyncio.to_thread(
            self._lake.get_daily_bars, symbol, limit=220, is_index=False, adjust="qfq"
        )
        if not sync_if_missing and not local_df.is_empty():
            return local_df
        try:
            df, _ = await asyncio.wait_for(
                self._market_sync.ensure_daily_bars(
                    symbol=symbol, lookback_days=300, limit=220, adjust="qfq"
                ),
                timeout=8.0,
            )
            return df
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"选股引擎加载 {symbol} 历史日线回退本地: {exc}")
            return local_df

    def _extract_factor_snapshot(
        self, symbol: str, name: str, theme: str, df: pl.DataFrame, spot: Any
    ) -> dict[str, Any]:
        opens = [float(x) for x in df["open"].to_list()]
        closes = [float(x) for x in df["close"].to_list()]
        highs = [float(x) for x in df["high"].to_list()]
        lows = [float(x) for x in df["low"].to_list()]
        vols = [float(x) for x in df["volume"].to_list()]
        amounts = [float(x or 0.0) for x in df["amount"].to_list()]
        turns = (
            [float(x) if x is not None else 0.0 for x in df["turnover_rate"].to_list()]
            if "turnover_rate" in df.columns
            else [0.0] * len(closes)
        )
        # W1-18：盘中存在有效 spot 时，先将当日实时价格/成交融合进局部序列再算技术指标，避免今日新价配昨日旧指标
        if spot is not None and spot.price > 0 and closes:
            eff_td_str = trading_calendar.effective_data_trading_day().isoformat()
            last_dt = str(df["trade_date"][-1])[:10] if "trade_date" in df.columns and len(df) > 0 else ""
            s_px = float(spot.price)
            s_open_raw = float(getattr(spot, "open", 0.0) or 0.0)
            s_open = s_open_raw if s_open_raw > 0 else s_px
            s_high = max(float(getattr(spot, "high", 0.0) or 0.0), s_px, s_open)
            s_low_raw = float(getattr(spot, "low", 0.0) or 0.0)
            s_low = min(s_low_raw, s_px, s_open) if s_low_raw > 0 else min(s_px, s_open)
            s_vol = float(getattr(spot, "volume", 0.0) or 0.0)
            s_amt = float(getattr(spot, "amount", 0.0) or 0.0)
            s_turn = (
                float(spot.turnover_rate)
                if getattr(spot, "turnover_rate", None) is not None
                else None
            )
            if last_dt == eff_td_str:
                opens[-1] = s_open
                closes[-1] = s_px
                highs[-1] = max(highs[-1], s_high)
                lows[-1] = min(lows[-1], s_low) if lows[-1] > 0 else s_low
                if s_vol > 0:
                    vols[-1] = s_vol
                if s_amt > 0:
                    amounts[-1] = s_amt
                if s_turn is not None:
                    turns[-1] = s_turn
            elif not last_dt or last_dt < eff_td_str:
                opens.append(s_open)
                closes.append(s_px)
                highs.append(s_high)
                lows.append(s_low)
                vols.append(s_vol)
                amounts.append(s_amt)
                turns.append(s_turn if s_turn is not None else 0.0)

        snap = self._fast_historical_snapshot(
            symbol, name, theme, opens, closes, highs, lows, vols, amounts, turns, len(closes) - 1
        )
        if spot is not None and spot.price > 0:
            snap["name"] = spot.name or name
            snap["price"] = round(spot.price, 2)
            snap["pct_chg"] = round(spot.pct_chg, 2)
            if spot.amount > 0:
                snap["amount_yi"] = round(spot.amount / 1e8, 2)
            if getattr(spot, "volume_ratio", None) is not None and float(spot.volume_ratio) > 0:
                snap["volume_ratio"] = round(float(spot.volume_ratio), 2)
            elif spot.amount > 0 and len(amounts) >= 2:
                amt_seg = [a for a in amounts[-20:] if a > 0]
                amt_ma20 = sum(amt_seg) / len(amt_seg) if amt_seg else 0.0
                if amt_ma20 > 0 and (snap["volume_ratio"] < 0.08 or snap["volume_ratio"] > 25.0):
                    snap["volume_ratio"] = round(spot.amount / amt_ma20, 2)
            if spot.turnover_rate is not None:
                snap["turnover_rate"] = round(spot.turnover_rate, 2)
            if spot.pe_ttm is not None:
                snap["pe_ttm"] = round(spot.pe_ttm, 2)
            if spot.pb is not None:
                snap["pb"] = round(spot.pb, 2)
            if spot.total_mv is not None:
                snap["total_mv_yi"] = round(spot.total_mv, 2)
        return snap

    @staticmethod
    def _fast_historical_snapshot(
        symbol: str,
        name: str,
        theme: str,
        opens: list[float],
        closes: list[float],
        highs: list[float],
        lows: list[float],
        vols: list[float],
        amounts: list[float],
        turns: list[float],
        idx: int,
        *,
        bench_ret20: float = 0.0,
    ) -> dict[str, Any]:
        """无未来函数快速计算第 idx 交易日处的 22 项选股因子。"""
        c = closes[idx]
        prev = closes[idx - 1] if idx >= 1 else c
        pct_chg = round((c - prev) / prev * 100.0, 2) if prev > 0 else 0.0
        ret_5d = round((c / closes[idx - 5] - 1.0) * 100.0, 2) if idx >= 5 and closes[idx - 5] > 0 else 0.0
        ret_20d = round((c / closes[idx - 20] - 1.0) * 100.0, 2) if idx >= 20 and closes[idx - 20] > 0 else 0.0
        ret_60d = round((c / closes[idx - 60] - 1.0) * 100.0, 2) if idx >= 60 and closes[idx - 60] > 0 else ret_20d

        def _ma(n: int) -> float:
            seg = closes[max(0, idx - n + 1) : idx + 1]
            return sum(seg) / len(seg) if seg else c

        ma5, ma10, ma20, ma60 = _ma(5), _ma(10), _ma(20), _ma(60)
        bias20 = round((c - ma20) / ma20 * 100.0, 2) if ma20 > 0 else 0.0

        gains = 0.0
        losses = 0.0
        for k in range(max(1, idx - 13), idx + 1):
            diff = closes[k] - closes[k - 1]
            if diff >= 0:
                gains += diff
            else:
                losses -= diff
        if losses > 1e-9:
            rsi14 = round(100.0 - 100.0 / (1.0 + gains / losses), 1)
        elif gains <= 1e-9:
            rsi14 = 50.0
        else:
            rsi14 = 100.0

        # DATA-FIX-06：扩大 EMA12/EMA26 递推预热窗口至 130 根日线，保证 MACD 柱与技术分析页小数级一致
        w = closes[max(0, idx - 130) : idx + 1]
        ema12 = w[0]
        ema26 = w[0]
        dea = 0.0
        dif = 0.0
        for p in w[1:]:
            ema12 = ema12 * (11 / 13) + p * (2 / 13)
            ema26 = ema26 * (25 / 27) + p * (2 / 27)
            dif = ema12 - ema26
            dea = dea * 0.8 + dif * 0.2
        macd_hist = round((dif - dea) * 2.0, 4)

        win20_high = max(highs[max(0, idx - 19) : idx + 1])
        win60_high = max(highs[max(0, idx - 59) : idx + 1])
        dist_high20_pct = round((c - win20_high) / win20_high * 100.0, 2) if win20_high > 0 else 0.0
        drawdown_60d = round((c - win60_high) / win60_high * 100.0, 2) if win60_high > 0 else 0.0

        vol_seg = vols[max(0, idx - 19) : idx + 1]
        vol_ma20 = sum(vol_seg) / max(1, len(vol_seg))
        vol_ratio = round(vols[idx] / vol_ma20, 2) if vol_ma20 > 0 else 1.0
        # 防御历史库中手/股百倍单位混用导致的量比失真（如 0.03x），自动回退成交额比口径
        if vol_ratio < 0.08 or vol_ratio > 25.0:
            amt_seg = [a for a in amounts[max(0, idx - 19) : idx + 1] if a > 0]
            amt_ma20 = sum(amt_seg) / len(amt_seg) if amt_seg else 0.0
            if amt_ma20 > 0 and amounts[idx] > 0:
                vol_ratio = round(amounts[idx] / amt_ma20, 2)

        # 欧奈尔口袋支点 (Pocket Pivot)：当日收阳且成交量大于过去 10 个交易日内所有下跌日的最高成交量
        max_down_vol10 = 0.0
        for k in range(max(1, idx - 10), idx):
            if closes[k] < closes[k - 1] or closes[k] < opens[k]:
                max_down_vol10 = max(max_down_vol10, vols[k])
        is_pocket = 1.0 if (c > prev and c >= opens[idx] and max_down_vol10 > 0 and vols[idx] > max_down_vol10) else 0.0

        # 60日成交量加权筹码获利盘、90%集中度与上方套牢盘阻力占比 (+3%~+15%)
        w_start = max(0, idx - 59)
        w_closes = closes[w_start : idx + 1]
        w_vols = vols[w_start : idx + 1]
        tot_w_vol = sum(w_vols)
        if tot_w_vol > 0:
            prof_vol = sum(v for px, v in zip(w_closes, w_vols, strict=False) if px <= c)
            profit_ratio = round(prof_vol / tot_w_vol * 100.0, 1)
            overhead_vol = sum(
                v for px, v in zip(w_closes, w_vols, strict=False) if c * 1.03 < px <= c * 1.15
            )
            overhead_supply_pct = round(overhead_vol / tot_w_vol * 100.0, 1)
            pairs = sorted(zip(w_closes, w_vols, strict=False), key=lambda x: x[0])
            cum = 0.0
            p05 = pairs[0][0]
            p95 = pairs[-1][0]
            for px, v in pairs:
                prev_r = cum / tot_w_vol
                cum += v
                cur_r = cum / tot_w_vol
                if prev_r <= 0.05 <= cur_r:
                    p05 = px
                if prev_r <= 0.95 <= cur_r:
                    p95 = px
            chip_conc90 = round((p95 - p05) / max(0.01, p95 + p05) * 100.0, 2)
        else:
            profit_ratio = 50.0
            overhead_supply_pct = 0.0
            chip_conc90 = 15.0

        # V4 快速 VCP 波动收缩评分与 TTM Squeeze 挤压检测（无未来函数）
        vcp_score = 0.0
        if idx >= 54:
            def _seg_amp(a: int, b: int) -> float:
                hi = max(highs[a:b])
                lo = min(lows[a:b])
                return (hi - lo) / hi * 100.0 if hi > 0 else 99.0

            a1 = _seg_amp(idx - 54, idx - 29)
            a2 = _seg_amp(idx - 29, idx - 11)
            a3 = _seg_amp(idx - 11, idx + 1)
            if a1 > a2 > a3:
                vcp_score += 40.0
            elif a1 > a3 and a3 <= 10.0:
                vcp_score += 22.0
            if a3 <= 7.0:
                vcp_score += 25.0
            elif a3 <= 11.0:
                vcp_score += 15.0
            v50 = sum(vols[idx - 49 : idx + 1]) / 50.0
            v5 = sum(vols[idx - 4 : idx + 1]) / 5.0
            if v50 > 0:
                vr5 = v5 / v50
                if vr5 <= 0.65:
                    vcp_score += 20.0
                elif vr5 <= 0.85:
                    vcp_score += 12.0
            if c >= ma60 and dist_high20_pct >= -6.0:
                vcp_score += 15.0

        squeeze_on = 0.0
        if idx >= 20:
            c20 = closes[idx - 19 : idx + 1]
            mean20 = sum(c20) / 20.0
            std20 = (sum((p - mean20) ** 2 for p in c20) / 20.0) ** 0.5
            tr_vals = [
                max(
                    highs[k] - lows[k],
                    abs(highs[k] - closes[k - 1]),
                    abs(lows[k] - closes[k - 1]),
                )
                for k in range(idx - 19, idx + 1)
            ]
            atr20 = sum(tr_vals) / 20.0
            if atr20 > 0 and (2.0 * std20) < (1.5 * atr20):
                squeeze_on = 1.0

        # 历史时点 RPS 代理（横截面扫描阶段会被全池精确百分位覆盖）
        rps20_est = min(99.0, max(1.0, 50.0 + ret_20d * 2.2))
        rps60_est = min(99.0, max(1.0, 50.0 + ret_60d * 1.4))

        return {
            "symbol": symbol,
            "name": name,
            "theme": theme,
            "price": round(c, 2),
            "pct_chg": pct_chg,
            "ret_5d": ret_5d,
            "ret_20d": ret_20d,
            "ret_60d": ret_60d,
            "rps20": round(rps20_est, 1),
            "rps60": round(rps60_est, 1),
            "rs_excess_20d": round(ret_20d - bench_ret20, 2),
            "drawdown_60d": drawdown_60d,
            "volume_ratio": vol_ratio,
            "turnover_rate": round(turns[idx], 2) if idx < len(turns) else 0.0,
            "pocket_pivot": is_pocket,
            "rsi14": rsi14,
            "bias20": bias20,
            "macd_hist": macd_hist,
            "above_ma20": 1.0 if c >= ma20 else 0.0,
            "above_ma60": 1.0 if c >= ma60 else 0.0,
            "ma_bullish": 1.0 if (c >= ma5 and ma5 >= ma10 and ma10 >= ma20) else 0.0,
            "dist_high20_pct": dist_high20_pct,
            "chip_conc90": chip_conc90,
            "profit_ratio": profit_ratio,
            "overhead_supply_pct": overhead_supply_pct,
            "vcp_score": round(vcp_score, 1),
            "squeeze_on": squeeze_on,
            "main_net_5d_wan": 0.0,
            "main_net_ratio": 0.0,
            "amount_yi": round(amounts[idx] / 1e8, 2),
            "total_mv_yi": None,
            "pe_ttm": None,
            "pb": None,
        }
