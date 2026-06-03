"""
风格趋势(MA10) + Scheme C 三种整合方案
=======================================
基于Scheme C（退出=宽度<0.60 AND 流动性动量<P30，入场=流动性>1.0），
加入小盘指数>MA10作为第三个风格趋势维度。

方案D1：三重AND退出（极保守退出）
  退出：breadth_MA10<0.60 AND liq_mom<P30 AND index<MA10
  入场：liq>1.0

方案D2：风格入场确认（更严格入场）
  退出：breadth_MA10<0.60 AND liq_mom<P30（同原Scheme C）
  入场：liq>1.0 AND index>MA10

方案D3：风格独立OR退出 + 入场确认（最积极过滤）
  退出：(breadth_MA10<0.60 AND liq_mom<P30) OR index<MA10
  入场：liq>1.0 AND index>MA10
"""
import sys, os, io, base64
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _init_mpl, calc_metrics, calc_yearly,
                                CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)
from style_gate_strategy import (build_style_gated_portfolio, aggregate_to_weekly,
                                  SELECT_N, TOP_PCT, COST_PER_SIDE,
                                  SCORING_FACTORS, SCORING_SIGNS)
from liquidity_ma_scan import compute_liquidity_with_ma

_init_mpl()

def fig_to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    fig.clf()
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")

def pct(x):
    if pd.isna(x): return "-"
    return f"{x*100:.1f}%"

def num(x, d=2):
    if pd.isna(x): return "-"
    return f"{x:.{d}f}"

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

# ====== 计算指标 ======
print("[3] 计算流动性指标 (MA40)...")
liq_daily = compute_liquidity_with_ma(df_filtered, 40)
liq_level = liq_daily["liq_lag1"].reindex(dates_idx)
liq_mom = liq_daily["liq_chg_5d_lag1"].reindex(dates_idx)
liq_mom_p30 = float(liq_mom.dropna().quantile(0.30))

print("[4] 计算市场宽度...")
daily_ret_pivot = close_pivot.pct_change()
valid_count = daily_ret_pivot.notna().sum(axis=1)
up_count = (daily_ret_pivot > 0).sum(axis=1)
breadth = (up_count / valid_count.replace(0, np.nan))
breadth_ma10 = breadth.rolling(10).mean()
breadth_ma10_lag1 = breadth_ma10.shift(1).reindex(dates_idx)

print("[5] 计算小盘等权指数MA10...")
# 小盘等权指数
small_ret = close_pivot.pct_change()
small_eq_ret = small_ret.mean(axis=1)
small_idx = (1 + small_eq_ret).cumprod()
small_ma10 = small_idx.rolling(10).mean()
style_above_ma10 = (small_idx > small_ma10).shift(1).reindex(dates_idx)  # lag-1

print(f"  流动性动量P30阈值: {liq_mom_p30:.4f}")
print(f"  宽度MA10均值: {breadth_ma10.mean():.3f}")
print(f"  风格>MA10占比: {style_above_ma10.sum()/style_above_ma10.notna().sum():.1%}")

