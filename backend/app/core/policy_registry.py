"""统一可演化策略参数注册与版本治理平面（PolicyRegistry · AEE v5.0）。

核心职责：
1. 将分散在各量化与 AI 引擎中的关键参数、权重、阈值与 Text-Policy 抽象为 12 个强类型策略域；
2. 全面支持「顺指数同周期（Regime-Indexed Policy Matrix）」独立参数槽，按大盘周期自动匹配对应策略配置；
3. 内置 L0 不可变安全红线（物理上下界、风控底线不变量、Trust-Region 单次变更步长约束），严防过拟合与风控漂移；
4. 提供 Git-like 不可变版本树持久化（SQLite `policy_versions`）、零 IO 阻塞热读取与一键秒级回滚。
"""
from __future__ import annotations

import asyncio
import json
import uuid
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from pydantic import BaseModel, ValidationError
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.event_bus import DomainEvent, EventBus
from app.storage.db import DatabaseManager
from app.storage.models import EvolutionAuditEvent, PolicyVersion, SystemSetting

from .policy_bindings import missing_consumers
from .policy_models import DEFAULT_INTRADAY_STRATEGY_IDS as DEFAULT_INTRADAY_STRATEGY_IDS
from .policy_models import POLICY_SCHEMAS as POLICY_SCHEMAS
from .policy_models import REGIME_LABELS as REGIME_LABELS
from .policy_models import REGIME_PRESET_OVERRIDES as REGIME_PRESET_OVERRIDES
from .policy_models import SCALAR_MAX_REL_STEP as SCALAR_MAX_REL_STEP
from .policy_models import VALID_REGIMES as VALID_REGIMES
from .policy_models import WEIGHT_MAX_DELTA as WEIGHT_MAX_DELTA
from .policy_models import AiDebateTextPolicy as AiDebateTextPolicy
from .policy_models import AutonomyLevel as AutonomyLevel
from .policy_models import CrossMarketFusionPolicy as CrossMarketFusionPolicy
from .policy_models import IntradayRegimeGatePolicy as IntradayRegimeGatePolicy
from .policy_models import IntradayStrategyMatrixPolicy as IntradayStrategyMatrixPolicy
from .policy_models import LhbSeatDynamicsPolicy as LhbSeatDynamicsPolicy
from .policy_models import MarketCycleRegimePolicy as MarketCycleRegimePolicy
from .policy_models import RegimeCode as RegimeCode
from .policy_models import ScreenerFactorWeightsPolicy as ScreenerFactorWeightsPolicy
from .policy_models import TradeAdvisorPolicy as TradeAdvisorPolicy
from .policy_models import TrendLeftRightPolicy as TrendLeftRightPolicy


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


def compute_policy_diff(old_data: dict[str, Any], new_data: dict[str, Any], prefix: str = "") -> dict[str, dict[str, Any]]:
    """计算两份策略参数字典的扁平结构化 Diff。"""
    diffs: dict[str, dict[str, Any]] = {}
    all_keys = sorted(set(old_data.keys()) | set(new_data.keys()))
    for key in all_keys:
        full_key = f"{prefix}.{key}" if prefix else key
        ov = old_data.get(key)
        nv = new_data.get(key)
        if isinstance(ov, dict) and isinstance(nv, dict):
            diffs.update(compute_policy_diff(ov, nv, prefix=full_key))
        elif ov != nv:
            diffs[full_key] = {"before": ov, "after": nv}
    return diffs


def _fmt_cn_dt(dt: datetime | None) -> str:
    """将数据库 UTC 时间规范化为北京时间（YYYY-MM-DD HH:MM:SS）。"""
    if dt is None:
        return ""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


