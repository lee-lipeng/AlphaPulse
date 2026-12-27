from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import shared_http_pool
from app.core.symbol import normalize_symbol
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_THEME_MAP

from .news_catalyst_common import (
    _ANN_HIGH_VALUE_KEYWORDS,
    _ANN_ROUTINE_SKIP_KEYWORDS,
    _HTML_TAG_RE,
)


class NewsCatalystEngineFeedsMixin:
    async def _fetch_jin10_flash(self) -> list[dict[str, Any]]:
        """直连金十数据 7×24 全球财经快讯流（覆盖宏观央行/汇率/大宗/外盘突发）。"""
        url = "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1"
        headers = {
            "x-app-id": "bVBF4FyRTn5NJF5n",
            "x-version": "1.0.0",
        }
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                url, headers=headers, timeout=httpx.Timeout(3.5, connect=1.8)
            )
            resp.raise_for_status()
            rows = (resp.json().get("data")) or []
            out: list[dict[str, Any]] = []
            for row in rows[:25]:
                d = row.get("data") or {}
                raw_html = str(d.get("content") or d.get("title") or "").strip()
                if not raw_html:
                    continue
                text = _HTML_TAG_RE.sub("", raw_html).strip()
                if not text or len(text) < 8:
                    continue
                title = str(d.get("title") or "").strip()
                if not title and "【" in text and "】" in text:
                    s_i = text.find("【")
                    e_i = text.find("】", s_i)
                    if e_i > s_i:
                        title = text[s_i + 1 : e_i].strip()
                pub_at = str(row.get("time") or datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"))
                important = int(row.get("important") or 0)
                out.append(
                    {
                        "source": "金十数据",
                        "title": title,
                        "content": text,
                        "published_at": pub_at,
                        "hint_importance": "A" if important >= 1 else None,
                    }
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"金十数据快讯拉取跳过: {exc}")
            return []

    async def _fetch_official_announcements(self) -> list[dict[str, Any]]:
        """直连沪深北上市公司正式公告通道，仅精选增减持/回购/业绩/重组/问询/异常波动等高价值公告。"""
        url = "https://np-anotice-stock.eastmoney.com/api/security/ann"
        params = {
            "sr": "-1",
            "page_size": "50",
            "page_index": "1",
            "ann_type": "A",
            "client_source": "web",
            "f_node": "0",
            "s_node": "0",
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Referer": "https://data.eastmoney.com/notices/",
        }
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                url, params=params, headers=headers, timeout=httpx.Timeout(4.0, connect=2.0)
            )
            resp.raise_for_status()
            rows = ((resp.json().get("data") or {}).get("list")) or []
            now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
            out: list[dict[str, Any]] = []
            seen_codes: dict[str, int] = {}
            for row in rows:
                raw_title = str(row.get("title") or "").strip()
                if not raw_title:
                    continue
                if any(skip in raw_title for skip in _ANN_ROUTINE_SKIP_KEYWORDS):
                    continue
                col_name = str(((row.get("columns") or [{}])[0]).get("column_name") or "").strip()
                check_text = f"{col_name} {raw_title}"
                if not any(kw in check_text for kw in _ANN_HIGH_VALUE_KEYWORDS):
                    continue

                codes_arr = row.get("codes") or []
                std_syms: list[str] = []
                lead_name = ""
                for c_obj in codes_arr[:4]:
                    sc = str(c_obj.get("stock_code") or "").strip()
                    sn = str(c_obj.get("short_name") or "").strip()
                    if sn and not lead_name:
                        lead_name = sn
                    # 跳过可转债代码(11/12开头)，优先挂载正股代码
                    if sc and not sc.startswith(("11", "12")):
                        try:
                            std = normalize_symbol(sc).standard
                            if std not in std_syms:
                                std_syms.append(std)
                        except ValueError:
                            pass
                # 同一只股票单次同步最多收录 2 条最核心公告，避免单公司刷屏
                lead_key = std_syms[0] if std_syms else raw_title[:8]
                if seen_codes.get(lead_key, 0) >= 2:
                    continue
                seen_codes[lead_key] = seen_codes.get(lead_key, 0) + 1

                # 发布时间优先取精确披露时间戳；若上游仅给日期（或 00:00:00），保留真实公告日期而非伪造当前时分秒
                disp_dt = str(row.get("display_time") or row.get("notice_date") or "").strip()
                if len(disp_dt) >= 19 and not disp_dt.endswith("00:00:00"):
                    pub_at = disp_dt[:19]
                elif len(disp_dt) >= 10:
                    pub_at = min(disp_dt[:10], now_str[:10])
                else:
                    pub_at = trading_calendar.effective_data_trading_day().isoformat()

                art_code = str(row.get("art_code") or "")
                prefix = f"[{col_name}] " if col_name and col_name != "其他" else ""
                content = f"{prefix}{raw_title}（来源：交易所正式披露公告，公告日 {str(row.get('notice_date') or '')[:10]}）"
                out.append(
                    {
                        "source": "上市公司公告",
                        "title": raw_title,
                        "content": content,
                        "published_at": pub_at,
                        "extra_symbols": std_syms,
                        "dedup_key": f"ann|{art_code or raw_title}",
                    }
                )
                if len(out) >= 16:
                    break
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"上市公司正式公告拉取跳过: {exc}")
            return []

    async def _fetch_fuyao_intelligence(self) -> list[dict[str, Any]]:
        """当已配置同花顺扶摇 Key 时，并发拉取官方增量快讯、热门深度专题、异动深度解读与小时热度速报。"""
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured:
            return []

        now_dt = datetime.now(CN_TZ)
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        hour_bucket = now_dt.strftime("%Y%m%d%H")
        rest = self._router.get_provider("fuyao")
        use_rest = rest is not None and rest.is_available() and hasattr(rest, "fetch_news_flash_list")

        items_out: list[dict[str, Any]] = []

        if use_rest:
            from app.providers.builtin.fuyao import FUYAO_FLASH_TAGS

            # 1. 增量拉取三大核心快讯栏目（A股 / 公告 / 异动），首轮 list 后续秒级 refresh 零冗余流量
            flash_tags = (
                (FUYAO_FLASH_TAGS["a_share"], "A股"),
                (FUYAO_FLASH_TAGS["notice"], "公告"),
                (FUYAO_FLASH_TAGS["anomaly"], "异动"),
            )

            async def _pull_flash(tag_id: int) -> list[dict[str, Any]]:
                cursor = self._fuyao_flash_cursors.get(tag_id)
                try:
                    if cursor is not None:
                        seq_c, ts_c = cursor
                        rows = await asyncio.wait_for(
                            rest.fetch_news_flash_refresh(
                                tag_id=tag_id, seq=seq_c, create_time_ms=ts_c
                            ),
                            timeout=3.5,
                        )
                    else:
                        rows = await asyncio.wait_for(
                            rest.fetch_news_flash_list(tag_id=tag_id, seq="0"),
                            timeout=4.0,
                        )
                    if rows:
                        top = rows[0]
                        top_seq = str(top.get("seq") or "").strip()
                        top_ts = int(top.get("create_time_ms") or 0)
                        if top_seq and top_ts > 0:
                            self._fuyao_flash_cursors[tag_id] = (top_seq, top_ts)
                    return rows[:12]
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"扶摇快讯栏目 {tag_id} 拉取跳过: {exc}")
                    return []

            async def _pull_topics() -> list[dict[str, Any]]:
                try:
                    res = await asyncio.wait_for(
                        rest.fetch_news_hot_topics(limit=6, important_only=False), timeout=4.0
                    )
                    return list((res.get("items") or [])[:6])
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"扶摇热门深度专题拉取跳过: {exc}")
                    return []

            async def _pull_news_anomalies() -> list[dict[str, Any]]:
                try:
                    end_d = now_dt.date()
                    begin_d = end_d - timedelta(days=1)
                    res = await asyncio.wait_for(
                        rest.fetch_news_anomaly_analysis(begin_d.isoformat(), end_d.isoformat()),
                        timeout=4.0,
                    )
                    return list((res.get("items") or [])[:6])
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"扶摇日期范围异动解读拉取跳过: {exc}")
                    return []

            async def _pull_hot() -> list[dict[str, Any]]:
                try:
                    return await asyncio.wait_for(rest.fetch_hot_stock_list(limit=6), timeout=3.5)
                except Exception:  # noqa: BLE001
                    return []

            async def _pull_sky() -> list[dict[str, Any]]:
                try:
                    return await asyncio.wait_for(rest.fetch_skyrocket_list(limit=4), timeout=3.5)
                except Exception:  # noqa: BLE001
                    return []

            flash_a, flash_n, flash_an, topic_rows, anom_rows, hot_items, sky_items = (
                await asyncio.gather(
                    _pull_flash(flash_tags[0][0]),
                    _pull_flash(flash_tags[1][0]),
                    _pull_flash(flash_tags[2][0]),
                    _pull_topics(),
                    _pull_news_anomalies(),
                    _pull_hot(),
                    _pull_sky(),
                )
            )

            seen_flash_ids: set[str] = set()
            _append_flash_news(flash_a, flash_an, flash_n, items_out, now_str, seen_flash_ids)

            for tp in topic_rows:
                tid = str(tp.get("id") or "").strip()
                title = str(tp.get("title") or "").strip()
                if not title:
                    continue
                chain = str(tp.get("propagation_chain") or "").strip()
                pin_lbl = str(tp.get("pin_label") or "").strip()
                pub_str = str(tp.get("source_updated_at") or tp.get("source_created_at") or now_str).strip()
                content_parts = [title]
                if pin_lbl:
                    content_parts.append(f"焦点标签：{pin_lbl}")
                if chain:
                    content_parts.append(f"产业传导链：{chain}")
                is_imp = int(tp.get("important_flag") or 0) == 1 or int(tp.get("pinned_flag") or 0) == 1
                items_out.append(
                    {
                        "source": "同花顺专题",
                        "title": f"【深度专题】{title}"[:240],
                        "content": "；".join(content_parts)[:1800],
                        "published_at": pub_str,
                        "hint_importance": "A" if is_imp else "B",
                        "dedup_key": f"fuyao_topic|{tid}" if tid else None,
                    }
                )

            for an in anom_rows:
                aid = str(an.get("analysis_id") or "").strip()
                body = str(an.get("analysis_content") or "").strip()
                if not body:
                    continue
                kws = [str(k) for k in (an.get("key_word_list") or []) if k]
                tag_n = str(an.get("tag_name") or "盘面异动").strip()
                ts_ms = an.get("last_anomaly_time") or an.get("create_time")
                pub_str = (
                    datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=CN_TZ).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                    if ts_ms
                    else now_str
                )
                kw_title = " / ".join(kws[:3]) if kws else body[:38]
                items_out.append(
                    {
                        "source": "同花顺异动解读",
                        "title": f"【{tag_n}】{kw_title}"[:240],
                        "content": body[:1800],
                        "published_at": pub_str,
                        "dedup_key": f"fuyao_news_anom|{aid}" if aid else None,
                    }
                )
        else:
            async def _safe_call(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
                try:
                    return await self._fuyao_mcp.call_tool("a-share", tool_name, args, timeout=5.0)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"扶摇情报工具 {tool_name} 跳过: {exc}")
                    return {}

            hot_res, sky_res = await asyncio.gather(
                _safe_call("get_a_share_special_data_hot_stock_list", {"limit": 6}),
                _safe_call("get_a_share_special_data_skyrocket_list", {"limit": 4}),
            )
            hot_items = ((hot_res.get("data") or {}).get("item")) or []
            sky_items = ((sky_res.get("data") or {}).get("item")) or []

        if hot_items or sky_items:
            hot_names = [str(x.get("name") or "") for x in hot_items[:5] if x.get("name")]
            sky_names = [str(x.get("name") or "") for x in sky_items[:4] if x.get("name")]
            extra_syms = [
                str(x.get("thscode"))
                for x in (hot_items[:4] + sky_items[:2])
                if x.get("thscode")
            ]
            parts: list[str] = []
            if hot_names:
                parts.append(f"热股前五：{'、'.join(hot_names)}")
            if sky_names:
                parts.append(f"飙升关注：{'、'.join(sky_names)}")
            items_out.append(
                {
                    "source": "同花顺扶摇",
                    "title": f"同花顺热股与飙升焦点（{now_dt.strftime('%H:00')}）：{'、'.join((hot_names or sky_names)[:4])}",
                    "content": f"盘面人气观察（非实质消息面催化，仅供参考）：{'；'.join(parts)}。",
                    "published_at": now_str,
                    "hint_importance": "C",
                    "extra_symbols": extra_syms,
                    "dedup_key": f"fuyao_heat_hourly|{hour_bucket}",
                }
            )

        return items_out

    async def _build_market_derived_dispatches(self) -> list[dict[str, Any]]:
        """当外部资讯源全部离线或限流时，基于实时指数与核心主线异动生成客观市场速报。"""
        now_dt = datetime.now(CN_TZ)
        if trading_calendar.is_market_live(now_dt):
            now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            eff_td = trading_calendar.effective_data_trading_day(now_dt).isoformat()
            now_str = f"{eff_td} 15:00:00"
        syms = ["000001.SH", "399006.SZ", "510300.SH"] + [s for s, _, _ in ACTIVE_UNIVERSE[:10]]
        try:
            quotes, _ = await self._router.fetch_spot_quotes(syms)
        except Exception:  # noqa: BLE001
            quotes = []

        qmap = {q.symbol: q for q in quotes}
        dispatches: list[dict[str, Any]] = []
        sh = qmap.get("000001.SH")
        cyb = qmap.get("399006.SZ")
        if sh and cyb:
            dispatches.append(
                {
                    "source": "AlphaPulse 盘面速报",
                    "title": f"指数观察：上证指数报 {sh.price:.2f}（{sh.pct_chg:+.2f}%），创业板指 {cyb.pct_chg:+.2f}%",
                    "content": f"截至最新行情切片，上证指数最新报 {sh.price:.2f} 点，涨跌幅 {sh.pct_chg:+.2f}%；创业板指报 {cyb.price:.2f} 点，涨跌幅 {cyb.pct_chg:+.2f}%。",
                    "published_at": now_str,
                }
            )
        movers = sorted(
            [q for q in quotes if q.symbol in UNIVERSE_THEME_MAP],
            key=lambda x: abs(x.pct_chg),
            reverse=True,
        )[:5]
        for q in movers:
            theme = UNIVERSE_THEME_MAP.get(q.symbol, "核心主线")
            verb = "拉升走强" if q.pct_chg >= 0 else "震荡回调"
            dispatches.append(
                {
                    "source": "AlphaPulse 异动快报",
                    "title": f"【{theme}】{q.name}({q.symbol.split('.')[0]}) {verb} {q.pct_chg:+.2f}%",
                    "content": f"{theme}板块代表标的 {q.name} 最新报 {q.price:.2f} 元，涨跌幅 {q.pct_chg:+.2f}%，成交额 {q.amount / 1e8:.2f} 亿元。",
                    "published_at": now_str,
                }
            )
        return dispatches