# ====== 基准回测 (无门控) ======
print("\n[6] 基准回测...")
dummy_signal = pd.Series(1.0, index=dates_idx)
daily_base, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
daily_base = daily_base.sort_index()
m_base = calc_metrics(aggregate_to_weekly(daily_base))
nav_base = (1 + daily_base).cumprod()
print(f"  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ====== 原始Scheme C ======
print("\n[7] 原始Scheme C回测...")
def build_scheme_c_signal(dates, liq_lv, liq_mm, brd, liq_exit_thr, breadth_exit_thr, liq_entry_thr):
    """原始Scheme C: 退出=宽度<thr AND 流动性动量<thr, 入场=流动性>thr"""
    signal = pd.Series(np.nan, index=dates)
    state = 1.0
    for d in dates:
        lv = liq_lv.loc[d] if d in liq_lv.index else np.nan
        mm = liq_mm.loc[d] if d in liq_mm.index else np.nan
        bv = brd.loc[d] if d in brd.index else np.nan
        if pd.isna(lv) or pd.isna(mm) or pd.isna(bv):
            signal[d] = state
            continue
        if state == 1.0:
            if bv < breadth_exit_thr and mm < liq_exit_thr:
                state = -1.0
        else:
            if lv > liq_entry_thr:
                state = 1.0
        signal[d] = state
    return signal

sig_c = build_scheme_c_signal(dates_idx, liq_level, liq_mom, breadth_ma10_lag1,
                               liq_mom_p30, 0.60, 1.0)
daily_c, log_c = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sig_c, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_c = daily_c.sort_index()
m_c = calc_metrics(aggregate_to_weekly(daily_c))
cash_c = sum(1 for l in log_c if l["position"] < 1.0) / len(log_c)
nav_c = (1 + daily_c).cumprod()
print(f"  Scheme C: Sharpe={m_c['sharpe']:+.2f} cum={m_c['cum']:+.0%} DD={m_c['dd']:+.1%} cash={cash_c:.0%}")

# ====== 方案D1：三重AND退出 ======
print("\n[8] 方案D1：三重AND退出...")
# 退出：breadth<0.60 AND liq_mom<P30 AND index<MA10
# 入场：liq>1.0
def build_d1_signal(dates, liq_lv, liq_mm, brd, style_flag,
                     liq_exit_thr, breadth_exit_thr, liq_entry_thr):
    signal = pd.Series(np.nan, index=dates)
    state = 1.0
    for d in dates:
        lv = liq_lv.loc[d] if d in liq_lv.index else np.nan
        mm = liq_mm.loc[d] if d in liq_mm.index else np.nan
        bv = brd.loc[d] if d in brd.index else np.nan
        sf = style_flag.loc[d] if d in style_flag.index else np.nan
        if pd.isna(lv) or pd.isna(mm) or pd.isna(bv) or pd.isna(sf):
            signal[d] = state
            continue
        if state == 1.0:
            # 三重确认退出：宽度差 AND 流动性差 AND 风格破位
            if bv < breadth_exit_thr and mm < liq_exit_thr and not sf:
                state = -1.0
        else:
            # 入场：流动性确认
            if lv > liq_entry_thr:
                state = 1.0
        signal[d] = state
    return signal

sig_d1 = build_d1_signal(dates_idx, liq_level, liq_mom, breadth_ma10_lag1, style_above_ma10,
                          liq_mom_p30, 0.60, 1.0)
daily_d1, log_d1 = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sig_d1, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_d1 = daily_d1.sort_index()
m_d1 = calc_metrics(aggregate_to_weekly(daily_d1))
cash_d1 = sum(1 for l in log_d1 if l["position"] < 1.0) / len(log_d1)
nav_d1 = (1 + daily_d1).cumprod()
print(f"  D1(三重AND退出): Sharpe={m_d1['sharpe']:+.2f} cum={m_d1['cum']:+.0%} DD={m_d1['dd']:+.1%} cash={cash_d1:.0%}")

# ====== 方案D2：风格入场确认 ======
print("\n[9] 方案D2：风格入场确认...")
# 退出：breadth<0.60 AND liq_mom<P30（同Scheme C）
# 入场：liq>1.0 AND index>MA10
def build_d2_signal(dates, liq_lv, liq_mm, brd, style_flag,
                     liq_exit_thr, breadth_exit_thr, liq_entry_thr):
    signal = pd.Series(np.nan, index=dates)
    state = 1.0
    for d in dates:
        lv = liq_lv.loc[d] if d in liq_lv.index else np.nan
        mm = liq_mm.loc[d] if d in liq_mm.index else np.nan
        bv = brd.loc[d] if d in brd.index else np.nan
        sf = style_flag.loc[d] if d in style_flag.index else np.nan
        if pd.isna(lv) or pd.isna(mm) or pd.isna(bv) or pd.isna(sf):
            signal[d] = state
            continue
        if state == 1.0:
            # 退出同Scheme C
            if bv < breadth_exit_thr and mm < liq_exit_thr:
                state = -1.0
        else:
            # 入场需要流动性 + 风格双确认
            if lv > liq_entry_thr and sf:
                state = 1.0
        signal[d] = state
    return signal

sig_d2 = build_d2_signal(dates_idx, liq_level, liq_mom, breadth_ma10_lag1, style_above_ma10,
                          liq_mom_p30, 0.60, 1.0)
daily_d2, log_d2 = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sig_d2, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_d2 = daily_d2.sort_index()
m_d2 = calc_metrics(aggregate_to_weekly(daily_d2))
cash_d2 = sum(1 for l in log_d2 if l["position"] < 1.0) / len(log_d2)
nav_d2 = (1 + daily_d2).cumprod()
print(f"  D2(风格入场确认): Sharpe={m_d2['sharpe']:+.2f} cum={m_d2['cum']:+.0%} DD={m_d2['dd']:+.1%} cash={cash_d2:.0%}")

# ====== 方案D3：风格独立OR退出 + 入场确认 ======
print("\n[10] 方案D3：风格OR退出+入场确认...")
# 退出：(breadth<0.60 AND liq_mom<P30) OR index<MA10
# 入场：liq>1.0 AND index>MA10
def build_d3_signal(dates, liq_lv, liq_mm, brd, style_flag,
                     liq_exit_thr, breadth_exit_thr, liq_entry_thr):
    signal = pd.Series(np.nan, index=dates)
    state = 1.0
    for d in dates:
        lv = liq_lv.loc[d] if d in liq_lv.index else np.nan
        mm = liq_mm.loc[d] if d in liq_mm.index else np.nan
        bv = brd.loc[d] if d in brd.index else np.nan
        sf = style_flag.loc[d] if d in style_flag.index else np.nan
        if pd.isna(lv) or pd.isna(mm) or pd.isna(bv) or pd.isna(sf):
            signal[d] = state
            continue
        if state == 1.0:
            # 退出：原Scheme C触发 OR 风格破位
            scheme_c_exit = (bv < breadth_exit_thr and mm < liq_exit_thr)
            style_exit = not sf
            if scheme_c_exit or style_exit:
                state = -1.0
        else:
            # 入场需要流动性 + 风格双确认
            if lv > liq_entry_thr and sf:
                state = 1.0
        signal[d] = state
    return signal

sig_d3 = build_d3_signal(dates_idx, liq_level, liq_mom, breadth_ma10_lag1, style_above_ma10,
                          liq_mom_p30, 0.60, 1.0)
daily_d3, log_d3 = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sig_d3, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_d3 = daily_d3.sort_index()
m_d3 = calc_metrics(aggregate_to_weekly(daily_d3))
cash_d3 = sum(1 for l in log_d3 if l["position"] < 1.0) / len(log_d3)
nav_d3 = (1 + daily_d3).cumprod()
print(f"  D3(风格OR退出): Sharpe={m_d3['sharpe']:+.2f} cum={m_d3['cum']:+.0%} DD={m_d3['dd']:+.1%} cash={cash_d3:.0%}")

# ====== 参数扫描：对D2做MA窗口和入场阈值敏感性分析 ======
print("\n[11] D2参数敏感性分析（MA窗口、流动性入场阈值）...")
ma_windows = [5, 10, 15, 20]
entry_levels = [0.9, 1.0, 1.1, 1.2]
sensitivity_results = []

for ma_win in ma_windows:
    style_ma = small_idx.rolling(ma_win).mean()
    style_flag_var = (small_idx > style_ma).shift(1).reindex(dates_idx)
    for el in entry_levels:
        sig = build_d2_signal(dates_idx, liq_level, liq_mom, breadth_ma10_lag1, style_flag_var,
                              liq_mom_p30, 0.60, el)
        gd, lg = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            sig, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
        gd = gd.sort_index()
        m = calc_metrics(aggregate_to_weekly(gd))
        cp = sum(1 for l in lg if l["position"] < 1.0) / len(lg)
        sensitivity_results.append({
            "MA窗口": ma_win, "流动性入场": el,
            "Sharpe": m["sharpe"], "累计收益": m["cum"],
            "最大回撤": m["dd"], "Calmar": m["calmar"], "空仓占比": cp
        })
        print(f"  MA{ma_win} entry>{el:.1f}: Sharpe={m['sharpe']:+.2f} cum={m['cum']:+.0%} DD={m['dd']:+.1%}")

sens_df = pd.DataFrame(sensitivity_results)

# ====== 对D3也做MA窗口敏感性 ======
print("\n[12] D3参数敏感性（MA窗口）...")
d3_sensitivity = []
for ma_win in ma_windows:
    style_ma = small_idx.rolling(ma_win).mean()
    style_flag_var = (small_idx > style_ma).shift(1).reindex(dates_idx)
    sig = build_d3_signal(dates_idx, liq_level, liq_mom, breadth_ma10_lag1, style_flag_var,
                          liq_mom_p30, 0.60, 1.0)
    gd, lg = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        sig, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
    gd = gd.sort_index()
    m = calc_metrics(aggregate_to_weekly(gd))
    cp = sum(1 for l in lg if l["position"] < 1.0) / len(lg)
    d3_sensitivity.append({
        "MA窗口": ma_win, "Sharpe": m["sharpe"], "累计收益": m["cum"],
        "最大回撤": m["dd"], "Calmar": m["calmar"], "空仓占比": cp
    })
    print(f"  D3-MA{ma_win}: Sharpe={m['sharpe']:+.2f} cum={m['cum']:+.0%} DD={m['dd']:+.1%} cash={cp:.0%}")

d3_sens_df = pd.DataFrame(d3_sensitivity)

# ====== 净值对比图 ======
print("\n[13] 生成对比图...")

fig1, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 11),
                                 gridspec_kw={'height_ratios': [3, 1]})