class PolicyRegistry:
    """统一可演化策略参数与版本治理注册中心（支持同步毫秒热读与异步事务持久化）。"""

    def __init__(self, db: DatabaseManager | None, event_bus: EventBus | None = None, *, ledger: Any = None) -> None:
        self.ledger = ledger
        for domain, fields in missing_consumers().items():
            logger.warning(f"策略域 {domain} 缺少字段消费声明 {fields}")
        self._db = db
        self._event_bus = event_bus
        # 内存热缓存：(domain, regime) -> (model_instance, version_id, status)
        self._active_cache: dict[tuple[str, str], tuple[BaseModel, str, str]] = {}
        self._current_regime: RegimeCode = "ALL"
        self._autonomy_level: AutonomyLevel = "lv2_guarded_semi"
        self._daily_token_budget: int = 120_000
        self._lock_loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None
        self._init_defaults()

    def _get_lock(self) -> asyncio.Lock:
        """按当前事件循环返回原子操作锁，防止并发发布/回滚导致版本链分叉。"""
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock_loop = loop
            self._lock = asyncio.Lock()
        return self._lock

    def mark_canary_graduated(self, domain: str, regime: str, version_id: str) -> None:
        """Canary 观察期满晋升稳定生效后，同步刷新内存热缓存状态避免永久卡在 canary。"""
        reg = str(regime or "ALL").strip().upper()
        cur = self._active_cache.get((domain, reg))
        if cur is not None and cur[1] == version_id and cur[2] == "canary":
            self._active_cache[(domain, reg)] = (cur[0], cur[1], "active")

    def _build_default_model(self, domain: str, regime: str = "ALL") -> BaseModel:
        meta = POLICY_SCHEMAS.get(domain)
        if meta is None:
            raise ValueError(f"未知策略域: {domain}")
        model_cls: type[BaseModel] = meta["model"]
        base_dict = model_cls().model_dump()
        if regime != "ALL":
            preset = (REGIME_PRESET_OVERRIDES.get(regime) or {}).get(domain)
            if preset:
                base_dict = _deep_merge(base_dict, preset)
        return model_cls.model_validate(base_dict)

    def default_payload(self, domain: str, regime: str) -> dict[str, Any]:
        return self._build_default_model(domain, regime).model_dump()

    def _init_defaults(self) -> None:
        self._active_cache.clear()
        for domain in POLICY_SCHEMAS:
            for regime in VALID_REGIMES:
                model = self._build_default_model(domain, regime)
                self._active_cache[(domain, regime)] = (model, f"default:{domain}:{regime}", "default")

    @property
    def current_regime(self) -> RegimeCode:
        return self._current_regime

    def set_current_regime(self, regime: str) -> RegimeCode:
        reg = str(regime or "ALL").strip().upper()
        if reg not in VALID_REGIMES:
            reg = "ALL"
        self._current_regime = reg  # type: ignore[assignment]
        return self._current_regime

    @property
    def autonomy_level(self) -> AutonomyLevel:
        return self._autonomy_level

    @property
    def daily_token_budget(self) -> int:
        return self._daily_token_budget

    async def hydrate_from_db(self) -> dict[str, Any]:
        """启动时从 SQLite 恢复全部生效策略版本、自治等级与当前周期。"""
        self._init_defaults()
        if self._db is None:
            return {"loaded_versions": 0, "autonomy_level": self._autonomy_level}

        loaded = 0
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(PolicyVersion)
                    .where(PolicyVersion.status.in_(("active", "canary")))
                    .order_by(PolicyVersion.created_at.asc())
                )
            ).scalars().all()
            for r in rows:
                if r.domain not in POLICY_SCHEMAS or r.regime not in VALID_REGIMES:
                    continue
                try:
                    payload = json.loads(r.payload_json or "{}")
                    model_cls: type[BaseModel] = POLICY_SCHEMAS[r.domain]["model"]
                    merged = _deep_merge(self._build_default_model(r.domain, r.regime).model_dump(), payload)
                    model = model_cls.model_validate(merged)
                    self._active_cache[(r.domain, r.regime)] = (model, r.version_id, r.status)
                    loaded += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"跳过无效持久化策略版本 [{r.version_id}]: {exc}")

            setting_rows = (
                await sess.execute(
                    select(SystemSetting).where(
                        SystemSetting.key.in_(
                            ("evolution_autonomy_level", "evolution_daily_token_budget", "evolution_current_regime")
                        )
                    )
                )
            ).scalars().all()
            for sr in setting_rows:
                if sr.key == "evolution_autonomy_level" and sr.value in (
                    "lv1_advisory",
                    "lv2_guarded_semi",
                    "lv3_bounded_auto",
                ):
                    self._autonomy_level = sr.value  # type: ignore[assignment]
                elif sr.key == "evolution_daily_token_budget":
                    try:
                        self._daily_token_budget = max(10_000, min(2_000_000, int(sr.value)))
                    except ValueError:
                        pass
                elif sr.key == "evolution_current_regime" and sr.value in VALID_REGIMES:
                    self._current_regime = sr.value  # type: ignore[assignment]

        logger.info(
            f"PolicyRegistry 加载完成: {loaded} 个持久化策略版本 · 自治等级={self._autonomy_level} · 当前周期={self._current_regime}"
        )
        return {"loaded_versions": loaded, "autonomy_level": self._autonomy_level, "current_regime": self._current_regime}

    async def set_governance_settings(
        self,
        *,
        autonomy_level: AutonomyLevel | None = None,
        daily_token_budget: int | None = None,
        current_regime: str | None = None,
    ) -> dict[str, Any]:
        """更新并持久化全局进化治理配置（自治等级/Token预算/当前周期）。"""
        updates: dict[str, str] = {}
        if autonomy_level is not None:
            if autonomy_level not in ("lv1_advisory", "lv2_guarded_semi", "lv3_bounded_auto"):
                raise ValueError(f"不支持的自治等级: {autonomy_level}")
            self._autonomy_level = autonomy_level
            updates["evolution_autonomy_level"] = autonomy_level
        if daily_token_budget is not None:
            val = max(10_000, min(2_000_000, int(daily_token_budget)))
            self._daily_token_budget = val
            updates["evolution_daily_token_budget"] = str(val)
        if current_regime is not None:
            reg = self.set_current_regime(current_regime)
            updates["evolution_current_regime"] = reg

        if self._db is not None and updates:
            now_utc = datetime.now(UTC)
            async with self._db.session() as sess:
                for k, v in updates.items():
                    row = await sess.get(SystemSetting, k)
                    if row is None:
                        sess.add(SystemSetting(key=k, value=v, updated_at=now_utc))
                    else:
                        row.value = v
                        row.updated_at = now_utc

        return {
            "autonomy_level": self._autonomy_level,
            "daily_token_budget": self._daily_token_budget,
            "current_regime": self._current_regime,
        }

    def get_policy(self, domain: str, regime: str | None = None) -> BaseModel:
        """同步毫秒级读取指定策略域当前生效强类型配置对象（自动按当前周期匹配）。"""
        if domain not in POLICY_SCHEMAS:
            raise ValueError(f"未知策略域: {domain}")
        target_regime = str(regime or self._current_regime or "ALL").strip().upper()
        if target_regime not in VALID_REGIMES:
            target_regime = "ALL"

        entry = self._active_cache.get((domain, target_regime))
        if entry is not None:
            return entry[0]
        return self._active_cache[(domain, "ALL")][0]

    def get_policy_meta(self, domain: str, regime: str | None = None) -> dict[str, Any]:
        """返回指定域与周期的生效参数字典、版本号与状态元数据。"""
        target_regime = str(regime or self._current_regime or "ALL").strip().upper()
        if target_regime not in VALID_REGIMES:
            target_regime = "ALL"
        model, version_id, status = self._active_cache[(domain, target_regime)]
        return {
            "domain": domain,
            "label": POLICY_SCHEMAS[domain]["label"],
            "tier": POLICY_SCHEMAS[domain]["tier"],
            "regime": target_regime,
            "regime_label": REGIME_LABELS.get(target_regime, target_regime),
            "version_id": version_id,
            "status": status,
            "payload": model.model_dump(),
        }

    def validate_patch(
        self,
        domain: str,
        regime: str,
        patch: dict[str, Any],
        *,
        allow_large_step: bool = False,
    ) -> dict[str, Any]:
        """Gate 1 核心校验：验证补丁是否合法、严守 L0 红线且未超出 Trust-Region 单次步长。"""
        if domain not in POLICY_SCHEMAS:
            return {"ok": False, "violations": [f"未知策略域: {domain}"], "diff": {}, "candidate": {}}
        reg = str(regime or "ALL").strip().upper()
        if reg not in VALID_REGIMES:
            return {"ok": False, "violations": [f"未知市场周期: {regime}"], "diff": {}, "candidate": {}}
        if not isinstance(patch, dict) or not patch:
            return {"ok": False, "violations": ["变更补丁不能为空"], "diff": {}, "candidate": {}}

        current_model = self.get_policy(domain, reg)
        current_dict = current_model.model_dump()
        merged = _deep_merge(current_dict, patch)

        # 自动归一化同一权重组，容忍 1e-4 浮点误差同时仍严格检验总和是否越界
        violations: list[str] = []
        model_cls: type[BaseModel] = POLICY_SCHEMAS[domain]["model"]
        try:
            validated_model = model_cls.model_validate(merged)
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(x) for x in err.get("loc") or [])
                violations.append(f"L0边界校验失败 [{loc or domain}]: {err.get('msg')}")
            return {
                "ok": False,
                "violations": violations,
                "diff": compute_policy_diff(current_dict, merged),
                "candidate": merged,
            }

        validated_dict = validated_model.model_dump()
        diff = compute_policy_diff(current_dict, validated_dict)
        if not diff:
            return {
                "ok": False,
                "violations": ["候选补丁与当前生效参数完全一致，无有效变更"],
                "diff": {},
                "candidate": validated_dict,
            }

        # Trust-Region 单次最大步长约束（防元策略剧烈震荡）
        if not allow_large_step:
            for key, chg in diff.items():
                before = chg.get("before")
                after = chg.get("after")
                if isinstance(before, (int, float)) and isinstance(after, (int, float)) and not isinstance(before, bool):
                    leaf = key.split(".")[-1]
                    delta = abs(float(after) - float(before))
                    if leaf.startswith("w_"):
                        if delta > WEIGHT_MAX_DELTA + 1e-6:
                            violations.append(
                                f"Trust-Region 超步长 [{key}]: 权重单次变动 {delta:.3f} 超过上限 {WEIGHT_MAX_DELTA:.2f}"
                            )
                    elif key.startswith("multipliers."):
                        if delta > 0.25 + 1e-6:
                            violations.append(
                                f"Trust-Region 超步长 [{key}]: 策略倍率单次变动 {delta:.3f} 超过上限 0.25"
                            )
                    elif abs(float(before)) >= 1.0:
                        rel = delta / max(1.0, abs(float(before)))
                        if rel > SCALAR_MAX_REL_STEP + 0.05:
                            violations.append(
                                f"Trust-Region 超步长 [{key}]: 参数相对变动 {rel * 100:.1f}% 超过单次上限 {(SCALAR_MAX_REL_STEP + 0.05) * 100:.0f}%"
                            )
                    else:
                        # [0, 1) 区间概率与比率参数同样受 Trust-Region 绝对步长保护，严禁满幅跳变
                        max_unit_step = 0.15
                        if delta > max_unit_step + 1e-6:
                            violations.append(
                                f"Trust-Region 超步长 [{key}]: 概率/比率参数单次变动 {delta:.3f} 超过上限 {max_unit_step:.2f}"
                            )

        return {
            "ok": len(violations) == 0,
            "violations": violations,
            "diff": diff,
            "candidate": validated_dict,
            "base_version_id": self._active_cache[(domain, reg)][1],
        }

    async def activate_patch(
        self,
        *,
        domain: str,
        regime: str,
        patch: dict[str, Any],
        actor: str,
        reason: str,
        proposal_id: str | None = None,
        metrics: dict[str, Any] | None = None,
        canary_days: int = 5,
        allow_large_step: bool = False,
    ) -> dict[str, Any]:
        """执行门禁验证后原子发布新策略版本，旧版本自动归档，写入审计日志与事件总线。"""
        async with self._get_lock():
            reg = str(regime or "ALL").strip().upper()
            check = self.validate_patch(domain, reg, patch, allow_large_step=allow_large_step)
            if not check["ok"]:
                raise ValueError("; ".join(check["violations"]))

            model_cls: type[BaseModel] = POLICY_SCHEMAS[domain]["model"]
            new_model = model_cls.model_validate(check["candidate"])
            parent_vid = self._active_cache[(domain, reg)][1]
            version_id = f"pv_{datetime.now(CN_TZ).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
            status = "canary" if canary_days > 0 else "active"
            now_utc = datetime.now(UTC)
            canary_until = (
                trading_calendar.add_trading_days(
                    datetime.now(CN_TZ).date(), max(1, int(canary_days))
                ).isoformat()
                if canary_days > 0
                else None
            )

            if self._db is not None:
                async with self._db.session() as sess:
                    prev_rows = (
                        await sess.execute(
                            select(PolicyVersion).where(
                                PolicyVersion.domain == domain,
                                PolicyVersion.regime == reg,
                                PolicyVersion.status.in_(("active", "canary")),
                            )
                        )
                    ).scalars().all()
                    for pr in prev_rows:
                        pr.status = "archived"

                    sess.add(
                        PolicyVersion(
                            version_id=version_id,
                            domain=domain,
                            regime=reg,
                            parent_version_id=parent_vid,
                            status=status,
                            payload_json=json.dumps(check["candidate"], ensure_ascii=False),
                            diff_json=json.dumps(check["diff"], ensure_ascii=False),
                            metrics_json=json.dumps(metrics or {}, ensure_ascii=False),
                            created_by=actor,
                            reason=reason[:300],
                            proposal_id=proposal_id,
                            activated_at=now_utc,
                            canary_until_date=canary_until,
                            created_at=now_utc,
                        )
                    )
                    sess.add(
                        EvolutionAuditEvent(
                            actor=actor,
                            action_type="policy_activated",
                            domain=domain,
                            regime=reg,
                            from_version=parent_vid,
                            to_version=version_id,
                            proposal_id=proposal_id,
                            summary=f"[{domain}/{reg}] 发布新版本 {version_id} ({status})：{reason[:180]}",
                            metadata_json=json.dumps({"diff": check["diff"]}, ensure_ascii=False),
                            created_at=now_utc,
                        )
                    )

            self._active_cache[(domain, reg)] = (new_model, version_id, status)

        if self._event_bus is not None:
            await self._event_bus.publish(
                DomainEvent(
                    topic="evolution.policy_activated",
                    payload={
                        "domain": domain,
                        "regime": reg,
                        "version_id": version_id,
                        "parent_version_id": parent_vid,
                        "actor": actor,
                        "proposal_id": proposal_id,
                        "diff": check["diff"],
                    },
                    source="policy_registry",
                )
            )

        return {
            "version_id": version_id,
            "parent_version_id": parent_vid,
            "domain": domain,
            "regime": reg,
            "status": status,
            "canary_until_date": canary_until,
            "diff": check["diff"],
            "payload": check["candidate"],
        }

    async def rollback_to_version(
        self,
        *,
        domain: str,
        regime: str = "ALL",
        target_version_id: str | None = None,
        actor: str = "user",
        reason: str = "手动回滚",
    ) -> dict[str, Any]:
        """一键秒级回滚至指定历史版本或上一个稳定版本（或出厂默认基线）。"""
        if domain not in POLICY_SCHEMAS:
            raise ValueError(f"未知策略域: {domain}")
        reg = str(regime or "ALL").strip().upper()
        if reg not in VALID_REGIMES:
            raise ValueError(f"未知市场周期: {regime}")

        async with self._get_lock():
            return await self._rollback_to_version_unlocked(
                domain=domain,
                reg=reg,
                target_version_id=target_version_id,
                actor=actor,
                reason=reason,
            )

    async def _rollback_to_version_unlocked(
        self,
        *,
        domain: str,
        reg: str,
        target_version_id: str | None = None,
        actor: str = "user",
        reason: str = "手动回滚",
    ) -> dict[str, Any]:
        cur_model, cur_vid, _ = self._active_cache[(domain, reg)]
        target_payload: dict[str, Any]
        resolved_target_vid: str

        if target_version_id and target_version_id.startswith("default:"):
            default_model = self._build_default_model(domain, reg)
            target_payload = default_model.model_dump()
            resolved_target_vid = f"default:{domain}:{reg}"
        elif self._db is not None:
            async with self._db.read_session() as sess:
                target_row: PolicyVersion | None = None
                if target_version_id:
                    target_row = await sess.get(PolicyVersion, target_version_id)
                else:
                    hist = (
                        await sess.execute(
                            select(PolicyVersion)
                            .where(
                                PolicyVersion.domain == domain,
                                PolicyVersion.regime == reg,
                                PolicyVersion.version_id != cur_vid,
                                PolicyVersion.status.in_(("archived", "active")),
                            )
                            .order_by(desc(PolicyVersion.created_at), desc(PolicyVersion.version_id))
                            .limit(1)
                        )
                    ).scalars().first()
                    target_row = hist
                if target_row is None:
                    default_model = self._build_default_model(domain, reg)
                    target_payload = default_model.model_dump()
                    resolved_target_vid = f"default:{domain}:{reg}"
                else:
                    target_payload = json.loads(target_row.payload_json or "{}")
                    resolved_target_vid = target_row.version_id
        else:
            default_model = self._build_default_model(domain, reg)
            target_payload = default_model.model_dump()
            resolved_target_vid = f"default:{domain}:{reg}"

        model_cls: type[BaseModel] = POLICY_SCHEMAS[domain]["model"]
        restored_model = model_cls.model_validate(
            _deep_merge(self._build_default_model(domain, reg).model_dump(), target_payload)
        )
        restored_dict = restored_model.model_dump()
        diff = compute_policy_diff(cur_model.model_dump(), restored_dict)
        now_utc = datetime.now(UTC)

        if self._db is not None:
            async with self._db.session() as sess:
                cur_row = await sess.get(PolicyVersion, cur_vid)
                if cur_row is not None and cur_row.status in ("active", "canary"):
                    cur_row.status = "rolled_back"
                if not resolved_target_vid.startswith("default:"):
                    t_row = await sess.get(PolicyVersion, resolved_target_vid)
                    if t_row is not None:
                        t_row.status = "active"
                        t_row.activated_at = now_utc
                sess.add(
                    EvolutionAuditEvent(
                        actor=actor,
                        action_type="policy_rolled_back",
                        domain=domain,
                        regime=reg,
                        from_version=cur_vid,
                        to_version=resolved_target_vid,
                        summary=f"[{domain}/{reg}] 由 {cur_vid} 回滚至 {resolved_target_vid}：{reason[:180]}",
                        metadata_json=json.dumps({"diff": diff}, ensure_ascii=False),
                        created_at=now_utc,
                    )
                )

        new_status = "default" if resolved_target_vid.startswith("default:") else "active"
        self._active_cache[(domain, reg)] = (restored_model, resolved_target_vid, new_status)

        if self._event_bus is not None:
            await self._event_bus.publish(
                DomainEvent(
                    topic="evolution.policy_rolled_back",
                    payload={
                        "domain": domain,
                        "regime": reg,
                        "from_version": cur_vid,
                        "to_version": resolved_target_vid,
                        "actor": actor,
                        "reason": reason,
                    },
                    source="policy_registry",
                )
            )

        return {
            "domain": domain,
            "regime": reg,
            "from_version": cur_vid,
            "to_version": resolved_target_vid,
            "status": new_status,
            "diff": diff,
            "payload": restored_dict,
        }

    async def list_versions(
        self, domain: str | None = None, regime: str | None = None, limit: int = 40, page: int = 1
    ) -> list[dict[str, Any]]:
        """列出策略版本演进历史（Git-like Timeline）。"""
        if self._db is None:
            return []
        async with self._db.read_session() as sess:
            stmt = select(PolicyVersion).order_by(desc(PolicyVersion.created_at), desc(PolicyVersion.version_id)).offset((page - 1) * limit).limit(max(1, min(limit, 100)))
            if domain:
                stmt = stmt.where(PolicyVersion.domain == domain)
            if regime:
                stmt = stmt.where(PolicyVersion.regime == regime)
            rows = (await sess.execute(stmt)).scalars().all()
        return [
            {
                "version_id": r.version_id,
                "domain": r.domain,
                "domain_label": (POLICY_SCHEMAS.get(r.domain) or {}).get("label", r.domain),
                "regime": r.regime,
                "regime_label": REGIME_LABELS.get(r.regime, r.regime),
                "parent_version_id": r.parent_version_id,
                "status": r.status,
                "diff": json.loads(r.diff_json or "{}"),
                "payload": json.loads(r.payload_json or "{}"),
                "metrics": json.loads(r.metrics_json or "{}"),
                "created_by": r.created_by,
                "reason": r.reason,
                "proposal_id": r.proposal_id,
                "canary_until_date": r.canary_until_date,
                "activated_at": _fmt_cn_dt(r.activated_at) or None,
                "created_at": _fmt_cn_dt(r.created_at),
            }
            for r in rows
        ]

    def list_domains_catalog(self, regime: str | None = None) -> list[dict[str, Any]]:
        """导出全量 8 大策略域的元数据、字段约束（L0 护栏上下界）与当前生效参数。"""
        reg = str(regime or self._current_regime or "ALL").strip().upper()
        if reg not in VALID_REGIMES:
            reg = "ALL"
        items: list[dict[str, Any]] = []
        for domain, meta in POLICY_SCHEMAS.items():
            model_cls: type[BaseModel] = meta["model"]
            model, vid, status = self._active_cache[(domain, reg)]
            default_vals = self._build_default_model(domain, reg).model_dump()
            schema = model_cls.model_json_schema()
            props = schema.get("properties") or {}
            fields_meta: list[dict[str, Any]] = []
            for fname, finfo in props.items():
                fields_meta.append(
                    {
                        "name": fname,
                        "type": finfo.get("type") or "object",
                        "description": finfo.get("description") or fname,
                        "minimum": finfo.get("minimum"),
                        "maximum": finfo.get("maximum"),
                        "default": default_vals.get(fname),
                        "current": model.model_dump().get(fname),
                    }
                )
            items.append(
                {
                    "domain": domain,
                    "label": meta["label"],
                    "tier": meta["tier"],
                    "description": meta["description"],
                    "regime": reg,
                    "regime_label": REGIME_LABELS.get(reg, reg),
                    "version_id": vid,
                    "status": status,
                    "payload": model.model_dump(),
                    "default_payload": default_vals,
                    "fields": fields_meta,
                }
            )
        return items
