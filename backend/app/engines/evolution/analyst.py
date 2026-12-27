"""慢环按域生成单步假设。留出集只检验训练期选出的一个候选。"""

import asyncio
from typing import Any

from loguru import logger

from app.ai.runtime import AgentRuntime

from .domain_replay import DOMAINS, EXCLUDED, evaluate


def neighbors(domain: str, current: dict):
    weights = [k for k in current if k.startswith("w_")]
    for i, key in enumerate(weights):
        other = weights[i - 1]
        for step in (-0.02, 0.02):
            yield {key: round(current[key] + step, 6), other: round(current[other] - step, 6)}
    for key, value in current.items():
        if key in weights or key in EXCLUDED.get(domain, ()):
            continue
        for direction in (-1, 1):
            step = (
                max(1, round(abs(value) * 0.1))
                if isinstance(value, int)
                else max(0.01, abs(value) * 0.1)
            )
            if key.endswith("_position_cap_pct"):
                step = min(3, step)
            if domain == "news.catalyst_scoring":
                # 词典分值以 0.28 为最小档，0.22 上调 10% 不能改变任何普通单词命中。
                step = 0.08
            yield {key: round(value + direction * step, 6)}


class EvolutionAnalystAgent:
    def __init__(self, policy: Any, replay: Any, runtime: AgentRuntime | None = None):
        self.runtime = runtime
        self.policy = policy
        self.replay = replay

    def select(self, domain, regime, rows):
        dates = sorted({row["day"] for row in rows})
        report = dict(
            domain=domain, regime=regime, samples=len(rows), days=len(dates), status="insufficient"
        )
        if len(dates) < 12:
            return report, None
        train = [row for row in rows if row["day"] < dates[len(dates) // 2]]
        current = self.policy.get_policy(domain, regime).model_dump()
        cost = self.replay.friction_pct()
        best, gain = None, 0
        for patch in neighbors(domain, current):
            check = self.policy.validate_patch(domain, regime, patch)
            if not check["ok"]:
                continue
            comparison = evaluate(domain, train, current, check["candidate"], cost)
            delta = (
                comparison["candidate"]["risk_adjusted_score"]
                - comparison["champion"]["risk_adjusted_score"]
            )
            if delta > gain:
                best, gain = patch, delta
        if not best:
            return dict(report, status="no_train_gain"), None
        result = evaluate(domain, rows, current, current | best, cost)
        report.update(
            status="rejected", p=result["oos_sign_p"], horizon_counts=result["horizon_counts"]
        )
        if not result["evidence_passed"]:
            return report, None
        return dict(report, status="validated"), dict(
            domain=domain,
            regime=regime,
            patch=best,
            title=f"{domain} 样本外校准",
            rationale=f"冻结观测 {len(rows)} 条，共 {len(dates)} 个交易日。留出期单侧符号检验 p={report['p']:.5f}。仅为方向评分，需要影子观察。",
            source_module="paired_replay",
            risk_level="low",
        )

    async def analyze(self, regime: str):
        reports, proposals = [], []
        if self.policy.ledger is None:
            return reports, proposals
        for domain in sorted(DOMAINS):
            scope = "ALL" if domain == "market.cycle_regime" else regime
            try:
                rows = await self.policy.ledger.load(domain, scope, 90)
                if isinstance(self.runtime, AgentRuntime):
                    report, proposal = await self.runtime.run_analysis(
                        f"evolution.{domain}", self.select, domain, scope, rows
                    )
                else:
                    report, proposal = await asyncio.to_thread(self.select, domain, scope, rows)
                reports.append(report)
                if proposal:
                    proposals.append(proposal)
            except Exception as exc:
                logger.warning(f"{domain} 样本分析失败 {type(exc).__name__}")
                reports.append(dict(domain=domain, status="error"))
        return reports, proposals