def _append_flash_news(
    flash_a, flash_an, flash_n, items_out: list[dict[str, Any]], now_str, seen_flash_ids: set[str]
) -> None:
    for tag_label, batch in (
        ("A股", flash_a),
        ("公告", flash_n),
        ("异动", flash_an),
    ):
        for row in batch:
            fid = str(row.get("id") or "").strip()
            title = str(row.get("title") or "").strip()
            summary = str(row.get("summary") or title).strip()
            if not title or (fid and fid in seen_flash_ids):
                continue
            if fid:
                seen_flash_ids.add(fid)
            ts_ms = row.get("create_time_ms") or row.get("update_time_ms")
            pub_str = (
                datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=CN_TZ).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
                if ts_ms
                else now_str
            )
            tag_names = [
                str(t.get("name") or "")
                for t in (row.get("tags") or [])
                if isinstance(t, dict) and t.get("name")
            ]
            tag_prefix = f"【同花顺{tag_label}】" if tag_label else ""
            content_body = summary
            if tag_names:
                content_body = f"{summary}（栏目：{'/'.join(tag_names[:3])}）"
            items_out.append(
                {
                    "source": "同花顺快讯",
                    "title": f"{tag_prefix}{title}"[:240],
                    "content": content_body[:1800],
                    "published_at": pub_str,
                    "dedup_key": f"fuyao_flash|{fid}" if fid else None,
                }
            )