ax1.plot(nav_base.index, nav_base.values, 'gray', linewidth=1.0, alpha=0.5,
         label=f'无门控 Sharpe={m_base["sharpe"]:+.2f}')
ax1.plot(nav_c.index, nav_c.values, 'purple', linewidth=1.5,
         label=f'Scheme C Sharpe={m_c["sharpe"]:+.2f}')
ax1.plot(nav_d1.index, nav_d1.values, 'blue', linewidth=1.3,
         label=f'D1-三重AND退出 Sharpe={m_d1["sharpe"]:+.2f}')
ax1.plot(nav_d2.index, nav_d2.values, 'green', linewidth=1.3,
         label=f'D2-风格入场确认 Sharpe={m_d2["sharpe"]:+.2f}')
ax1.plot(nav_d3.index, nav_d3.values, 'red', linewidth=1.3,
         label=f'D3-风格OR退出 Sharpe={m_d3["sharpe"]:+.2f}')
ax1.set_ylabel('净值')
ax1.set_title('Scheme C + 风格趋势(MA10) 整合方案对比')
ax1.legend(fontsize=9, ncol=2)
ax1.grid(True, alpha=0.3)
ax1.set_yscale('log')

# 仓位对比
schemes = [("C原始", log_c, 'purple'), ("D1", log_d1, 'blue'),
           ("D2", log_d2, 'green'), ("D3", log_d3, 'red')]
