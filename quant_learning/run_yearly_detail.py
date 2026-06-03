"""
多因子年度详细回测: 反转 + neg下行风险 + negVROC
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
import pandas as pd
from data_loader import get_data
from multi_factor import build_composite_factor, zscore_cross_section
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from config import N_GROUPS, IC_LAG

factor_configs = [
    {"key": "sector_relative", "sign": 1, "weight": 1.0},
    {"key": "updown_vol", "sign": -1, "weight": 1.0},
    {"key": "vroc_12", "sign": -1, "weight": 1.0},
]

print("Loading data...")
df = get_data()

print("\nBuilding composite factor...")
composite, _ = build_composite_factor(df, factor_configs)
forward_returns = compute_forward_returns(df, periods=IC_LAG)
close_df = df.pivot(index="trade_date", columns="ts_code", values="close")

# 分组回测 (非重叠)
group_ret = group_backtest(composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)

# ============================================================
# 1. 各组年度累计收益
# ============================================================
print("\n" + "=" * 85)
print("  各组年度累计收益")
print("=" * 85)

header = f"  {'年份':<6s}"
for g in range(1, N_GROUPS + 1):
    header += f"  {'G'+str(g):>8s}"
header += f"  {'多空':>8s}"
print(header)
print("  " + "-" * 78)

for year in sorted(group_ret.index.year.unique()):
    mask = group_ret.index.year == year
    row = f"  {year:<6d}"
    for g in list(range(1, N_GROUPS + 1)) + ["long_short"]:
        yr_ret = group_ret.loc[mask, g]
        cum = (1 + yr_ret).prod() - 1
        row += f"  {cum:>+7.2%}"
    print(row)

# 全期
row = f"  {'全期':<6s}"
for g in list(range(1, N_GROUPS + 1)) + ["long_short"]:
    cum = (1 + group_ret[g]).prod() - 1
    row += f"  {cum:>+7.2%}"
print(row)

# ============================================================
# 2. 多空组合年度详细指标
# ============================================================
print("\n" + "=" * 85)
print("  多空组合年度详细指标")
print("=" * 85)

ls = group_ret["long_short"]
periods_per_year = 252 / IC_LAG

print(f"\n  {'年份':<6s}  {'累计收益':>8s}  {'年化收益':>8s}  {'年化波动':>8s}  {'夏普':>6s}  "
      f"{'最大回撤':>8s}  {'Calmar':>7s}  {'胜率':>5s}  {'期数':>4s}")
print("  " + "-" * 78)

for year in sorted(ls.index.year.unique()):
    mask = ls.index.year == year
    yr = ls[mask]
    if len(yr) < 2:
        continue

    cum = (1 + yr).prod() - 1
    ann_ret = yr.mean() * periods_per_year
    ann_vol = yr.std() * np.sqrt(periods_per_year)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0

    nav = (1 + yr).cumprod()
    dd = (nav / nav.expanding().max() - 1).min()
    calmar = ann_ret / abs(dd) if dd != 0 else 0
    win_rate = (yr > 0).mean()

    print(f"  {year:<6d}  {cum:>+7.2%}  {ann_ret:>+7.2%}  {ann_vol:>7.2%}  {sharpe:>+5.2f}  "
          f"  {dd:>+6.2%}  {calmar:>+6.2f}  {win_rate:>4.0%}  {len(yr):>4d}")

# 全期
cum = (1 + ls).prod() - 1
ann_ret = ls.mean() * periods_per_year
ann_vol = ls.std() * np.sqrt(periods_per_year)
sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
nav = (1 + ls).cumprod()
dd = (nav / nav.expanding().max() - 1).min()
calmar = ann_ret / abs(dd) if dd != 0 else 0
win_rate = (ls > 0).mean()
print(f"  {'全期':<6s}  {cum:>+7.2%}  {ann_ret:>+7.2%}  {ann_vol:>7.2%}  {sharpe:>+5.2f}  "
      f"  {dd:>+6.2%}  {calmar:>+6.2f}  {win_rate:>4.0%}  {len(ls):>4d}")

# ============================================================
# 3. 各组年度夏普比率
# ============================================================
print("\n" + "=" * 85)
print("  各组年度夏普比率")
print("=" * 85)

header = f"  {'年份':<6s}"
for g in range(1, N_GROUPS + 1):
    header += f"  {'G'+str(g):>8s}"
header += f"  {'多空':>8s}"
print(header)
print("  " + "-" * 78)

for year in sorted(group_ret.index.year.unique()):
    mask = group_ret.index.year == year
    row = f"  {year:<6d}"
    for g in list(range(1, N_GROUPS + 1)) + ["long_short"]:
        yr = group_ret.loc[mask, g]
        if len(yr) < 2 or yr.std() == 0:
            row += f"  {'N/A':>8s}"
        else:
            s = yr.mean() / yr.std() * np.sqrt(periods_per_year)
            row += f"  {s:>+7.2f}"
    print(row)

# ============================================================
# 4. 月度IC走势
# ============================================================
print("\n" + "=" * 85)
print("  月度IC走势")
print("=" * 85)

ic = calc_ic_series(composite, forward_returns, method="rank")
ic_monthly = ic.resample("ME").mean()

current_year = None
for date, val in ic_monthly.items():
    year = date.year
    if year != current_year:
        current_year = year
        print(f"\n  {year}:")

    month = date.strftime("%m")
    bar_len = int(abs(val) / 0.15 * 25)
    bar_len = min(bar_len, 30)
    if val >= 0:
        bar = " " * 25 + "|" + "#" * bar_len
    else:
        pad = 25 - bar_len
        bar = " " * pad + "#" * bar_len + "|"
    print(f"    {month}月 {bar} {val:+.4f}")

# ============================================================
# 5. 多空月度收益
# ============================================================
print("\n" + "=" * 85)
print("  多空月度收益")
print("=" * 85)

ls_monthly = ls.resample("ME").apply(lambda x: (1 + x).prod() - 1)

current_year = None
for date, val in ls_monthly.items():
    year = date.year
    if year != current_year:
        current_year = year
        print(f"\n  {year}:")

    month = date.strftime("%m")
    bar_len = int(abs(val) / 0.08 * 25)
    bar_len = min(bar_len, 30)
    if val >= 0:
        bar = " " * 25 + "|" + "#" * bar_len
    else:
        pad = 25 - bar_len
        bar = " " * pad + "#" * bar_len + "|"
    print(f"    {month}月 {bar} {val:+.2%}")

# ============================================================
# 6. 多空净值走势 (季度)
# ============================================================
print("\n" + "=" * 85)
print("  多空净值走势 (季度)")
print("=" * 85)

nav_quarterly = nav.resample("QE").last().dropna()
if len(nav_quarterly) > 0:
    min_v = float(nav_quarterly.min()) * 0.98
    max_v = float(nav_quarterly.max()) * 1.02
    rng = max_v - min_v if max_v > min_v else 1
    for dt, val in nav_quarterly.items():
        bar_len = int((val - min_v) / rng * 40)
        bar = "#" * max(bar_len, 1)
        q_label = f"{dt.year}-Q{dt.quarter}"
        print(f"    {q_label} |{bar} {val:.4f}")

print("\n" + "=" * 85)
print("  年度详细分析完成")
print("=" * 85)
