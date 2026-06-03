"""临时: RS门控MA周期参数扫描"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')
import numpy as np, pandas as pd
from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, calc_metrics, calc_yearly,
                                CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)
from style_gate_strategy import (build_style_gated_portfolio, aggregate_to_weekly,
                                  SELECT_N, TOP_PCT, COST_PER_SIDE,
                                  SCORING_FACTORS, SCORING_SIGNS)

def compute_smb_signal_ma(df, comp, ma_period=20):
    """计算RS的MA信号，可指定MA周期"""
    df = df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.sort_values(["ts_code", "trade_date"])
    df["daily_ret"] = df.groupby("ts_code")["close"].pct_change()

    if comp:
        snap_dates = sorted(comp.keys())
        all_dates = sorted(df["trade_date"].unique())
        zz1000_codes_by_date = {}
        si = 0
        for d in all_dates:
            while si + 1 < len(snap_dates) and snap_dates[si + 1] <= d:
                si += 1
            if snap_dates[si] <= d:
                zz1000_codes_by_date[d] = comp[snap_dates[si]]
    else:
        zz1000_codes_by_date = {}

    daily_data = []
    for date, grp in df.groupby("trade_date"):
        grp_valid = grp.dropna(subset=["daily_ret", "total_mv"])
        if len(grp_valid) < 100:
            continue
        zz_codes = zz1000_codes_by_date.get(date, set())
        small = grp_valid[grp_valid["ts_code"].isin(zz_codes) &
                          (grp_valid["total_mv"] >= MCAP_LOW) &
                          (grp_valid["total_mv"] <= MCAP_HIGH)]
        large = grp_valid.nlargest(300, "total_mv")
        if len(small) < 50 or len(large) < 50:
            continue
        r_small = small["daily_ret"].mean()
        r_large = large["daily_ret"].mean()
        daily_data.append({"date": date, "r_small": r_small, "r_large": r_large})

    rs_df = pd.DataFrame(daily_data).set_index("date").sort_index()
    rs_df["RS"] = rs_df["r_small"] - rs_df["r_large"]
    rs_df["RS_MA"] = rs_df["RS"].rolling(ma_period).mean()
    # 滞后1天：用昨天的信号决定今天的仓位
    rs_df["RS_MA_lag"] = rs_df["RS_MA"].shift(1)
    return rs_df["RS_MA_lag"]


print('[1] 加载数据...')
df_train = load_cached('20190101', '20211231')
df_test = load_cached('20220101', '20260501')
df = pd.concat([df_train, df_test], ignore_index=True)
df['trade_date'] = pd.to_datetime(df['trade_date'])
df = df.drop_duplicates(subset=['ts_code','trade_date']).sort_values(['ts_code','trade_date']).reset_index(drop=True)
comp = load_index_components('20190101', '20260501')
df_filtered = filter_stocks(df, comp)
df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

print('\n[2] 计算因子...')
factors = compute_all_factors(df_filtered)
fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
normed = {k: zscore_cross_section(factors[k]) for k in factors}

close_pivot = df_filtered.pivot_table(index='trade_date', columns='ts_code', values='close').sort_index()
all_dates_list = sorted(close_pivot.index.tolist())
all_dates = sorted(fwd.index)
rebal_dates = all_dates[::IC_LAG]

print('\n[3] 参数扫描: MA周期 = 3, 5, 10, 15, 20, 30, 40, 60')
ma_periods = [3, 5, 10, 15, 20, 30, 40, 60]

results = []
for ma in ma_periods:
    print(f'  计算 MA{ma}...')
    rs_sig = compute_smb_signal_ma(df, comp, ma_period=ma)

    # RS门控(0%) — 空仓版
    daily, log = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        rs_sig, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0)
    weekly = aggregate_to_weekly(daily)
    m = calc_metrics(weekly)

    non_zero = weekly[weekly != 0]
    win_rate = (non_zero > 0).mean() if len(non_zero) > 0 else 0
    trade_pct = len(non_zero) / len(weekly) if len(weekly) > 0 else 0

    results.append({
        "ma": ma, "sharpe": m["sharpe"], "cum": m["cum"],
        "ann": m["ann_ret"], "dd": m["dd"], "calmar": m["calmar"],
        "win_rate": win_rate, "trade_pct": trade_pct
    })

# 同样测试 RS门控(30%)
results_30 = []
for ma in ma_periods:
    rs_sig = compute_smb_signal_ma(df, comp, ma_period=ma)
    daily, log = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        rs_sig, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.3)
    weekly = aggregate_to_weekly(daily)
    m = calc_metrics(weekly)
    results_30.append({
        "ma": ma, "sharpe": m["sharpe"], "cum": m["cum"],
        "ann": m["ann_ret"], "dd": m["dd"]
    })

print(f'\n{"="*90}')
print(f'  RS门控(0%/空仓) — MA周期参数扫描')
print(f'{"="*90}')
print(f'  {"MA":>4s}  {"Sharpe":>8s}  {"累计":>8s}  {"年化":>8s}  {"回撤":>8s}  {"Calmar":>8s}  {"胜率":>6s}  {"交易占比":>8s}')
print(f'  {"-"*65}')
for r in results:
    print(f'  MA{r["ma"]:<3d} {r["sharpe"]:>+7.2f}  {r["cum"]:>+7.0%}  {r["ann"]:>+7.1%}  {r["dd"]:>+7.1%}  {r["calmar"]:>+7.2f}  {r["win_rate"]:>5.1%}  {r["trade_pct"]:>7.1%}')

print(f'\n{"="*90}')
print(f'  RS门控(30%) — MA周期参数扫描')
print(f'{"="*90}')
print(f'  {"MA":>4s}  {"Sharpe":>8s}  {"累计":>8s}  {"年化":>8s}  {"回撤":>8s}')
print(f'  {"-"*40}')
for r in results_30:
    print(f'  MA{r["ma"]:<3d} {r["sharpe"]:>+7.2f}  {r["cum"]:>+7.0%}  {r["ann"]:>+7.1%}  {r["dd"]:>+7.1%}')

# 最优参数
best_0 = max(results, key=lambda x: x["sharpe"])
best_30 = max(results_30, key=lambda x: x["sharpe"])
print(f'\n  最优(0%空仓): MA{best_0["ma"]}  Sharpe={best_0["sharpe"]:+.2f}')
print(f'  最优(30%降仓): MA{best_30["ma"]}  Sharpe={best_30["sharpe"]:+.2f}')
