"""
小盘风格趋势深度分析
====================
用户观察：小盘指数 > MA20 或 < MA120 时收益率不错
分析：
 1. 验证这两个条件下的收益特征
 2. 理解逻辑：>MA20=短期上升趋势，<MA120=深度回调反弹机会
 3. OR组合门控回测
 4. 与方案C（流动性+宽度）的对比和融合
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

# ====== 计算小盘等权指数 ======
print("[3] 计算小盘等权指数...")
stock_ret = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index().pct_change()
small_daily_ret = stock_ret.mean(axis=1)
small_index = (1 + small_daily_ret).cumprod()

# 计算各MA
ma_windows = [5, 10, 20, 40, 60, 120]
ma_dict = {}
for w in ma_windows:
    ma_dict[w] = small_index.rolling(w, min_periods=max(5, w//2)).mean()

print(f"  小盘指数最新值: {small_index.iloc[-1]:.3f}")
print(f"  MA20: {ma_dict[20].iloc[-1]:.3f}, MA120: {ma_dict[120].iloc[-1]:.3f}")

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

# ====== §1: 各均线条件下的收益分析 ======
print("\n[5] 各均线条件下收益分析...")

# 对齐到策略日期
aligned = pd.DataFrame({"strategy_ret": daily_base}, index=daily_base.index)
for w in ma_windows:
    # lag1: 用昨天的指数位置判断今天
    aligned[f"above_ma{w}"] = (small_index.shift(1) > ma_dict[w].shift(1)).reindex(aligned.index)
    aligned[f"below_ma{w}"] = (small_index.shift(1) < ma_dict[w].shift(1)).reindex(aligned.index)

# 分条件统计
cond_stats = []
for w in ma_windows:
    for label, col in [(f">MA{w}", f"above_ma{w}"), (f"<MA{w}", f"below_ma{w}")]:
        sub = aligned.loc[aligned[col] == True, "strategy_ret"].dropna()
        if len(sub) < 20:
            continue
        nav_sub = (1 + sub).cumprod()
        dd_sub = (nav_sub / nav_sub.expanding().max() - 1).min()
        ann_ret = sub.mean() * 252
        ann_vol = sub.std() * np.sqrt(252)
        sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
        cond_stats.append({
            "条件": label,
            "样本天数": len(sub),
            "占比": len(sub) / len(aligned),
            "日均收益": sub.mean(),
            "年化收益": ann_ret,
            "年化波动": ann_vol,
            "Sharpe": sharpe,
            "胜率": (sub > 0).mean(),
            "累计收益": nav_sub.iloc[-1] - 1,
            "最大回撤": dd_sub,
        })

cond_df = pd.DataFrame(cond_stats)
print("\n  条件收益统计:")
print(f"  {'条件':<10} {'天数':>6} {'占比':>6} {'年化收益':>8} {'Sharpe':>7} {'胜率':>6} {'累计':>8} {'回撤':>8}")
print("  " + "-" * 70)
for _, r in cond_df.iterrows():
    print(f"  {r['条件']:<10} {int(r['样本天数']):>6} {r['占比']:>6.0%} {r['年化收益']:>+8.1%} "
          f"{r['Sharpe']:>+7.2f} {r['胜率']:>6.1%} {r['累计收益']:>+8.0%} {r['最大回撤']:>+8.1%}")

# ====== §2: 用户观察验证 — >MA20 OR <MA120 ======
print("\n[6] 验证 >MA20 OR <MA120 条件...")

# OR条件
or_cond = aligned["above_ma20"] | aligned["below_ma120"]
sub_or = aligned.loc[or_cond == True, "strategy_ret"].dropna()
sub_neither = aligned.loc[or_cond == False, "strategy_ret"].dropna()

nav_or = (1 + sub_or).cumprod()
nav_neither = (1 + sub_neither).cumprod()

print(f"  >MA20 OR <MA120: {len(sub_or)}天 ({len(sub_or)/len(aligned):.0%})")
print(f"    年化收益: {sub_or.mean()*252:+.1%}, Sharpe: {sub_or.mean()/sub_or.std()*np.sqrt(252):+.2f}")
print(f"  其余时间: {len(sub_neither)}天 ({len(sub_neither)/len(aligned):.0%})")
print(f"    年化收益: {sub_neither.mean()*252:+.1%}, Sharpe: {sub_neither.mean()/sub_neither.std()*np.sqrt(252):+.2f}")

# 更多OR组合
or_combos = [
    (">MA20 OR <MA120", "above_ma20", "below_ma120"),
    (">MA20 OR <MA60", "above_ma20", "below_ma60"),
    (">MA10 OR <MA120", "above_ma10", "below_ma120"),
    (">MA5 OR <MA120", "above_ma5", "below_ma120"),
    (">MA20 OR <MA40", "above_ma20", "below_ma40"),
    (">MA40 OR <MA120", "above_ma40", "below_ma120"),
]

combo_stats = []
for label, col_a, col_b in or_combos:
    cond = aligned[col_a] | aligned[col_b]
    sub = aligned.loc[cond == True, "strategy_ret"].dropna()
    if len(sub) < 50:
        continue
    nav_sub = (1 + sub).cumprod()
    dd_sub = (nav_sub / nav_sub.expanding().max() - 1).min()
    ann_ret = sub.mean() * 252
    ann_vol = sub.std() * np.sqrt(252)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    combo_stats.append({
        "条件": label,
        "持仓天数": len(sub),
        "占比": len(sub) / len(aligned),
        "年化收益": ann_ret,
        "Sharpe": sharpe,
        "胜率": (sub > 0).mean(),
        "累计收益": nav_sub.iloc[-1] - 1,
        "最大回撤": dd_sub,
    })
combo_df = pd.DataFrame(combo_stats)

# ====== §3: 门控回测 — 各条件 ======
print("\n[7] 门控回测扫描...")

gate_conditions = [
    ("仅>MA20", lambda: aligned["above_ma20"].reindex(dates_idx).fillna(False)),
    ("仅<MA120", lambda: aligned["below_ma120"].reindex(dates_idx).fillna(False)),
    (">MA20 OR <MA120", lambda: (aligned["above_ma20"] | aligned["below_ma120"]).reindex(dates_idx).fillna(False)),
    (">MA20 OR <MA60", lambda: (aligned["above_ma20"] | aligned["below_ma60"]).reindex(dates_idx).fillna(False)),
    (">MA10 OR <MA120", lambda: (aligned["above_ma10"] | aligned["below_ma120"]).reindex(dates_idx).fillna(False)),
    (">MA20 OR <MA40", lambda: (aligned["above_ma20"] | aligned["below_ma40"]).reindex(dates_idx).fillna(False)),
    ("仅>MA10", lambda: aligned["above_ma10"].reindex(dates_idx).fillna(False)),
    ("仅>MA40", lambda: aligned["above_ma40"].reindex(dates_idx).fillna(False)),
]

gate_results = []
gate_navs = {"无门控": nav_base}

for label, cond_fn in gate_conditions:
    cond = cond_fn()
    # 满足条件时满仓，否则空仓
    signal = pd.Series(np.where(cond, 1.0, -1.0), index=dates_idx)
    signal[cond.isna()] = np.nan
    
    gated_daily, log = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        signal, gate_threshold=0.0, full_pos=1.0,
        reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
    gated_daily = gated_daily.sort_index()
    weekly = aggregate_to_weekly(gated_daily)
    m = calc_metrics(weekly)
    cash_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
    
    gate_results.append({
        "条件": label,
        "Sharpe": m["sharpe"],
        "累计收益": m["cum"],
        "年化收益": m["ann_ret"],
        "最大回撤": m["dd"],
        "Calmar": m["calmar"],
        "空仓占比": cash_pct,
    })
    gate_navs[label] = (1 + gated_daily).cumprod()
    print(f"  {label:<20s}: Sharpe={m['sharpe']:+.2f} cum={m['cum']:+.0%} DD={m['dd']:+.1%} cash={cash_pct:.0%}")

gate_df = pd.DataFrame(gate_results).sort_values("Sharpe", ascending=False)

# ====== §4: >MA20 OR <MA120 的年度拆解 ======
print("\n[8] 年度拆解...")

# 用>MA20 OR <MA120门控
best_label = ">MA20 OR <MA120"
best_nav = gate_navs[best_label]
best_m = gate_df[gate_df["条件"] == best_label].iloc[0]

# 年度拆解：哪些年>MA20贡献多，哪些年<MA120贡献多
aligned["year"] = aligned.index.year
yearly_breakdown = []

for year in sorted(aligned["year"].unique()):
    yr_data = aligned[aligned["year"] == year]
    yr_ret = yr_data["strategy_ret"].dropna()
    if len(yr_ret) == 0:
        continue
    
    # >MA20的天数和收益
    above20 = yr_data.loc[yr_data["above_ma20"] == True, "strategy_ret"].dropna()
    # <MA120的天数和收益
    below120 = yr_data.loc[yr_data["below_ma120"] == True, "strategy_ret"].dropna()
    # OR条件
    or_cond = yr_data["above_ma20"] | yr_data["below_ma120"]
    in_cond = yr_data.loc[or_cond == True, "strategy_ret"].dropna()
    out_cond = yr_data.loc[or_cond == False, "strategy_ret"].dropna()
    
    yearly_breakdown.append({
        "年份": year,
        "总天数": len(yr_ret),
        ">MA20天数": len(above20),
        "<MA120天数": len(below120),
        "OR持仓天数": len(in_cond),
        "OR占比": len(in_cond) / len(yr_ret) if len(yr_ret) > 0 else 0,
        ">MA20年化": above20.mean() * 252 if len(above20) > 10 else np.nan,
        "<MA120年化": below120.mean() * 252 if len(below120) > 10 else np.nan,
        "OR持仓年化": in_cond.mean() * 252 if len(in_cond) > 10 else np.nan,
        "非OR年化": out_cond.mean() * 252 if len(out_cond) > 10 else np.nan,
    })

breakdown_df = pd.DataFrame(yearly_breakdown)

# ====== §5: 可视化 ======
print("\n[9] 生成图表...")

# 图1: 小盘指数 + MA + 策略净值
fig1, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 10), sharex=True,
                                 gridspec_kw={'height_ratios': [2, 1]})
ax1.plot(small_index.index, small_index.values, 'b-', linewidth=1.0, label='小盘等权指数')
ax1.plot(ma_dict[20].index, ma_dict[20].values, 'r--', linewidth=0.8, label='MA20')
ax1.plot(ma_dict[120].index, ma_dict[120].values, 'green', linewidth=1.0, label='MA120')

# 高亮 >MA20区间
above20_mask = small_index > ma_dict[20]
ax1.fill_between(small_index.index, small_index.values, ma_dict[20].values,
                 where=above20_mask.values, alpha=0.15, color='blue', label='>MA20')
# 高亮 <MA120区间
below120_mask = small_index < ma_dict[120]
ax1.fill_between(small_index.index, small_index.values, ma_dict[120].values,
                 where=below120_mask.values, alpha=0.15, color='orange', label='<MA120')
ax1.set_ylabel('小盘指数')
ax1.set_title('小盘等权指数与均线趋势')
ax1.legend(fontsize=9, ncol=3)
ax1.grid(True, alpha=0.2)

ax2.plot(nav_base.index, nav_base.values, 'gray', linewidth=1.0, alpha=0.6, label='策略(无门控)')
ax2.plot(best_nav.index, best_nav.values, 'r-', linewidth=1.2, label=f'策略({best_label})')
ax2.set_ylabel('策略净值')
ax2.set_xlabel('日期')
ax2.legend(fontsize=9)
ax2.grid(True, alpha=0.2)
img_ts = fig_to_base64(fig1)

# 图2: 各条件门控对比
fig2, ax = plt.subplots(figsize=(16, 7))
colors = ['gray', '#1565c0', '#c62828', '#2e7d32', '#ff6f00', '#6a1b9a', '#00838f', '#d84315', '#4527a0']
for i, (label, nav) in enumerate(gate_navs.items()):
    lw = 1.0 if label == "无门控" else 1.2
    ls = '--' if label == "无门控" else '-'
    ax.plot(nav.index, nav.values, color=colors[i % len(colors)],
            linewidth=lw, linestyle=ls, label=label, alpha=0.8 if label == "无门控" else 1.0)
ax.set_ylabel('净值')
ax.set_title('风格趋势门控对比')
ax.legend(fontsize=8, ncol=2)
ax.grid(True, alpha=0.2)
img_gate_compare = fig_to_base64(fig2)

# 图3: 条件收益柱状图
fig3, ax = plt.subplots(figsize=(14, 5))
x_labels = cond_df["条件"].tolist()
ann_rets = cond_df["年化收益"].values
colors = ['#1565c0' if v > 0 else '#c62828' for v in ann_rets]
bars = ax.bar(range(len(x_labels)), ann_rets * 100, color=colors, alpha=0.85)
ax.axhline(0, color='black', linewidth=0.5)
ax.set_xticks(range(len(x_labels)))
ax.set_xticklabels(x_labels, rotation=45, ha='right', fontsize=9)
ax.set_ylabel('年化收益 (%)')
ax.set_title('各均线条件下的策略年化收益')
for bar, v in zip(bars, ann_rets):
    ax.text(bar.get_x() + bar.get_width()/2, v*100 + (1 if v>=0 else -2),
            f'{v*100:+.1f}%', ha='center', fontsize=8)
ax.grid(True, axis='y', alpha=0.2)
plt.tight_layout()
img_cond_bars = fig_to_base64(fig3)

# 图4: 年度拆解
fig4, ax = plt.subplots(figsize=(14, 6))
years = breakdown_df["年份"].values
width = 0.3
x = np.arange(len(years))
bars1 = ax.bar(x - width, breakdown_df[">MA20年化"].fillna(0) * 100, width,
               label='>MA20 年化', color='#1565c0', alpha=0.8)
bars2 = ax.bar(x, breakdown_df["<MA120年化"].fillna(0) * 100, width,
               label='<MA120 年化', color='#ff6f00', alpha=0.8)
bars3 = ax.bar(x + width, breakdown_df["非OR年化"].fillna(0) * 100, width,
               label='非OR(空仓期) 年化', color='#9e9e9e', alpha=0.7)
ax.axhline(0, color='black', linewidth=0.5)
ax.set_xticks(x)
ax.set_xticklabels(years)
ax.set_ylabel('年化收益 (%)')
ax.set_title('年度拆解: >MA20 vs <MA120 vs 其余时间')
ax.legend(fontsize=9)
ax.grid(True, axis='y', alpha=0.2)
plt.tight_layout()
img_yearly = fig_to_base64(fig4)

# ====== 生成HTML ======
print("\n[10] 生成HTML报告...")

html_parts = []
html_parts.append("""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>小盘风格趋势深度分析</title>
<style>
body{font-family:'Segoe UI',sans-serif;max-width:1400px;margin:auto;padding:20px;background:#f5f5f5}
h1{color:#1a1a2e;border-bottom:3px solid #1565c0;padding-bottom:10px}
h2{color:#16213e;margin-top:40px;border-left:4px solid #1565c0;padding-left:12px}
.card{background:white;border-radius:8px;padding:20px;margin:15px 0;box-shadow:0 2px 8px rgba(0,0,0,0.1)}
table{border-collapse:collapse;width:100%;margin:10px 0}
th,td{border:1px solid #ddd;padding:8px;text-align:center;font-size:13px}
th{background:#1565c0;color:white}
tr:nth-child(even){background:#f9f9f9}
tr:hover{background:#e3f2fd}
.pos{color:#27ae60;font-weight:bold} .neg{color:#e74c3c;font-weight:bold}
.best{background:#e8f5e9!important;font-weight:bold}
.highlight{background:#e3f2fd;padding:15px;border-radius:5px;border-left:4px solid #1565c0;margin:10px 0}
img{max-width:100%;height:auto;border-radius:4px}
</style></head><body>
<h1>小盘风格趋势深度分析</h1>
<div class="highlight">
<strong>核心假设：</strong>小盘指数 &gt; MA20（短期上升趋势）或 &lt; MA120（深度回调超卖）时，策略表现优异。<br>
<strong>逻辑：</strong>&gt;MA20=趋势向上，因子选股有效；&lt;MA120=极端超卖后的均值回复机会。
</div>
""")

# §1 条件收益
html_parts.append(f"""
<h2>§1 各均线条件下的策略收益特征</h2>
<div class="card">
<img src="data:image/png;base64,{img_cond_bars}">
<table>
<tr><th>条件</th><th>样本天数</th><th>占比</th><th>年化收益</th><th>Sharpe</th><th>胜率</th><th>累计收益</th><th>最大回撤</th></tr>
""")
for _, r in cond_df.iterrows():
    s_cls = 'pos' if r['年化收益'] > 0 else 'neg'
    html_parts.append(f"<tr><td>{r['条件']}</td><td>{int(r['样本天数'])}</td><td>{pct(r['占比'])}</td>"
                      f"<td class='{s_cls}'>{pct(r['年化收益'])}</td>"
                      f"<td>{num(r['Sharpe'])}</td><td>{pct(r['胜率'])}</td>"
                      f"<td class='{s_cls}'>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td></tr>")
html_parts.append("</table></div>")

# §2 OR组合分析
html_parts.append(f"""
<h2>§2 OR组合条件分析</h2>
<div class="card">
<p>将"趋势向上"和"深度超卖"两个信号OR组合：</p>
<table>
<tr><th>条件</th><th>持仓天数</th><th>占比</th><th>年化收益</th><th>Sharpe</th><th>胜率</th><th>累计收益</th><th>最大回撤</th></tr>
""")
for _, r in combo_df.iterrows():
    s_cls = 'pos' if r['年化收益'] > 0 else 'neg'
    html_parts.append(f"<tr><td>{r['条件']}</td><td>{int(r['持仓天数'])}</td><td>{pct(r['占比'])}</td>"
                      f"<td class='{s_cls}'>{pct(r['年化收益'])}</td>"
                      f"<td>{num(r['Sharpe'])}</td><td>{pct(r['胜率'])}</td>"
                      f"<td class='{s_cls}'>{pct(r['累计收益'])}</td>"
                      f"<td class='neg'>{pct(r['最大回撤'])}</td></tr>")
html_parts.append("</table></div>")

# §3 时序图
html_parts.append(f"""
<h2>§3 小盘指数与均线趋势</h2>
<div class="card">
<p>蓝色填充=指数&gt;MA20区间，橙色填充=指数&lt;MA120区间。</p>
<img src="data:image/png;base64,{img_ts}">
</div>
""")

# §4 门控回测
html_parts.append(f"""
<h2>§4 风格趋势门控回测对比</h2>
<div class="card">
<table>
<tr><th>条件</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr>
<tr><td>无门控(基准)</td><td>{m_base['sharpe']:+.2f}</td><td>{pct(m_base['cum'])}</td><td>{pct(m_base['dd'])}</td><td>{num(m_base['calmar'])}</td><td>0%</td></tr>
""")
for _, r in gate_df.iterrows():
    cls = ' class="best"' if r['Sharpe'] == gate_df.iloc[0]['Sharpe'] else ''
    s_cls = 'pos' if r['Sharpe'] > 0 else 'neg'
    html_parts.append(f"<tr{cls}><td>{r['条件']}</td><td class='{s_cls}'>{r['Sharpe']:+.2f}</td>"
                      f"<td>{pct(r['累计收益'])}</td><td class='neg'>{pct(r['最大回撤'])}</td>"
                      f"<td>{num(r['Calmar'])}</td><td>{pct(r['空仓占比'])}</td></tr>")
html_parts.append(f"""</table>
<img src="data:image/png;base64,{img_gate_compare}">
</div>
""")

# §5 年度拆解
html_parts.append(f"""
<h2>§5 年度拆解: 各条件贡献</h2>
<div class="card">
<img src="data:image/png;base64,{img_yearly}">
<table>
<tr><th>年份</th><th>总天数</th><th>&gt;MA20天数</th><th>&lt;MA120天数</th><th>OR占比</th><th>&gt;MA20年化</th><th>&lt;MA120年化</th><th>OR持仓年化</th><th>非OR年化</th></tr>
""")
for _, r in breakdown_df.iterrows():
    ma20_cls = 'pos' if r.get('>MA20年化', 0) > 0 else 'neg'
    ma120_cls = 'pos' if r.get('<MA120年化', 0) > 0 else 'neg'
    or_cls = 'pos' if r.get('OR持仓年化', 0) > 0 else 'neg'
    non_cls = 'pos' if r.get('非OR年化', 0) > 0 else 'neg'
    html_parts.append(
        f"<tr><td>{int(r['年份'])}</td><td>{int(r['总天数'])}</td>"
        f"<td>{int(r['>MA20天数'])}</td><td>{int(r['<MA120天数'])}</td>"
        f"<td>{pct(r['OR占比'])}</td>"
        f"<td class='{ma20_cls}'>{pct(r.get('>MA20年化', np.nan))}</td>"
        f"<td class='{ma120_cls}'>{pct(r.get('<MA120年化', np.nan))}</td>"
        f"<td class='{or_cls}'>{pct(r.get('OR持仓年化', np.nan))}</td>"
        f"<td class='{non_cls}'>{pct(r.get('非OR年化', np.nan))}</td></tr>"
    )
html_parts.append("</table></div>")

# 总结
html_parts.append(f"""
<h2>§6 结论</h2>
<div class="card">
<div class="highlight">
<strong>验证结果：</strong><br>
• &gt;MA20: 短期上升趋势，因子选股环境好<br>
• &lt;MA120: 极端超卖，均值回复机会<br>
• OR组合兼顾两种环境，覆盖面更广<br>
• 最优门控: <strong>{gate_df.iloc[0]['条件']}</strong> Sharpe={gate_df.iloc[0]['Sharpe']:+.2f}
</div>
</div>
""")
html_parts.append("</body></html>")

report_path = os.path.join(os.path.dirname(__file__), "report_style_trend_deep.html")
with open(report_path, "w", encoding="utf-8") as f:
    f.write("\n".join(html_parts))
print(f"\n[完成] 报告已保存: {report_path}")
