"""统计每年选股胜率 — 使用3%理想止损"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)

SELECT_N = 10
TOP_PCT = 0.1  # G10
SL_PCT = -0.03

SCORING_FACTORS = [f['key'] for f in CASCADE_FILTERS]
SCORING_SIGNS = [f['sign'] for f in CASCADE_FILTERS]

df_train = load_cached("20190101", "20211231")
df_test = load_cached("20220101", "20260501")
df = pd.concat([df_train, df_test], ignore_index=True)
df["trade_date"] = pd.to_datetime(df["trade_date"])
df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
comp = load_index_components("20190101", "20260501")
df = filter_stocks(df, comp)
df = filter_by_mcap(df, MCAP_LOW, MCAP_HIGH)

factors = compute_all_factors(df)
fwd = compute_forward_returns(df, periods=IC_LAG)
normed = {k: zscore_cross_section(factors[k]) for k in factors}

close_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
all_dates_list = sorted(close_pivot.index.tolist())
all_dates = sorted(fwd.index)
rebal_dates = all_dates[::IC_LAG]
sc_factor = normed["small_cap"]

# 逐期统计
records = []
for date in rebal_dates:
    if date not in sc_factor.index or date not in fwd.index:
        continue
    sc = sc_factor.loc[date].dropna()
    ret = fwd.loc[date].dropna()
    common = sc.index.intersection(ret.index)
    if len(common) < 50:
        continue

    sc_vals = sc[common].sort_values(ascending=False)
    n_top = max(int(len(sc_vals) * TOP_PCT), SELECT_N + 5)
    g10 = sc_vals.index[:n_top]

    # 评分选股
    score = pd.Series(0.0, index=g10)
    nv = 0
    for fkey, fsign in zip(SCORING_FACTORS, SCORING_SIGNS):
        if fkey not in normed or date not in normed[fkey].index:
            continue
        fvals = normed[fkey].loc[date].reindex(g10).dropna() * fsign
        if len(fvals) < SELECT_N:
            continue
        z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
        score[z.index] += z
        nv += 1
    if nv == 0:
        continue
    selected = list(score.sort_values(ascending=False).index[:SELECT_N])

    # 理想止损下的个股收益
    idx = all_dates_list.index(date) if date in all_dates_list else -1
    if idx < 0:
        continue
    end_idx = min(idx + IC_LAG, len(all_dates_list) - 1)
    hold_dates = all_dates_list[idx:end_idx + 1]
    if len(hold_dates) < 2:
        continue

    for s in selected:
        if s not in close_pivot.columns or pd.isna(close_pivot.at[hold_dates[0], s]):
            continue
        p0 = close_pivot.at[hold_dates[0], s]
        final_ret = 0.0
        triggered_sl = False
        for d in hold_dates[1:]:
            if pd.isna(close_pivot.at[d, s]):
                continue
            cum_ret = close_pivot.at[d, s] / p0 - 1
            if cum_ret <= SL_PCT:
                final_ret = SL_PCT
                triggered_sl = True
                break
            final_ret = cum_ret
        records.append({
            "date": date, "year": date.year, "stock": s,
            "ret": final_ret, "win": 1 if final_ret > 0 else 0,
            "sl_triggered": triggered_sl,
        })

rdf = pd.DataFrame(records)

print("=" * 90)
print("  G10 评分选股 — 逐年胜率统计 (理想止损-3%)")
print("=" * 90)
print(f"\n  {'年份':>6s}  {'选股次数':>8s}  {'胜率':>8s}  {'均收益':>8s}  {'赢均值':>8s}  {'亏均值':>8s}  {'盈亏比':>8s}  {'止损率':>8s}")
print(f"  {'-'*76}")

for year in sorted(rdf["year"].unique()):
    ydf = rdf[rdf["year"] == year]
    n = len(ydf)
    wins = ydf["win"].sum()
    wr = wins / n
    avg_ret = ydf["ret"].mean()
    avg_win = ydf[ydf["ret"] > 0]["ret"].mean() if (ydf["ret"] > 0).any() else 0
    avg_loss = ydf[ydf["ret"] <= 0]["ret"].mean() if (ydf["ret"] <= 0).any() else 0
    pl_ratio = abs(avg_win / avg_loss) if avg_loss != 0 else float('inf')
    sl_rate = ydf["sl_triggered"].mean()
    print(f"  {year:>6d}  {n:>8d}  {wr:>7.1%}  {avg_ret:>+7.2%}  {avg_win:>+7.2%}  {avg_loss:>+7.2%}  {pl_ratio:>8.2f}  {sl_rate:>7.1%}")

# 总计
n = len(rdf)
wins = rdf["win"].sum()
wr = wins / n
avg_ret = rdf["ret"].mean()
avg_win = rdf[rdf["ret"] > 0]["ret"].mean()
avg_loss = rdf[rdf["ret"] <= 0]["ret"].mean()
pl_ratio = abs(avg_win / avg_loss)
sl_rate = rdf["sl_triggered"].mean()
print(f"  {'-'*76}")
print(f"  {'全期':>6s}  {n:>8d}  {wr:>7.1%}  {avg_ret:>+7.2%}  {avg_win:>+7.2%}  {avg_loss:>+7.2%}  {pl_ratio:>8.2f}  {sl_rate:>7.1%}")

# 收益分布
print(f"\n  收益分布:")
bins = [(-999, -0.05), (-0.05, -0.03), (-0.03, -0.01), (-0.01, 0), (0, 0.01), (0.01, 0.03), (0.03, 0.05), (0.05, 0.10), (0.10, 999)]
labels = ["<-5%", "-5~-3%", "-3~-1%", "-1~0%", "0~1%", "1~3%", "3~5%", "5~10%", ">10%"]
for (lo, hi), label in zip(bins, labels):
    cnt = ((rdf["ret"] > lo) & (rdf["ret"] <= hi)).sum()
    pct = cnt / n
    bar = "█" * int(pct * 80)
    print(f"    {label:>8s}  {cnt:>5d} ({pct:>5.1%}) {bar}")