for label, log_data, color in schemes:
    pos_s = pd.Series({l["date"]: l["position"] for l in log_data})
    ax2.fill_between(pos_s.index, pos_s.values, alpha=0.15, color=color, label=label)
ax2.set_ylabel('仓位')
ax2.set_xlabel('日期')
ax2.set_ylim(-0.1, 1.2)
ax2.legend(fontsize=9, ncol=4)
ax2.grid(True, alpha=0.3)
img_nav = fig_to_base64(fig1)

# 状态切换时间线（最优方案）
all_schemes = [("C", m_c, daily_c, log_c),
               ("D1", m_d1, daily_d1, log_d1),
               ("D2", m_d2, daily_d2, log_d2),
               ("D3", m_d3, daily_d3, log_d3)]
best_scheme = max(all_schemes, key=lambda x: x[1]["sharpe"])
bs_name, bs_m, bs_daily, bs_log = best_scheme

fig2, axes = plt.subplots(4, 1, figsize=(16, 14), sharex=True)
bs_nav = (1 + bs_daily).cumprod()
bs_pos = pd.Series({l["date"]: l["position"] for l in bs_log})
state_changes = bs_pos.diff().fillna(0) != 0
change_dates = bs_pos[state_changes]

axes[0].plot(bs_nav.index, bs_nav.values, 'darkgreen', linewidth=1.0,
             label=f'{bs_name} 净值')
