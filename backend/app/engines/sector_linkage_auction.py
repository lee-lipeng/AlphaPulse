from __future__ import annotations

import asyncio
from datetime import datetime, time
from typing import Any


class SectorLinkageEngineAuctionMixin:
    async def _build_auction_sector_matrix(
        self,
        target_td: str,
        concept_syms: dict[str, list[str]],
        name_map: dict[str, str],
    ) -> list[dict[str, Any]]:
        try:
            t_0919, t_0920, t_0925 = await asyncio.gather(
                self._lake.run_async(self._lake.get_auction_ticks, target_td, "0919_trial"),
                self._lake.run_async(self._lake.get_auction_ticks, target_td, "0920_locked"),
                self._lake.run_async(self._lake.get_auction_ticks, target_td, "0925_final"),
            )
        except Exception:  # noqa: BLE001
            return []

        final_map = t_0925 or t_0920 or t_0919
        if not final_map:
            return []

        matrix: list[dict[str, Any]] = []
        for th, syms in concept_syms.items():
            if len(syms) < 4:
                continue
            high_open_cnt = 0
            limit_lock_cnt = 0
            nuke_cnt = 0
            cancel_trap_cnt = 0
            total_matched_yi = 0.0
            open_pcts: list[float] = []
            best_sym = ""
            best_open = -99.0

            for s in syms:
                r_fin = final_map.get(s)
                if not r_fin:
                    continue
                op = float(r_fin.get("open_pct") or 0.0)
                open_pcts.append(op)
                total_matched_yi += float(r_fin.get("matched_amount") or 0.0) / 1e8
                if op >= 2.0:
                    high_open_cnt += 1
                if op >= 8.5:
                    limit_lock_cnt += 1
                if op <= -4.5:
                    nuke_cnt += 1
                r19 = t_0919.get(s)
                r20 = t_0920.get(s)
                if r19 and r20 and float(r19.get("open_pct") or 0.0) >= 5.0 and (
                    float(r20.get("open_pct") or 0.0) - float(r19.get("open_pct") or 0.0) <= -3.0
                ):
                    cancel_trap_cnt += 1
                if op > best_open:
                    best_open = op
                    best_sym = s

            if not open_pcts:
                continue
            avg_open = round(sum(open_pcts) / len(open_pcts), 2)
            if high_open_cnt == 0 and nuke_cnt == 0 and total_matched_yi < 0.5:
                continue
            stance = (
                "竞价强攻定调"
                if (limit_lock_cnt >= 1 and high_open_cnt >= 3)
                else ("核按钮避雷" if nuke_cnt >= 2 else ("撤单诱多警示" if cancel_trap_cnt >= 2 else "温和开盘"))
            )
            matrix.append(
                {
                    "theme": th,
                    "avg_open_pct": avg_open,
                    "high_open_count": high_open_cnt,
                    "limit_lock_count": limit_lock_cnt,
                    "nuke_count": nuke_cnt,
                    "cancel_trap_count": cancel_trap_cnt,
                    "matched_amount_yi": round(total_matched_yi, 2),
                    "leader_symbol": best_sym,
                    "leader_name": name_map.get(best_sym, best_sym),
                    "leader_open_pct": round(best_open, 2) if best_open > -90 else 0.0,
                    "stance": stance,
                }
            )

        matrix.sort(
            key=lambda x: (x["limit_lock_count"] * 5 + x["high_open_count"] * 2 + x["matched_amount_yi"]),
            reverse=True,
        )
        return matrix[:10]

    def _build_intraday_decision_playbook(
        self,
        *,
        dt_now: datetime,
        gate: dict[str, Any] | None,
        attack_sectors: list[dict[str, Any]],
        retreat_sectors: list[dict[str, Any]],
        seesaw_pairs: list[dict[str, Any]],
        fan_rotation: dict[str, Any],
        negative_wall: dict[str, Any],
    ) -> dict[str, Any]:
        t_cur = dt_now.time()
        if time(9, 15) <= t_cur < time(9, 30):
            window_label = "集合竞价定调窗口"
        elif time(9, 30) <= t_cur < time(10, 0):
            window_label = "早盘黄金 30 分钟·主线确认与去弱留强"
        elif time(10, 0) <= t_cur < time(11, 30):
            window_label = "盘中分歧检验窗口·防冲高诱多"
        elif time(13, 0) <= t_cur < time(14, 25):
            window_label = "午后资金回流与切换博弈窗口"
        elif time(14, 25) <= t_cur <= time(15, 0):
            window_label = "尾盘先手窗口·聚焦全天强承接"
        else:
            window_label = "盘后复盘与次日预案窗口"

        mode = str((gate or {}).get("mode") or "STRUCTURAL_DIVERGENCE")
        # 显式判空：退潮防守局 position_cap_pct=0 为合法值，禁止使用 `or 50` 误覆盖
        raw_cap = (gate or {}).get("position_cap_pct")
        pos_cap = int(raw_cap) if raw_cap is not None else 50
        actions: list[dict[str, str]] = []

        if negative_wall["alert_level"] == "danger" or mode == "DEFENSIVE_FREEZE":
            stance = "防守优先·严格控仓"
            stance_level = "danger"
            actions.append(
                {
                    "tag": "风控底线",
                    "level": "danger",
                    "text": f"负反馈扩散（{negative_wall['summary']}），冻结普通追高与后排补涨，优先处理破位弱势持仓。",
                }
            )
        elif fan_rotation["level"] == "danger":
            stance = "电风扇行情·只低吸不追涨"
            stance_level = "warn"
            actions.append(
                {
                    "tag": "轮动纪律",
                    "level": "warn",
                    "text": fan_rotation["advice"],
                }
            )
        elif attack_sectors and attack_sectors[0]["limit_up_count"] >= 3:
            stance = "主线聚焦·顺势联动"
            stance_level = "ok"
            top = attack_sectors[0]
            actions.append(
                {
                    "tag": "主攻方向",
                    "level": "ok",
                    "text": f"主线【{top['theme']}】涨停 {top['limit_up_count']} 家、净流 {top['main_net_inflow']/1e8:+.1f}亿；前排买不到优先看同主线 20cm 弹性或中军回踩 VWAP 低吸。",
                }
            )
        else:
            stance = "结构博弈·精选前排"
            stance_level = "warn"
            if attack_sectors:
                top = attack_sectors[0]
                actions.append(
                    {
                        "tag": "观察主线",
                        "level": "info",
                        "text": f"当前领涨【{top['theme']}】({top['avg_pct_chg']:+.2f}%)，需验证中军与 20cm 联动后再介入，严防独狼脉冲诱多。",
                    }
                )

        if retreat_sectors:
            r0 = retreat_sectors[0]
            actions.append(
                {
                    "tag": "退潮规避",
                    "level": "danger" if r0["broken_count"] >= 2 or r0["limit_down_count"] >= 1 else "warn",
                    "text": (
                        f"【{r0['theme']}】主力流出 "
                        + (
                            f"{abs(r0['main_net_inflow'])/1e8:.2f}亿"
                            if abs(r0["main_net_inflow"]) >= 1e7
                            else f"{abs(r0['main_net_inflow'])/1e4:.0f}万"
                        )
                        + f"（炸板 {r0['broken_count']} / 跌停 {r0['limit_down_count']}），严禁逆势抄底该方向后排。"
                    ),
                }
            )

        if seesaw_pairs:
            sp = seesaw_pairs[0]
            actions.append(
                {
                    "tag": "资金跷跷板",
                    "level": "info",
                    "text": sp["note"],
                }
            )

        return {
            "window_label": window_label,
            "stance": stance,
            "stance_level": stance_level,
            "position_cap_pct": pos_cap,
            "actions": actions[:4],
        }
