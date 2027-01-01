"""用原始开收盘与当日参考价独立给全部平仓事件重定价，不读取信号面板或收益标签。"""

from __future__ import annotations

from evidence import PERIODS, STUDIES
from prepare import ROOT, database


def audit(source):
    files = [
        ROOT / group / period / "events.parquet"
        for group in STUDIES
        for period in PERIODS
        if period.startswith(source + "_") and (ROOT / group / period / "events.parquet").exists()
    ]
    with database() as db:
        # 由原始价格直接连乘每日涨跌幅。日内开盘入场先计当日持有回报，再计后续交易日。
        db.execute(f"""
            create temp table prices as
            with raw as (
                select symbol,td,c,o,pre,
                    sum(ln(c/pre)) over(partition by symbol order by td rows unbounded preceding) total_log,
                    case when starts_with(symbol,'68') or (starts_with(symbol,'30') and td>='2020-08-24') then 0.2
                         when st and td<'2026-07-06' then 0.05 else 0.10 end lim,
                    case when td<'2005-01-24' then 0.002
                         when td>='2007-05-30' and td<'2008-04-24' then 0.003
                         when td>='2023-08-28' then 0.0005 else 0.001 end stamp,
                    case when td<'2010-01-01' then 0.00062
                         when td<'2022-04-29' then 0.00002 else 0.00001 end other
                from '{ROOT / (source + ".parquet")}'
            )
            select symbol,td,total_log, c/o as intraday, o<round(pre*(1+lim)+1e-8,2) as buyable,
                   c>round(pre*(1-lim)+1e-8,2) as sellable,
                   least(1.001,round(pre*(1+lim)+1e-8,2)/o)*
                     (1.00025+other+case when td<'2008-09-19' then stamp else 0 end) as cost,
                   greatest(0.999,round(pre*(1-lim)+1e-8,2)/c)*(0.99975-other-stamp) as proceeds
            from raw
        """)
        db.read_parquet([str(path) for path in files]).create_view("events")
        result = db.execute("""
            with priced as (
                select e.symbol,e.entry_date,e.exit_date,b.buyable,s.sellable,
                    abs(e.return_pct-100*(b.intraday*exp(s.total_log-b.total_log)*s.proceeds/b.cost-1)) err
                from events e left join prices b on b.symbol=e.symbol and b.td=e.entry_date
                left join prices s on s.symbol=e.symbol and s.td=e.exit_date
                where e.status='closed'
            )
            select count(*),count_if(err is null),count_if(not buyable),count_if(not sellable),
                count_if(err>.0001),max(err) from priced
        """).fetchone()
        print(source, "总事件/缺价/开盘被封/收盘被封/偏差超限/最大偏差百分点", result, flush=True)
        if not result[0] or any(result[1:5]):
            raise ValueError(f"{source} 重定价未通过")


if __name__ == "__main__":
    for name in ("early", "pit", "ths"):
        audit(name)
