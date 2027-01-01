"""固定中文问题离线评测。只测候选检索，不调用模型、业务接口或行情源。"""

import json
import math
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.operations.actions import current_owner  # noqa: E402
from app.operations.discovery import RunTools  # noqa: E402
from app.tools.builtin import register_builtin_tools  # noqa: E402
from app.tools.registry import AlphaPulseToolRegistry  # noqa: E402

CASES = (
    ("全球宏观有哪些美国通胀指标", "macro_catalog"),
    ("拉一下美国 CPI 历史曲线和发布日期", "macro_history"),
    ("今天的宏观经济日历", "global_macro_calendar"),
    ("看看美联储降息概率", "global_macro_fedwatch"),
    ("找一下贵州茅台的证券代码", "market_search_securities"),
    ("上证指数和创业板指最新点位", "market_core_indices"),
    ("这只股票的日 K 线和均线", "market_kline_with_indicators"),
    ("看看银行板块资金流向", "analysis_flows"),
    ("今天的连板梯队和炸板率", "analysis_sentiment"),
    ("帮我查半导体板块最近的新闻", "analysis_news"),
    ("国家队 ETF 最新资金动向", "analysis_national_etf"),
    ("上证50的期权链", "options_option_chain"),
    ("查一下今天的盘前作战计划", "short_term_list_daily_battle_plan"),
    ("有哪些选股策略和因子可用", "research_list_screener_strategies"),
    ("算一下止损后合理的仓位", "research_calculate_position_size"),
    ("我之前有哪些成交记录", "research_list_trade_executions"),
    ("持仓策略组合回测", "research_run_strategy_portfolio_backtest"),
    ("查询待审批的进化提案", "evolution_list_evolution_proposals"),
    ("我现在有哪些自选分组", "watchlist_list_watchlist_groups"),
    ("帮我新建一个自选分组叫观察", "watchlist_create_group"),
    ("把这两只股票批量加入自选", "watchlist_batch_add"),
    ("把自选股价格预警上限设为 20", "watchlist_alerts"),
    ("支持哪些消息推送渠道", "notify_list_channel_types"),
    ("本地行情覆盖了多少只股票", "system_coverage"),
    ("查看我提交的后台任务进度", "work_jobs"),
    ("哪个数据源熔断了，通知渠道可用吗", "system_availability"),
    ("修改交易日志的复盘反思", "short_term_update_journal_entry"),
    ("创建一个动态自选分组", "watchlist_create_dynamic_watchlist_group"),
    ("重新扫描动态自选分组", "watchlist_refresh_dynamic_group"),
    ("重命名自选分组", "watchlist_rename_watchlist_group"),
    ("发起一个策略进化提案", "evolution_create_evolution_proposal"),
    ("给策略补丁做反事实重放", "evolution_simulate_policy_patch"),
    ("预览自选和持仓的个人简报", "notify_preview_personal_brief"),
    ("执行二维参数热力图回测", "research_run_strategy_parameter_heatmap"),
    ("查询龙虎榜营业部席位画像", "short_term_lhb_seat_profiles"),
    ("把当日市场日线数据落湖", "system_trigger_lake_sync_eod"),
    ("首页市场总览宏观、全球宏观和自动同步加载成功了吗", "overview_market_overview"),
    ("行情数据湖小批量补全后台任务 batch_size", "system_trigger_lake_hydrate"),
    ("查我的今日作战计划单和最近的交易日志", "short_term_daily_review"),
    ("用内置策略创建一个核心股票池选股后台作业", "research_run_screener"),
)


def main():
    registry = AlphaPulseToolRegistry(SimpleNamespace())
    register_builtin_tools(registry)
    ranks, sizes, times = [], [], []
    token = current_owner.set("offline-eval")
    try:
        for question, expected in CASES:
            started = time.perf_counter()
            run = RunTools(registry, question, "")
            prompt = json.dumps(run.schemas(), ensure_ascii=False, separators=(",", ":"))
            times.append(1000 * (time.perf_counter() - started))
            sizes.append(len(prompt))
            names = [item.name for item in run.rank(question)]
            rank = names.index(expected) + 1
            ranks.append(rank)
            if rank != 1:
                print(f"第 {rank} 位  {question}  期望 {expected}  首位 {names[0]}")
    finally:
        current_owner.reset(token)
    for k in (1, 9):
        print(f"前 {k} 名命中 {sum(rank <= k for rank in ranks)}/{len(ranks)}")
    for title, samples in (("候选签名字符数", sizes), ("检索及序列化毫秒", times)):
        print(
            f"{title} P50={statistics.median(samples):.2f} P95={sorted(samples)[math.ceil(len(samples) * 0.95) - 1]:.2f}"
        )


if __name__ == "__main__":
    main()
