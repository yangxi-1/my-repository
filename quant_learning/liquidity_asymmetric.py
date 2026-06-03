"""
流动性非对称门控实验
===================
观察到：
 1. 策略上涨区间，收益顶峰落后于流动性下降 → 流动性动量是领先退出信号
 2. 策略下跌区间，只有当流动性大涨突破1.4~1.5时，才伴随策略收益反转 → 绝对水平是再入场信号

设计非对称门控：
 - 退出：流动性动量 < 阈值 → 空仓
 - 入场：流动性绝对水平 > 阈值 → 满仓
 - 状态机：满仓/空仓两态切换

对比：
 A. 对称OR门控（当前方案）
 B. 非对称门控（退出用动量，入场用绝对水平）
 C. 参数扫描找最优绝对水平阈值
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

# ====== 流动性指标 ======
MA_PERIOD = 40  # 之前确认最优
print(f"[3] 计算流动性指标 (MA{MA_PERIOD})...")
liq_daily = compute_liquidity_with_ma(df_filtered, MA_PERIOD)
liq_level = liq_daily["liq_lag1"].reindex(dates_idx)
liq_mom = liq_daily["liq_chg_5d_lag1"].reindex(dates_idx)

# ====== 基准回测 ======
print("[4] 基准回测...")
dummy_signal = pd.Series(1.0, index=dates_idx)
daily_base, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
weekly_base = aggregate_to_weekly(daily_base)
m_base = calc_metrics(weekly_base)
nav_base = (1 + daily_base).cumprod()
print(f"  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ====== §1: 流动性与策略收益的领先滞后关系可视化 ======
print("\n[5] 分析流动性与策略收益的时序关系...")

# 计算策略20日滚动收益
nav_s = nav_base.copy()
roll_ret = nav_s.pct_change(20)  # 20日滚动收益

# 对齐
common_idx = liq_level.dropna().index.intersection(roll_ret.dropna().index)
liq_aligned = liq_level.reindex(common_idx)
ret_aligned = roll_ret.reindex(common_idx)

# 领先滞后相关性
lags = list(range(-40, 41))
lead_lag_corrs = []
for lag in lags:
    if lag > 0:
        shifted_liq = liq_aligned.shift(lag)
    elif lag < 0:
        shifted_liq = liq_aligned.shift(lag)
    else:
        shifted_liq = liq_aligned
    valid = shifted_liq.dropna().index.intersection(ret_aligned.dropna().index)
    if len(valid) > 100:
        c = shifted_liq.reindex(valid).corr(ret_aligned.reindex(valid))
    else:
        c = np.nan
    lead_lag_corrs.append(c)

fig1, ax = plt.subplots(figsize=(12, 5))
ax.bar(lags, lead_lag_corrs, width=1.0, color='steelblue', alpha=0.7)
ax.axhline(0, color='black', linewidth=0.5)
ax.axvline(0, color='red', linewidth=0.8, linestyle='--', label='同步')
ax.set_xlabel('流动性领先天数（正=流动性领先，负=滞后）')
ax.set_ylabel('相关系数')
ax.set_title('流动性 vs 策略20日滚动收益：领先滞后相关性')
ax.legend()
ax.grid(True, alpha=0.3)
img_lead_lag = fig_to_base64(fig1)

# 找到最大正相关的领先天数
best_lag_idx = np.nanargmax(lead_lag_corrs)
best_lag = lags[best_lag_idx]
best_corr = lead_lag_corrs[best_lag_idx]
print(f"  最大正相关: lag={best_lag}天, corr={best_corr:.3f}")

# ====== §2: 绝对水平分析 — 1.4/1.5附近的反转现象 ======
print("\n[6] 分析流动性绝对水平与策略反转...")

# 流动性分布
valid_liq = liq_level.dropna()
print(f"  流动性统计: mean={valid_liq.mean():.3f}, std={valid_liq.std():.3f}, "
      f"min={valid_liq.min():.3f}, max={valid_liq.max():.3f}")
print(f"  分位数: P25={valid_liq.quantile(0.25):.3f}, P50={valid_liq.quantile(0.50):.3f}, "
      f"P75={valid_liq.quantile(0.75):.3f}, P90={valid_liq.quantile(0.90):.3f}, P95={valid_liq.quantile(0.95):.3f}")

# 画流动性时序 + 策略净值 + 水平线
fig2, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 10), sharex=True)

ax1.plot(nav_base.index, nav_base.values, 'b-', linewidth=1.0, label='策略净值')
ax1.set_ylabel('策略净值')
ax1.set_title('策略净值 vs 流动性绝对水平')
ax1.legend(loc='upper left')
ax1.grid(True, alpha=0.3)

ax2.plot(liq_level.dropna().index, liq_level.dropna().values, 'darkorange', linewidth=0.8, label='流动性(lag1)')
for thr in [1.2, 1.3, 1.4, 1.5]:
    ax2.axhline(thr, color='red', linewidth=0.6, linestyle='--', alpha=0.5)
    ax2.text(liq_level.dropna().index[-1], thr, f' {thr}', va='center', fontsize=8, color='red')
ax2.set_ylabel('流动性 (vol/MA40vol)')
ax2.set_xlabel('日期')
ax2.legend(loc='upper left')
ax2.grid(True, alpha=0.3)

# 高亮流动性 > 1.4 的区域
high_liq = liq_level.dropna()
high_mask = high_liq > 1.4
if high_mask.any():
    ax2.fill_between(high_liq.index, high_liq.values, 1.4,
                     where=high_mask.values, alpha=0.3, color='green', label='流动性>1.4')
img_ts_overlay = fig_to_base64(fig2)

# ====== §3: 流动性突破事件分析 ======
print("\n[7] 流动性突破事件分析...")

# 找到流动性从下方突破各阈值的事件
entry_thresholds = [1.2, 1.3, 1.4, 1.5, 1.6]
event_analysis = []

for thr in entry_thresholds:
    above = liq_level > thr
    prev_below = liq_level.shift(1) <= thr
    crossup = above & prev_below
    cross_dates = crossup[crossup].index

    if len(cross_dates) == 0:
        event_analysis.append({
            'threshold': thr, 'events': 0,
            'fwd5_mean': np.nan, 'fwd10_mean': np.nan, 'fwd20_mean': np.nan
        })
        continue

    # 事件后策略N日收益
    fwd_rets = {'5d': [], '10d': [], '20d': []}
    for d in cross_dates:
        pos = nav_base.index.get_loc(d) if d in nav_base.index else None
        if pos is None:
            continue
        for horizon, key in [(5, '5d'), (10, '10d'), (20, '20d')]:
            if pos + horizon < len(nav_base):
                r = nav_base.iloc[pos + horizon] / nav_base.iloc[pos] - 1
                fwd_rets[key].append(r)

    event_analysis.append({
        'threshold': thr,
        'events': len(cross_dates),
        'fwd5_mean': np.mean(fwd_rets['5d']) if fwd_rets['5d'] else np.nan,
        'fwd10_mean': np.mean(fwd_rets['10d']) if fwd_rets['10d'] else np.nan,
        'fwd20_mean': np.mean(fwd_rets['20d']) if fwd_rets['20d'] else np.nan,
        'fwd5_wr': np.mean([r > 0 for r in fwd_rets['5d']]) if fwd_rets['5d'] else np.nan,
        'fwd10_wr': np.mean([r > 0 for r in fwd_rets['10d']]) if fwd_rets['10d'] else np.nan,
        'fwd20_wr': np.mean([r > 0 for r in fwd_rets['20d']]) if fwd_rets['20d'] else np.nan,
    })

event_df = pd.DataFrame(event_analysis)
print("  突破事件统计:")
print(event_df.to_string(index=False))

# ====== §4: 非对称门控回测 ======
print("\n[8] 非对称门控回测...")

def build_asymmetric_signal(liq_level, liq_mom, exit_mom_thr, entry_level_thr, dates):
    """
    非对称状态机门控：
    - 满仓 → 空仓: 当 liq_mom < exit_mom_thr (流动性动量触发退出)
    - 空仓 → 满仓: 当 liq_level > entry_level_thr (流动性绝对水平突破入场)
    
    所有信号使用lag1，即用昨天的值决定今天的仓位
    """
    signal = pd.Series(np.nan, index=dates)
    state = 1.0  # 初始满仓
    
    for d in dates:
        lv = liq_level.get(d, np.nan) if hasattr(liq_level, 'get') else (
            liq_level.loc[d] if d in liq_level.index else np.nan)
        mv = liq_mom.get(d, np.nan) if hasattr(liq_mom, 'get') else (
            liq_mom.loc[d] if d in liq_mom.index else np.nan)
        
        if pd.isna(lv) or pd.isna(mv):
            signal[d] = state
            continue
        
        if state == 1.0:
            # 满仓中，检查退出条件
            if mv < exit_mom_thr:
                state = -1.0  # 切换到空仓
        else:
            # 空仓中，检查入场条件
            if lv > entry_level_thr:
                state = 1.0  # 切换到满仓
        
        signal[d] = state
    
    return signal


# 参数扫描
# 退出动量阈值：使用分位数
mom_valid = liq_mom.dropna()
exit_mom_qs = [0.15, 0.20, 0.25, 0.30]
exit_mom_vals = {q: float(mom_valid.quantile(q)) for q in exit_mom_qs}

# 入场水平阈值：使用绝对值
entry_levels = [1.1, 1.2, 1.3, 1.4, 1.5]

asym_results = []
asym_best = {"Sharpe": -999}

for eq in exit_mom_qs:
    ev = exit_mom_vals[eq]
    for el in entry_levels:
        print(f"  退出P{int(eq*100)} ({ev:.4f}) × 入场>{el:.1f} ...", end="")
        
        signal = build_asymmetric_signal(liq_level, liq_mom, ev, el, dates_idx)
        
        gated_daily, log = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            signal, gate_threshold=0.0, full_pos=1.0,
            reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
        gated_daily = gated_daily.sort_index()
        weekly = aggregate_to_weekly(gated_daily)
        m = calc_metrics(weekly)
        cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
        
        row = {
            "退出动量分位": f"P{int(eq*100)}",
            "退出阈值": ev,
            "入场水平": el,
            "Sharpe": m["sharpe"],
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "最大回撤": m["dd"],
            "Calmar": m["calmar"],
            "空仓占比": cash_pct,
        }
        asym_results.append(row)
        print(f" Sharpe={m['sharpe']:+.2f} 累计={m['cum']:+.0%} DD={m['dd']:+.1%} cash={cash_pct:.0%}")
        
        if m["sharpe"] > asym_best["Sharpe"]:
            asym_best = {**row, "daily": gated_daily, "log": log}

asym_df = pd.DataFrame(asym_results).sort_values("Sharpe", ascending=False).reset_index(drop=True)

print(f"\n  非对称最优: 退出={asym_best['退出动量分位']} 入场>{asym_best['入场水平']:.1f} "
      f"Sharpe={asym_best['Sharpe']:+.2f} 累计={asym_best['累计收益']:+.0%} DD={asym_best['最大回撤']:+.1%}")

# ====== §5: 与对称OR门控对比 ======
print("\n[9] 对称OR门控对比...")
from liquidity_ma_scan import build_combo_signal_fast

# 之前最优的OR方案: P50水平 + P20动量
level_val_p50 = float(liq_level.dropna().quantile(0.50))
mom_val_p20 = float(liq_mom.dropna().quantile(0.20))
sym_signal = build_combo_signal_fast(liq_level, liq_mom, level_val_p50, mom_val_p20, dates_idx)
sym_daily, sym_log = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    sym_signal, gate_threshold=0.0, full_pos=1.0,
    reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
sym_daily = sym_daily.sort_index()
weekly_sym = aggregate_to_weekly(sym_daily)
m_sym = calc_metrics(weekly_sym)
sym_cash = sum(1 for l in sym_log if l["position"] < 1.0) / len(sym_log) if sym_log else 0

print(f"  对称OR(P50/P20): Sharpe={m_sym['sharpe']:+.2f}  累计={m_sym['cum']:+.0%}  "
      f"DD={m_sym['dd']:+.1%}  cash={sym_cash:.0%}")

# ====== §6: 净值曲线对比图 ======
print("\n[10] 生成对比图...")

nav_asym = (1 + asym_best["daily"]).cumprod()
nav_sym = (1 + sym_daily).cumprod()

fig3, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 10), sharex=True,
                                 gridspec_kw={'height_ratios': [3, 1]})

ax1.plot(nav_base.index, nav_base.values, 'gray', linewidth=1.0, alpha=0.7, label=f'无门控 Sharpe={m_base["sharpe"]:+.2f}')
ax1.plot(nav_sym.index, nav_sym.values, 'b-', linewidth=1.2,
         label=f'对称OR(P50/P20) Sharpe={m_sym["sharpe"]:+.2f}')
ax1.plot(nav_asym.index, nav_asym.values, 'r-', linewidth=1.2,
         label=f'非对称(退出{asym_best["退出动量分位"]},入场>{asym_best["入场水平"]:.1f}) Sharpe={asym_best["Sharpe"]:+.2f}')
ax1.set_ylabel('净值')
ax1.set_title('对称 vs 非对称门控策略净值对比')
ax1.legend(fontsize=9)
ax1.grid(True, alpha=0.3)

# 仓位对比
asym_pos = pd.Series({l["date"]: l["position"] for l in asym_best["log"]})
sym_pos = pd.Series({l["date"]: l["position"] for l in sym_log})
ax2.fill_between(asym_pos.index, asym_pos.values, alpha=0.4, color='red', label='非对称仓位')
ax2.fill_between(sym_pos.index, sym_pos.values, alpha=0.3, color='blue', label='对称仓位')
ax2.set_ylabel('仓位')
ax2.set_xlabel('日期')
ax2.set_ylim(-0.1, 1.2)
ax2.legend(fontsize=9)
ax2.grid(True, alpha=0.3)
img_nav_compare = fig_to_base64(fig3)

# ====== §7: 状态切换时间线 ======
asym_pos_s = pd.Series({l["date"]: l["position"] for l in asym_best["log"]})
state_changes = asym_pos_s.diff().fillna(0) != 0
change_dates = asym_pos_s[state_changes]

fig4, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 9), sharex=True)
ax1.plot(nav_asym.index, nav_asym.values, 'r-', linewidth=1.0, label='非对称策略净值')
for d in change_dates.index:
    if d in nav_asym.index:
        if asym_pos_s.loc[d] > 0.5:
            ax1.axvline(d, color='green', alpha=0.4, linewidth=0.8)
        else:
            ax1.axvline(d, color='red', alpha=0.4, linewidth=0.8)
ax1.set_ylabel('净值')
ax1.set_title('非对称门控：状态切换时间线（绿=入场，红=退出）')
ax1.legend()
ax1.grid(True, alpha=0.3)

ax2.plot(liq_level.dropna().index, liq_level.dropna().values, 'darkorange', linewidth=0.8, label='流动性水平')
ax2.axhline(asym_best["入场水平"], color='green', linewidth=1.0, linestyle='--',
            label=f'入场线 {asym_best["入场水平"]:.1f}')
mom_thr = asym_best["退出阈值"]
for d in change_dates.index:
    if d in liq_level.index:
        if asym_pos_s.loc[d] > 0.5:
            ax2.axvline(d, color='green', alpha=0.4, linewidth=0.8)
        else:
            ax2.axvline(d, color='red', alpha=0.4, linewidth=0.8)
ax2.set_ylabel('流动性')
ax2.set_xlabel('日期')
ax2.legend()
ax2.grid(True, alpha=0.3)
img_state_timeline = fig_to_base64(fig4)

# ====== §8: 年度对比 ======
print("\n[11] 年度对比...")
yearly_base = calc_yearly(daily_base)
yearly_sym = calc_yearly(sym_daily)
yearly_asym = calc_yearly(asym_best["daily"])

# ====== §9: 非对称门控参数热力图 ======
fig5, axes = plt.subplots(1, 3, figsize=(18, 5))
for ax, metric, title in zip(axes, ["Sharpe", "累计收益", "最大回撤"],
                              ["Sharpe", "累计收益", "最大回撤"]):
    pivot = asym_df.pivot_table(index="退出动量分位", columns="入场水平", values=metric, aggfunc='first')
    im = ax.imshow(pivot.values, cmap='RdYlGn' if metric != "最大回撤" else 'RdYlGn_r',
                   aspect='auto')
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels([f'{x:.1f}' for x in pivot.columns], fontsize=8)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels(pivot.index, fontsize=8)
    ax.set_xlabel('入场水平阈值')
    ax.set_ylabel('退出动量分位')
    ax.set_title(title)
    for i in range(len(pivot.index)):
        for j in range(len(pivot.columns)):
            v = pivot.values[i, j]
            if not np.isnan(v):
                txt = f'{v:+.2f}' if metric == "Sharpe" else f'{v:+.0%}'
                ax.text(j, i, txt, ha='center', va='center', fontsize=7)
    plt.colorbar(im, ax=ax, shrink=0.8)
plt.tight_layout()
img_heatmap = fig_to_base64(fig5)

# ====== 生成HTML报告 ======
print("\n[12] 生成HTML报告...")

def pct(x):
    if pd.isna(x): return "-"
    return f"{x*100:.1f}%"

def num(x, d=2):
    if pd.isna(x): return "-"
    return f"{x:.{d}f}"

html_parts = []
html_parts.append("""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>流动性非对称门控实验</title>
<style>
body{font-family:'Segoe UI',sans-serif;max-width:1400px;margin:auto;padding:20px;background:#f5f5f5}
h1{color:#1a1a2e;border-bottom:3px solid #e94560;padding-bottom:10px}
h2{color:#16213e;margin-top:40px;border-left:4px solid #e94560;padding-left:12px}
.card{background:white;border-radius:8px;padding:20px;margin:15px 0;box-shadow:0 2px 8px rgba(0,0,0,0.1)}
table{border-collapse:collapse;width:100%;margin:10px 0}
th,td{border:1px solid #ddd;padding:8px;text-align:center;font-size:13px}
th{background:#16213e;color:white}
tr:nth-child(even){background:#f9f9f9}
tr:hover{background:#e8f4fd}
.pos{color:#27ae60;font-weight:bold} .neg{color:#e74c3c;font-weight:bold}
.best{background:#d4edda!important;font-weight:bold}
.highlight{background:#fff3cd;padding:15px;border-radius:5px;border-left:4px solid #ffc107;margin:10px 0}
img{max-width:100%;height:auto;border-radius:4px}
</style></head><body>
<h1>流动性非对称门控实验</h1>
<div class="highlight">
<strong>核心假设：</strong>流动性对策略收益的影响是<strong>不对称</strong>的。<br>
退出信号 → 流动性动量下降（领先指标）<br>
入场信号 → 流动性绝对水平突破阈值（确认反转信号）
</div>
""")

# §1 领先滞后
html_parts.append(f"""
<h2>§1 流动性与策略收益的领先/滞后关系</h2>
<div class="card">
<p>对流动性(lag1)与策略20日滚动收益做领先滞后相关分析。正lag=流动性领先，负lag=滞后。</p>
<p><strong>结果：</strong>流动性最大正相关出现在 lag={best_lag} 天，corr={best_corr:.3f}</p>
<img src="data:image/png;base64,{img_lead_lag}">
</div>
""")

# §2 时序叠加
html_parts.append(f"""
<h2>§2 流动性绝对水平与策略净值叠加</h2>
<div class="card">
<p>上图：策略净值。下图：流动性绝对水平，红色虚线标注1.2/1.3/1.4/1.5水平，绿色填充=流动性>1.4区域。</p>
<p>流动性统计: mean={valid_liq.mean():.3f}, P50={valid_liq.quantile(0.5):.3f}, P75={valid_liq.quantile(0.75):.3f}, P90={valid_liq.quantile(0.9):.3f}, P95={valid_liq.quantile(0.95):.3f}</p>
<img src="data:image/png;base64,{img_ts_overlay}">
</div>
""")

# §3 突破事件
html_parts.append("""
<h2>§3 流动性向上突破事件分析</h2>
<div class="card">
<p>统计流动性从下方向上突破各阈值后，策略未来5/10/20日的平均收益和胜率：</p>
<table>
<tr><th>突破阈值</th><th>事件数</th><th>5日均收益</th><th>5日胜率</th><th>10日均收益</th><th>10日胜率</th><th>20日均收益</th><th>20日胜率</th></tr>
""")
for _, r in event_df.iterrows():
    html_parts.append(f"<tr><td>{r['threshold']:.1f}</td><td>{r['events']}</td>")
    for k in ['fwd5_mean', 'fwd5_wr', 'fwd10_mean', 'fwd10_wr', 'fwd20_mean', 'fwd20_wr']:
        if k in r and not pd.isna(r.get(k, np.nan)):
            v = r[k]
            cls = 'pos' if v > 0 else 'neg'
            html_parts.append(f"<td class='{cls}'>{pct(v)}</td>")
        else:
            html_parts.append("<td>-</td>")
    html_parts.append("</tr>")
html_parts.append("</table></div>")

# §4 参数扫描热力图
html_parts.append(f"""
<h2>§4 非对称门控参数扫描</h2>
<div class="card">
<p>退出条件：流动性5日动量 < 分位数阈值。入场条件：流动性绝对水平 > 阈值。</p>
<img src="data:image/png;base64,{img_heatmap}">
</div>
""")

# §5 扫描结果表
html_parts.append("""
<h2>§5 非对称门控全部结果</h2>
<div class="card">
<table>
<tr><th>退出动量分位</th><th>入场水平</th><th>Sharpe</th><th>累计收益</th><th>年化收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in asym_df.iterrows():
    cls = ' class="best"' if i == 0 else ''
    sharpe_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    cum_cls = 'pos' if r['累计收益'] > 0 else 'neg'
    dd_cls = 'neg'
    html_parts.append(f"<tr{cls}><td>{r['退出动量分位']}</td><td>{r['入场水平']:.1f}</td>"
                      f"<td class='{sharpe_cls}'>{r['Sharpe']:+.2f}</td>"
                      f"<td class='{cum_cls}'>{pct(r['累计收益'])}</td>"
                      f"<td>{pct(r['年化收益'])}</td>"
                      f"<td class='{dd_cls}'>{pct(r['最大回撤'])}</td>"
                      f"<td>{num(r['Calmar'])}</td>"
                      f"<td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# §6 净值对比
html_parts.append(f"""
<h2>§6 对称 vs 非对称门控净值对比</h2>
<div class="card">
<table>
<tr><th>方案</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
<tr><td>无门控(基准)</td><td>{m_base['sharpe']:+.2f}</td><td>{pct(m_base['cum'])}</td><td>{pct(m_base['dd'])}</td><td>{num(m_base['calmar'])}</td><td>0%</td></tr>
<tr><td>对称OR(P50/P20)</td><td class="{'pos' if m_sym['sharpe']>0 else 'neg'}">{m_sym['sharpe']:+.2f}</td><td>{pct(m_sym['cum'])}</td><td>{pct(m_sym['dd'])}</td><td>{num(m_sym['calmar'])}</td><td>{pct(sym_cash)}</td></tr>
<tr class="best"><td>非对称(退出{asym_best['退出动量分位']},入场>{asym_best['入场水平']:.1f})</td><td class="pos">{asym_best['Sharpe']:+.2f}</td><td>{pct(asym_best['累计收益'])}</td><td>{pct(asym_best['最大回撤'])}</td><td>{num(asym_best['Calmar'])}</td><td>{pct(asym_best['空仓占比'])}</td></tr>
</table>
<img src="data:image/png;base64,{img_nav_compare}">
</div>
""")

# §7 状态切换
html_parts.append(f"""
<h2>§7 非对称门控状态切换时间线</h2>
<div class="card">
<p>绿色竖线=入场信号（流动性突破{asym_best['入场水平']:.1f}），红色竖线=退出信号（动量<{asym_best['退出动量分位']}）</p>
<img src="data:image/png;base64,{img_state_timeline}">
</div>
""")

# §8 年度对比
html_parts.append("""
<h2>§8 年度收益对比</h2>
<div class="card">
<table>
<tr><th>年份</th><th>无门控</th><th>对称OR</th><th>非对称</th></tr>
""")
all_years = sorted(set(list(yearly_base.keys()) + list(yearly_sym.keys()) + list(yearly_asym.keys())))
for y in all_years:
    b = yearly_base.get(y, {}).get("cum", 0) if isinstance(yearly_base.get(y), dict) else yearly_base.get(y, 0)
    s = yearly_sym.get(y, {}).get("cum", 0) if isinstance(yearly_sym.get(y), dict) else yearly_sym.get(y, 0)
    a = yearly_asym.get(y, {}).get("cum", 0) if isinstance(yearly_asym.get(y), dict) else yearly_asym.get(y, 0)
    bc = 'pos' if b > 0 else 'neg'
    sc = 'pos' if s > 0 else 'neg'
    ac = 'pos' if a > 0 else 'neg'
    html_parts.append(f"<tr><td>{y}</td><td class='{bc}'>{pct(b)}</td>"
                      f"<td class='{sc}'>{pct(s)}</td><td class='{ac}'>{pct(a)}</td></tr>")
html_parts.append("</table></div>")

html_parts.append("</body></html>")

report_path = os.path.join(os.path.dirname(__file__), "report_liquidity_asymmetric.html")
with open(report_path, "w", encoding="utf-8") as f:
    f.write("\n".join(html_parts))
print(f"\n[完成] 报告已保存: {report_path}")
