"""多策略选股工厂、扩展因子库与 A 股 T+1 真实摩擦回测引擎（OPT-16 & OPT-17）。

核心升级（v2.1）：
1. OPT-16 可视化因子与多条件选股：
   - 新增横截面欧奈尔 RPS(20/60)、换手率、总市值、动态市盈率 PE-TTM、市净率 PB、口袋支点(Pocket Pivot)、筹码90%集中度、获利盘比例；
   - 新增标准选股前置过滤开关（剔除 ST/*ST、剔除北交所、剔除低流动性股、剔除红灯排雷股），全数据湖扫描放开至 5500+ 容量。
2. OPT-17 A 股真实交易规则回测验证：
   - 采用 T+1 开盘价入场（自动识别并剔除 T+1 一字涨停无法买入信号）；
   - 严格执行 T+1 锁定期，出场日若一字跌停封死无法卖出则顺延至首个开板日收盘成交；
   - 按运行配置估算佣金、滑点、卖出印花税（ETF 免印花税）；
   - 输出扣费净收益、毛收益、相对沪深300超额 Alpha、盈亏比及大盘行情环境三切片表现。
"""
from __future__ import annotations

import asyncio
import json
import math
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import delete, select

from app.core.calendar import trading_calendar
from app.core.config_center import RuntimeConfigCenter, runtime_config_center
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl

    from app.engines.cross_market_fusion import CrossMarketFusionEngine
else:
    pl = lazy_module("polars")
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.engines.short_term import ACTIVE_UNIVERSE
from app.engines.technical import TechnicalEngine
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import CustomStrategy, DynamicWatchlistGroup
from app.strategies.base import BaseStrategy

if TYPE_CHECKING:
    from app.engines.universe import MarketUniverseEngine

from .screener_common import BUILTIN_STRATEGIES as BUILTIN_STRATEGIES
from .screener_common import DSL_FIELD_CATALOG as DSL_FIELD_CATALOG
from .screener_common import MULTIFACTOR_PRESETS as MULTIFACTOR_PRESETS
from .screener_common import selection_order
from .screener_factors import (
    FLOW_FIELDS,
    HISTORY_FIELDS,
    MARKET_FIELDS,
    market_factors,
    requested_fields,
)
from .screener_scoring import ScreenerEngineScoringMixin
from .screener_validation import ScreenerEngineValidationMixin


