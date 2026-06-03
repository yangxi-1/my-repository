"""
方案C 逐年选股胜率统计
======================
统计每次调仓期间：选出的股票中上涨数量 / 选股总数
按年汇总，区分持仓期与空仓期
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np, pandas as pd

from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _init_mpl, calc_metrics,
                                CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)
from style_gate_strategy import (SELECT_N, TOP_PCT, COST_PER_SIDE,
                                  SCORING_FACTORS, SCORING_SIGNS)
from liquidity_ma_scan import compute_liquidity_with_ma

# ====== 数据加载 ======
print("[1] 加载数据...")
df_train = load_cached("20190101", "20211231")
df_test = load_cached("20220101", "20260501")
df = pd.concat([df_train, df_test], ignore_index=True)
df["trade_date"] = pd.to_datetime(df["trade_date"])
df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
comp = load_index_components("20190101", "20260501")
df_filtered = filter_stocks(df, comp)
df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

print("[2] 计算因子...")
factors = compute_all_factors(df_filtered)
fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
normed = {k: zscore_cross_section(factors[k]) for k in factors}
close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
all_dates_list = sorted(close_pivot.index.tolist())
dates_idx = pd.DatetimeIndex(all_dates_list)
all_dates = sorted(fwd.index)
rebal_dates = all_dates[::IC_LAG]

# ====== 构建方案C信号 ======
print("[3] 构建方案C信号...")
liq_daily = compute_liquidity_with_ma(df_filtered, 40)
liq_level = liq_daily["liq_lag1"].reindex(dates_idx)
liq_mom = liq_daily["liq_chg_5d_lag1"].reindex(dates_idx)
liq_mom_p30 = float(liq_mom.dropna().quantile(0.30))

daily_ret_pivot = close_pivot.pct_change()
valid_count = daily_ret_pivot.notna().sum(axis=1)
up_count = (daily_ret_pivot > 0).sum(axis=1)
breadth = (up_count / valid_count.replace(0, np.nan))
breadth_ma10_lag1 = breadth.rolling(10).mean().shift(1).reindex(dates_idx)

# 方案C: 退出=宽度<0.60 AND 流动性动量<P30, 入场=流动性>1.0
signal = pd.Series(np.nan, index=dates_idx)
state = 1.0
for d in dates_idx:
    lv = liq_level.loc[d] if d in liq_level.index else np.nan
    mm = liq_mom.loc[d] if d in liq_mom.index else np.nan
    bv = breadth_ma10_lag1.loc[d] if d in breadth_ma10_lag1.index else np.nan
    if pd.isna(lv) or pd.isna(mm) or pd.isna(bv):
        signal[d] = state
        continue
    if state == 1.0:
        if bv < 0.60 and mm < liq_mom_p30:
            state = -1.0
    else:
        if lv > 1.0:
            state = 1.0
    signal[d] = state

# ====== 逐期选股并追踪个股收益 ======
print("[4] 逐期选股统计...")

sc_factor = normed["small_cap"]
records = []

for ri, rdate in enumerate(rebal_dates):
    if rdate not in sc_factor.index or rdate not in fwd.index:
        continue

    sc = sc_factor.loc[rdate].dropna()
    ret = fwd.loc[rdate].dropna()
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
        if fkey not in normed or rdate not in normed[fkey].index:
            continue
        fvals = normed[fkey].loc[rdate].reindex(g10).dropna() * fsign
        if len(fvals) < SELECT_N:
            continue
        z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
        score[z.index] += z
        nv += 1
    if nv == 0:
        continue

    selected = list(score.sort_values(ascending=False).index[:SELECT_N])

    # 持仓期
    idx = all_dates_list.index(rdate) if rdate in all_dates_list else -1
    if idx < 0:
        continue
    end_idx = min(idx + IC_LAG, len(all_dates_list) - 1)
    hold_start = all_dates_list[idx]
    hold_end = all_dates_list[end_idx]

    # 判断该期间仓位
    sig_val = signal.get(hold_start, np.nan) if hasattr(signal, 'get') else (
        signal.loc[hold_start] if hold_start in signal.index else np.nan)
    is_holding = not (not pd.isna(sig_val) and sig_val <= 0)

    # 个股收益
    entry_prices = close_pivot.loc[hold_start].reindex(selected)
    exit_prices = close_pivot.loc[hold_end].reindex(selected)
    valid = entry_prices.dropna().index.intersection(exit_prices.dropna().index)

    if len(valid) == 0:
        continue

    stock_rets = exit_prices[valid] / entry_prices[valid] - 1
    n_up = (stock_rets > 0).sum()
    n_total = len(stock_rets)
    avg_ret = stock_rets.mean()
    median_ret = stock_rets.median()

    records.append({
        "调仓日": rdate,
        "年份": rdate.year,
        "持仓": is_holding,
        "选股数": n_total,
        "上涨数": n_up,
        "胜率": n_up / n_total,
        "平均收益": avg_ret,
        "中位收益": median_ret,
        "最大收益": stock_rets.max(),
        "最小收益": stock_rets.min(),
    })

df_records = pd.DataFrame(records)

# ====== 按年汇总 ======
print("\n[5] 按年汇总...")

# 全部调仓期（不论是否持仓）
print("\n" + "=" * 90)
print("  全部调仓期 — 逐年选股胜率")
print("=" * 90)
print(f"{'年份':>6} {'调仓次数':>8} {'平均胜率':>8} {'上涨数/总数':>12} {'平均收益':>10} {'中位收益':>10}")
print("-" * 90)

yearly_all = df_records.groupby("年份").agg(
    调仓次数=("胜率", "count"),
    平均胜率=("胜率", "mean"),
    总上涨数=("上涨数", "sum"),
    总选股数=("选股数", "sum"),
    平均收益=("平均收益", "mean"),
    中位收益=("中位收益", "mean"),
).reset_index()

for _, r in yearly_all.iterrows():
    print(f"{int(r['年份']):>6} {int(r['调仓次数']):>8} {r['平均胜率']:>8.1%} "
          f"{int(r['总上涨数']):>5}/{int(r['总选股数']):<5} "
          f"{r['平均收益']:>+10.2%} {r['中位收益']:>+10.2%}")

total = df_records
print(f"{'合计':>6} {len(total):>8} {total['胜率'].mean():>8.1%} "
      f"{int(total['上涨数'].sum()):>5}/{int(total['选股数'].sum()):<5} "
      f"{total['平均收益'].mean():>+10.2%} {total['中位收益'].mean():>+10.2%}")

# 仅持仓期
print("\n" + "=" * 90)
print("  仅持仓期（方案C有仓位时）— 逐年选股胜率")
print("=" * 90)
print(f"{'年份':>6} {'持仓次数':>8} {'平均胜率':>8} {'上涨数/总数':>12} {'平均收益':>10} {'中位收益':>10}")
print("-" * 90)

hold_only = df_records[df_records["持仓"]]
yearly_hold = hold_only.groupby("年份").agg(
    持仓次数=("胜率", "count"),
    平均胜率=("胜率", "mean"),
    总上涨数=("上涨数", "sum"),
    总选股数=("选股数", "sum"),
    平均收益=("平均收益", "mean"),
    中位收益=("中位收益", "mean"),
).reset_index()

for _, r in yearly_hold.iterrows():
    print(f"{int(r['年份']):>6} {int(r['持仓次数']):>8} {r['平均胜率']:>8.1%} "
          f"{int(r['总上涨数']):>5}/{int(r['总选股数']):<5} "
          f"{r['平均收益']:>+10.2%} {r['中位收益']:>+10.2%}")

if len(hold_only) > 0:
    print(f"{'合计':>6} {len(hold_only):>8} {hold_only['胜率'].mean():>8.1%} "
          f"{int(hold_only['上涨数'].sum()):>5}/{int(hold_only['选股数'].sum()):<5} "
          f"{hold_only['平均收益'].mean():>+10.2%} {hold_only['中位收益'].mean():>+10.2%}")

# 空仓期的选股表现（如果不空仓会怎样）
print("\n" + "=" * 90)
print("  空仓期（方案C空仓时的选股表现 — 如果不空仓会怎样）")
print("=" * 90)
print(f"{'年份':>6} {'空仓次数':>8} {'平均胜率':>8} {'上涨数/总数':>12} {'平均收益':>10} {'中位收益':>10}")
print("-" * 90)

cash_only = df_records[~df_records["持仓"]]
if len(cash_only) > 0:
    yearly_cash = cash_only.groupby("年份").agg(
        空仓次数=("胜率", "count"),
        平均胜率=("胜率", "mean"),
        总上涨数=("上涨数", "sum"),
        总选股数=("选股数", "sum"),
        平均收益=("平均收益", "mean"),
        中位收益=("中位收益", "mean"),
    ).reset_index()

    for _, r in yearly_cash.iterrows():
        print(f"{int(r['年份']):>6} {int(r['空仓次数']):>8} {r['平均胜率']:>8.1%} "
              f"{int(r['总上涨数']):>5}/{int(r['总选股数']):<5} "
              f"{r['平均收益']:>+10.2%} {r['中位收益']:>+10.2%}")
    
    print(f"{'合计':>6} {len(cash_only):>8} {cash_only['胜率'].mean():>8.1%} "
          f"{int(cash_only['上涨数'].sum()):>5}/{int(cash_only['选股数'].sum()):<5} "
          f"{cash_only['平均收益'].mean():>+10.2%} {cash_only['中位收益'].mean():>+10.2%}")

# 对比
print("\n" + "=" * 90)
print("  持仓 vs 空仓 对比")
print("=" * 90)
if len(hold_only) > 0 and len(cash_only) > 0:
    print(f"  持仓期: {len(hold_only)}次, 平均胜率={hold_only['胜率'].mean():.1%}, 平均收益={hold_only['平均收益'].mean():+.2%}")
    print(f"  空仓期: {len(cash_only)}次, 平均胜率={cash_only['胜率'].mean():.1%}, 平均收益={cash_only['平均收益'].mean():+.2%}")
    print(f"  → 门控有效性: 持仓期胜率高出 {hold_only['胜率'].mean() - cash_only['胜率'].mean():.1%}, "
          f"收益高出 {hold_only['平均收益'].mean() - cash_only['平均收益'].mean():+.2%}")

print("\n[完成]")
