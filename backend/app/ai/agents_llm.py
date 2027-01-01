from __future__ import annotations

import json
import re
from typing import Any, Literal

from .agents_common import DISCLAIMER


class MultiAgentResearchServiceLlmMixin:
    async def _call_llm_with_fallback(
        self,
        system_prompt: str,
        user_content: str,
        fallback: str,
        node_id: str = "stock",
        tier: Literal["default", "fast", "reasoning"] = "default",
    ) -> tuple[str, str]:
        rp = self._runtime_config.current.runtime_profiles
        node_timeout = rp.llm_reasoning_timeout_seconds if tier == "reasoning" else rp.llm_standard_timeout_seconds
        from app.ai.runtime import run_analyst

        return await run_analyst(
            self._llm, node_id, system_prompt=system_prompt, user_content=user_content,
            fallback=fallback, tier=tier, timeout=node_timeout,
        )

    @staticmethod
    def _deterministic_specialist_report(role_id: str, d: dict[str, Any]) -> str:
        lr = d["left_right"]
        m = lr["metrics"]
        if role_id == "technical_analyst":
            knife = "已触发防接飞刀熔断，严禁盲目抄底" if lr["left_side"]["knife_risk_triggered"] else "未触发飞刀熔断"
            return (
                f"- **双视角定性**：{lr['verdict']}（右侧 {lr['right_side']['score']} 分 / 左侧 {lr['left_side']['score']} 分，{knife}）。\n"
                f"- **均线与动量**：MA5={m['ma5']}、MA20={m['ma20']}、MA60={m['ma60']}，20日超额收益 {m['rel_strength_20d']:+.2f}%，BIAS20={m['bias20']:+.2f}%。\n"
                f"- **关键参考位**：60日支撑 {lr['left_side']['key_support']}，ATR 止损位 {lr['right_side']['stop_loss_price']}，目标参考 {lr['right_side']['target_price']}（盈亏比 {lr['right_side']['risk_reward_ratio']}:1）。"
            )
        if role_id == "capital_analyst":
            liq = d["liquidity"]
            sf = d["stock_flow"]
            flow_str = (
                f"核心池主力净额 {sf['main_net_inflow'] / 1e8:+.2f} 亿（净占比 {sf['main_net_ratio']:+.2f}%）"
                if sf
                else "暂未进入主力大单极值前排，资金呈常规换手特征"
            )
            return (
                f"- **全市场量能**：预计全天成交 {liq['predicted_full_day_amount'] / 1e8:.0f} 亿（较基准 {liq['vs_baseline_pct']:+.1f}%）。\n"
                f"- **个股资金**：{flow_str}。\n"
                f"- **宽基与托底**：8大宽基近5日净流 {d['etf_summary']['total_net_flow_5d'] / 1e8:+.2f} 亿，护盘监测 {d['intervention']['score']} 分（{d['intervention']['level']}）。"
            )
        if role_id == "sentiment_analyst":
            s = d["sentiment"]
            top_themes = "、".join(t["theme"] for t in d["top_sectors"][:3]) or "均衡轮动"
            return (
                f"- **市场情绪坐标**：处于【{s['stage']}】（{s['score']} 分），涨停 {s['limit_up_count']} 家 / 跌停 {s['limit_down_count']} 家，炸板率 {s['broken_board_rate']}%。\n"
                f"- **主线映射**：标的所属【{d['theme']}】，当前资金主攻前排板块为：{top_themes}。\n"
                f"- **情绪仓位纪律**：{s['position_advice']}。"
            )
        # news_analyst
        if not d["news"]:
            return "- 近期暂无直接命中该标的的 S/A 级突发公告或电报催化，走势主要受量价与大盘情绪主导。"
        lines = [
            f"- [{n.get('scope', '范围未标明')} · {n['importance']}级/{n['sentiment']}] {n['title']}（{n['published_at']}）"
            for n in d["news"][:3]
        ]
        return "\n".join(lines)

    @staticmethod
    def _deterministic_debate_report(side: str, d: dict[str, Any]) -> str:
        lr = d["left_right"]
        m = lr["metrics"]
        if side == "bull":
            sector_match = next(
                (row for row in d.get("top_sectors") or [] if row.get("theme") == d.get("theme")),
                None,
            )
            flow = (
                f"所属【{d['theme']}】出现在当前资金前排清单，仍需观察后续承接。"
                if sector_match else "现有板块快照未证实该标的属于资金主线。"
            )
            return (
                f"- **结构与相对强弱**：{d['name']} 当前右侧评分 {lr['right_side']['score']} 分，20日相对沪深300超额 {m['rel_strength_20d']:+.2f}%，具备趋势弹性基础。\n"
                f"- **赔率与关键位**：若站稳 20 日均线 {m['ma20']} 并将硬止损严控在 {lr['right_side']['stop_loss_price']}，理论盈亏比达 {lr['right_side']['risk_reward_ratio']}:1。\n"
                f"- **流动性核验**：{flow}"
            )
        rr = d.get("risk_radar") or {}
        risk_line = (
            f"- **基本面与公告排雷**：{rr.get('label', '常态')} — {'; '.join((rr.get('red_flags') or rr.get('yellow_flags') or ['近期未见立案/减持红灯'])[:2])}。\n"
            if rr
            else ""
        )
        rm = d.get("reflective_memory") or {}
        mem_warn = str(rm.get("risk_bias_warning") or "").strip()
        mem_line = f"- **历史反思记忆警示**：{mem_warn}\n" if mem_warn else ""
        return (
            f"{risk_line}"
            f"{mem_line}"
            f"- **回撤与乖离风险**：当前 BIAS20={m['bias20']:+.2f}%、RSI={m['rsi14']}、60日最大回撤 {m['drawdown_60d']:.2f}%，需防范脉冲冲高回落或量能不济导致的假突破。\n"
            f"- **大盘情绪约束**：市场当前情绪处于【{d['sentiment']['stage']}】（{d['sentiment']['score']} 分），若市场整体缩量或炸板率抬升，个股独立走强难度加大。\n"
            f"- **核心证伪条件**：一旦放量跌破 {lr['right_side']['stop_loss_price']} 或跌穿 60 日关键支撑 {lr['left_side']['key_support']}，多头假设即告失效。"
        )

    @staticmethod
    def _deterministic_chief_verdict(d: dict[str, Any]) -> str:
        lr = d["left_right"]
        s = d["sentiment"]
        if (d.get("risk_radar") or {}).get("risk_level") == "red":
            return (
                f"### 综合定性\n**{d['name']} ({d['symbol']})**：**【红灯风险回避】**。"
                f"风险红灯优先，技术评分不构成开仓依据。\n\n> {DISCLAIMER}"
            )
        return (
            f"### 综合定性\n"
            f"**{d['name']} ({d['symbol']})** 最新价 **{d['price']}**（{d['pct_chg']:+.2f}%），"
            f"四维分析与多空辩论综合定性为：**【{lr['verdict']}】**。\n\n"
            f"### 左右侧策略适配\n"
            f"- **右侧策略（{lr['right_side']['score']} 分）**：{lr['right_side']['action_plan']}\n"
            f"- **左侧策略（{lr['left_side']['score']} 分）**：{lr['left_side']['action_plan']}\n\n"
            f"### 关键价位与风控底线\n"
            f"- 60日关键支撑：**{lr['left_side']['key_support']}** · ATR 止损位：**{lr['right_side']['stop_loss_price']}** · 目标参考：**{lr['right_side']['target_price']}**（盈亏比 {lr['right_side']['risk_reward_ratio']}:1）\n"
            f"- 结合大盘【{s['stage']}】情绪环境，建议仓位纪律：**{s['position_advice']}**\n\n"
            f"### 逻辑证伪条件\n"
            f"- 连续 2 个交易日放量跌破 ATR 止损位 **{lr['right_side']['stop_loss_price']}** 或大盘情绪跌入冰点/退潮期，应无条件减仓回避。\n\n"
            f"> {DISCLAIMER}"
        )

    @staticmethod
    def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
        text = raw_text.strip()
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _rule_parse_nl_to_dsl(prompt: str) -> dict[str, Any]:
        """确定性中文金融自然语言 → 标准 ScreenerEngine JSON DSL 规则编译器。"""
        rules: list[dict[str, Any]] = []
        logic: Literal["AND", "OR"] = "OR" if ("或者" in prompt or "任一" in prompt) else "AND"

        if any(k in prompt for k in ("多头排列", "均线多头", "右侧主升")):
            rules.append({"field": "ma_bullish", "op": "==", "value": 1})
        if any(k in prompt for k in ("站上20日", "20日线上", "站稳20日", "高于20日均线", "大于20日均线")):
            rules.append({"field": "above_ma20", "op": "==", "value": 1})
        if any(k in prompt for k in ("站上60日", "60日线上", "生命线上", "高于60日均线", "大于60日均线")):
            rules.append({"field": "above_ma60", "op": "==", "value": 1})
        compact = re.sub(r"\s+", "", prompt).upper()
        if "MACD红柱" in compact and not any(k in compact for k in ("红柱增长","红柱放大")):
            rules.append({"field": "macd_hist", "op": ">", "value": 0})
        if "零轴上方" in compact or "零轴以上" in compact:
            rules.append({"field": "macd_dif", "op": ">", "value": 0})
            if "双线" in compact:
                rules.append({"field": "macd_dea", "op": ">", "value": 0})
        # 金叉只在交叉当日触发。视频的选股式和主图 B/S 点也各自独立。
        for keywords, field in (
            (("MACD金叉",), "macd_cross_up"),
            (("MACD死叉",), "macd_cross_down"),
            (("MACD红柱增长","MACD红柱放大"), "macd_red_growing"),
            (("MACD绿柱缩短","MACD绿柱收缩"), "macd_green_shrinking"),
            (("KDJ金叉",), "kdj_cross_up"),
            (("KDJ死叉",), "kdj_cross_down"),
            (("DMA金叉","DMA上穿AMA"), "dma_cross_up"),
            (("TRIX金叉","TRIX上穿TRMA"), "trix_cross_up"),
            (("PSY金叉","PSY上穿PSYMA"), "psy_cross_up"),
            (("DMI金叉","PDI上穿MDI"), "dmi_cross_up"),
            (("上穿SAR",), "sar_cross_up"),
            (("5日线上穿10日线","MA5上穿MA10"), "ma5_cross_ma10"),
            (("20日线上穿60日线","MA20上穿MA60"), "ma20_cross_ma60"),
            (("布林下轨收回", "收回布林下轨"), "boll_reclaim_lower"),
            (("触及布林下轨", "触碰布林下轨"), "boll_touch_lower"),
            (("上穿布林中轨",), "boll_cross_mid"),
            (("上穿布林上轨", "突破布林上轨"), "boll_break_upper"),
            (("上穿BBI",), "bbi_cross_up"),
            (("炸板",), "limit_up_opened"),
            (("一字涨停","一字板"), "limit_up_one_price"),
            (("昨日涨停","昨天涨停","昨涨停"), "after_limit_up"),
            (("今日涨停","今天涨停","收盘涨停"), "limit_up"),
            (("沪深主板",), "is_main_board"),
        ):
            matched = next((key for key in keywords if key in compact), None)
            if matched:
                negative = compact.partition(matched)[0].endswith(("非","剔除","排除","不要","不含"))
                rules.append({"field": field, "op": "==", "value": int(not negative)})
        if "首板" in compact:
            previous = compact.partition("首板")[0].endswith(("昨日","昨天","昨"))
            rules.append({"field": "after_streak" if previous else "limit_up_first", "op": "==", "value": 1})
        for aliases, value in ((("大盘强势","强势市","强市"),1),(("大盘震荡","震荡市"),0),
                              (("大盘弱势","弱势市","弱市"),-1)):
            if any(k in compact for k in aliases):
                rules.append({"field":"market_regime","op":"==","value":value})
        if "布林顶底" in compact or "筛选公式2.0" in compact:
            signals = [field for key, field in (("B点", "boll_v2_buy"), ("S点", "boll_v2_sell")) if key in compact]
            for field in signals or ["boll_v2_screen"]:
                rules.append({"field": field, "op": "==", "value": 1})
        for m in re.finditer(r"(昨日|昨天|昨)?(至少)?([二三四五六七八九]|\d{1,2})?(连板|连续涨停)", compact):
            count = m[3]
            height = 2 if not count else int(count) if count.isdigit() else "一二三四五六七八九".index(count) + 1
            op = ">=" if not count or m[2] or "以上" in compact[m.end() : m.end() + 3] else "=="
            rules.append({"field": "after_streak" if m[1] else "limit_up_streak", "op": op, "value": height})
        if any(k in prompt for k in ("突破20日新高", "逼近新高", "创20日新高")):
            rules.append({"field": "dist_high20_pct", "op": ">=", "value": -2.5})
        if any(k in prompt for k in ("超跌", "左侧", "潜伏", "深跌")):
            rules.append({"field": "drawdown_60d", "op": "<=", "value": -12.0})
            rules.append({"field": "rsi14", "op": "<=", "value": 45.0})
        if "缩量" in prompt:
            rules.append({"field": "volume_ratio", "op": "<=", "value": 0.95})
        elif "放量" in prompt:
            rules.append({"field": "volume_ratio", "op": ">=", "value": 1.2})
        if "口袋支点" in prompt:
            rules.append({"field": "pocket_pivot", "op": "==", "value": 1})
        if "筹码集中" in prompt:
            rules.append({"field": "chip_conc90", "op": "<=", "value": 16.0})

        # 提取常见数值阈值（成交额、RSI、RPS、换手率、市盈率、市净率、市值、涨幅、回撤、量比）
        if m := re.search(r"rps\s*60[^\d]{0,4}(\d+(?:\.\d+)?)", prompt, re.IGNORECASE):
            rules.append({"field": "rps60", "op": ">=", "value": float(m.group(1))})
        elif m := re.search(r"rps(?:\s*20)?[^\d]{0,4}(\d+(?:\.\d+)?)", prompt, re.IGNORECASE):
            rules.append({"field": "rps20", "op": ">=", "value": float(m.group(1))})
        if m := re.search(
            r"(?:(5|20)日(?:平均|均))?换手率?\s*(不低于|不少于|至少|大于等于|大于|高于|超过|不高于|不超过|至多|小于等于|小于|低于|>=|<=|>|<|≥|≤)\s*(\d+(?:\.\d+)?)",
            prompt,
        ):
            period, relation, threshold = m.groups()
            if relation in ("大于", "高于", "超过", ">"):
                op = ">"
            elif relation in ("小于", "低于", "<"):
                op = "<"
            elif relation in ("不高于", "不超过", "至多", "小于等于", "<=", "≤"):
                op = "<="
            else:
                op = ">="
            field = f"turnover_ma{period}" if period else "turnover_rate"
            rules.append({"field": field, "op": op, "value": float(threshold)})
        if m := re.search(r"(?:pe|市盈率)[小于低于<=]+(\d+(?:\.\d+)?)", prompt, re.IGNORECASE):
            rules.append({"field": "pe_ttm", "op": ">", "value": 0})
            rules.append({"field": "pe_ttm", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"(?:pb|市净率)[小于低于<=]+(\d+(?:\.\d+)?)", prompt, re.IGNORECASE):
            rules.append({"field": "pb", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"市值[大于超过>=]+(\d+(?:\.\d+)?)\s*亿", prompt):
            rules.append({"field": "total_mv_yi", "op": ">=", "value": float(m.group(1))})
        elif m := re.search(r"市值[小于低于<=]+(\d+(?:\.\d+)?)\s*亿", prompt):
            rules.append({"field": "total_mv_yi", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"成交额[大于超过>=至少]+(\d+(?:\.\d+)?)\s*亿", prompt):
            rules.append({"field": "amount_yi", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"量比[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "volume_ratio", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"rsi[^\d]{0,4}(\d+(?:\.\d+)?)\s*[到至\-~]\s*(\d+(?:\.\d+)?)", prompt, re.IGNORECASE):
            rules.append({"field": "rsi14", "op": ">=", "value": float(m.group(1))})
            rules.append({"field": "rsi14", "op": "<=", "value": float(m.group(2))})
        elif m := re.search(r"rsi[小于低于<=]+(\d+(?:\.\d+)?)", prompt, re.IGNORECASE):
            rules.append({"field": "rsi14", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"涨幅[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "pct_chg", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"回撤[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "drawdown_60d", "op": "<=", "value": -abs(float(m.group(1)))})

        if not rules:
            raise ValueError("未识别到可执行的选股条件，请明确指标、比较关系和阈值。")

        clean_title = re.sub(r"^(?:请帮我|帮我|筛选|找出|选出|寻找|查找)+", "", prompt.strip()).strip()
        if len(clean_title) > 26:
            clean_title = clean_title[:25].rstrip("、，, ；;") + "…"
        return {
            "name": clean_title or "自然语言选股策略",
            "explanation": f"已通过量化语法编译器解析为 {len(rules)} 条透明可编辑因子规则（逻辑：{logic}），可在下方微调后一键扫描与历史验证。",
            "dsl": {"logic": logic, "rules": rules},
            "parser_mode": "rule_compiler",
        }
