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
from datetime import datetime
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ
from app.core.http import Push2CooldownGuard, push2_cooldown_guard, shared_http_pool
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

from .macro_timing_common import FUTURES_BENCHMARKS as FUTURES_BENCHMARKS
from .macro_timing_common import GLOBAL_EM_INDEX_CODES as GLOBAL_EM_INDEX_CODES
from .macro_timing_common import GLOBAL_SINA_CODES as GLOBAL_SINA_CODES
from .macro_timing_common import GLOBAL_TENCENT_CODES as GLOBAL_TENCENT_CODES
from .macro_timing_common import _days_to_cffex_settlement as _days_to_cffex_settlement
from .macro_timing_common import _third_friday_settlement as _third_friday_settlement
from .macro_timing_common import _to_f as _to_f
from .macro_timing_valuation import MacroTimingEngineValuationMixin


class MacroTimingEngine(
    MacroTimingEngineValuationMixin,
):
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

        t_items, s_items = await asyncio.gather(_pull_tencent(), _pull_sina_and_em(client))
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


async def _pull_sina_and_em(client) -> list[dict[str, Any]]:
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
    await _fill_missing_indices(client, found, missing_targets)

    still_missing = [c for c in em_candidates if c[1] not in found]
    await _fill_indices_from_bars(client, found, still_missing)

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


async def _fill_missing_indices(client, found: dict[str, dict[str, Any]], missing_targets) -> None:
    if missing_targets and not push2_cooldown_guard.is_cooling():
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
                    timeout=httpx.Timeout(2.5, connect=1.4),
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
            except Exception as exc:  # noqa: BLE001
                if Push2CooldownGuard.is_disconnect_error(exc):
                    push2_cooldown_guard.mark_disconnected(f"macro_em:{exc}")
                    break
                continue


async def _fill_indices_from_bars(client, found: dict[str, dict[str, Any]], still_missing) -> None:
    if still_missing and not push2_cooldown_guard.is_cooling():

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
                            headers={
                                "Referer": "https://quote.eastmoney.com/",
                                "Connection": "close",
                            },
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