for d in change_dates.index:
    if d in bs_nav.index:
        c = 'green' if bs_pos.loc[d] > 0.5 else 'red'
        axes[0].axvline(d, color=c, alpha=0.3, linewidth=0.8)
axes[0].set_ylabel('净值')
axes[0].set_title(f'最优方案 {bs_name} 状态切换（绿=入场 红=退出）')
axes[0].legend()
axes[0].grid(True, alpha=0.2)

axes[1].plot(liq_level.dropna().index, liq_level.dropna().values, 'darkorange', linewidth=0.8, label='流动性(lag1)')
axes[1].axhline(1.0, color='green', linewidth=0.8, linestyle='--', label='入场线1.0')
axes[1].set_ylabel('流动性')
axes[1].legend(fontsize=8)
axes[1].grid(True, alpha=0.2)

axes[2].plot(breadth_ma10_lag1.dropna().index, breadth_ma10_lag1.dropna().values * 100,
             'steelblue', linewidth=0.8, label='宽度MA10(lag1)')
axes[2].axhline(60, color='red', linewidth=0.8, linestyle='--', label='退出阈值60%')
axes[2].set_ylabel('宽度(%)')
axes[2].legend(fontsize=8)
axes[2].grid(True, alpha=0.2)

# 风格趋势
axes[3].plot(small_idx.index, small_idx.values, 'k-', linewidth=0.8, label='小盘等权指数')
axes[3].plot(small_ma10.index, small_ma10.values, 'r--', linewidth=0.8, label='MA10')
for d in change_dates.index:
    if d in small_idx.index:
        c = 'green' if bs_pos.loc[d] > 0.5 else 'red'
        axes[3].axvline(d, color=c, alpha=0.2, linewidth=0.8)
axes[3].set_ylabel('小盘指数')
axes[3].set_xlabel('日期')
axes[3].legend(fontsize=8)
axes[3].grid(True, alpha=0.2)
img_timeline = fig_to_base64(fig2)

# D2敏感性热力图
fig3, axes3 = plt.subplots(1, 3, figsize=(18, 5))
for ax, metric, cmap in zip(axes3, ["Sharpe", "累计收益", "最大回撤"],
                             ['RdYlGn', 'RdYlGn', 'RdYlGn_r']):
    pivot = sens_df.pivot_table(index="MA窗口", columns="流动性入场", values=metric, aggfunc='first')
    im = ax.imshow(pivot.values, cmap=cmap, aspect='auto')
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels([f'{x:.1f}' for x in pivot.columns], fontsize=9)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels([f'MA{int(x)}' for x in pivot.index], fontsize=9)
    ax.set_xlabel('流动性入场阈值')
    ax.set_ylabel('风格MA窗口')
    ax.set_title(f'D2: {metric}')
    for i in range(len(pivot.index)):
        for j in range(len(pivot.columns)):
            v = pivot.values[i, j]
            if not np.isnan(v):
                txt = f'{v:+.2f}' if metric == "Sharpe" else f'{v:+.0%}'
                ax.text(j, i, txt, ha='center', va='center', fontsize=9, fontweight='bold')
    plt.colorbar(im, ax=ax, shrink=0.8)
plt.tight_layout()
img_heatmap = fig_to_base64(fig3)

# ====== 年度对比 ======
print("\n[14] 年度对比...")
yearly_base = calc_yearly(daily_base)
yearly_c = calc_yearly(daily_c)
yearly_d1 = calc_yearly(daily_d1)
yearly_d2 = calc_yearly(daily_d2)
yearly_d3 = calc_yearly(daily_d3)

# ====== 生成HTML ======
print("\n[15] 生成HTML报告...")

