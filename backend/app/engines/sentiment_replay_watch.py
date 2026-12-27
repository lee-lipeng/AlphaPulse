from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from app.core.policy_bindings import typed_policy
from app.core.policy_models import LhbSeatDynamicsPolicy
from app.core.symbol import (
    MarketBoard,
    normalize_symbol,
    normalize_theme_name,
)
from app.storage.models import (
    CorporateAnnouncement,
)


class SentimentReplayEngineWatchMixin:
    # =========================================================================
    # 7. 六维高辨识度核心观察股 + 一票一策定量三情景推演剧本
    # =========================================================================
    async def _build_six_dim_watch_pool(
        self,
        *,
        target_td: str,
        sentiment_summary: dict[str, Any],
        limit_up_pool: list[dict[str, Any]],
        broken_pool: list[dict[str, Any]],
        dual_sectors: list[dict[str, Any]],
        stock_flow_map: dict[str, dict[str, Any]],
        lhb_profiles: dict[str, dict[str, Any]],
        hot_rows: list[dict[str, Any]],
        takeover_events: list[dict[str, Any]],
        resonance_events: list[dict[str, Any]],
        abnormal_radar: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
        ind_map: dict[str, str],
        quote_map: dict[str, Any],
    ) -> list[dict[str, Any]]:
        micro_map = self._universe.get_microstructure_map()
        hot_map = {r["symbol"]: r for r in hot_rows}
        takeover_syms = {e["challenger_symbol"]: e for e in takeover_events}
        resonance_syms = {e["symbol"]: e for e in resonance_events}
        abnormal_map = {a["symbol"]: a for a in abnormal_radar}
        sector_rank_map = {s["theme"]: idx for idx, s in enumerate(dual_sectors[:25], start=1)}

        cands_map = _watch_candidates(
            limit_up_pool, broken_pool, takeover_events, stock_flow_map, hot_rows, quote_map
        )

        if not cands_map:
            return []

        cand_syms = list(cands_map.keys())
        gene_map = await self._lake.run_async(self._lake.get_stock_gene_map, cand_syms)

        # 读取个股新闻催化 + 主题新闻催化 + 公告排雷（打破全员固定 58 分的平坦化）
        (
            news_hits,
            theme_news_cnt,
            red_risk_syms,
            yellow_risk_syms,
        ) = await self._load_watch_catalysts(cand_syms, cands_map)

        stage_str = str(sentiment_summary.get("stage") or "混沌震荡")
        sent_score = float(sentiment_summary.get("score") or 50.0)

        scored: list[dict[str, Any]] = []
        lhb_pol = None
        pol_reg = getattr(self, "_policy", None)
        if pol_reg is not None:
            try:
                lhb_pol = pol_reg.get_policy("lhb.seat_dynamics")
            except Exception:  # noqa: BLE001
                lhb_pol = None
        lhb_pol_cfg = typed_policy(lhb_pol, LhbSeatDynamicsPolicy)
        w_ec = float(lhb_pol_cfg.w_echelon)
        w_ca = float(lhb_pol_cfg.w_capital)
        w_lh = float(lhb_pol_cfg.w_lhb)
        w_po = float(lhb_pol_cfg.w_popularity)
        w_se = float(lhb_pol_cfg.w_sector)
        w_ct = float(lhb_pol_cfg.w_catalyst)
        w_tot = (w_ec + w_ca + w_lh + w_po + w_se + w_ct) or 1.0
        for sym, info in cands_map.items():
            if sym in red_risk_syms:
                continue
            q = quote_map.get(sym)
            m = micro_map.get(sym)
            price = float(q.price) if (q and q.price > 0) else float(info.get("price") or 0.0)
            pct = round(float(q.pct_chg) if (q and q.price > 0) else float(info.get("pct_chg") or 0.0), 2)
            amount = float(q.amount) if (q and q.amount > 0) else float(info.get("amount") or 0.0)
            mv_yi = round(float(q.circ_mv) / 1e8, 1) if (q and q.circ_mv and q.circ_mv > 1e6) else 0.0
            norm = normalize_symbol(sym)
            is_20cm = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            theme = normalize_theme_name(
                str(info.get("theme") or (sym_concepts.get(sym) or [ind_map.get(sym, "A股")])[0])
            )
            boards = int(info.get("continuous_boards") or 0)
            sf = stock_flow_map.get(sym) or {}
            main_net = float(sf.get("main_net_inflow") or 0.0)
            main_ratio = float(sf.get("main_net_ratio") or 0.0)
            lhb = lhb_profiles.get(sym)
            hot = hot_map.get(sym)
            gene = gene_map.get(sym)
            abn = abnormal_map.get(sym)
            takeover = takeover_syms.get(sym)
            resonance = resonance_syms.get(sym)

            # 1) 梯队周期（25%）
            d_echelon = _echelon_score(boards, takeover, resonance, abn)

            # 2) 资金承接（20%）
            d_capital = _capital_support_score(info, main_net, main_ratio, m)

            # 3) 龙虎席位（20%）
            d_lhb = 50.0
            if lhb is not None:
                d_lhb = max(10.0, min(100.0, 62.0 + float(lhb["score_adj"]) * 1.8))

            # 4) 人气与股性基因（15%）
            d_pop = 38.0
            if hot is not None:
                rk = int(hot["rank"])
                d_pop += max(6.0, 44.0 - rk * 0.55)
                if int(hot.get("rank_change") or 0) >= 15:
                    d_pop += 14.0
            if gene is not None:
                d_pop += min(24.0, float(gene.get("gene_score") or 0.0) * 0.28)
            d_pop = max(5.0, min(100.0, d_pop))

            # 5) 板块带动（10%）
            sec_rk = sector_rank_map.get(theme)
            d_sector = (94.0 - sec_rk * 2.8) if sec_rk is not None else (74.0 if resonance else (60.0 if takeover else 46.0))
            d_sector = max(20.0, min(100.0, d_sector))

            # 6) 消息催化与排雷（10%，综合个股消息+题材热度+黄灯扣分，消除全员 58）
            c_news = news_hits.get(sym) or []
            th_n_hits = theme_news_cnt.get(theme, 0)
            d_catalyst = 46.0 + min(34.0, len(c_news) * 18.0) + min(18.0, th_n_hits * 6.0)
            if hot is not None and int(hot.get("rank_change") or 0) >= 20:
                d_catalyst += 8.0
            if sym in yellow_risk_syms:
                d_catalyst -= 15.0
            d_catalyst = max(20.0, min(100.0, d_catalyst))

            total_score = round(
                (
                    d_echelon * w_ec
                    + d_capital * w_ca
                    + d_lhb * w_lh
                    + d_pop * w_po
                    + d_sector * w_se
                    + d_catalyst * w_ct
                )
                / w_tot,
                1,
            )

            if takeover:
                tactical_role = f"卡位新核心({boards}板)"
            elif boards >= 3:
                tactical_role = f"空间总龙({boards}板)"
            elif is_20cm and (boards >= 1 or pct >= 10.0):
                tactical_role = "20cm 辨识度先锋"
            elif info.get("pool_tag") == "broken_w2s":
                tactical_role = "烂板弱转强备选"
            elif mv_yi >= 150.0 or amount >= 18e8 or info.get("pool_tag") == "capacity_flow":
                tactical_role = "容量资金核心中军"
            elif boards == 2:
                tactical_role = "主线换手晋级龙(2板)"
            else:
                tactical_role = "主线人气核心"

            badges: list[str] = []
            if resonance:
                badges.append(resonance["verdict"])
            if takeover:
                badges.append(takeover["type"])
            if lhb:
                badges.append(lhb["profile_tag"])
            if hot and int(hot["rank"]) <= 80:
                rc = int(hot.get("rank_change") or 0)
                badges.append(f"人气#{hot['rank']}" + (f"(↑{rc})" if rc > 0 else ""))
            if gene and gene.get("gene_tag"):
                badges.append(gene["gene_tag"].split("(")[0])
            if abn and abn["risk_level"] in ("danger", "warn"):
                badges.append(abn["status_tag"])
            if c_news:
                badges.append("消息催化命中")

            scenarios = self._build_next_day_scenarios(
                name=str(info.get("name") or (q.name if q else sym)),
                tactical_role=tactical_role,
                theme=theme,
                boards=boards,
                is_20cm=is_20cm,
                price=price,
                amount_yi=round(amount / 1e8, 2),
                main_net_yi=round(main_net / 1e8, 2),
                hot_rank=int(hot["rank"]) if hot else None,
                stage_str=stage_str,
                sent_score=sent_score,
                lhb=lhb,
                abn=abn,
                takeover=takeover,
            )

            scored.append(
                {
                    "symbol": sym,
                    "name": str(info.get("name") or (q.name if q else sym)),
                    "theme": theme,
                    "tactical_role": tactical_role,
                    "recognition_score": total_score,
                    "price": round(price, 2),
                    "pct_chg": pct,
                    "continuous_boards": boards,
                    "amount_yi": round(amount / 1e8, 2),
                    "main_net_yi": round(main_net / 1e8, 2),
                    "hot_rank": int(hot["rank"]) if hot else None,
                    "hot_rank_change": int(hot.get("rank_change") or 0) if hot else None,
                    "lhb_tag": lhb["profile_tag"] if lhb else None,
                    "badges": badges[:5],
                    "dimension_scores": {
                        "echelon_cycle": round(d_echelon, 1),
                        "capital_strength": round(d_capital, 1),
                        "lhb_seat": round(d_lhb, 1),
                        "popularity_gene": round(d_pop, 1),
                        "sector_drive": round(d_sector, 1),
                        "catalyst_risk": round(d_catalyst, 1),
                    },
                    "news_catalysts": c_news[:2],
                    "scenarios": scenarios,
                }
            )

        scored.sort(key=lambda x: x["recognition_score"], reverse=True)
        return scored[:12]

    async def _load_watch_catalysts(self, cand_syms, cands_map: dict[str, dict[str, Any]]):
        news_hits: dict[str, list[str]] = defaultdict(list)
        theme_news_cnt: dict[str, int] = defaultdict(int)
        if self._news is not None:
            try:
                feed = await self._news.get_news_feed(limit=80)
                for art in feed.get("items") or []:
                    if art.get("sentiment") == "bearish":
                        continue
                    imp = art.get("importance") or "C"
                    for s_sym in art.get("symbols") or []:
                        if s_sym in cands_map and imp in ("S", "A", "B"):
                            news_hits[s_sym].append(str(art.get("title") or "")[:36])
                    if imp in ("S", "A"):
                        for th_n in art.get("themes") or []:
                            theme_news_cnt[normalize_theme_name(str(th_n))] += 1
            except Exception:  # noqa: BLE001
                pass

        red_risk_syms: set[str] = set()
        yellow_risk_syms: set[str] = set()
        try:
            async with self._db.read_session() as sess:
                ann_rows = (
                    await sess.execute(
                        select(
                            CorporateAnnouncement.symbol, CorporateAnnouncement.risk_level
                        ).where(
                            CorporateAnnouncement.symbol.in_(cand_syms),
                            CorporateAnnouncement.risk_level.in_(("red", "yellow")),
                        )
                    )
                ).all()
            for s_sym, r_lvl in ann_rows:
                if r_lvl == "red":
                    red_risk_syms.add(str(s_sym))
                elif r_lvl == "yellow":
                    yellow_risk_syms.add(str(s_sym))
        except Exception:  # noqa: BLE001
            pass
        return news_hits, theme_news_cnt, red_risk_syms, yellow_risk_syms

    def _build_next_day_scenarios(
        self,
        *,
        name: str,
        tactical_role: str,
        theme: str,
        boards: int,
        is_20cm: bool,
        price: float,
        amount_yi: float,
        main_net_yi: float,
        hot_rank: int | None,
        stage_str: str,
        sent_score: float,
        lhb: dict[str, Any] | None,
        abn: dict[str, Any] | None,
        takeover: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """一票一策生成次日定量三情景条件推演剧本（融合具体价位、成交体量、龙虎榜、监管与情绪温度）。"""
        stop_ref = round(price * (0.955 if not is_20cm else 0.935), 2) if price > 0 else 0.0
        strong_open_px = round(price * (1.025 if not is_20cm else 1.035), 2) if price > 0 else 0.0
        weak_open_px = round(price * 0.965, 2) if price > 0 else 0.0
        auction_amt_req = round(max(0.15, amount_yi * 0.065), 2) if amount_yi > 0 else 0.3

        notes: list[str] = []
        if lhb:
            fc = lhb.get("next_day_forecast") or {}
            if fc.get("has_lhb_data") and fc.get("action_probs"):
                probs = fc["action_probs"]
                notes.append(
                    f"席位五态:{fc.get('dominant_label')}(砸+T {(probs.get('dump_open', 0) + probs.get('intraday_t0', 0)) * 100:.0f}%/格局+加仓 {(probs.get('lock_hold', 0) + probs.get('add_position', 0)) * 100:.0f}%)"
                )
            else:
                notes.append(f"席位:{lhb['profile_tag']}")
        if abn and abn["risk_level"] in ("danger", "warn"):
            notes.append(f"监管:{abn['status_tag']}")
        if hot_rank and hot_rank <= 50:
            notes.append(f"人气#{hot_rank}")
        if main_net_yi >= 1.0:
            notes.append(f"今日主力+{main_net_yi:.1f}亿")
        ctx_suffix = f"（{' · '.join(notes)}）" if notes else ""

        pos_hint = (
            f"单票上限 ≤ 8%（{stage_str} {sent_score:.0f}分·冰点/高危严控仓）"
            if (sent_score < 35 or (abn and abn["risk_level"] == "danger"))
            else (
                f"单票 15%~20%（{stage_str}·顺势聚焦）"
                if sent_score >= 60
                else f"单票 10%~15%（{stage_str}·分批博弈）"
            )
        )

        if "中军" in tactical_role:
            return {
                "position_hint": pos_hint,
                "strong": {
                    "label": "超预期强攻剧本",
                    "trigger": f"竞价站稳 {price:.2f}~{strong_open_px:.2f} 元（0%~+2.5%）、竞价额 ≥{auction_amt_req:.2f}亿，开盘 15m 稳居 VWAP 上方且【{theme}】前排加强",
                    "action": f"沿 VWAP 上方顺势低吸或持有格局，严禁偏离均价线 >+3.5% 脉冲追高{ctx_suffix}",
                },
                "divergence": {
                    "label": "良性分歧低吸剧本",
                    "trigger": f"早盘随板块回踩 {stop_ref:.2f}~{price:.2f} 元区间缩量企稳、10:00 后重新站回 VWAP 且主力未持续砸盘",
                    "action": f"分批承接做趋势波段，硬止损严格锚定 {stop_ref:.2f} 元或日线 MA10",
                },
                "weak": {
                    "label": "走弱证伪规避剧本",
                    "trigger": f"低开破 {weak_open_px:.2f} 元或放量被压制在 VWAP 下方，且【{theme}】主力净流出扩大",
                    "action": "放弃买入；持仓反抽均价线不过果断减仓防退潮补跌",
                },
            }

        if "弱转强" in tactical_role:
            return {
                "position_hint": pos_hint,
                "strong": {
                    "label": "真·弱转强确认剧本",
                    "trigger": f"09:25 竞价高开 ≥{strong_open_px:.2f} 元(+2%以上) 且竞价额 ≥{auction_amt_req:.2f}亿、09:20 无撤单跳水，开盘 5m 放量突破开盘前高",
                    "action": f"确认为分歧转一致弱转强，可半路/回封确认，止损位死守当日开盘最低价{ctx_suffix}",
                },
                "divergence": {
                    "label": "水下洗盘承接剧本",
                    "trigger": f"平开或小低开在 {weak_open_px:.2f}~{price:.2f} 元区间不核按钮，且【{theme}】有前排封板带动回流翻红",
                    "action": "仅在放量站稳 VWAP 翻红时轻仓试错，绝不在水下左侧接飞刀",
                },
                "weak": {
                    "label": "不及预期核按钮规避",
                    "trigger": f"竞价低开破 {weak_open_px:.2f} 元(-3.5%以下) 或开盘直线下杀失守均价线",
                    "action": "坚决放弃接力，防昨日炸板筹码踩踏出逃",
                },
            }

        if takeover:
            old_nm = takeover["old_leader_name"]
            return {
                "position_hint": pos_hint,
                "strong": {
                    "label": f"卡位确立加速剧本（锚定 {old_nm} 反馈）",
                    "trigger": f"竞价高开至 {strong_open_px:.2f} 元上方(+2.5%~+6.5%)、竞价额 ≥{auction_amt_req:.2f}亿，且旧高标 {old_nm} 未出现恶劣核按钮拖累【{theme}】",
                    "action": f"完成换手分歧后回封或沿 VWAP 承接可博弈新周期龙头身位{ctx_suffix}",
                },
                "divergence": {
                    "label": "换手洗盘检验剧本",
                    "trigger": f"高开回踩 {stop_ref:.2f}~{price:.2f} 元区间换手承接，板块中军保持红盘",
                    "action": "等分时首次缩量回踩 VWAP 企稳拐头再介入，严控仓位",
                },
                "weak": {
                    "label": "卡位证伪规避剧本",
                    "trigger": f"低开破 {weak_open_px:.2f} 元或旧高标 {old_nm} 跌停按死带崩【{theme}】",
                    "action": f"卡位逻辑证伪（当前情绪 {stage_str} {sent_score:.0f}分），直接放弃接力",
                },
            }

        open_hi = round(price * (1.065 if not is_20cm else 1.09), 2) if price > 0 else 0.0
        return {
            "position_hint": pos_hint,
            "strong": {
                "label": f"超预期晋级剧本({boards}→{boards + 1}板)" if boards >= 1 else "超预期放量强攻剧本",
                "trigger": f"09:25 竞价落在 {strong_open_px:.2f}~{open_hi:.2f} 元（竞价额 ≥{auction_amt_req:.2f}亿、非缩量顶死一字），【{theme}】有同梯队助攻",
                "action": f"开盘充分换手不破 VWAP 可博弈晋级确认；若缩量一字买不到，切同主线 20cm/中军套利{ctx_suffix}",
            },
            "divergence": {
                "label": "换手分歧承接剧本",
                "trigger": f"平开或冲高回落消化获利盘，但守住 {stop_ref:.2f} 元且【{theme}】无炸板潮扩散",
                "action": "等待盘中首次缩量回踩 VWAP 企稳或放量分歧转一致节点再出手",
            },
            "weak": {
                "label": "退潮/监管证伪规避",
                "trigger": f"竞价低开破 {weak_open_px:.2f} 元、盘中冲高主力大单持续净流出、或【{theme}】前排集体炸板",
                "action": f"果断放弃（当前情绪 {stage_str} {sent_score:.0f}分）；持仓跌破 VWAP 反抽无力及时兑现",
            },
        }


def _watch_candidates(
    limit_up_pool: list[dict[str, Any]],
    broken_pool: list[dict[str, Any]],
    takeover_events: list[dict[str, Any]],
    stock_flow_map: dict[str, dict[str, Any]],
    hot_rows: list[dict[str, Any]],
    quote_map: dict[str, Any],
):
    cands_map: dict[str, dict[str, Any]] = {}

    def _add_cand(sym: str, base_info: dict[str, Any]) -> None:
        if not sym or sym in cands_map:
            return
        nm = str(base_info.get("name") or sym)
        if "ST" in nm.upper() or "退市" in nm:
            return
        cands_map[sym] = base_info

    for it in limit_up_pool[:20]:
        _add_cand(it["symbol"], {**it, "pool_tag": "limit_up"})
    for e in takeover_events[:5]:
        sym = e["challenger_symbol"]
        if sym not in cands_map:
            q = quote_map.get(sym)
            _add_cand(
                sym,
                {
                    "symbol": sym,
                    "name": e["challenger_name"],
                    "theme": e["theme"],
                    "continuous_boards": e["challenger_boards"],
                    "price": q.price if q else 0.0,
                    "pct_chg": q.pct_chg if q else 10.0,
                    "pool_tag": "takeover",
                },
            )
    for it in broken_pool[:6]:
        if float(it.get("amount") or 0.0) >= 4e8:
            _add_cand(it["symbol"], {**it, "pool_tag": "broken_w2s"})
    top_flows = sorted(
        stock_flow_map.values(), key=lambda x: float(x.get("main_net_inflow") or 0.0), reverse=True
    )[:12]
    for sf in top_flows:
        if (
            float(sf.get("main_net_inflow") or 0.0) >= 1.5e8
            and float(sf.get("pct_chg") or 0.0) >= 2.0
        ):
            _add_cand(sf["symbol"], {**sf, "pool_tag": "capacity_flow"})
    for h in hot_rows[:15]:
        if float(h.get("pct_chg") or 0.0) >= 3.0:
            _add_cand(h["symbol"], {**h, "pool_tag": "hot_surge"})
    return cands_map


def _echelon_score(boards, takeover, resonance, abn):
    d_echelon = 42.0
    if boards >= 3:
        d_echelon += min(36.0, boards * 9.5)
    elif boards == 2:
        d_echelon += 22.0
    elif boards == 1:
        d_echelon += 14.0
    if takeover:
        d_echelon += 15.0
    if resonance and resonance["verdict"] == "真·阵眼带动龙":
        d_echelon += 12.0
    if abn and abn["risk_level"] == "danger":
        d_echelon -= 22.0
    elif abn and abn["is_suppressing"]:
        d_echelon += 8.0
    d_echelon = max(5.0, min(100.0, d_echelon))
    return d_echelon


def _capital_support_score(info, main_net, main_ratio, m):
    seal_yi = float(info.get("seal_amount") or 0.0) / 1e8
    d_capital = 44.0
    if main_net > 0:
        d_capital += min(32.0, main_net / 1e8 * 9.5)
    elif main_net < -3e7:
        d_capital -= min(30.0, abs(main_net) / 1e8 * 10.0)
    if main_ratio >= 8.0:
        d_capital += 10.0
    if seal_yi >= 0.8:
        d_capital += min(18.0, seal_yi * 6.5)
    if m is not None and m.above_vwap_ratio >= 0.75:
        d_capital += 7.0
    d_capital = max(5.0, min(100.0, d_capital))
    return d_capital
