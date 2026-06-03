"""临时: RS门控(0%)胜率统计"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')
import numpy as np, pandas as pd
from style_gate_strategy import *

print('[1] 加载数据...')
df_train = load_cached('20190101', '20211231')
df_test = load_cached('20220101', '20260501')
df = pd.concat([df_train, df_test], ignore_index=True)
df['trade_date'] = pd.to_datetime(df['trade_date'])
df = df.drop_duplicates(subset=['ts_code','trade_date']).sort_values(['ts_code','trade_date']).reset_index(drop=True)
comp = load_index_components('20190101', '20260501')
df_filtered = filter_stocks(df, comp)
df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

rs_signal = compute_smb_signal(df, comp)
factors = compute_all_factors(df_filtered)
fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
normed = {k: zscore_cross_section(factors[k]) for k in factors}

close_pivot = df_filtered.pivot_table(index='trade_date', columns='ts_code', values='close').sort_index()
all_dates_list = sorted(close_pivot.index.tolist())
all_dates = sorted(fwd.index)
rebal_dates = all_dates[::IC_LAG]

print('\n[2] 统计RS门控(0%)周频胜率...')
daily, log = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    rs_signal, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0)

weekly = aggregate_to_weekly(daily)

print(f'\n  全期统计:')
print(f'    总调仓期数: {len(weekly)}')
print(f'    盈利期数: {(weekly > 0).sum()}')
print(f'    亏损期数: {(weekly < 0).sum()}')
print(f'    平仓(0收益)期数: {(weekly == 0).sum()}')
non_zero = weekly[weekly != 0]
print(f'    实际交易期数: {len(non_zero)}')
print(f'    交易胜率: {(non_zero > 0).mean():.1%}')
print(f'    平均盈利: {non_zero[non_zero>0].mean():+.2%}')
print(f'    平均亏损: {non_zero[non_zero<0].mean():+.2%}')
print(f'    盈亏比: {abs(non_zero[non_zero>0].mean() / non_zero[non_zero<0].mean()):.2f}')

print(f'\n  年度胜率明细:')
header = f'    {"年份":>6s}  {"交易期":>6s}  {"胜率":>6s}  {"空仓期":>6s}  {"均盈":>8s}  {"均亏":>8s}  {"盈亏比":>6s}  {"累计":>8s}'
print(header)
print(f'    {"-"*70}')
for yr in sorted(set(d.year for d in weekly.index)):
    mask = [d.year == yr for d in weekly.index]
    yr_data = weekly[mask]
    yr_nonzero = yr_data[yr_data != 0]
    yr_zero = (yr_data == 0).sum()
    if len(yr_nonzero) > 0:
        wr = (yr_nonzero > 0).mean()
        avg_win = yr_nonzero[yr_nonzero>0].mean() if (yr_nonzero>0).any() else 0
        avg_loss = yr_nonzero[yr_nonzero<0].mean() if (yr_nonzero<0).any() else 0
        pl_ratio = abs(avg_win / avg_loss) if avg_loss != 0 else float('inf')
        cum = (1 + yr_data).prod() - 1
        print(f'    {yr:>6d}  {len(yr_nonzero):>6d}  {wr:>5.1%}  {yr_zero:>6d}  {avg_win:>+7.2%}  {avg_loss:>+7.2%}  {pl_ratio:>6.2f}  {cum:>+7.1%}')
    else:
        cum = (1 + yr_data).prod() - 1
        print(f'    {yr:>6d}  {0:>6d}  {"N/A":>6s}  {yr_zero:>6d}  {"--":>8s}  {"--":>8s}  {"--":>6s}  {cum:>+7.1%}')
