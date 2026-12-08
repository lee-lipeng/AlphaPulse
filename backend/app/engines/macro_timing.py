"""大盘宏观择时、全球跨市场映射、股债性价比 (ERP) 与期指基差/股债跷跷板引擎（OPT-07 & OPT-08）。

核心能力（100% 免费真实数据源，零硬编码假数据）：
1. OPT-07 隔夜外盘与跨市场映射：
   - 并发采集恒生指数、恒生科技、纳斯达克、标普500、道琼斯、离岸人民币(USD/CNH) 等实时快照，输出开盘风险偏好映射提示；
2. OPT-07 中长期股债性价比（ERP = 1/PE_HS300 - Y_CN10Y）：
   - 对接 `ak.bond_zh_us_yield_em` 获取中债 10 年期与美债 10 年期真实国债收益率序列，结合沪深300估值计算当前 ERP 及近 5 年分位水位；
3. OPT-08 股指期货升贴水基差（IF / IH / IC / IM）与国债跷跷板监测：
   - 拉取中金所四大期指当月连续合约实时价对比对应现货指数，核算升贴水点位与年化基差率（重点预警 IM 中证1000 深度贴水异动）；
   - 结合 30 年国债 ETF (`511090.SH`) 与 10 年国债 ETF (`511260.SH`) 实时涨跌识别日内「股债跷跷板」资金流向。
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import GLOBAL_V8_LOCK, shared_http_pool
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

GLOBAL_TENCENT_CODES: list[tuple[str, str, str]] = [
    ("hkHSI", "恒生指数", "港股宽基"),
    ("hkHSTECH", "恒生科技", "港股科技"),
    ("usIXIC", "纳斯达克", "美股科技"),
    ("usINX", "标普500", "美股宽基"),
    ("usDJI", "道琼斯", "美股蓝筹"),
    ("whUSDCNH", "离岸人民币", "汇率锚"),
]

# FIX-07 & DATA-FIX-04：新浪免密期货锚点（A50 / 黄金 / 原油 / 伦铜）；金龙与费半改走东财 fltt=2 精确指数通道
GLOBAL_SINA_CODES: list[tuple[str, str, str, str]] = [
    ("hf_CHA50CFD", "富时中国A50", "A50期指", "hf"),
    ("hf_GC", "COMEX黄金", "大宗商品", "hf"),
    ("hf_CL", "WTI原油", "大宗商品", "hf"),
    ("hf_CAD", "LME伦铜", "大宗商品", "hf"),
]

GLOBAL_EM_INDEX_CODES: list[tuple[str, str, str, str, float]] = [
    ("100.HXC", "100.HXC", "纳斯达克金龙", "中概金龙", 1000.0),
    ("100.SOX", "100.SOX", "费城半导体", "海外半导体", 1000.0),
]

FUTURES_BENCHMARKS: list[tuple[str, str, str, str]] = [
    ("IF0", "沪深300期指", "000300.SH", "大盘权重对冲"),
    ("IH0", "上证50期指", "510050.SH", "超大盘蓝筹"),
    ("IC0", "中证500期指", "000905.SH", "中盘成长对冲"),
    ("IM0", "中证1000期指", "000852.SH", "小盘雪球/量化对冲"),
]


def _third_friday_settlement(year: int, month: int) -> date:
    """计算中金所指定年月的合约最后交易日（当月第三个周五，遇法定节假日顺延至下一交易日）。"""
    first_day = date(year, month, 1)
    # weekday(): Monday=0 ... Friday=4
    days_to_first_friday = (4 - first_day.weekday()) % 7
    third_friday = first_day + timedelta(days=days_to_first_friday + 14)
    settle = third_friday
    for _ in range(15):
        if trading_calendar.is_trading_day(settle):
            return settle
        settle += timedelta(days=1)
    return settle


def _days_to_cffex_settlement(
    today: date, *, roll_delivery_week: bool = False
) -> tuple[date, int]:
    """计算中金所股指期货交割日与剩余自然天数（FIX-07 & W1-14）。

    当 `roll_delivery_week=True`（适用于新浪 nf_IF0/IH0/IC0/IM0 主力连续合约）且距当月第 3 个周五
    <= 2 天或已过交割日时，主力持仓已移仓切换至下月合约，自动顺延至下月第 3 个周五，
    避免 0~2 天剩余天数将年化基差放大百倍畸变。
    """
    settle = _third_friday_settlement(today.year, today.month)
    should_roll = (settle - today).days <= 2 if roll_delivery_week else today > settle
    if should_roll:
        next_year = today.year + (1 if today.month == 12 else 0)
        next_month = 1 if today.month == 12 else today.month + 1
        settle = _third_friday_settlement(next_year, next_month)
    remaining = max(0, (settle - today).days)
    return settle, remaining


class MacroTimingEngine:
    """宏观外盘、股债性价比 ERP、期指升贴水基差与股债跷跷板引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        cache: MemoryTTLCache,
    ) -> None:
        self._router = router
        self._lake = lake
        self._cache = cache
        self._erp_lock = asyncio.Lock()

    async def get_macro_overview(self) -> dict[str, Any]:
        """汇总外盘映射、股债性价比 ERP、四大期指基差与股债跷跷板全景（OPT-07 & OPT-08）。"""
        cached = await self._cache.get("macro:overview_v2")
        if cached is not None:
            return cached

        spot_syms = ["000001.SH", "000300.SH", "000905.SH", "000852.SH", "510300.SH", "511090.SH", "511260.SH"]
        global_task = self._fetch_global_anchors()
        spot_task = self._router.fetch_spot_quotes(spot_syms)
        erp_task = self._compute_erp_valuation()
        futures_task = self._fetch_index_futures_sina()

        global_items, spot_res, erp_data, fut_map = await asyncio.gather(
            global_task, spot_task, erp_task, futures_task, return_exceptions=True
        )

        g_list = global_items if isinstance(global_items, list) else []
        quotes = spot_res[0] if isinstance(spot_res, tuple) else []
        q_map = {q.symbol: q for q in quotes}
        erp_info = erp_data if isinstance(erp_data, dict) else {"data_status": "unavailable"}
        f_dict = fut_map if isinstance(fut_map, dict) else {}

        # 1. 生成外盘与汇率联动映射提示
        mapping_hints: list[str] = []
        a50 = next((x for x in g_list if x["code"] == "hf_CHA50CFD"), None)
        hxc = next((x for x in g_list if x["code"] in ("gb_hxc", "100.HXC")), None)
        sox = next((x for x in g_list if x["code"] in ("gb_sox", "100.SOX")), None)
        hstech = next((x for x in g_list if x["code"] == "hkHSTECH"), None)
        nasdaq = next((x for x in g_list if x["code"] == "usIXIC"), None)
        cnh = next((x for x in g_list if x["code"] == "whUSDCNH"), None)
        if a50 and abs(a50["pct_chg"]) >= 0.45:
            tone = "偏暖高开预期" if a50["pct_chg"] > 0 else "承压低开预期"
            mapping_hints.append(f"富时中国 A50 期指 {a50['pct_chg']:+.2f}%，权重蓝筹呈现{tone}")
        if hxc and abs(hxc["pct_chg"]) >= 1.2:
            tone = "外资对中概风险偏好回暖，利好恒生科技与成长主线" if hxc["pct_chg"] > 0 else "中概承压，开盘警惕成长主线情绪扰动"
            mapping_hints.append(f"纳斯达克中国金龙指数 {hxc['pct_chg']:+.2f}%，{tone}")
        if sox and abs(sox["pct_chg"]) >= 1.5:
            tone = "利好 A 股半导体设备、光模块与算力硬件映射" if sox["pct_chg"] > 0 else "半导体海外映射链宜防高开低走或获利兑现"
            mapping_hints.append(f"费城半导体指数 {sox['pct_chg']:+.2f}%，{tone}")
        if hstech and hstech["pct_chg"] >= 1.2:
            mapping_hints.append(f"恒生科技走强 ({hstech['pct_chg']:+.2f}%)，港A科技互联网与AI应用风险偏好获正反馈")
        elif hstech and hstech["pct_chg"] <= -1.2:
            mapping_hints.append(f"恒生科技承压 ({hstech['pct_chg']:+.2f}%)，警惕高弹性成长赛道开盘情绪受抑")
        if nasdaq and abs(nasdaq["pct_chg"]) >= 1.0:
            dir_txt = "显著收涨，利好光模块/算力硬件映射" if nasdaq["pct_chg"] > 0 else "回调明显，海外映射链宜防高开兑现"
            mapping_hints.append(f"隔夜纳指 {nasdaq['pct_chg']:+.2f}% {dir_txt}")
        if cnh and cnh["pct_chg"] <= -0.20:
            mapping_hints.append(f"离岸人民币升值 ({cnh['price']:.4f}, {cnh['pct_chg']:+.2f}%)，利于核心资产与外资回流")
        elif cnh and cnh["pct_chg"] >= 0.25:
            mapping_hints.append(f"离岸人民币贬值波动 ({cnh['price']:.4f}, {cnh['pct_chg']:+.2f}%)，大盘权重估值暂受汇率约束")
        if not mapping_hints:
            mapping_hints.append("隔夜外盘与离岸汇率整体平稳，今日盘面主要由内部量能与结构主线主导")

        # 2. 核算 IF / IH / IC / IM 期指升贴水基差（OPT-08 & FIX-07 精确第三个周五交割日）
        ih_spot_quotes, _ = await self._router.fetch_spot_quotes(["000016.SH"])
        if ih_spot_quotes:
            q_map["000016.SH"] = ih_spot_quotes[0]

        today_cn = datetime.now(CN_TZ).date()
        cur_month_settle = _third_friday_settlement(today_cn.year, today_cn.month)
        is_roll_window = 0 <= (cur_month_settle - today_cn).days <= 2
        settle_date, remaining_days = _days_to_cffex_settlement(today_cn, roll_delivery_week=True)
        eff_days = max(5, remaining_days)

        basis_rows: list[dict[str, Any]] = []
        im_warning = ""
        spot_lookup = {
            "IF0": "000300.SH",
            "IH0": "000016.SH",
            "IC0": "000905.SH",
            "IM0": "000852.SH",
        }
        for f_code, f_name, _, role_desc in FUTURES_BENCHMARKS:
            s_sym = spot_lookup[f_code]
            sq = q_map.get(s_sym)
            f_px = f_dict.get(f_code, 0.0)
            if sq and sq.price > 0 and f_px > 0:
                basis_pts = round(f_px - sq.price, 2)
                basis_pct = round(basis_pts / sq.price * 100.0, 2)
                ann_basis_pct = round(basis_pct * (365.0 / eff_days), 2)
                base_status = (
                    "升水(偏多)"
                    if basis_pts > 2.0
                    else "深度贴水"
                    if ann_basis_pct <= -8.0
                    else "温和贴水"
                    if basis_pts < -2.0
                    else "平水附近"
                )
                status_tag = (
                    f"{base_status}·交割周移仓窗口"
                    if is_roll_window or remaining_days <= 2
                    else base_status
                )
                if f_code == "IM0" and ann_basis_pct <= -10.0:
                    im_warning = (
                        f"IM 中证1000 期指年化贴水达 {ann_basis_pct:.1f}%（距交割日 {settle_date.isoformat()} 剩 {remaining_days} 天），"
                        "量化中性对冲盘折价较深，注意中小微盘波动放大"
                    )
                basis_rows.append(
                    {
                        "contract": f_code,
                        "name": f_name,
                        "spot_symbol": s_sym,
                        "spot_price": round(sq.price, 2),
                        "futures_price": round(f_px, 2),
                        "basis_points": basis_pts,
                        "basis_pct": basis_pct,
                        "annualized_basis_pct": ann_basis_pct,
                        "settlement_date": settle_date.isoformat(),
                        "remaining_days": remaining_days,
                        "status": status_tag,
                        "role": role_desc,
                    }
                )

        # 3. 股债跷跷板实时状态判定（OPT-08：上证/沪深300 vs 30年国债ETF/10年国债ETF）
        sh_pct = q_map["000001.SH"].pct_chg if "000001.SH" in q_map else 0.0
        tl30_q = q_map.get("511090.SH")
        t10_q = q_map.get("511260.SH")
        bond_pct = tl30_q.pct_chg if tl30_q else (t10_q.pct_chg if t10_q else 0.0)

        if sh_pct >= 0.25 and bond_pct <= -0.10:
            seesaw_regime = "股强债弱（风险偏好回升，资金由债入股）"
        elif sh_pct <= -0.25 and bond_pct >= 0.10:
            seesaw_regime = "债强股弱（避险情绪升温，防御与红利占优）"
        elif sh_pct > 0.15 and bond_pct > 0.08:
            seesaw_regime = "股债双强（流动性预期宽裕驱动）"
        elif sh_pct < -0.15 and bond_pct < -0.08:
            seesaw_regime = "股债同跌（警惕短期资金面收敛）"
        else:
            seesaw_regime = "股债均衡震荡（无明显跨资产单边挤出）"

        payload = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "data_status": "live" if (g_list or basis_rows) else "partial",
            "global_anchors": g_list,
            "mapping_hints": mapping_hints,
            "erp": erp_info,
            "futures_basis": basis_rows,
            "im_basis_warning": im_warning,
            "stock_bond_seesaw": {
                "regime": seesaw_regime,
                "sh_index_pct": round(sh_pct, 2),
                "bond_30y_etf_price": round(tl30_q.price, 3) if tl30_q else None,
                "bond_30y_etf_pct": round(tl30_q.pct_chg, 2) if tl30_q else None,
                "bond_10y_etf_pct": round(t10_q.pct_chg, 2) if t10_q else None,
            },
        }
        await self._cache.set("macro:overview_v2", payload, ttl_seconds=45.0)
        return payload

    async def get_futures_basis_fast(self) -> dict[str, Any]:
        """盘中高频极速通道（~150ms）：仅拉取 IF0/IH0/IC0/IM0 基差，绕开慢速 5 年国债/PE 序列，供盘中总闸门复用。"""
        cached_ov = await self._cache.get("macro:overview_v2")
        if cached_ov is not None:
            return {"futures_basis": cached_ov.get("futures_basis") or []}

        cached_fast = await self._cache.get("macro:futures_basis_fast")
        if cached_fast is not None:
            return cached_fast

        spot_syms = ["000300.SH", "000016.SH", "000905.SH", "000852.SH"]
        spot_res, fut_map = await asyncio.gather(
            self._router.fetch_spot_quotes(spot_syms),
            self._fetch_index_futures_sina(),
            return_exceptions=True,
        )
        quotes = spot_res[0] if isinstance(spot_res, tuple) else []
        q_map = {q.symbol: q for q in quotes}
        f_dict = fut_map if isinstance(fut_map, dict) else {}

        today_cn = datetime.now(CN_TZ).date()
        settle_date, remaining_days = _days_to_cffex_settlement(today_cn, roll_delivery_week=True)
        eff_days = max(5, remaining_days)
        spot_lookup = {
            "IF0": "000300.SH",
            "IH0": "000016.SH",
            "IC0": "000905.SH",
            "IM0": "000852.SH",
        }
        basis_rows: list[dict[str, Any]] = []
        for f_code, f_name, _, role_desc in FUTURES_BENCHMARKS:
            s_sym = spot_lookup[f_code]
            sq = q_map.get(s_sym)
            f_px = f_dict.get(f_code, 0.0)
            if sq and sq.price > 0 and f_px > 0:
                basis_pts = round(f_px - sq.price, 2)
                basis_pct = round(basis_pts / sq.price * 100.0, 2)
                ann_basis_pct = round(basis_pct * (365.0 / eff_days), 2)
                basis_rows.append(
                    {
                        "contract": f_code,
                        "name": f_name,
                        "spot_symbol": s_sym,
                        "spot_price": round(sq.price, 2),
                        "futures_price": round(f_px, 2),
                        "basis_points": basis_pts,
                        "basis_pct": basis_pct,
                        "annualized_basis_pct": ann_basis_pct,
                        "settlement_date": settle_date.isoformat(),
                        "remaining_days": remaining_days,
                        "role": role_desc,
                    }
                )
        out = {"futures_basis": basis_rows}
        await self._cache.set("macro:futures_basis_fast", out, ttl_seconds=15.0)
        return out

    async def _fetch_global_anchors(self) -> list[dict[str, Any]]:
        """并发通过腾讯 + 新浪 + 东财免密接口秒级拉取全球跨市场锚点（FIX-07）。"""
        client = shared_http_pool.get_client()

        async def _pull_tencent() -> list[dict[str, Any]]:
            codes = ",".join(c for c, _, _ in GLOBAL_TENCENT_CODES)
            meta_map = {c: (name, cat) for c, name, cat in GLOBAL_TENCENT_CODES}
            out: list[dict[str, Any]] = []
            try:
                resp = await client.get(
                    f"https://qt.gtimg.cn/q={codes}",
                    headers={"Referer": "https://gu.qq.com/"},
                    timeout=httpx.Timeout(3.5, connect=1.8),
                )
                resp.raise_for_status()
                text = resp.content.decode("gbk", errors="ignore")
                for line in text.strip().splitlines():
                    if "=" not in line or '"' not in line:
                        continue
                    lhs, rhs = line.split("=", 1)
                    raw_code = lhs.replace("v_", "").strip()
                    if raw_code not in meta_map:
                        continue
                    parts = rhs.strip().strip(";").strip('"').split("~")
                    if len(parts) < 33:
                        continue
                    px = _to_f(parts[3])
                    prev = _to_f(parts[4])
                    if px <= 0:
                        continue
                    pct = (
                        _to_f(parts[32])
                        if parts[32]
                        else (round((px - prev) / prev * 100.0, 2) if prev > 0 else 0.0)
                    )
                    name, cat = meta_map[raw_code]
                    out.append(
                        {
                            "code": raw_code,
                            "name": name,
                            "category": cat,
                            "price": round(px, 4 if raw_code == "whUSDCNH" else 2),
                            "pct_chg": round(pct, 2),
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取腾讯外盘快照跳过: {exc}")
            return out

        async def _pull_sina_and_em() -> list[dict[str, Any]]:
            s_codes = ",".join(c for c, _, _, _ in GLOBAL_SINA_CODES)
            s_meta = {c: (name, cat, kind) for c, name, cat, kind in GLOBAL_SINA_CODES}
            found: dict[str, dict[str, Any]] = {}
            try:
                resp = await client.get(
                    f"https://hq.sinajs.cn/list={s_codes}",
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(3.2, connect=1.8),
                )
                if resp.status_code == 200:
                    text = resp.content.decode("gbk", errors="ignore")
                    for line in text.strip().splitlines():
                        if "=" not in line or '"' not in line:
                            continue
                        lhs, rhs = line.split("=", 1)
                        raw_code = lhs.split("hq_str_")[-1].strip()
                        if raw_code not in s_meta:
                            continue
                        seg = rhs.strip().strip(";").strip('"').split(",")
                        name, cat, kind = s_meta[raw_code]
                        if kind == "hf" and len(seg) >= 8:
                            px = _to_f(seg[0])
                            prev = _to_f(seg[7])
                            if px <= 0:
                                continue
                            pct = round((px - prev) / prev * 100.0, 2) if prev > 0 else _to_f(seg[1])
                            found[raw_code] = {
                                "code": raw_code,
                                "name": name,
                                "category": cat,
                                "price": round(px, 2),
                                "pct_chg": round(pct, 2),
                            }
                        elif kind == "gb" and len(seg) >= 3:
                            px = _to_f(seg[1])
                            pct = _to_f(seg[2])
                            if px <= 0:
                                continue
                            found[raw_code] = {
                                "code": raw_code,
                                "name": name,
                                "category": cat,
                                "price": round(px, 2),
                                "pct_chg": round(pct, 2),
                            }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取新浪外盘扩展锚点跳过: {exc}")

            # DATA-FIX-04 & V3.1：多源冗余拉取纳斯达克金龙(251.HXC / gb_$hxc)与费城半导体(124.SOX / gb_$sox)，严格校验点数 >= 1000
            try:
                resp_idx = await client.get(
                    "https://hq.sinajs.cn/list=gb_$hxc,gb_$sox",
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(2.8, connect=1.5),
                )
                if resp_idx.status_code == 200:
                    txt_idx = resp_idx.content.decode("gbk", errors="ignore")
                    sina_idx_meta = {
                        "gb_$hxc": ("100.HXC", "纳斯达克金龙", "中概金龙", 1000.0),
                        "gb_$sox": ("100.SOX", "费城半导体", "海外半导体", 1000.0),
                    }
                    for line in txt_idx.strip().splitlines():
                        if "=" not in line or '"' not in line:
                            continue
                        lhs, rhs = line.split("=", 1)
                        raw_k = lhs.split("hq_str_")[-1].strip().lower()
                        if raw_k not in sina_idx_meta:
                            continue
                        seg = rhs.strip().strip(";").strip('"').split(",")
                        if len(seg) >= 3:
                            out_code, label, cat, min_pts = sina_idx_meta[raw_k]
                            px = _to_f(seg[1])
                            pct = _to_f(seg[2])
                            if px >= min_pts:
                                found[out_code] = {
                                    "code": out_code,
                                    "name": label,
                                    "category": cat,
                                    "price": round(px, 2),
                                    "pct_chg": round(pct, 2),
                                }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"新浪美股指数锚点($hxc/$sox)跳过: {exc}")

            # 东财多子域名与正确的全球指数市场前缀回退（金龙=251.HXC/100.HXC，费半=124.SOX/100.SOX）
            em_candidates: list[tuple[tuple[str, ...], str, str, str, float]] = [
                (("251.HXC", "100.HXC"), "100.HXC", "纳斯达克金龙", "中概金龙", 1000.0),
                (("124.SOX", "100.SOX"), "100.SOX", "费城半导体", "海外半导体", 1000.0),
            ]
            missing_targets = [c for c in em_candidates if c[1] not in found]
            if missing_targets:
                all_secids = ",".join(sid for c in missing_targets for sid in c[0])
                code_to_meta = {
                    sid.split(".")[1].upper(): (c[1], c[2], c[3], c[4])
                    for c in missing_targets
                    for sid in c[0]
                }
                for q_host in ("http://82.push2.eastmoney.com", "https://push2delay.eastmoney.com"):
                    try:
                        resp_e = await client.get(
                            f"{q_host}/api/qt/ulist.np/get",
                            params={
                                "fltt": "2",
                                "invt": "2",
                                "np": "1",
                                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                                "secids": all_secids,
                                "fields": "f12,f14,f2,f3,f18",
                            },
                            headers={"Referer": "https://quote.eastmoney.com/", "Connection": "close"},
                            timeout=httpx.Timeout(2.8, connect=1.5),
                        )
                        if resp_e.status_code == 200:
                            diff = ((resp_e.json().get("data") or {}).get("diff")) or []
                            for row in diff:
                                if not isinstance(row, dict):
                                    continue
                                c_em = str(row.get("f12") or "").upper()
                                meta_info = code_to_meta.get(c_em)
                                if not meta_info or meta_info[0] in found:
                                    continue
                                px = _to_f(row.get("f2")) or _to_f(row.get("f18"))
                                pct = _to_f(row.get("f3"))
                                if px >= meta_info[3]:
                                    found[meta_info[0]] = {
                                        "code": meta_info[0],
                                        "name": meta_info[1],
                                        "category": meta_info[2],
                                        "price": round(px, 2),
                                        "pct_chg": round(pct, 2),
                                    }
                        if all(c[1] in found for c in missing_targets):
                            break
                    except Exception:  # noqa: BLE001
                        continue

            still_missing = [c for c in em_candidates if c[1] not in found]
            if still_missing:
                async def _pull_em_kline_fb(cand: tuple[tuple[str, ...], str, str, str, float]) -> None:
                    secid_tuple, out_code, label, cat, min_pts = cand
                    for sid in secid_tuple:
                        for host in ("http://61.push2his.eastmoney.com", "http://push2his.eastmoney.com"):
                            try:
                                rk = await client.get(
                                    f"{host}/api/qt/stock/kline/get",
                                    params={
                                        "secid": sid,
                                        "klt": "101",
                                        "fqt": "1",
                                        "lmt": "3",
                                        "end": "20500101",
                                        "ut": "7eea3edcaed734bea9cbfc24409ed989",
                                        "fields1": "f1,f2,f3",
                                        "fields2": "f51,f52,f53,f54,f55,f59",
                                    },
                                    headers={"Referer": "https://quote.eastmoney.com/", "Connection": "close"},
                                    timeout=httpx.Timeout(2.6, connect=1.4),
                                )
                                if rk.status_code != 200:
                                    continue
                                klines = ((rk.json().get("data") or {}).get("klines")) or []
                                if not klines:
                                    continue
                                seg = str(klines[-1]).split(",")
                                if len(seg) >= 6:
                                    px = _to_f(seg[2])
                                    pct = _to_f(seg[5])
                                    if px >= min_pts:
                                        found[out_code] = {
                                            "code": out_code,
                                            "name": label,
                                            "category": cat,
                                            "price": round(px, 2),
                                            "pct_chg": round(pct, 2),
                                        }
                                        return
                            except Exception:  # noqa: BLE001
                                continue

                await asyncio.gather(*[_pull_em_kline_fb(c) for c in still_missing])

            ordered: list[dict[str, Any]] = []
            for code_key in [
                "hf_CHA50CFD",
                "100.HXC",
                "100.SOX",
                "hf_GC",
                "hf_CL",
                "hf_CAD",
            ]:
                if code_key in found:
                    ordered.append(found[code_key])
            return ordered

        t_items, s_items = await asyncio.gather(_pull_tencent(), _pull_sina_and_em())
        # A50 置顶，其次港美股、金龙、半导体、汇率与大宗商品
        a50_items = [x for x in s_items if x["code"] == "hf_CHA50CFD"]
        other_s = [x for x in s_items if x["code"] != "hf_CHA50CFD"]
        return a50_items + t_items + other_s

    async def _fetch_index_futures_sina(self) -> dict[str, float]:
        """获取中金所四大期指（IF0 / IH0 / IC0 / IM0）实时价格（OPT-08）。"""
        cached = await self._cache.get("macro:cffex_futures")
        if cached is not None:
            return cached

        # 优先走新浪财经期货连续接口 `nf_IF0,nf_IH0,nf_IC0,nf_IM0`，毫秒级无阻塞
        out: dict[str, float] = {}
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                "https://hq.sinajs.cn/list=nf_IF0,nf_IH0,nf_IC0,nf_IM0",
                headers={"Referer": "https://finance.sina.com.cn"},
                timeout=httpx.Timeout(3.2, connect=1.8),
            )
            if resp.status_code == 200:
                txt = resp.content.decode("gbk", errors="ignore")
                for line in txt.strip().splitlines():
                    if "=" not in line or '"' not in line:
                        continue
                    lhs, rhs = line.split("=", 1)
                    f_code = lhs.split("nf_")[-1].strip()
                    seg = rhs.strip().strip(";").strip('"').split(",")
                    # 中金所股指期货行情串第 4 列 (index 3) 为最新成交价
                    if len(seg) > 3 and _to_f(seg[3]) > 100:
                        out[f_code] = _to_f(seg[3])
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取中金所股指期货连续行情跳过: {exc}")

        if out:
            await self._cache.set("macro:cffex_futures", out, ttl_seconds=15.0)
        return out

    async def _compute_erp_valuation(self) -> dict[str, Any]:
        """结合中债 10 年期国债收益率与沪深300真实滚动 PE_TTM 核算 5 年 ERP 分位（OPT-07 & FIX-07）。"""
        cached = await self._cache.get("macro:erp_valuation_v2")
        if cached is not None:
            return cached

        # 单飞并发锁：避免多请求并发穿透慢速外网与 V8 引擎
        async with self._erp_lock:
            cached = await self._cache.get("macro:erp_valuation_v2")
            if cached is not None:
                return cached

            lake_hist = self._lake.get_macro_pe_history(limit=1300)
            latest_lake_dt = str(lake_hist[-1]["trade_date"])[:10] if lake_hist else ""
            valid_erp_cnt = sum(1 for r in lake_hist if r.get("erp_pct") is not None)
            fresh_cutoff = (date.today() - timedelta(days=5)).isoformat()
            need_remote = not (latest_lake_dt >= fresh_cutoff and valid_erp_cnt >= 30)

            sync_res: dict[str, Any] = {}
            if need_remote:
                # 若本地已有较完整历史底座则仅增量拉取近 90 天；冷启动拉满 5 年历史中债收益率（失败安全降级 365 天）
                is_incremental = valid_erp_cnt >= 250
                bond_lookback_days = 90 if is_incremental else (365 * 5 + 30)

                def _sync_bond_and_pe() -> dict[str, Any]:
                    import akshare as ak

                    bond_by_dt: dict[str, tuple[float, float]] = {}
                    cn10y_local = 0.0
                    us10y_local = 0.0
                    as_of_local = ""
                    lookback_attempts = (
                        [bond_lookback_days]
                        if is_incremental
                        else [bond_lookback_days, 365]
                    )
                    for lb_days in lookback_attempts:
                        start_s = (date.today() - timedelta(days=lb_days)).strftime("%Y%m%d")
                        try:
                            df = ak.bond_zh_us_yield_em(start_date=start_s)
                            if df is not None and not df.empty:
                                cn_col = "中国国债收益率10年"
                                us_col = "美国国债收益率10年"
                                valid = df.dropna(subset=[cn_col])
                                if not valid.empty:
                                    for r in valid.to_dict(orient="records"):
                                        d_s = str(r.get("日期") or "")[:10]
                                        c_v = _to_f(r.get(cn_col))
                                        u_v = _to_f(r.get(us_col))
                                        if d_s and c_v > 0:
                                            bond_by_dt[d_s] = (c_v, u_v)
                                    last_row = valid.iloc[-1]
                                    cn10y_local = _to_f(last_row.get(cn_col))
                                    us10y_local = _to_f(last_row.get(us_col))
                                    as_of_local = str(last_row.get("日期") or "")[:10]
                                    break
                        except Exception as exc:  # noqa: BLE001
                            logger.debug(f"拉取中美国债收益率({lb_days}天)跳过: {exc}")

                    # FIX-07：废除硬编码 EPS=312，接入真实沪深300滚动 PE_TTM 序列（受全局 V8 锁保护防多线程崩溃）
                    pe_by_dt_local: dict[str, float] = {}
                    try:
                        with GLOBAL_V8_LOCK:
                            df_pe = ak.stock_index_pe_lg(symbol="沪深300")
                        if df_pe is not None and not df_pe.empty:
                            cutoff_str = (date.today() - timedelta(days=365 * 5 + 30)).isoformat()
                            for r in df_pe.to_dict(orient="records"):
                                d_s = str(r.get("日期") or "")[:10]
                                pe_v = _to_f(
                                    r.get("滚动市盈率") or r.get("市盈率") or r.get("静态市盈率")
                                )
                                if d_s >= cutoff_str and 3.0 < pe_v < 80.0:
                                    pe_by_dt_local[d_s] = pe_v
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"拉取乐咕沪深300真实 PE_TTM 跳过: {exc}")

                    return {
                        "cn10y": cn10y_local,
                        "us10y": us10y_local,
                        "as_of": as_of_local,
                        "bond_by_dt": bond_by_dt,
                        "pe_by_dt": pe_by_dt_local,
                    }

                try:
                    sync_timeout = 10.0 if is_incremental else 15.0
                    sync_res = await asyncio.wait_for(
                        asyncio.to_thread(_sync_bond_and_pe), timeout=sync_timeout
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"同步中债与沪深300真实PE超时: {exc}")
                    sync_res = {}

            bond_by_dt: dict[str, tuple[float, float]] = sync_res.get("bond_by_dt") or {}
            pe_by_dt: dict[str, float] = sync_res.get("pe_by_dt") or {}
            cn10y = float(sync_res.get("cn10y") or 0.0)
            us10y = float(sync_res.get("us10y") or 0.0)
            as_of_dt = str(sync_res.get("as_of") or "")

            # 将真实 (trade_date, cn10y_yield, hs300_pe, erp_pct) 增量持久化至 DuckDB macro_market_daily
            # W1-05：严格仅对 bond_by_dt 覆盖起始日及之后日期做前向填充（ffill），严禁用未来今日值 cn10y 倒填前 4 年历史
            if pe_by_dt:
                existing_valid_dts = {
                    str(r["trade_date"])[:10]
                    for r in lake_hist
                    if r.get("cn10y_yield") is not None and r.get("erp_pct") is not None
                }
                upsert_rows: list[dict[str, Any]] = []
                sorted_bond_dts = sorted(bond_by_dt.keys())
                first_bond_dt = sorted_bond_dts[0] if sorted_bond_dts else ""
                bond_cursor = 0
                last_y: float | None = None
                for d_s in sorted(pe_by_dt.keys()):
                    pe_val = pe_by_dt[d_s]
                    while bond_cursor < len(sorted_bond_dts) and sorted_bond_dts[bond_cursor] <= d_s:
                        last_y = bond_by_dt[sorted_bond_dts[bond_cursor]][0]
                        bond_cursor += 1
                    if first_bond_dt and d_s >= first_bond_dt and last_y is not None and last_y > 0:
                        y_val: float | None = last_y
                    else:
                        # 增量同步时保留库内既有已核验历史国债/ERP 行，不被 NULL 覆盖
                        if valid_erp_cnt >= 250 and d_s in existing_valid_dts:
                            continue
                        y_val = None
                    erp_val = (
                        round((100.0 / pe_val) - y_val, 3)
                        if (y_val is not None and y_val > 0 and pe_val > 0)
                        else None
                    )
                    try:
                        dt_obj = date.fromisoformat(d_s)
                    except ValueError:
                        continue
                    upsert_rows.append(
                        {
                            "trade_date": dt_obj,
                            "cn10y_yield": round(y_val, 4) if (y_val is not None and y_val > 0) else None,
                            "hs300_pe": round(pe_val, 3),
                            "erp_pct": erp_val,
                        }
                    )
                if upsert_rows:
                    try:
                        self._lake.upsert_macro_market_daily(upsert_rows)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"缓存沪深300真实 PE 至 DuckDB 跳过: {exc}")
                lake_hist = self._lake.get_macro_pe_history(limit=1300)

            # 合并 DuckDB 已落盘的历史真实 PE_TTM 序列作为离线/降级底座
            if not pe_by_dt and lake_hist:
                for row in lake_hist:
                    pe_v = float(row.get("hs300_pe") or 0.0)
                    if pe_v > 0:
                        pe_by_dt[str(row["trade_date"])[:10]] = pe_v
                    if row.get("cn10y_yield"):
                        cn10y = float(row["cn10y_yield"])
                        as_of_dt = str(row["trade_date"])[:10]

            if cn10y <= 0 or not pe_by_dt:
                unavail = {
                    "data_status": "unavailable",
                    "status_note": "沪深300真实滚动 PE 或中债 10Y 收益率暂不可用，不采用估算值替代",
                }
                # 失败短冷却 120s，避免每次并发请求重复阻塞超时
                await self._cache.set("macro:erp_valuation_v2", unavail, ttl_seconds=120.0)
                return unavail

            latest_pe_dt = max(pe_by_dt.keys())
            hs300_pe = round(pe_by_dt[latest_pe_dt], 2)
            earnings_yield_pct = 100.0 / hs300_pe
            erp_pct = round(earnings_yield_pct - cn10y, 2)

            hist_erps: list[float] = []
            if lake_hist:
                hist_erps = [
                    float(r["erp_pct"])
                    for r in lake_hist
                    if r.get("erp_pct") is not None
                ]
            if not hist_erps:
                sorted_bond_dts = sorted(bond_by_dt.keys())
                first_bond_dt = sorted_bond_dts[0] if sorted_bond_dts else ""
                bond_cursor = 0
                last_y_fb: float | None = None
                for d_s, pe_v in sorted(pe_by_dt.items()):
                    while bond_cursor < len(sorted_bond_dts) and sorted_bond_dts[bond_cursor] <= d_s:
                        last_y_fb = bond_by_dt[sorted_bond_dts[bond_cursor]][0]
                        bond_cursor += 1
                    if first_bond_dt and d_s >= first_bond_dt and last_y_fb is not None and last_y_fb > 0 and pe_v > 0:
                        hist_erps.append((100.0 / pe_v) - last_y_fb)

            below_cnt = sum(1 for v in hist_erps if v <= erp_pct)
            erp_pctile = round(below_cnt / max(1, len(hist_erps)) * 100.0, 1)

            if erp_pctile >= 80.0:
                regime = "战略左侧高赔率区（股票相对国债极具性价比）"
            elif erp_pctile >= 55.0:
                regime = "权益性价比偏优区（中线多头配置窗口）"
            elif erp_pctile >= 25.0:
                regime = "股债估值中性均衡区（重结构轻指数）"
            else:
                regime = "权益风险溢价偏低区（警惕中长期估值透支）"

            out = {
                "data_status": "live" if sync_res.get("pe_by_dt") else "cached",
                "as_of": as_of_dt or latest_pe_dt,
                "pe_as_of": latest_pe_dt,
                "cn10y_yield_pct": round(cn10y, 3),
                "us10y_yield_pct": round(us10y, 3) if us10y > 0 else None,
                "cn_us_spread_bp": round((cn10y - us10y) * 100.0, 1) if us10y > 0 else None,
                "hs300_pe": hs300_pe,
                "hs300_pe_ttm": hs300_pe,
                "erp_pct": erp_pct,
                "percentile_5y": erp_pctile,
                "erp_5y_percentile": erp_pctile,
                "regime": regime,
            }
            await self._cache.set("macro:erp_valuation_v2", out, ttl_seconds=1800.0)
            return out

    # =========================================================================
    # V4 跨市场「大盘五维顶底共振灯」（市场宽度 + 期权PCR/QVIX + 中金所机构 + 国家队ETF + 宏观ERP）
    # =========================================================================
    async def get_five_dim_cycle_resonance(
        self,
        *,
        options_engine: Any | None = None,
    ) -> dict[str, Any]:
        """聚合五大本地量化维度输出 0~100 市场周期温度计（0=极度冰点黄金坑，50=中性，100=过热顶背离）。"""
        cached = await self._cache.get("macro:five_dim_cycle_resonance")
        if cached is not None:
            return cached

        # 1. 市场宽度（MA20 占比 + NH-NL 差）
        breadth_hist = self._lake.get_market_breadth_history(limit=5)
        b_latest = breadth_hist[-1] if breadth_hist else None
        if b_latest:
            ma20_pct = float(b_latest.get("pct_above_ma20") or 50.0)
            nh_nl = int(b_latest.get("nh_nl_diff") or 0)
            temp_breadth = max(0.0, min(100.0, ma20_pct * 0.85 + max(0.0, min(100.0, 50.0 + nh_nl * 0.25)) * 0.15))
            b_detail = f"MA20宽度 {ma20_pct:.1f}% · 新高新低差 {nh_nl:+d} ({b_latest.get('trade_date')})"
            b_signal = "冰点极值" if ma20_pct <= 20.0 else ("过热拥挤" if ma20_pct >= 78.0 else "正常区间")
        else:
            ma20_pct = 50.0
            temp_breadth = 50.0
            b_detail = "本地市场宽度序列尚未落湖，暂按中性 50 估测"
            b_signal = "待同步"

        # 2. 期权情绪与恐慌温度（9 大股票期权持仓 PCR + QVIX）
        # PCR 越高（恐慌/卖沽护盘）→ 市场越冷（温度低）；PCR 越低（认购极度亢奋）→ 市场越热（温度高）
        opt_date, opt_rows = self._lake.get_option_daily_stats_by_date()
        if opt_rows:
            c_oi = sum(float(r.get("call_oi") or 0.0) for r in opt_rows)
            p_oi = sum(float(r.get("put_oi") or 0.0) for r in opt_rows)
            oi_pcr = round(p_oi / c_oi * 100.0, 2) if c_oi > 0 else 75.0
            qvix_vals = [float(r["qvix"]) for r in opt_rows if r.get("qvix")]
            avg_qvix = round(sum(qvix_vals) / len(qvix_vals), 2) if qvix_vals else None
            # oi_pcr 105% -> temp ~15; 75% -> 50; 48% -> ~85
            pcr_temp = max(0.0, min(100.0, 50.0 + (75.0 - oi_pcr) * 1.25))
            qvix_adj = -10.0 if (avg_qvix and avg_qvix >= 28.0) else (6.0 if (avg_qvix and avg_qvix <= 14.0) else 0.0)
            temp_option = max(0.0, min(100.0, pcr_temp + qvix_adj))
            opt_detail = (
                f"9大股票期权持仓PCR {oi_pcr:.1f}%"
                + (f" · 均QVIX {avg_qvix:.1f}" if avg_qvix is not None else "")
                + f" ({opt_date})"
            )
            opt_signal = "恐慌冰点/卖沽护盘" if oi_pcr >= 95.0 else ("认购亢奋过热" if oi_pcr <= 55.0 else "情绪均衡")
        else:
            oi_pcr = 75.0
            temp_option = 50.0
            opt_detail = "期权统计尚未落湖（可前往 /options 同步）"
            opt_signal = "待同步"

        # 3. 中金所机构多空风向（IF + IM 前 20 机构近 3 日净多空变动）
        if_hist = self._lake.get_cffex_net_history("IF", broker=None, limit=5)
        im_hist = self._lake.get_cffex_net_history("IM", broker=None, limit=5)
        if if_hist or im_hist:
            net_3d = sum(float(x.get("net_chg") or 0.0) for x in if_hist[-3:]) + sum(
                float(x.get("net_chg") or 0.0) for x in im_hist[-3:]
            )
            # 机构近3日大幅加空（net_3d < -5000）→ 过热/见顶风险升温（温度偏高警戒）；大幅减空加多（> +5000）→ 见底回暖（温度偏低机会）
            temp_cffex = max(0.0, min(100.0, 50.0 - net_3d / 200.0))
            cffex_detail = f"IF+IM 前20机构近3日净变动 {net_3d:+.0f} 手（正=加多/平空，负=加空对冲）"
            cffex_signal = "机构回补做多" if net_3d >= 3000 else ("机构大举加空预警" if net_3d <= -3000 else "多空均衡")
        else:
            net_3d = 0.0
            temp_cffex = 50.0
            cffex_detail = "中金所机构持仓尚未落湖"
            cffex_signal = "待同步"

        # 4. 国家队宽基 ETF 资金流（近 5 日 510300/510050/510500/159915 合并净申购亿元）
        etf_5d_flow_yi = 0.0
        etf_has_data = False
        for sym in ("510300.SH", "510050.SH", "510500.SH", "159915.SZ", "510310.SH"):
            hist = self._lake.get_etf_share_history(sym, limit=5, verified_only=True)
            if hist:
                etf_has_data = True
                etf_5d_flow_yi += sum(float(x.get("net_flow_yuan") or 0.0) for x in hist) / 1e8
        etf_5d_flow_yi = round(etf_5d_flow_yi, 2)
        if etf_has_data:
            # 国家队大额净申购（如 > +100亿）通常出现在左侧下跌托底期 → 温度偏低(左侧机会)；大幅净赎回 → 高位派发(温度偏高)
            temp_etf = max(0.0, min(100.0, 50.0 - etf_5d_flow_yi * 0.28))
            etf_detail = f"核心宽基ETF近5日合计净申赎 {etf_5d_flow_yi:+.1f} 亿元"
            etf_signal = "疑似托底护盘" if etf_5d_flow_yi >= 80.0 else ("高位减仓兑现" if etf_5d_flow_yi <= -80.0 else "平稳申赎")
        else:
            temp_etf = 50.0
            etf_detail = "宽基 ETF 官方份额尚未落湖"
            etf_signal = "待同步"

        # 5. 宏观股债性价比（ERP）与 IM 贴水率
        erp_hist = self._lake.get_macro_pe_history(limit=250)
        basis_fast: dict[str, Any] = {}
        if self._router is not None:
            try:
                basis_fast = await self.get_futures_basis_fast()
            except Exception:  # noqa: BLE001
                basis_fast = {}
        im_basis_row = next(
            (r for r in (basis_fast.get("futures_basis") or []) if r.get("contract") == "IM0"),
            None,
        )
        im_ann = float(im_basis_row["annualized_basis_pct"]) if im_basis_row else None
        if erp_hist:
            latest_erp = float(erp_hist[-1].get("erp_pct") or 5.0)
            hist_erps = [float(x["erp_pct"]) for x in erp_hist if x.get("erp_pct") is not None]
            erp_pctile = round(sum(1 for v in hist_erps if v <= latest_erp) / max(1, len(hist_erps)) * 100.0, 1)
            # ERP 分位越高（股票越便宜）→ 温度越低（左侧高赔率）
            temp_macro = max(0.0, min(100.0, 100.0 - erp_pctile))
            macro_detail = (
                f"股债ERP {latest_erp:.2f}% (分位 {erp_pctile:.0f}%)"
                + (f" · IM年化基差 {im_ann:+.1f}%" if im_ann is not None else "")
            )
            macro_signal = "估值高赔率区间" if erp_pctile >= 75.0 else ("估值偏贵区" if erp_pctile <= 25.0 else "估值中性")
        else:
            temp_macro = 50.0
            macro_detail = (
                f"IM年化基差 {im_ann:+.1f}%（ERP 历史待同步）" if im_ann is not None else "宏观估值历史待同步"
            )
            macro_signal = "待同步"

        # 综合加权周期温度（0=极度冰点黄金坑，50=中性震荡，100=极度过热顶背离）
        temperature = round(
            temp_breadth * 0.28
            + temp_option * 0.24
            + temp_cffex * 0.18
            + temp_etf * 0.15
            + temp_macro * 0.15,
            1,
        )

        resonance_alerts: list[str] = []
        if ma20_pct <= 22.0 and oi_pcr >= 90.0:
            resonance_alerts.append("左侧冰点共振：市场宽度极低 + 期权持仓PCR高位恐慌，历史高胜率左侧布局窗口")
        if etf_5d_flow_yi >= 80.0 and ma20_pct <= 35.0:
            resonance_alerts.append("国家队宽基托底共振：宽基ETF近5日大额净申购叠加低宽度，下行空间受限")
        if ma20_pct >= 75.0 and net_3d <= -3000:
            resonance_alerts.append("右侧顶背离预警：市场宽度高位拥挤但中金所前20机构连续加空对冲，警惕指数回撤")
        if oi_pcr <= 55.0 and ma20_pct >= 70.0:
            resonance_alerts.append("期权认购亢奋预警：持仓PCR极低叠加普涨高潮，短线谨防获利盘集中兑现")

        if temperature <= 25.0:
            regime_code, regime_label, pos_advice = "golden_pit", "左侧黄金坑（极度冰点共振）", "建议 70%~85% 分批左侧定投宽基或核心超跌龙头"
        elif temperature <= 40.0:
            regime_code, regime_label, pos_advice = "accumulation", "偏低估蓄势区", "建议 55%~75% 逢分歧低吸主线中军与高赔率标的"
        elif temperature <= 62.0:
            regime_code, regime_label, pos_advice = "neutral", "中性结构震荡区", "建议 40%~60% 精选独立主线，严控追高"
        elif temperature <= 78.0:
            regime_code, regime_label, pos_advice = "crowded", "偏热拥挤区（注意止盈）", "建议 30%~45% 去弱留强，逐步兑现高位浮盈"
        else:
            regime_code, regime_label, pos_advice = "overheated_top", "右侧过热顶背离风险区", "建议 ≤25% 防御控仓，防范系统性退潮与踩踏"

        payload = {
            "as_of": (
                datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
                if trading_calendar.is_market_live()
                else f"{trading_calendar.effective_data_trading_day().isoformat()} 收盘"
            ),
            "temperature_score": temperature,
            "regime_code": regime_code,
            "regime_label": regime_label,
            "position_advice": pos_advice,
            "resonance_alerts": resonance_alerts,
            "dimensions": [
                {
                    "id": "breadth",
                    "name": "市场宽度",
                    "weight_pct": 28,
                    "temperature": round(temp_breadth, 1),
                    "signal": b_signal,
                    "detail": b_detail,
                },
                {
                    "id": "options",
                    "name": "期权情绪与QVIX",
                    "weight_pct": 24,
                    "temperature": round(temp_option, 1),
                    "signal": opt_signal,
                    "detail": opt_detail,
                },
                {
                    "id": "cffex",
                    "name": "中金所机构多空",
                    "weight_pct": 18,
                    "temperature": round(temp_cffex, 1),
                    "signal": cffex_signal,
                    "detail": cffex_detail,
                },
                {
                    "id": "national_etf",
                    "name": "国家队宽基资金",
                    "weight_pct": 15,
                    "temperature": round(temp_etf, 1),
                    "signal": etf_signal,
                    "detail": etf_detail,
                },
                {
                    "id": "macro_erp",
                    "name": "宏观ERP与基差",
                    "weight_pct": 15,
                    "temperature": round(temp_macro, 1),
                    "signal": macro_signal,
                    "detail": macro_detail,
                },
            ],
        }
        await self._cache.set("macro:five_dim_cycle_resonance", payload, ttl_seconds=90.0)
        return payload


def _to_f(val: Any) -> float:
    try:
        if val in (None, "", "-", "--"):
            return 0.0
        f = float(val)
        return 0.0 if f != f else f
    except (TypeError, ValueError):
        return 0.0
