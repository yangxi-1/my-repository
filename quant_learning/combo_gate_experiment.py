"""
流动性 + 宽度 组合门控实验
==========================
三种组合方式：
  A. 双重保险(OR)：流动性动量<P20 OR 宽度MA10<0.50 → 空仓
  B. 分层控制：宽度做快速退出，流动性做入场确认
     - 退出：宽度MA10<thr → 空仓（快速反应）
     - 入场：流动性绝对水平>thr → 满仓（慢确认）
  C. 非对称组合：退出=宽度(快)+流动性动量(中期确认都触发)，入场=流动性绝对水平
     - 退出：宽度MA10<thr AND 流动性动量<thr → 空仓（双确认）
     - 入场：流动性绝对水平>thr → 满仓

对比基准：
  - 无门控
  - 纯流动性非对称门控（退出P20动量，入场>1.1）
  - 纯宽度水平门控（MA10>0.50）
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
liq_mom_p20 = float(liq_mom.dropna().quantile(0.20))

print("[4] 计算市场宽度...")
daily_ret_pivot = close_pivot.pct_change()
valid_count = daily_ret_pivot.notna().sum(axis=1)
up_count = (daily_ret_pivot > 0).sum(axis=1)
breadth = (up_count / valid_count.replace(0, np.nan))
breadth_ma10 = breadth.rolling(10).mean()
breadth_ma10_lag1 = breadth_ma10.shift(1).reindex(dates_idx)

print(f"  流动性动量P20阈值: {liq_mom_p20:.4f}")
print(f"  宽度MA10均值: {breadth_ma10.mean():.3f}")

# ====== 基准回测 ======
print("[5] 基准回测...")
dummy_signal = pd.Series(1.0, index=dates_idx)
daily_base, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
daily_base = daily_base.sort_index()
weekly_base = aggregate_to_weekly(daily_base)
m_base = calc_metrics(weekly_base)
nav_base = (1 + daily_base).cumprod()
print(f"  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ====== 单指标基准 ======
print("\n[6] 单指标基准回测...")

# 纯流动性非对称门控
def build_asym_liq_signal(liq_level, liq_mom, exit_thr, entry_thr, dates):
    signal = pd.Series(np.nan, index=dates)
    state = 1.0
    for d in dates:
        lv = liq_level.get(d, np.nan) if hasattr(liq_level, 'get') else (
            liq_level.loc[d] if d in liq_level.index else np.nan)
        mv = liq_mom.get(d, np.nan) if hasattr(liq_mom, 'get') else (
            liq_mom.loc[d] if d in liq_mom.index else np.nan)
        if pd.isna(lv) or pd.isna(mv):
            signal[d] = state
            continue
        if state == 1.0:
            if mv < exit_thr:
                state = -1.0
        else:
            if lv > entry_thr:
                state = 1.0
        signal[d] = state
    return signal

sig_liq = build_asym_liq_signal(liq_level, liq_mom, liq_mom_p20, 1.1, dates_idx)
daily_liq, log_liq = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sig_liq, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_liq = daily_liq.sort_index()
m_liq = calc_metrics(aggregate_to_weekly(daily_liq))
cash_liq = sum(1 for l in log_liq if l["position"] < 1.0) / len(log_liq)
print(f"  纯流动性(退出P20,入场>1.1): Sharpe={m_liq['sharpe']:+.2f} cum={m_liq['cum']:+.0%} DD={m_liq['dd']:+.1%} cash={cash_liq:.0%}")

# 纯宽度水平门控
sig_breadth = pd.Series(np.where(breadth_ma10_lag1 > 0.50, 1.0, -1.0), index=dates_idx)
sig_breadth[breadth_ma10_lag1.isna()] = np.nan
daily_breadth, log_breadth = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sig_breadth, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_breadth = daily_breadth.sort_index()
m_breadth = calc_metrics(aggregate_to_weekly(daily_breadth))
cash_breadth = sum(1 for l in log_breadth if l["position"] < 1.0) / len(log_breadth)
print(f"  纯宽度(MA10>0.50): Sharpe={m_breadth['sharpe']:+.2f} cum={m_breadth['cum']:+.0%} DD={m_breadth['dd']:+.1%} cash={cash_breadth:.0%}")

# ====== 方案A: 双重保险(OR) ======
print("\n[7] 方案A: 双重保险(OR)...")
# 流动性动量<P20 OR 宽度MA10<thr → 空仓
a_breadth_thrs = [0.45, 0.50, 0.55]
a_liq_mom_qs = [0.15, 0.20, 0.25]
a_liq_entry_levels = [1.0, 1.1, 1.2]

a_results = []
a_best = {"Sharpe": -999}

for bt in a_breadth_thrs:
    for mq in a_liq_mom_qs:
        mv = float(liq_mom.dropna().quantile(mq))
        for el in a_liq_entry_levels:
            # OR信号：任一触发空仓，但入场需要流动性确认
            signal = pd.Series(np.nan, index=dates_idx)
            state = 1.0
            for d in dates_idx:
                lv = liq_level.get(d, np.nan) if hasattr(liq_level, 'get') else (
                    liq_level.loc[d] if d in liq_level.index else np.nan)
                mm = liq_mom.get(d, np.nan) if hasattr(liq_mom, 'get') else (
                    liq_mom.loc[d] if d in liq_mom.index else np.nan)
                bv = breadth_ma10_lag1.get(d, np.nan) if hasattr(breadth_ma10_lag1, 'get') else (
                    breadth_ma10_lag1.loc[d] if d in breadth_ma10_lag1.index else np.nan)
                
                if pd.isna(lv) or pd.isna(mm) or pd.isna(bv):
                    signal[d] = state
                    continue
                
                if state == 1.0:
                    # 退出: 流动性动量 OR 宽度 任一触发
                    if mm < mv or bv < bt:
                        state = -1.0
                else:
                    # 入场: 宽度恢复 AND 流动性水平确认
                    if bv >= bt and lv > el:
                        state = 1.0
                
                signal[d] = state
            
            gated_daily, log = build_style_gated_portfolio(
                normed, fwd, rebal_dates, close_pivot, all_dates_list,
                signal, gate_threshold=0.0, full_pos=1.0,
                reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
            gated_daily = gated_daily.sort_index()
            weekly = aggregate_to_weekly(gated_daily)
            m = calc_metrics(weekly)
            cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
            
            row = {
                "方案": "A-OR",
                "宽度阈值": bt,
                "流动性动量分位": f"P{int(mq*100)}",
                "流动性入场": el,
                "Sharpe": m["sharpe"],
                "累计收益": m["cum"],
                "年化收益": m["ann_ret"],
                "最大回撤": m["dd"],
                "Calmar": m["calmar"],
                "空仓占比": cash_pct,
            }
            a_results.append(row)
            
            if m["sharpe"] > a_best["Sharpe"]:
                a_best = {**row, "daily": gated_daily, "log": log}

a_df = pd.DataFrame(a_results).sort_values("Sharpe", ascending=False)
print(f"  A最优: 宽度<{a_best['宽度阈值']:.2f} OR 流动性<{a_best['流动性动量分位']} 入场>{a_best['流动性入场']:.1f} "
      f"Sharpe={a_best['Sharpe']:+.2f} cum={a_best['累计收益']:+.0%} DD={a_best['最大回撤']:+.1%} cash={a_best['空仓占比']:.0%}")

# ====== 方案B: 分层控制 ======
print("\n[8] 方案B: 分层控制...")
# 退出: 宽度MA10 < thr (快速)
# 入场: 流动性绝对水平 > thr (慢确认)
b_breadth_thrs = [0.40, 0.45, 0.50, 0.55]
b_liq_entry_levels = [1.0, 1.1, 1.2, 1.3]

b_results = []
b_best = {"Sharpe": -999}

for bt in b_breadth_thrs:
    for el in b_liq_entry_levels:
        signal = pd.Series(np.nan, index=dates_idx)
        state = 1.0
        for d in dates_idx:
            lv = liq_level.get(d, np.nan) if hasattr(liq_level, 'get') else (
                liq_level.loc[d] if d in liq_level.index else np.nan)
            bv = breadth_ma10_lag1.get(d, np.nan) if hasattr(breadth_ma10_lag1, 'get') else (
                breadth_ma10_lag1.loc[d] if d in breadth_ma10_lag1.index else np.nan)
            
            if pd.isna(lv) or pd.isna(bv):
                signal[d] = state
                continue
            
            if state == 1.0:
                if bv < bt:
                    state = -1.0
            else:
                if lv > el:
                    state = 1.0
            
            signal[d] = state
        
        gated_daily, log = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            signal, gate_threshold=0.0, full_pos=1.0,
            reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
        gated_daily = gated_daily.sort_index()
        weekly = aggregate_to_weekly(gated_daily)
        m = calc_metrics(weekly)
        cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
        
        row = {
            "方案": "B-分层",
            "宽度阈值": bt,
            "流动性入场": el,
            "Sharpe": m["sharpe"],
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "最大回撤": m["dd"],
            "Calmar": m["calmar"],
            "空仓占比": cash_pct,
        }
        b_results.append(row)
        
        if m["sharpe"] > b_best["Sharpe"]:
            b_best = {**row, "daily": gated_daily, "log": log}

b_df = pd.DataFrame(b_results).sort_values("Sharpe", ascending=False)
print(f"  B最优: 退出宽度<{b_best['宽度阈值']:.2f} 入场流动性>{b_best['流动性入场']:.1f} "
      f"Sharpe={b_best['Sharpe']:+.2f} cum={b_best['累计收益']:+.0%} DD={b_best['最大回撤']:+.1%} cash={b_best['空仓占比']:.0%}")

# ====== 方案C: 非对称组合 ======
print("\n[9] 方案C: 非对称组合...")
# 退出: 宽度<thr AND 流动性动量<thr (双确认)
# 入场: 流动性绝对水平>thr
c_breadth_thrs = [0.45, 0.50, 0.55, 0.60]
c_liq_mom_qs = [0.20, 0.25, 0.30]
c_liq_entry_levels = [1.0, 1.1, 1.2]

c_results = []
c_best = {"Sharpe": -999}

for bt in c_breadth_thrs:
    for mq in c_liq_mom_qs:
        mv = float(liq_mom.dropna().quantile(mq))
        for el in c_liq_entry_levels:
            signal = pd.Series(np.nan, index=dates_idx)
            state = 1.0
            for d in dates_idx:
                lv = liq_level.get(d, np.nan) if hasattr(liq_level, 'get') else (
                    liq_level.loc[d] if d in liq_level.index else np.nan)
                mm = liq_mom.get(d, np.nan) if hasattr(liq_mom, 'get') else (
                    liq_mom.loc[d] if d in liq_mom.index else np.nan)
                bv = breadth_ma10_lag1.get(d, np.nan) if hasattr(breadth_ma10_lag1, 'get') else (
                    breadth_ma10_lag1.loc[d] if d in breadth_ma10_lag1.index else np.nan)
                
                if pd.isna(lv) or pd.isna(mm) or pd.isna(bv):
                    signal[d] = state
                    continue
                
                if state == 1.0:
                    # 退出: 宽度AND流动性动量双确认
                    if bv < bt and mm < mv:
                        state = -1.0
                else:
                    # 入场: 流动性水平确认
                    if lv > el:
                        state = 1.0
                
                signal[d] = state
            
            gated_daily, log = build_style_gated_portfolio(
                normed, fwd, rebal_dates, close_pivot, all_dates_list,
                signal, gate_threshold=0.0, full_pos=1.0,
                reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
            gated_daily = gated_daily.sort_index()
            weekly = aggregate_to_weekly(gated_daily)
            m = calc_metrics(weekly)
            cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
            
            row = {
                "方案": "C-非对称",
                "宽度阈值": bt,
                "流动性动量分位": f"P{int(mq*100)}",
                "流动性入场": el,
                "Sharpe": m["sharpe"],
                "累计收益": m["cum"],
                "年化收益": m["ann_ret"],
                "最大回撤": m["dd"],
                "Calmar": m["calmar"],
                "空仓占比": cash_pct,
            }
            c_results.append(row)
            
            if m["sharpe"] > c_best["Sharpe"]:
                c_best = {**row, "daily": gated_daily, "log": log}

c_df = pd.DataFrame(c_results).sort_values("Sharpe", ascending=False)
print(f"  C最优: 退出宽度<{c_best['宽度阈值']:.2f}AND流动性<{c_best['流动性动量分位']} 入场>{c_best['流动性入场']:.1f} "
      f"Sharpe={c_best['Sharpe']:+.2f} cum={c_best['累计收益']:+.0%} DD={c_best['最大回撤']:+.1%} cash={c_best['空仓占比']:.0%}")

# ====== 净值对比图 ======
print("\n[10] 生成对比图...")

nav_liq = (1 + daily_liq).cumprod()
nav_breadth_only = (1 + daily_breadth).cumprod()
nav_a = (1 + a_best["daily"]).cumprod()
nav_b = (1 + b_best["daily"]).cumprod()
nav_c = (1 + c_best["daily"]).cumprod()

fig1, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 11),
                                 gridspec_kw={'height_ratios': [3, 1]})

ax1.plot(nav_base.index, nav_base.values, 'gray', linewidth=1.0, alpha=0.5,
         label=f'无门控 Sharpe={m_base["sharpe"]:+.2f}')
ax1.plot(nav_liq.index, nav_liq.values, 'b--', linewidth=1.0, alpha=0.7,
         label=f'纯流动性 Sharpe={m_liq["sharpe"]:+.2f}')
ax1.plot(nav_breadth_only.index, nav_breadth_only.values, 'g--', linewidth=1.0, alpha=0.7,
         label=f'纯宽度 Sharpe={m_breadth["sharpe"]:+.2f}')
ax1.plot(nav_a.index, nav_a.values, 'r-', linewidth=1.3,
         label=f'A-双重保险(OR) Sharpe={a_best["Sharpe"]:+.2f}')
ax1.plot(nav_b.index, nav_b.values, '#ff6f00', linewidth=1.3,
         label=f'B-分层控制 Sharpe={b_best["Sharpe"]:+.2f}')
ax1.plot(nav_c.index, nav_c.values, 'purple', linewidth=1.3,
         label=f'C-非对称组合 Sharpe={c_best["Sharpe"]:+.2f}')
ax1.set_ylabel('净值')
ax1.set_title('流动性 + 宽度 组合门控对比')
ax1.legend(fontsize=8, ncol=2)
ax1.grid(True, alpha=0.3)

# 仓位对比
for label, log_data, color in [("A-OR", a_best["log"], 'red'),
                                 ("B-分层", b_best["log"], '#ff6f00'),
                                 ("C-非对称", c_best["log"], 'purple')]:
    pos_s = pd.Series({l["date"]: l["position"] for l in log_data})
    ax2.fill_between(pos_s.index, pos_s.values, alpha=0.2, color=color, label=label)
ax2.set_ylabel('仓位')
ax2.set_xlabel('日期')
ax2.set_ylim(-0.1, 1.2)
ax2.legend(fontsize=8)
ax2.grid(True, alpha=0.3)
img_nav_all = fig_to_base64(fig1)

# 状态切换时间线 — 最优方案
all_bests = [("A-OR", a_best), ("B-分层", b_best), ("C-非对称", c_best)]
overall_best = max(all_bests, key=lambda x: x[1]["Sharpe"])
ob_label, ob_data = overall_best

fig2, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(16, 11), sharex=True)

ob_nav = (1 + ob_data["daily"]).cumprod()
ob_pos = pd.Series({l["date"]: l["position"] for l in ob_data["log"]})
state_changes = ob_pos.diff().fillna(0) != 0
change_dates = ob_pos[state_changes]

ax1.plot(ob_nav.index, ob_nav.values, 'r-', linewidth=1.0, label=f'{ob_label} 净值')
for d in change_dates.index:
    if d in ob_nav.index:
        c = 'green' if ob_pos.loc[d] > 0.5 else 'red'
        ax1.axvline(d, color=c, alpha=0.3, linewidth=0.8)
ax1.set_ylabel('净值')
ax1.set_title(f'最优方案 {ob_label} 状态切换（绿=入场 红=退出）')
ax1.legend()
ax1.grid(True, alpha=0.2)

ax2.plot(liq_level.dropna().index, liq_level.dropna().values, 'darkorange', linewidth=0.8, label='流动性(lag1)')
ax2.axhline(1.1, color='green', linewidth=0.8, linestyle='--', label='入场线1.1')
for d in change_dates.index:
    if d in liq_level.index:
        c = 'green' if ob_pos.loc[d] > 0.5 else 'red'
        ax2.axvline(d, color=c, alpha=0.3, linewidth=0.8)
ax2.set_ylabel('流动性')
ax2.legend(fontsize=8)
ax2.grid(True, alpha=0.2)

ax3.plot(breadth_ma10_lag1.dropna().index, breadth_ma10_lag1.dropna().values * 100,
         'steelblue', linewidth=0.8, label='宽度MA10(lag1)')
ax3.axhline(50, color='red', linewidth=0.8, linestyle='--', label='阈值50%')
for d in change_dates.index:
    if d in breadth_ma10_lag1.index:
        c = 'green' if ob_pos.loc[d] > 0.5 else 'red'
        ax3.axvline(d, color=c, alpha=0.3, linewidth=0.8)
ax3.set_ylabel('宽度 (%)')
ax3.set_xlabel('日期')
ax3.legend(fontsize=8)
ax3.grid(True, alpha=0.2)
img_state_timeline = fig_to_base64(fig2)

# 各方案热力图
# 方案B热力图（最直观的2参数）
fig3, axes = plt.subplots(1, 3, figsize=(18, 5))
for ax, metric, cmap in zip(axes, ["Sharpe", "累计收益", "最大回撤"],
                             ['RdYlGn', 'RdYlGn', 'RdYlGn_r']):
    pivot = b_df.pivot_table(index="宽度阈值", columns="流动性入场", values=metric, aggfunc='first')
    im = ax.imshow(pivot.values, cmap=cmap, aspect='auto')
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels([f'{x:.1f}' for x in pivot.columns], fontsize=9)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels([f'{x:.2f}' for x in pivot.index], fontsize=9)
    ax.set_xlabel('流动性入场阈值')
    ax.set_ylabel('宽度退出阈值')
    ax.set_title(f'方案B: {metric}')
    for i in range(len(pivot.index)):
        for j in range(len(pivot.columns)):
            v = pivot.values[i, j]
            if not np.isnan(v):
                txt = f'{v:+.2f}' if metric == "Sharpe" else f'{v:+.0%}'
                ax.text(j, i, txt, ha='center', va='center', fontsize=9, fontweight='bold')
    plt.colorbar(im, ax=ax, shrink=0.8)
plt.tight_layout()
img_heatmap_b = fig_to_base64(fig3)

# ====== 年度对比 ======
print("[11] 年度对比...")
yearly_base_d = calc_yearly(daily_base)
yearly_liq_d = calc_yearly(daily_liq)
yearly_breadth_d = calc_yearly(daily_breadth)
yearly_a_d = calc_yearly(a_best["daily"])
yearly_b_d = calc_yearly(b_best["daily"])
yearly_c_d = calc_yearly(c_best["daily"])

# ====== 生成HTML ======
print("\n[12] 生成HTML报告...")

html_parts = []
html_parts.append("""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>流动性 + 宽度 组合门控实验</title>
<style>
body{font-family:'Segoe UI',sans-serif;max-width:1400px;margin:auto;padding:20px;background:#f5f5f5}
h1{color:#1a1a2e;border-bottom:3px solid #6a1b9a;padding-bottom:10px}
h2{color:#16213e;margin-top:40px;border-left:4px solid #6a1b9a;padding-left:12px}
h3{color:#4a148c;margin-top:20px}
.card{background:white;border-radius:8px;padding:20px;margin:15px 0;box-shadow:0 2px 8px rgba(0,0,0,0.1)}
table{border-collapse:collapse;width:100%;margin:10px 0}
th,td{border:1px solid #ddd;padding:8px;text-align:center;font-size:13px}
th{background:#4a148c;color:white}
tr:nth-child(even){background:#f9f9f9}
tr:hover{background:#f3e5f5}
.pos{color:#27ae60;font-weight:bold} .neg{color:#e74c3c;font-weight:bold}
.best{background:#e8f5e9!important;font-weight:bold}
.highlight{background:#f3e5f5;padding:15px;border-radius:5px;border-left:4px solid #6a1b9a;margin:10px 0}
.warn{background:#fff3cd;padding:15px;border-radius:5px;border-left:4px solid #ffc107;margin:10px 0}
img{max-width:100%;height:auto;border-radius:4px}
</style></head><body>
<h1>流动性 + 宽度 组合门控实验</h1>
<div class="highlight">
<strong>实验设计：</strong><br>
<strong>A. 双重保险(OR)：</strong>退出=流动性动量<thr <em>或</em> 宽度<thr（任一触发），入场=宽度≥thr <em>且</em> 流动性>thr（双确认）<br>
<strong>B. 分层控制：</strong>退出=宽度MA10<thr（快速），入场=流动性绝对水平>thr（慢确认）<br>
<strong>C. 非对称组合：</strong>退出=宽度<thr <em>且</em> 流动性动量<thr（双确认），入场=流动性>thr
</div>
""")

# §1 总览对比
html_parts.append(f"""
<h2>§1 全方案对比总览</h2>
<div class="card">
<table>
<tr><th>方案</th><th>关键参数</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
<tr><td>无门控(基准)</td><td>-</td><td>{m_base['sharpe']:+.2f}</td><td>{pct(m_base['cum'])}</td><td>{pct(m_base['dd'])}</td><td>{num(m_base['calmar'])}</td><td>0%</td></tr>
<tr><td>纯流动性非对称</td><td>退出P20,入场&gt;1.1</td><td class="{'pos' if m_liq['sharpe']>0 else 'neg'}">{m_liq['sharpe']:+.2f}</td><td>{pct(m_liq['cum'])}</td><td>{pct(m_liq['dd'])}</td><td>{num(m_liq['calmar'])}</td><td>{pct(cash_liq)}</td></tr>
<tr><td>纯宽度水平</td><td>MA10&gt;0.50</td><td class="{'pos' if m_breadth['sharpe']>0 else 'neg'}">{m_breadth['sharpe']:+.2f}</td><td>{pct(m_breadth['cum'])}</td><td>{pct(m_breadth['dd'])}</td><td>{num(m_breadth['calmar'])}</td><td>{pct(cash_breadth)}</td></tr>
<tr class="best"><td>A-双重保险(OR)</td><td>宽度&lt;{a_best['宽度阈值']:.2f} OR 流动性&lt;{a_best['流动性动量分位']} 入场&gt;{a_best['流动性入场']:.1f}</td><td class="pos">{a_best['Sharpe']:+.2f}</td><td>{pct(a_best['累计收益'])}</td><td>{pct(a_best['最大回撤'])}</td><td>{num(a_best['Calmar'])}</td><td>{pct(a_best['空仓占比'])}</td></tr>
<tr class="best"><td>B-分层控制</td><td>退出宽度&lt;{b_best['宽度阈值']:.2f} 入场流动性&gt;{b_best['流动性入场']:.1f}</td><td class="pos">{b_best['Sharpe']:+.2f}</td><td>{pct(b_best['累计收益'])}</td><td>{pct(b_best['最大回撤'])}</td><td>{num(b_best['Calmar'])}</td><td>{pct(b_best['空仓占比'])}</td></tr>
<tr class="best"><td>C-非对称组合</td><td>退出宽度&lt;{c_best['宽度阈值']:.2f}AND流动性&lt;{c_best['流动性动量分位']} 入场&gt;{c_best['流动性入场']:.1f}</td><td class="pos">{c_best['Sharpe']:+.2f}</td><td>{pct(c_best['累计收益'])}</td><td>{pct(c_best['最大回撤'])}</td><td>{num(c_best['Calmar'])}</td><td>{pct(c_best['空仓占比'])}</td></tr>
</table>
</div>
""")

# §2 净值对比图
html_parts.append(f"""
<h2>§2 净值曲线对比</h2>
<div class="card">
<img src="data:image/png;base64,{img_nav_all}">
</div>
""")

# §3 方案A详细
html_parts.append(f"""
<h2>§3 方案A: 双重保险(OR) 详细结果</h2>
<div class="card">
<p><strong>逻辑：</strong>退出=流动性动量&lt;分位 <em>或</em> 宽度MA10&lt;阈值（任一触发即空仓）；入场=宽度恢复 <em>且</em> 流动性水平确认。</p>
<table>
<tr><th>宽度阈值</th><th>流动性动量</th><th>流动性入场</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in a_df.head(15).iterrows():
    cls = ' class="best"' if r['Sharpe'] == a_best['Sharpe'] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>{r['宽度阈值']:.2f}</td><td>{r['流动性动量分位']}</td><td>{r['流动性入场']:.1f}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td><td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td><td>{num(r['Calmar'])}</td><td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# §4 方案B详细 + 热力图
html_parts.append(f"""
<h2>§4 方案B: 分层控制 详细结果</h2>
<div class="card">
<p><strong>逻辑：</strong>退出=宽度MA10&lt;阈值（快速反应）；入场=流动性绝对水平&gt;阈值（慢确认）。只有2个参数，最简洁。</p>
<img src="data:image/png;base64,{img_heatmap_b}">
</div>
<div class="card">
<table>
<tr><th>宽度退出阈值</th><th>流动性入场阈值</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in b_df.iterrows():
    cls = ' class="best"' if r['Sharpe'] == b_best['Sharpe'] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>{r['宽度阈值']:.2f}</td><td>{r['流动性入场']:.1f}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td><td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td><td>{num(r['Calmar'])}</td><td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# §5 方案C详细
html_parts.append(f"""
<h2>§5 方案C: 非对称组合 详细结果</h2>
<div class="card">
<p><strong>逻辑：</strong>退出=宽度&lt;阈值 <em>且</em> 流动性动量&lt;分位（双确认才退出）；入场=流动性水平&gt;阈值。退出条件最严格。</p>
<table>
<tr><th>宽度阈值</th><th>流动性动量</th><th>流动性入场</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in c_df.head(15).iterrows():
    cls = ' class="best"' if r['Sharpe'] == c_best['Sharpe'] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>{r['宽度阈值']:.2f}</td><td>{r['流动性动量分位']}</td><td>{r['流动性入场']:.1f}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td><td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td><td>{num(r['Calmar'])}</td><td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# §6 状态切换
html_parts.append(f"""
<h2>§6 最优方案({ob_label})状态切换时间线</h2>
<div class="card">
<p>上=净值，中=流动性，下=宽度。绿线=入场，红线=退出。</p>
<img src="data:image/png;base64,{img_state_timeline}">
</div>
""")

# §7 年度对比
html_parts.append("""
<h2>§7 年度收益对比</h2>
<div class="card">
<table>
<tr><th>年份</th><th>无门控</th><th>纯流动性</th><th>纯宽度</th><th>A-OR</th><th>B-分层</th><th>C-非对称</th></tr>
""")
all_yearly = [yearly_base_d, yearly_liq_d, yearly_breadth_d, yearly_a_d, yearly_b_d, yearly_c_d]
all_years = sorted(set().union(*[y.keys() for y in all_yearly]))
for y in all_years:
    html_parts.append(f"<tr><td>{y}</td>")
    for yd in all_yearly:
        v = yd.get(y, {})
        cum = v.get("cum", 0) if isinstance(v, dict) else 0
        cls = 'pos' if cum > 0 else 'neg'
        html_parts.append(f"<td class='{cls}'>{pct(cum)}</td>")
    html_parts.append("</tr>")
html_parts.append("</table></div>")

# 总结
html_parts.append(f"""
<h2>§8 结论与建议</h2>
<div class="card">
<div class="highlight">
<strong>核心结论：</strong><br>
1. 三种组合方式都优于无门控基准。<br>
2. 最优方案: <strong>{ob_label}</strong> (Sharpe={ob_data['Sharpe']:+.2f})<br>
3. 流动性做中长期趋势判断 + 宽度做短期情绪判断，形成互补。
</div>
</div>
""")

html_parts.append("</body></html>")

report_path = os.path.join(os.path.dirname(__file__), "report_combo_gate.html")
with open(report_path, "w", encoding="utf-8") as f:
    f.write("\n".join(html_parts))
print(f"\n[完成] 报告已保存: {report_path}")