html_parts = []
html_parts.append("""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>风格趋势(MA10) + Scheme C 整合实验</title>
<style>
body{font-family:'Segoe UI',sans-serif;max-width:1400px;margin:auto;padding:20px;background:#f5f5f5}
h1{color:#1a1a2e;border-bottom:3px solid #00695c;padding-bottom:10px}
h2{color:#16213e;margin-top:40px;border-left:4px solid #00695c;padding-left:12px}
h3{color:#004d40;margin-top:20px}
.card{background:white;border-radius:8px;padding:20px;margin:15px 0;box-shadow:0 2px 8px rgba(0,0,0,0.1)}
table{border-collapse:collapse;width:100%;margin:10px 0}
th,td{border:1px solid #ddd;padding:8px;text-align:center;font-size:13px}
th{background:#00695c;color:white}
tr:nth-child(even){background:#f9f9f9}
tr:hover{background:#e0f2f1}
.pos{color:#27ae60;font-weight:bold} .neg{color:#e74c3c;font-weight:bold}
.best{background:#e8f5e9!important;font-weight:bold}
.highlight{background:#e0f2f1;padding:15px;border-radius:5px;border-left:4px solid #00695c;margin:10px 0}
.warn{background:#fff3cd;padding:15px;border-radius:5px;border-left:4px solid #ffc107;margin:10px 0}
img{max-width:100%;height:auto;border-radius:4px}
</style></head><body>
<h1>风格趋势(MA10) + Scheme C 整合实验</h1>
<div class="highlight">
<strong>实验背景：</strong>Scheme C（退出=宽度&lt;0.60 AND 流动性动量&lt;P30, 入场=流动性&gt;1.0）已获得Sharpe +1.51。<br>
现在加入第三维度：小盘等权指数是否&gt;MA10（风格趋势），测试三种整合方式。<br><br>
<strong>D1 三重AND退出：</strong>退出需三信号全部确认（极保守，少退出）<br>
<strong>D2 风格入场确认：</strong>退出不变，入场需风格趋势也确认（更谨慎入场）<br>
<strong>D3 风格OR退出+入场确认：</strong>风格破位可独立触发退出（最积极过滤）
</div>
""")