class ScreenerEngine(
    ScreenerEngineScoringMixin,
    ScreenerEngineValidationMixin,
):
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
        fusion_engine: CrossMarketFusionEngine | None = None,
        policy_registry: Any = None,
        runtime_config: RuntimeConfigCenter | None = None,
    ) -> None:
        self._policy = policy_registry
        self._runtime_config = runtime_config or runtime_config_center
        self._fusion = fusion_engine
        self._router = router
        self._lake = lake
        self._db = db
        self._market_sync = market_sync
        self._technical = technical_engine
        self._plugins = plugin_manager
        self._cache = cache
        self._universe = universe_engine
        self._screen_lock = asyncio.Lock()

    _CUSTOM_ORIGIN_LABELS: dict[str, str] = {
        "manual": "手动编排",
        "nl_screener": "自然语言选股",
        "ai_assistant": "AI 助手生成",
    }

    @classmethod
    def _normalize_origin(cls, raw: Any) -> str:
        val = str(raw or "manual").strip().lower()
        return val if val in cls._CUSTOM_ORIGIN_LABELS else "manual"

    @staticmethod
    def _parse_backtest_summary(raw_json: str | None) -> dict[str, Any] | None:
        if not raw_json or not raw_json.strip():
            return None
        try:
            parsed = json.loads(raw_json)
            return parsed if isinstance(parsed, dict) and parsed else None
        except json.JSONDecodeError:
            return None

    async def list_strategies(self) -> dict[str, Any]:
        """列出全部内置策略、自定义 DSL 策略及 Python 外部策略插件（明确区分系统模块库与个人自定义库）。"""
        builtin_items: list[dict[str, Any]] = [
            {
                **s,
                "source": "builtin",
                "library_type": "module",
                "library_label": "系统模块策略",
            }
            for s in BUILTIN_STRATEGIES
        ]

        plugin_items: list[dict[str, Any]] = []
        for desc in self._plugins.list_by_category(PluginCategory.STRATEGY, enabled_only=True):
            if isinstance(desc.instance, BaseStrategy):
                plugin_items.append(
                    {
                        "strategy_id": desc.instance.strategy_id,
                        "name": desc.instance.name,
                        "category": desc.instance.category,
                        "description": desc.instance.description or desc.description,
                        "dsl": None,
                        "source": "plugin",
                        "library_type": "module",
                        "library_label": "Python 插件策略",
                    }
                )

        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(CustomStrategy).order_by(CustomStrategy.updated_at.desc())
                )
            ).scalars().all()
        custom_items: list[dict[str, Any]] = []
        for r in rows:
            origin = self._normalize_origin(getattr(r, "origin", "manual"))
            custom_items.append(
                {
                    "strategy_id": r.strategy_id,
                    "name": r.name,
                    "category": r.category,
                    "description": r.description,
                    "dsl": json.loads(r.dsl_json or "{}"),
                    "source": "custom",
                    "library_type": "custom",
                    "library_label": "我的自定义策略",
                    "origin": origin,
                    "origin_label": self._CUSTOM_ORIGIN_LABELS[origin],
                    "nl_prompt": str(getattr(r, "nl_prompt", "") or ""),
                    "backtest_summary": self._parse_backtest_summary(
                        getattr(r, "backtest_summary_json", "")
                    ),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                }
            )

        items: list[dict[str, Any]] = [*builtin_items, *plugin_items, *custom_items]

        lake_stats, hyd = await self._lake.run_async(
            lambda: (self._lake.get_stats(), self._lake.get_hydration_stats(min_bars=25))
        )
        cov = max(hyd["covered_count"], hyd["mature_count"], 1)
        return {
            "strategies": items,
            "counts": {
                "custom": len(custom_items),
                "builtin": len(builtin_items),
                "plugin": len(plugin_items),
                "module": len(builtin_items) + len(plugin_items),
                "total": len(items),
            },
            "field_catalog": DSL_FIELD_CATALOG,
            "multifactor_presets": MULTIFACTOR_PRESETS,
            "universe_size": max(len(ACTIVE_UNIVERSE), lake_stats.get("covered_symbols", 0)),
            "lake_hydration": {
                "mature_count": hyd["mature_count"],
                "covered_count": hyd["covered_count"],
                "progress_pct": round(hyd["mature_count"] / cov * 100.0, 1) if hyd["covered_count"] > 0 else 0.0,
            },
        }

    @staticmethod
    async def _clear_subscriptions(sess, strategy_id: str) -> None:
        from app.engines.dynamic_watchlist import clear_group_matches

        groups = await sess.scalars(
            select(DynamicWatchlistGroup).where(DynamicWatchlistGroup.strategy_id == strategy_id)
        )
        for group in groups:
            clear_group_matches(group)

    async def save_custom_strategy(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_sid = str(payload.get("strategy_id") or "").strip()
        if raw_sid.startswith("builtin_"):
            raise ValueError("内置系统模块策略不可覆盖，请保存为新的自定义策略")
        sid = raw_sid or f"custom_{uuid.uuid4().hex[:8]}"
        if not sid.startswith("custom_"):
            sid = f"custom_{sid}"
        sid = sid[:64]
        name = str(payload.get("name") or "未命名策略").strip()[:100]
        if not name:
            raise ValueError("策略名称不能为空")
        category = str(payload.get("category") or "自定义策略").strip()[:32] or "自定义策略"
        description = str(payload.get("description") or "").strip()[:400]
        dsl = payload.get("dsl") or {"logic": "AND", "rules": []}
        self._validate_dsl(dsl)

        origin_provided = payload.get("origin") is not None
        origin = self._normalize_origin(payload.get("origin"))
        nl_prompt_provided = payload.get("nl_prompt") is not None
        nl_prompt = str(payload.get("nl_prompt") or "").strip()[:1000]
        bt_summary = payload.get("backtest_summary")
        bt_summary_clean: dict[str, Any] | None = (
            bt_summary if isinstance(bt_summary, dict) and bt_summary else None
        )

        now = datetime.now(UTC)
        is_update = False
        async with self._db.session() as sess:
            row = await sess.get(CustomStrategy, sid)
            if row is None:
                row = CustomStrategy(
                    strategy_id=sid,
                    name=name,
                    category=category,
                    description=description,
                    dsl_json=json.dumps(dsl, ensure_ascii=False),
                    origin=origin,
                    nl_prompt=nl_prompt,
                    backtest_summary_json=(
                        json.dumps(bt_summary_clean, ensure_ascii=False)
                        if bt_summary_clean is not None
                        else ""
                    ),
                    created_at=now,
                    updated_at=now,
                )
                sess.add(row)
            else:
                is_update = True
                if json.loads(row.dsl_json) != dsl:
                    # 旧快照属于旧规则。仅改名称等元数据时才允许沿用。
                    row.backtest_summary_json = ""
                    await self._clear_subscriptions(sess, sid)
                row.name = name
                row.category = category
                row.description = description
                row.dsl_json = json.dumps(dsl, ensure_ascii=False)
                if origin_provided:
                    row.origin = origin
                else:
                    origin = self._normalize_origin(row.origin)
                if nl_prompt_provided:
                    row.nl_prompt = nl_prompt
                else:
                    nl_prompt = str(row.nl_prompt or "")
                if bt_summary_clean is not None:
                    row.backtest_summary_json = json.dumps(bt_summary_clean, ensure_ascii=False)
                else:
                    bt_summary_clean = self._parse_backtest_summary(row.backtest_summary_json)
                row.updated_at = now

        return {
            "strategy_id": sid,
            "name": name,
            "category": category,
            "description": description,
            "dsl": dsl,
            "source": "custom",
            "library_type": "custom",
            "library_label": "我的自定义策略",
            "origin": origin,
            "origin_label": self._CUSTOM_ORIGIN_LABELS[origin],
            "nl_prompt": nl_prompt,
            "backtest_summary": bt_summary_clean,
            "saved": True,
            "updated": is_update,
        }

    async def delete_custom_strategy(self, strategy_id: str) -> bool:
        async with self._db.session() as sess:
            res = await sess.execute(
                delete(CustomStrategy).where(CustomStrategy.strategy_id == strategy_id)
            )
            if res.rowcount:
                await self._clear_subscriptions(sess, strategy_id)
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
        if dsl is not None:
            self._validate_dsl(dsl)

        universe = await self._resolve_universe(
            universe_scope, exclude_st=exclude_st and not run_backtest, exclude_bse=exclude_bse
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

        raw_snaps, dfs, bench_df, source = await self._scan_current_rows(
            universe, exclude_st, requested_fields(dsl)
        )

        matched_rows = await asyncio.to_thread(
            self._match_rows, raw_snaps, dsl, plugin_strategy
        )

        validation = None
        if run_backtest:
            # 先在历史行情中抽样，不能用今天的 ST、股价或实时快照剔除过去可选的证券。
            bundles = [
                (sym, name, theme, df)
                for (sym, name, theme), df in zip(universe, dfs, strict=True)
                if len(df) >= 61
            ]
            validation = await asyncio.to_thread(
                self._validate_sampled_bundles, bundles, dsl, plugin_strategy, bench_df, exclude_st
            )

        return {
            "as_of": (raw_snaps[0][-1].get("signal_date") if raw_snaps else None)
            or trading_calendar.effective_data_trading_day().isoformat(),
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
        fields: set[str] | None = None,
        bench_df: pl.DataFrame | None = None,
    ) -> list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]]:
        market = (
            market_factors(bench_df)
            if bench_df is not None and (fields is None or fields & MARKET_FIELDS or "rs_excess_20d" in fields)
            else {}
        )
        # 昨日涨停、首板和连板需要按当时的 ST 状态回溯，不能把今日证券简称套到全段。
        load_history = getattr(getattr(self, "_lake", None), "get_valuations_history_batch", None)
        history = (
            load_history([s for s, _, _ in universe])
            if load_history and (exclude_st or fields is None or fields & HISTORY_FIELDS)
            else {}
        )
        load_flows = getattr(getattr(self, "_lake", None), "get_capital_flows_history_batch", None)
        active_dfs = [self._traded_bars(df) for df in dfs]
        flows = {}
        if load_flows and (fields is None or fields & FLOW_FIELDS):
            since = min(
                (str(df["trade_date"][-5])[:10] for df in active_dfs if len(df) >= 25 and "trade_date" in df.columns),
                default=None,
            )
            if since:
                flows = load_flows([s for s, _, _ in universe], start_date=since)
        raw_snaps: list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]] = []
        for (sym, name, theme), original, df in zip(universe, dfs, active_dfs, strict=False):
            if df.is_empty() or len(df) < 25:
                continue
            spot = qmap.get(sym)
            stamp = self._quote_time(spot)
            if stamp and "trade_date" in original.columns and stamp.date().isoformat() < str(original["trade_date"][-1])[:10]:
                spot = None
            if exclude_st and ("ST" in name.upper() or (spot and "ST" in spot.name.upper())):
                continue
            if not self._has_trade(spot):
                if "trade_date" in original.columns and original["trade_date"][-1] != df["trade_date"][-1]:
                    # 最新已知日没有成交，不能把停牌前一日旧信号作为当日命中。
                    continue
                spot = None
            # 过滤面值退市红灯股（股价 < 1.5 元）
            cur_px = spot.price if (spot and spot.price > 0) else float(df["close"][-1])
            if cur_px < 1.5 and normalize_symbol(sym).board != MarketBoard.ETF:
                continue
            snap = self._extract_factor_snapshot(
                sym, name, theme, df, spot, fields=fields, market=market,
                valuation_history=history.get(sym, ()), flow_history=flows.get(sym, ()),
            )
            if exclude_st and history.get(sym):
                latest = next((v for d, v in reversed(history[sym]) if d <= snap["signal_date"]), None)
                if latest and latest.get("is_st"):
                    continue
            raw_snaps.append((sym, name, theme, df, snap))

        # 日期基准在 ST、低价和预热过滤前确定。即使自选池全部停牌，也不能把旧日当成今天。
        observed = max(
            (str(df["trade_date"][-1])[:10] for df in dfs if len(df) and "trade_date" in df.columns),
            default="",
        )
        if bench_df is not None and not bench_df.is_empty():
            observed = max(observed, str(bench_df["trade_date"][-1])[:10])
        latest = self._latest_quote_time(qmap)
        if latest is not None:
            observed = max(observed, latest.date().isoformat())
        current = self._assign_cross_sectional_rps([x[4] for x in raw_snaps], observed)
        # 过期快照也不能通过不含 RPS 的其他条件或多因子缺项重加权入选。
        return [row for row in raw_snaps if row[-1]["signal_date"] == current]

    def _match_rows(
        self,
        raw_snaps: list[tuple[str, str, str, pl.DataFrame, dict[str, Any]]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
    ) -> list[dict[str, Any]]:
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

        matched_rows.sort(key=selection_order)
        return matched_rows

    def _validate_sampled_bundles(
        self,
        bundles: list[tuple[str, str, str, pl.DataFrame]],
        dsl: dict[str, Any] | None,
        plugin_strategy: BaseStrategy | None,
        bench_df: pl.DataFrame,
        exclude_st: bool = True,
    ) -> dict[str, Any]:
        sampled_bundles = self.select_stratified_bundles(bundles, target_size=640)
        return self._run_realistic_t1_validation(
            sampled_bundles, dsl, plugin_strategy, bench_df, exclude_st=exclude_st
        )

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
            if not math.isfinite(weight):
                raise ValueError(f"因子 {field} 的权重必须是有限数值")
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
                f"{c['label'].split(' (')[0]}={c['raw_value']:.5g}({c['std_score']:.0f}分)"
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

        ranked_out.sort(key=selection_order)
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
