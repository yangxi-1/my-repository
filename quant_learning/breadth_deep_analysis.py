"""
市场宽度深度分析
================
1. 滚动相关系数分析：负相关阶段特征与回撤关系
2. 宽度绝对水平 vs 策略收益的非线性关系
3. 宽度变化速度（动量）分析
4. 宽度门控参数扫描（水平 + 动量 + 滚动相关）
5. 负相关阶段的时间分布与市场特征
6. 与流动性门控的对比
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

# ====== 计算宽度指标 ======
print("[3] 计算市场宽度...")
daily_ret_pivot = close_pivot.pct_change()
valid_count = daily_ret_pivot.notna().sum(axis=1)
up_count = (daily_ret_pivot > 0).sum(axis=1)
breadth = (up_count / valid_count.replace(0, np.nan)).rename("breadth")

# 多周期MA
for w in [5, 10, 20, 40, 60]:
    breadth_df_tmp = breadth.rolling(w).mean()
    locals()[f"breadth_ma{w}"] = breadth_df_tmp

breadth_df = pd.DataFrame({
    "breadth": breadth,
    "breadth_ma5": breadth.rolling(5).mean(),
    "breadth_ma10": breadth.rolling(10).mean(),
    "breadth_ma20": breadth.rolling(20).mean(),
    "breadth_ma40": breadth.rolling(40).mean(),
    "breadth_ma60": breadth.rolling(60).mean(),
})

# 宽度动量
breadth_df["breadth_chg_5d"] = breadth_df["breadth_ma5"].diff(5)
breadth_df["breadth_chg_10d"] = breadth_df["breadth_ma5"].diff(10)

print(f"  宽度均值: {breadth.mean():.3f}, std: {breadth.std():.3f}")
print(f"  宽度分位: P10={breadth.quantile(0.1):.3f}, P25={breadth.quantile(0.25):.3f}, "
      f"P50={breadth.quantile(0.5):.3f}, P75={breadth.quantile(0.75):.3f}, P90={breadth.quantile(0.9):.3f}")

# ====== 基准回测 ======
print("[4] 基准回测...")
dummy_signal = pd.Series(1.0, index=dates_idx)
daily_base, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
daily_base = daily_base.sort_index()
weekly_base = aggregate_to_weekly(daily_base)
m_base = calc_metrics(weekly_base)
nav_base = (1 + daily_base).cumprod()
print(f"  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ====== §1: 滚动相关分析 ======
print("\n[5] 滚动相关分析...")

# 多窗口滚动相关
corr_windows = [20, 40, 60, 120]
corr_dict = {}
for w in corr_windows:
    breadth_lag1 = breadth.shift(1).reindex(daily_base.index)
    rc = breadth_lag1.rolling(w).corr(daily_base)
    corr_dict[w] = rc

# 画滚动相关时序
fig1, axes = plt.subplots(len(corr_windows), 1, figsize=(16, 3*len(corr_windows)), sharex=True)
for ax, w in zip(axes, corr_windows):
    rc = corr_dict[w].dropna()
    ax.plot(rc.index, rc.values, linewidth=0.8, color='steelblue')
    ax.fill_between(rc.index, rc.values, 0,
                    where=rc.values < 0, alpha=0.3, color='red', label='负相关')
    ax.fill_between(rc.index, rc.values, 0,
                    where=rc.values >= 0, alpha=0.2, color='green', label='正相关')
    ax.axhline(0, color='black', linewidth=0.5)
    ax.set_ylabel(f'{w}日相关')
    ax.set_title(f'{w}日滚动相关: 宽度(lag1) vs 策略日收益')
    ax.legend(loc='upper right', fontsize=8)
    ax.grid(True, alpha=0.2)
    # 标注统计
    neg_pct = (rc < 0).mean()
    ax.text(0.01, 0.95, f'负相关占比: {neg_pct:.0%}  均值: {rc.mean():.3f}',
            transform=ax.transAxes, fontsize=9, va='top',
            bbox=dict(boxstyle='round', facecolor='wheat', alpha=0.5))
plt.tight_layout()
img_rolling_corr = fig_to_base64(fig1)

# ====== §2: 负相关阶段 vs 策略回撤 ======
print("[6] 负相关阶段与回撤分析...")

# 用60日滚动相关做主分析
rc60 = corr_dict[60].dropna()

# 找到负相关区间
neg_mask = rc60 < 0
# 识别连续负相关段
neg_segments = []
in_seg = False
seg_start = None
for d, v in neg_mask.items():
    if v and not in_seg:
        in_seg = True
        seg_start = d
    elif not v and in_seg:
        in_seg = False
        neg_segments.append((seg_start, d))
if in_seg:
    neg_segments.append((seg_start, neg_mask.index[-1]))

print(f"  共 {len(neg_segments)} 个负相关区间")

# 计算每个负相关区间内的策略表现
seg_analysis = []
for start, end in neg_segments:
    mask = (daily_base.index >= start) & (daily_base.index <= end)
    seg_rets = daily_base[mask]
    if len(seg_rets) < 5:
        continue
    seg_nav = (1 + seg_rets).cumprod()
    seg_dd = (seg_nav / seg_nav.expanding().max() - 1).min()
    seg_cum = seg_nav.iloc[-1] - 1
    seg_days = len(seg_rets)
    mean_breadth = breadth.reindex(seg_rets.index).mean()
    mean_corr = rc60.reindex(seg_rets.index).mean()

    seg_analysis.append({
        "开始": start.strftime("%Y-%m-%d"),
        "结束": end.strftime("%Y-%m-%d"),
        "天数": seg_days,
        "累计收益": seg_cum,
        "最大回撤": seg_dd,
        "平均宽度": mean_breadth,
        "平均相关": mean_corr,
    })

seg_df = pd.DataFrame(seg_analysis)
if len(seg_df) > 0:
    print(f"  负相关区间平均累计收益: {seg_df['累计收益'].mean():+.2%}")
    print(f"  负相关区间平均最大回撤: {seg_df['最大回撤'].mean():+.2%}")
    print(f"  超过5%回撤的区间数: {(seg_df['最大回撤'] < -0.05).sum()}")

# 画策略净值 + 负相关区间标注
fig2, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 9), sharex=True,
                                 gridspec_kw={'height_ratios': [2, 1]})
ax1.plot(nav_base.index, nav_base.values, 'b-', linewidth=1.0, label='策略净值')
for start, end in neg_segments:
    ax1.axvspan(start, end, alpha=0.15, color='red')
ax1.set_ylabel('净值')
ax1.set_title('策略净值与负相关区间（红色阴影=宽度与收益负相关）')
ax1.legend()
ax1.grid(True, alpha=0.2)

ax2.plot(rc60.index, rc60.values, 'steelblue', linewidth=0.8)
ax2.fill_between(rc60.index, rc60.values, 0, where=rc60.values < 0,
                 alpha=0.3, color='red')
ax2.axhline(0, color='black', linewidth=0.5)
ax2.set_ylabel('60日滚动相关')
ax2.set_xlabel('日期')
ax2.grid(True, alpha=0.2)
img_neg_segments = fig_to_base64(fig2)

# ====== §3: 宽度绝对水平分桶 + 非线性分析 ======
print("\n[7] 宽度水平分桶分析...")

# 用lag1的宽度MA来预测未来收益
breadth_lag1 = breadth_df["breadth_ma5"].shift(1).reindex(daily_base.index)

# 分10个桶
n_buckets = 10
bucket_labels = [f"B{i+1}" for i in range(n_buckets)]
breadth_bucket = pd.qcut(breadth_lag1.dropna(), q=n_buckets, labels=bucket_labels, duplicates='drop')

# 对应的策略收益
bucket_rets = daily_base.reindex(breadth_bucket.index).groupby(breadth_bucket)
bucket_stats = bucket_rets.agg(['mean', 'std', 'count'])
bucket_stats.columns = ['mean_ret', 'std_ret', 'count']
bucket_stats['sharpe_daily'] = bucket_stats['mean_ret'] / bucket_stats['std_ret']
# 每个桶的宽度均值
bucket_stats['breadth_mean'] = breadth_lag1.groupby(breadth_bucket).mean()

fig3, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8))

# 收益柱状图
colors = ['#c62828' if v < 0 else '#1565c0' for v in bucket_stats['mean_ret']]
ax1.bar(bucket_stats.index, bucket_stats['mean_ret'] * 10000, color=colors, alpha=0.85)
ax1.axhline(0, color='black', linewidth=0.5)
ax1.set_ylabel('日均收益 (bps)')
ax1.set_title('宽度MA5(lag1) 10分位对应的策略日均收益')
for i, (idx, row) in enumerate(bucket_stats.iterrows()):
    ax1.text(i, row['mean_ret']*10000 + (0.3 if row['mean_ret']>=0 else -0.5),
             f"{row['mean_ret']*10000:.1f}bp", ha='center', fontsize=8)
ax1.grid(True, axis='y', alpha=0.2)

# 宽度均值标注
ax3 = ax1.twiny()
ax3.set_xlim(ax1.get_xlim())
ax3.set_xticks(range(len(bucket_stats)))
ax3.set_xticklabels([f"{v:.1%}" for v in bucket_stats['breadth_mean']], fontsize=7, rotation=45)
ax3.set_xlabel('宽度MA5均值', fontsize=8)

# 波动率柱状图
ax2.bar(bucket_stats.index, bucket_stats['std_ret'] * 10000, color='#ff8f00', alpha=0.85)
ax2.set_ylabel('日波动率 (bps)')
ax2.set_xlabel('宽度分位（B1=最低 B10=最高）')
ax2.set_title('宽度MA5(lag1) 10分位对应的策略日波动率')
ax2.grid(True, axis='y', alpha=0.2)

plt.tight_layout()
img_buckets = fig_to_base64(fig3)

# ====== §4: 宽度动量分析 ======
print("[8] 宽度动量（变化速度）分析...")

breadth_mom5 = breadth_df["breadth_chg_5d"].shift(1).reindex(daily_base.index)
breadth_mom10 = breadth_df["breadth_chg_10d"].shift(1).reindex(daily_base.index)

# 5日动量分桶
mom_bucket = pd.qcut(breadth_mom5.dropna(), q=5, labels=["急跌", "缓跌", "平稳", "缓升", "急升"],
                     duplicates='drop')
mom_rets = daily_base.reindex(mom_bucket.index).groupby(mom_bucket)
mom_stats = mom_rets.agg(['mean', 'std', 'count'])
mom_stats.columns = ['mean_ret', 'std_ret', 'count']
mom_stats['mom_mean'] = breadth_mom5.groupby(mom_bucket).mean()

fig4, ax = plt.subplots(figsize=(10, 5))
colors = ['#c62828' if v < 0 else '#1565c0' for v in mom_stats['mean_ret']]
ax.bar(mom_stats.index, mom_stats['mean_ret'] * 10000, color=colors, alpha=0.85)
ax.axhline(0, color='black', linewidth=0.5)
ax.set_ylabel('日均收益 (bps)')
ax.set_title('宽度5日变化分位 vs 策略日均收益')
for i, (idx, row) in enumerate(mom_stats.iterrows()):
    ax.text(i, row['mean_ret']*10000 + (0.3 if row['mean_ret']>=0 else -0.5),
            f"{row['mean_ret']*10000:.1f}bp\n(n={row['count']:.0f})", ha='center', fontsize=8)
ax.grid(True, axis='y', alpha=0.2)
plt.tight_layout()
img_momentum = fig_to_base64(fig4)

# ====== §5: 多维度门控参数扫描 ======
print("\n[9] 宽度门控参数扫描...")

# A. 宽度水平门控（不同MA周期）
print("  A. 不同MA周期的宽度水平门控...")
ma_periods = [5, 10, 20, 40]
level_thresholds = [0.35, 0.40, 0.45, 0.50, 0.55]

level_results = []
for ma in ma_periods:
    col = f"breadth_ma{ma}"
    bm_lag1 = breadth_df[col].shift(1).reindex(dates_idx)
    for thr in level_thresholds:
        signal = pd.Series(np.where(bm_lag1 > thr, 1.0, -1.0), index=dates_idx)
        signal[bm_lag1.isna()] = np.nan
        
        gated_daily, log = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            signal, gate_threshold=0.0, full_pos=1.0,
            reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
        gated_daily = gated_daily.sort_index()
        weekly = aggregate_to_weekly(gated_daily)
        m = calc_metrics(weekly)
        cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
        
        level_results.append({
            "MA周期": ma,
            "阈值": thr,
            "Sharpe": m["sharpe"],
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "最大回撤": m["dd"],
            "Calmar": m["calmar"],
            "空仓占比": cash_pct,
        })
        print(f"    MA{ma} thr={thr:.2f}: Sharpe={m['sharpe']:+.2f} cum={m['cum']:+.0%} DD={m['dd']:+.1%} cash={cash_pct:.0%}")

level_df = pd.DataFrame(level_results).sort_values("Sharpe", ascending=False)

# B. 宽度动量门控
print("\n  B. 宽度动量门控...")
mom_qs = [0.15, 0.20, 0.25, 0.30]
mom_results = []

for mq in mom_qs:
    bm5_lag1 = breadth_df["breadth_chg_5d"].shift(1).reindex(dates_idx)
    thr_val = float(bm5_lag1.dropna().quantile(mq))
    signal = pd.Series(np.where(bm5_lag1 > thr_val, 1.0, -1.0), index=dates_idx)
    signal[bm5_lag1.isna()] = np.nan
    
    gated_daily, log = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        signal, gate_threshold=0.0, full_pos=1.0,
        reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
    gated_daily = gated_daily.sort_index()
    weekly = aggregate_to_weekly(gated_daily)
    m = calc_metrics(weekly)
    cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
    
    mom_results.append({
        "动量分位": f"P{int(mq*100)}",
        "阈值": thr_val,
        "Sharpe": m["sharpe"],
        "累计收益": m["cum"],
        "年化收益": m["ann_ret"],
        "最大回撤": m["dd"],
        "Calmar": m["calmar"],
        "空仓占比": cash_pct,
    })
    print(f"    P{int(mq*100)} thr={thr_val:.4f}: Sharpe={m['sharpe']:+.2f} cum={m['cum']:+.0%} DD={m['dd']:+.1%} cash={cash_pct:.0%}")

mom_df = pd.DataFrame(mom_results).sort_values("Sharpe", ascending=False)

# C. 滚动相关门控
print("\n  C. 滚动相关门控...")
corr_thresholds = [-0.2, -0.1, 0.0, 0.1]
corr_windows_scan = [20, 40, 60]
corr_results = []

for cw in corr_windows_scan:
    rc = corr_dict.get(cw)
    if rc is None:
        breadth_l1 = breadth.shift(1).reindex(daily_base.index)
        rc = breadth_l1.rolling(cw).corr(daily_base)
    rc_lag1 = rc.shift(1).reindex(dates_idx)
    
    for ct in corr_thresholds:
        signal = pd.Series(np.where(rc_lag1 > ct, 1.0, -1.0), index=dates_idx)
        signal[rc_lag1.isna()] = np.nan
        
        gated_daily, log = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            signal, gate_threshold=0.0, full_pos=1.0,
            reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
        gated_daily = gated_daily.sort_index()
        weekly = aggregate_to_weekly(gated_daily)
        m = calc_metrics(weekly)
        cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
        
        corr_results.append({
            "相关窗口": cw,
            "相关阈值": ct,
            "Sharpe": m["sharpe"],
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "最大回撤": m["dd"],
            "Calmar": m["calmar"],
            "空仓占比": cash_pct,
        })
        print(f"    W{cw} thr={ct:+.1f}: Sharpe={m['sharpe']:+.2f} cum={m['cum']:+.0%} DD={m['dd']:+.1%} cash={cash_pct:.0%}")

corr_df = pd.DataFrame(corr_results).sort_values("Sharpe", ascending=False)

# ====== §6: 最优方案净值对比 ======
print("\n[10] 生成最优方案净值对比...")

# 选各类型最优
best_level = level_df.iloc[0]
best_mom = mom_df.iloc[0]
best_corr = corr_df.iloc[0]

# 重跑最优方案获取daily
# Level
bl_ma = int(best_level["MA周期"])
bl_thr = best_level["阈值"]
bm_lag1 = breadth_df[f"breadth_ma{bl_ma}"].shift(1).reindex(dates_idx)
signal_level = pd.Series(np.where(bm_lag1 > bl_thr, 1.0, -1.0), index=dates_idx)
signal_level[bm_lag1.isna()] = np.nan
daily_level, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    signal_level, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_level = daily_level.sort_index()
nav_level = (1 + daily_level).cumprod()

# Momentum
bq = best_mom["动量分位"]
bm5_lag1 = breadth_df["breadth_chg_5d"].shift(1).reindex(dates_idx)
thr_val = float(bm5_lag1.dropna().quantile(float(bq.replace('P',''))/100))
signal_mom = pd.Series(np.where(bm5_lag1 > thr_val, 1.0, -1.0), index=dates_idx)
signal_mom[bm5_lag1.isna()] = np.nan
daily_mom, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    signal_mom, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_mom = daily_mom.sort_index()
nav_mom = (1 + daily_mom).cumprod()

# Corr
bc_w = int(best_corr["相关窗口"])
bc_thr = best_corr["相关阈值"]
breadth_l1 = breadth.shift(1).reindex(daily_base.index)
rc_best = breadth_l1.rolling(bc_w).corr(daily_base)
rc_best_lag1 = rc_best.shift(1).reindex(dates_idx)
signal_corr = pd.Series(np.where(rc_best_lag1 > bc_thr, 1.0, -1.0), index=dates_idx)
signal_corr[rc_best_lag1.isna()] = np.nan
daily_corr, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    signal_corr, gate_threshold=0.0, full_pos=1.0, reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
daily_corr = daily_corr.sort_index()
nav_corr = (1 + daily_corr).cumprod()

# 画对比图
fig5, ax = plt.subplots(figsize=(16, 7))
ax.plot(nav_base.index, nav_base.values, 'gray', linewidth=1.2, alpha=0.6,
        label=f'无门控 Sharpe={m_base["sharpe"]:+.2f}')
ax.plot(nav_level.index, nav_level.values, 'b-', linewidth=1.2,
        label=f'宽度水平(MA{bl_ma}>{bl_thr:.2f}) Sharpe={best_level["Sharpe"]:+.2f}')
ax.plot(nav_mom.index, nav_mom.values, 'g-', linewidth=1.2,
        label=f'宽度动量({bq}) Sharpe={best_mom["Sharpe"]:+.2f}')
ax.plot(nav_corr.index, nav_corr.values, 'r-', linewidth=1.2,
        label=f'滚动相关(W{bc_w}>{bc_thr:+.1f}) Sharpe={best_corr["Sharpe"]:+.2f}')
ax.set_ylabel('净值')
ax.set_title('宽度门控三种方式最优方案对比')
ax.legend(fontsize=9)
ax.grid(True, alpha=0.3)
img_nav_compare = fig_to_base64(fig5)

# ====== §7: OR组合门控 — 水平 + 动量 ======
print("\n[11] 宽度OR组合门控扫描...")
combo_results = []
best_combo = {"Sharpe": -999}

# 用最优MA周期
scan_ma = bl_ma
bm_level_lag1 = breadth_df[f"breadth_ma{scan_ma}"].shift(1).reindex(dates_idx)
bm_mom_lag1 = breadth_df["breadth_chg_5d"].shift(1).reindex(dates_idx)

combo_level_thrs = [0.40, 0.45, 0.50, 0.55]
combo_mom_qs = [0.15, 0.20, 0.25, 0.30]

for lt in combo_level_thrs:
    for mq in combo_mom_qs:
        mv = float(bm_mom_lag1.dropna().quantile(mq))
        
        # OR: 任一触发则空仓
        trigger = (bm_level_lag1 < lt) | (bm_mom_lag1 < mv)
        signal = pd.Series(np.nan, index=dates_idx)
        mask = bm_level_lag1.notna() & bm_mom_lag1.notna()
        signal[mask] = np.where(trigger[mask], -1.0, 1.0)
        
        gated_daily, log = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            signal, gate_threshold=0.0, full_pos=1.0,
            reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
        gated_daily = gated_daily.sort_index()
        weekly = aggregate_to_weekly(gated_daily)
        m = calc_metrics(weekly)
        cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
        
        row = {
            "MA周期": scan_ma,
            "水平阈值": lt,
            "动量分位": f"P{int(mq*100)}",
            "Sharpe": m["sharpe"],
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "最大回撤": m["dd"],
            "Calmar": m["calmar"],
            "空仓占比": cash_pct,
        }
        combo_results.append(row)
        
        if m["sharpe"] > best_combo["Sharpe"]:
            best_combo = {**row, "daily": gated_daily}

combo_df = pd.DataFrame(combo_results).sort_values("Sharpe", ascending=False)
print(f"  OR组合最优: 水平<{best_combo['水平阈值']:.2f} OR 动量<{best_combo['动量分位']} "
      f"Sharpe={best_combo['Sharpe']:+.2f} cum={best_combo['累计收益']:+.0%} DD={best_combo['最大回撤']:+.1%}")

# OR组合热力图
fig6, axes = plt.subplots(1, 3, figsize=(18, 5))
for ax, metric, cmap in zip(axes, ["Sharpe", "累计收益", "最大回撤"],
                             ['RdYlGn', 'RdYlGn', 'RdYlGn_r']):
    pivot = combo_df.pivot_table(index="动量分位", columns="水平阈值", values=metric, aggfunc='first')
    im = ax.imshow(pivot.values, cmap=cmap, aspect='auto')
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels([f'{x:.2f}' for x in pivot.columns], fontsize=8)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels(pivot.index, fontsize=8)
    ax.set_xlabel('水平阈值')
    ax.set_ylabel('动量分位')
    ax.set_title(metric)
    for i in range(len(pivot.index)):
        for j in range(len(pivot.columns)):
            v = pivot.values[i, j]
            if not np.isnan(v):
                txt = f'{v:+.2f}' if metric == "Sharpe" else f'{v:+.0%}'
                ax.text(j, i, txt, ha='center', va='center', fontsize=8)
    plt.colorbar(im, ax=ax, shrink=0.8)
plt.tight_layout()
img_combo_heatmap = fig_to_base64(fig6)

# 最优组合净值
nav_combo = (1 + best_combo["daily"]).cumprod()
fig7, ax = plt.subplots(figsize=(16, 6))
ax.plot(nav_base.index, nav_base.values, 'gray', linewidth=1.0, alpha=0.6,
        label=f'无门控 Sharpe={m_base["sharpe"]:+.2f}')
ax.plot(nav_combo.index, nav_combo.values, 'r-', linewidth=1.2,
        label=f'宽度OR组合 Sharpe={best_combo["Sharpe"]:+.2f}')
ax.set_ylabel('净值')
ax.set_title('宽度OR组合门控 vs 无门控')
ax.legend(fontsize=10)
ax.grid(True, alpha=0.3)
img_combo_nav = fig_to_base64(fig7)

# ====== §8: 年度对比 ======
print("\n[12] 年度对比...")
yearly_base = calc_yearly(daily_base)
yearly_combo = calc_yearly(best_combo["daily"])
yearly_level = calc_yearly(daily_level)

# ====== 生成HTML ======
print("\n[13] 生成HTML报告...")

html_parts = []
html_parts.append("""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>市场宽度深度分析</title>
<style>
body{font-family:'Segoe UI',sans-serif;max-width:1400px;margin:auto;padding:20px;background:#f5f5f5}
h1{color:#1a1a2e;border-bottom:3px solid #0d47a1;padding-bottom:10px}
h2{color:#16213e;margin-top:40px;border-left:4px solid #0d47a1;padding-left:12px}
.card{background:white;border-radius:8px;padding:20px;margin:15px 0;box-shadow:0 2px 8px rgba(0,0,0,0.1)}
table{border-collapse:collapse;width:100%;margin:10px 0}
th,td{border:1px solid #ddd;padding:8px;text-align:center;font-size:13px}
th{background:#1a237e;color:white}
tr:nth-child(even){background:#f9f9f9}
tr:hover{background:#e8f4fd}
.pos{color:#27ae60;font-weight:bold} .neg{color:#e74c3c;font-weight:bold}
.best{background:#d4edda!important;font-weight:bold}
.highlight{background:#e3f2fd;padding:15px;border-radius:5px;border-left:4px solid #1565c0;margin:10px 0}
.warn{background:#fff3cd;padding:15px;border-radius:5px;border-left:4px solid #ffc107;margin:10px 0}
img{max-width:100%;height:auto;border-radius:4px}
</style></head><body>
<h1>市场宽度深度分析</h1>
<div class="highlight">
<strong>研究目标：</strong>深入分析市场宽度与策略收益的关系，特别是负相关阶段的风险特征。<br>
探索三种门控维度：宽度水平、宽度动量（变化速度）、滚动相关系数。
</div>
""")

# §1 滚动相关
html_parts.append(f"""
<h2>§1 多窗口滚动相关分析</h2>
<div class="card">
<p>宽度(lag1)与策略日收益的滚动相关，不同窗口(20/40/60/120日)对比。红色区域=负相关。</p>
<img src="data:image/png;base64,{img_rolling_corr}">
</div>
""")

# §2 负相关区间
html_parts.append(f"""
<h2>§2 负相关区间与策略回撤</h2>
<div class="card">
<p>红色阴影=60日滚动相关为负的区间。共 <strong>{len(neg_segments)}</strong> 个负相关区间。</p>
<img src="data:image/png;base64,{img_neg_segments}">
</div>
""")

# 负相关区间表
if len(seg_df) > 0:
    html_parts.append("""
<div class="card">
<h3>负相关区间详情（天数≥5）</h3>
<table>
<tr><th>开始</th><th>结束</th><th>天数</th><th>累计收益</th><th>最大回撤</th><th>平均宽度</th><th>平均相关</th></tr>
""")
    for _, r in seg_df.iterrows():
        cum_cls = 'pos' if r['累计收益'] > 0 else 'neg'
        dd_cls = 'neg' if r['最大回撤'] < -0.05 else ''
        html_parts.append(f"<tr><td>{r['开始']}</td><td>{r['结束']}</td><td>{r['天数']}</td>"
                          f"<td class='{cum_cls}'>{pct(r['累计收益'])}</td>"
                          f"<td class='{dd_cls}'>{pct(r['最大回撤'])}</td>"
                          f"<td>{r['平均宽度']:.1%}</td>"
                          f"<td>{r['平均相关']:+.2f}</td></tr>")
    
    # 统计摘要
    neg_cum = seg_df['累计收益'].mean()
    neg_dd = seg_df['最大回撤'].mean()
    big_dd_count = (seg_df['最大回撤'] < -0.05).sum()
    html_parts.append(f"""</table>
<div class="warn">
<strong>统计：</strong>负相关区间平均累计收益 <span class="{'pos' if neg_cum>0 else 'neg'}">{pct(neg_cum)}</span>，
平均最大回撤 <span class="neg">{pct(neg_dd)}</span>，
超5%回撤区间 <strong>{big_dd_count}</strong> 个。
</div></div>
""")

# §3 分桶
html_parts.append(f"""
<h2>§3 宽度绝对水平10分位分析</h2>
<div class="card">
<p>将宽度MA5(lag1)分为10个等频分位，观察各分位对应的策略日均收益和波动率。</p>
<img src="data:image/png;base64,{img_buckets}">
</div>
""")

# §4 动量
html_parts.append(f"""
<h2>§4 宽度动量（变化速度）分析</h2>
<div class="card">
<p>宽度MA5的5日变化，分为5组：急跌/缓跌/平稳/缓升/急升。</p>
<img src="data:image/png;base64,{img_momentum}">
</div>
""")

# §5 门控扫描结果
html_parts.append("""
<h2>§5 宽度门控参数扫描</h2>
""")

# Level table
html_parts.append("""
<div class="card">
<h3>A. 宽度水平门控（不同MA周期 × 阈值）</h3>
<table>
<tr><th>MA周期</th><th>阈值</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in level_df.head(20).iterrows():
    cls = ' class="best"' if i == level_df.index[0] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>MA{int(r['MA周期'])}</td><td>{r['阈值']:.2f}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
                      f"<td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td>"
                      f"<td>{num(r['Calmar'])}</td>"
                      f"<td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# Momentum table
html_parts.append("""
<div class="card">
<h3>B. 宽度动量门控</h3>
<table>
<tr><th>动量分位</th><th>阈值</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in mom_df.iterrows():
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr><td>{r['动量分位']}</td><td>{r['阈值']:.4f}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
                      f"<td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td>"
                      f"<td>{num(r['Calmar'])}</td>"
                      f"<td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# Correlation table
html_parts.append("""
<div class="card">
<h3>C. 滚动相关门控</h3>
<table>
<tr><th>相关窗口</th><th>相关阈值</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in corr_df.head(12).iterrows():
    cls = ' class="best"' if i == corr_df.index[0] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>{int(r['相关窗口'])}</td><td>{r['相关阈值']:+.1f}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
                      f"<td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td>"
                      f"<td>{num(r['Calmar'])}</td>"
                      f"<td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table></div>")

# §6 三种方式最优对比
html_parts.append(f"""
<h2>§6 三种门控方式最优方案对比</h2>
<div class="card">
<table>
<tr><th>方案</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
<tr><td>无门控(基准)</td><td>{m_base['sharpe']:+.2f}</td><td>{pct(m_base['cum'])}</td><td>{pct(m_base['dd'])}</td><td>{num(m_base['calmar'])}</td><td>0%</td></tr>
<tr><td>宽度水平(MA{bl_ma}>{bl_thr:.2f})</td><td class="{'pos' if best_level['Sharpe']>0 else 'neg'}">{best_level['Sharpe']:+.2f}</td><td>{pct(best_level['累计收益'])}</td><td>{pct(best_level['最大回撤'])}</td><td>{num(best_level['Calmar'])}</td><td>{pct(best_level['空仓占比'])}</td></tr>
<tr><td>宽度动量({best_mom['动量分位']})</td><td class="{'pos' if best_mom['Sharpe']>0 else 'neg'}">{best_mom['Sharpe']:+.2f}</td><td>{pct(best_mom['累计收益'])}</td><td>{pct(best_mom['最大回撤'])}</td><td>{num(best_mom['Calmar'])}</td><td>{pct(best_mom['空仓占比'])}</td></tr>
<tr><td>滚动相关(W{bc_w}>{bc_thr:+.1f})</td><td class="{'pos' if best_corr['Sharpe']>0 else 'neg'}">{best_corr['Sharpe']:+.2f}</td><td>{pct(best_corr['累计收益'])}</td><td>{pct(best_corr['最大回撤'])}</td><td>{num(best_corr['Calmar'])}</td><td>{pct(best_corr['空仓占比'])}</td></tr>
</table>
<img src="data:image/png;base64,{img_nav_compare}">
</div>
""")

# §7 OR组合
html_parts.append(f"""
<h2>§7 宽度OR组合门控（水平 + 动量）</h2>
<div class="card">
<p>使用MA{scan_ma}宽度水平 + 5日宽度动量，OR逻辑（任一触发则空仓）。</p>
<img src="data:image/png;base64,{img_combo_heatmap}">
</div>
""")

# OR组合表
html_parts.append("""
<div class="card">
<h3>OR组合全部结果</h3>
<table>
<tr><th>水平阈值</th><th>动量分位</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
""")
for i, r in combo_df.iterrows():
    cls = ' class="best"' if r['Sharpe'] == best_combo['Sharpe'] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>{r['水平阈值']:.2f}</td><td>{r['动量分位']}</td>"
                      f"<td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
                      f"<td>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td>"
                      f"<td>{num(r['Calmar'])}</td>"
                      f"<td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append("</table>")

html_parts.append(f"""
<img src="data:image/png;base64,{img_combo_nav}">
</div>
""")

# §8 年度对比
html_parts.append("""
<h2>§8 年度收益对比</h2>
<div class="card">
<table>
<tr><th>年份</th><th>无门控</th><th>宽度水平门控</th><th>宽度OR组合</th></tr>
""")
all_years = sorted(set(list(yearly_base.keys()) + list(yearly_combo.keys()) + list(yearly_level.keys())))
for y in all_years:
    b = yearly_base.get(y, {}).get("cum", 0) if isinstance(yearly_base.get(y), dict) else 0
    l = yearly_level.get(y, {}).get("cum", 0) if isinstance(yearly_level.get(y), dict) else 0
    c = yearly_combo.get(y, {}).get("cum", 0) if isinstance(yearly_combo.get(y), dict) else 0
    bc = 'pos' if b > 0 else 'neg'
    lc = 'pos' if l > 0 else 'neg'
    cc = 'pos' if c > 0 else 'neg'
    html_parts.append(f"<tr><td>{y}</td><td class='{bc}'>{pct(b)}</td>"
                      f"<td class='{lc}'>{pct(l)}</td><td class='{cc}'>{pct(c)}</td></tr>")
html_parts.append("</table></div>")

html_parts.append("</body></html>")

report_path = os.path.join(os.path.dirname(__file__), "report_breadth_deep.html")
with open(report_path, "w", encoding="utf-8") as f:
    f.write("\n".join(html_parts))
print(f"\n[完成] 报告已保存: {report_path}")