# §1 核心对比
html_parts.append(f"""
<h2>§1 核心方案对比</h2>
<div class="card">
<img src="data:image/png;base64,{img_nav}" alt="净值对比">
</div>
<div class="card">
<table>
<tr><th>方案</th><th>Sharpe</th><th>累计收益</th><th>年化收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for name, m, cash in [("无门控", m_base, 0),
                       ("Scheme C", m_c, cash_c),
                       ("D1-三重AND退出", m_d1, cash_d1),
                       ("D2-风格入场确认", m_d2, cash_d2),
                       ("D3-风格OR退出", m_d3, cash_d3)]:
    best_cls = " class='best'" if m["sharpe"] == max(m_c["sharpe"], m_d1["sharpe"], m_d2["sharpe"], m_d3["sharpe"]) and name != "无门控" else ""
    s_cls = 'pos' if m['sharpe'] > 0 else 'neg'
    c_cls = 'pos' if m['cum'] > 0 else 'neg'
    d_cls = 'neg' if m['dd'] < -0.20 else 'pos'
    html_parts.append(
        f"<tr{best_cls}><td>{name}</td>"
        f"<td class='{s_cls}'>{m['sharpe']:+.2f}</td>"
        f"<td class='{c_cls}'>{m['cum']:+.0%}</td>"
        f"<td class='{c_cls}'>{m['ann_ret']:+.1%}</td>"
        f"<td class='{d_cls}'>{m['dd']:+.1%}</td>"
        f"<td>{m['calmar']:.2f}</td>"
        f"<td>{cash:.0%}</td></tr>"
    )
html_parts.append("</table></div>")

# §2 状态切换时间线
html_parts.append(f"""
<h2>§2 最优方案 {bs_name} 状态切换时间线</h2>
<div class="card">
<img src="data:image/png;base64,{img_timeline}" alt="状态切换">
</div>
""")

# §3 D2敏感性
html_parts.append(f"""
<h2>§3 D2参数敏感性（MA窗口 × 流动性入场阈值）</h2>
<div class="card">
<img src="data:image/png;base64,{img_heatmap}" alt="D2热力图">
<table>
<tr><th>MA窗口</th><th>流动性入场</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for _, r in sens_df.sort_values("Sharpe", ascending=False).head(8).iterrows():
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(
        f"<tr><td>MA{int(r['MA窗口'])}</td><td>{r['流动性入场']:.1f}</td>"
        f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
        f"<td>{r['累计收益']:+.0%}</td>"
        f"<td>{r['最大回撤']:+.1%}</td>"
        f"<td>{r['Calmar']:.2f}</td>"
        f"<td>{r['空仓占比']:.0%}</td></tr>"
    )
html_parts.append("</table></div>")

# §4 D3敏感性
html_parts.append("""
<h2>§4 D3 MA窗口敏感性</h2>
<div class="card">
<table>
<tr><th>MA窗口</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for _, r in d3_sens_df.sort_values("Sharpe", ascending=False).iterrows():
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(
        f"<tr><td>MA{int(r['MA窗口'])}</td>"
        f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
        f"<td>{r['累计收益']:+.0%}</td>"
        f"<td>{r['最大回撤']:+.1%}</td>"
        f"<td>{r['Calmar']:.2f}</td>"
        f"<td>{r['空仓占比']:.0%}</td></tr>"
    )
html_parts.append("</table></div>")

# §5 年度分解
html_parts.append("""
<h2>§5 年度收益对比</h2>
<div class="card">
<table>
<tr><th>年份</th><th>无门控</th><th>Scheme C</th><th>D1-三重AND</th><th>D2-风格入场</th><th>D3-风格OR退出</th></tr>
""")
years = sorted(set(yearly_base.keys()) | set(yearly_c.keys()))
for y in years:
    row = f"<tr><td>{y}</td>"
    for yd in [yearly_base, yearly_c, yearly_d1, yearly_d2, yearly_d3]:
        if y in yd:
            v = yd[y]
            cum = v["cum"] if isinstance(v, dict) else v
            cls = 'pos' if cum > 0 else 'neg'
            row += f"<td class='{cls}'>{cum:+.1%}</td>"
        else:
            row += "<td>-</td>"
    row += "</tr>"
    html_parts.append(row)
html_parts.append("</table></div>")

# §6 结论
html_parts.append(f"""
<h2>§6 结论与建议</h2>
<div class="card">
<div class="highlight">
<strong>核心发现：</strong><br>
• Scheme C 基准: Sharpe={m_c['sharpe']:+.2f}, DD={m_c['dd']:+.1%}, 空仓={cash_c:.0%}<br>
• D1 三重AND退出: Sharpe={m_d1['sharpe']:+.2f}, DD={m_d1['dd']:+.1%}, 空仓={cash_d1:.0%}<br>
• D2 风格入场确认: Sharpe={m_d2['sharpe']:+.2f}, DD={m_d2['dd']:+.1%}, 空仓={cash_d2:.0%}<br>
• D3 风格OR退出: Sharpe={m_d3['sharpe']:+.2f}, DD={m_d3['dd']:+.1%}, 空仓={cash_d3:.0%}<br>
</div>
<div class="highlight">
<strong>逻辑分析：</strong><br>
• D1（三重AND）= 减少退出次数 → 如果Sharpe高，说明原Scheme C退出有时过早<br>
• D2（风格入场）= 延迟入场 → 如果Sharpe高，说明过早入场带来了损失<br>
• D3（风格OR退出）= 增加退出 → 如果Sharpe高，说明风格破位确实有独立择时价值<br>
</div>
</div>
""")

html_parts.append("</body></html>")

html_content = "\n".join(html_parts)
output_path = os.path.join(os.path.dirname(__file__), "report_style_scheme_c.html")
with open(output_path, "w", encoding="utf-8") as f:
    f.write(html_content)
print(f"\n[完成] 报告已保存: {output_path}")
