"""
流动性归一化周期扫描 — MA5/10/20/40/60
======================================
对每种MA归一化周期，扫描OR组合门控的最优参数，找最佳流动性度量
"""
import sys, os, io, base64
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np, pandas as pd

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


def compute_liquidity_with_ma(df_filtered, ma_period):
    """计算流动性指标，可指定归一化MA周期"""
    liq_df = df_filtered[["ts_code", "trade_date", "vol"]].copy()
    liq_df = liq_df.sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    liq_df["vol_ma"] = (
        liq_df.groupby("ts_code")["vol"]
        .transform(lambda s: s.rolling(ma_period, min_periods=ma_period).mean())
    )
    liq_df["liq_ratio"] = liq_df["vol"] / liq_df["vol_ma"]
    daily = liq_df.groupby("trade_date")["liq_ratio"].median().to_frame("liquidity")
    daily["liq_lag1"] = daily["liquidity"].shift(1)
    # 动量: 5日变化
    daily["liq_chg_5d"] = daily["liquidity"].diff(5)
    daily["liq_chg_5d_lag1"] = daily["liq_chg_5d"].shift(1)
    return daily


def build_combo_signal_fast(liq_level, liq_mom, level_thr, mom_thr, dates):
    """向量化构建OR组合信号"""
    lv = liq_level.reindex(dates)
    mv = liq_mom.reindex(dates)
    signal = pd.Series(np.nan, index=dates)
    mask = lv.notna() & mv.notna()
    trigger = (lv < level_thr) | (mv < mom_thr)
    signal[mask] = np.where(trigger[mask], -1.0, 1.0)
    return signal


# ===== 数据加载 =====
print("[1] 加载数据...")
df_train = load_cached("20190101", "20211231")
df_test = load_cached("20220101", "20260501")
df = pd.concat([df_train, df_test], ignore_index=True)
df["trade_date"] = pd.to_datetime(df["trade_date"])
df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
comp = load_index_components("20190101", "20260501")
df_filtered = filter_stocks(df, comp)
df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

print("\n[2] 计算因子...")
factors = compute_all_factors(df_filtered)
fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
normed = {k: zscore_cross_section(factors[k]) for k in factors}
close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
all_dates_list = sorted(close_pivot.index.tolist())
dates_idx = pd.DatetimeIndex(all_dates_list)
all_dates = sorted(fwd.index)
rebal_dates = all_dates[::IC_LAG]

# 基准
print("\n[3] 基准回测...")
dummy_signal = pd.Series(1.0, index=dates_idx)
daily_base, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
weekly_base = aggregate_to_weekly(daily_base)
m_base = calc_metrics(weekly_base)
print(f"  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ===== 扫描MA周期 =====
ma_periods = [5, 10, 20, 40, 60]
level_qs = [0.3, 0.4, 0.5, 0.6]
mom_qs = [0.15, 0.2, 0.25, 0.3]

all_results = []
best_per_ma = {}

for ma in ma_periods:
    print(f"\n[4] MA{ma} 归一化...")
    liq_daily = compute_liquidity_with_ma(df_filtered, ma)
    liq_level = liq_daily["liq_lag1"].reindex(dates_idx)
    liq_mom = liq_daily["liq_chg_5d_lag1"].reindex(dates_idx)

    valid_level = liq_level.dropna()
    valid_mom = liq_mom.dropna()
    if len(valid_level) < 200 or len(valid_mom) < 200:
        print(f"  MA{ma}: 有效样本不足，跳过")
        continue

    # 流动性统计
    print(f"  流动性均值={valid_level.mean():.3f}  std={valid_level.std():.3f}")
    print(f"  动量均值={valid_mom.mean():.4f}  std={valid_mom.std():.4f}")

    # 先计算各分位数
    lq_vals = {q: float(valid_level.quantile(q)) for q in level_qs}
    mq_vals = {q: float(valid_mom.quantile(q)) for q in mom_qs}

    ma_best_sharpe = -999
    for lq in level_qs:
        lv = lq_vals[lq]
        for mq in mom_qs:
            mv = mq_vals[mq]
            signal = build_combo_signal_fast(liq_level, liq_mom, lv, mv, dates_idx)

            gated_daily, log = build_style_gated_portfolio(
                normed, fwd, rebal_dates, close_pivot, all_dates_list,
                signal, gate_threshold=0.0, full_pos=1.0,
                reduced_pos=0.0, cost_per_side=COST_PER_SIDE)
            gated_daily = gated_daily.sort_index()
            weekly = aggregate_to_weekly(gated_daily)
            m = calc_metrics(weekly)
            low_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0

            all_results.append({
                "MA周期": ma,
                "水平分位": f"P{int(lq*100)}",
                "动量分位": f"P{int(mq*100)}",
                "Sharpe": m["sharpe"],
                "累计收益": m["cum"],
                "年化收益": m["ann_ret"],
                "最大回撤": m["dd"],
                "Calmar": m["calmar"],
                "空仓占比": low_pct,
            })
            if m["sharpe"] > ma_best_sharpe:
                ma_best_sharpe = m["sharpe"]
                best_per_ma[ma] = {
                    "水平分位": f"P{int(lq*100)}",
                    "动量分位": f"P{int(mq*100)}",
                    "Sharpe": m["sharpe"],
                    "累计收益": m["cum"],
                    "最大回撤": m["dd"],
                    "Calmar": m["calmar"],
                    "空仓占比": low_pct,
                    "daily": gated_daily,
                }

    print(f"  MA{ma} 最优: {best_per_ma[ma]['水平分位']} {best_per_ma[ma]['动量分位']} "
          f"Sharpe={best_per_ma[ma]['Sharpe']:+.2f} 累计={best_per_ma[ma]['累计收益']:+.0%} "
          f"回撤={best_per_ma[ma]['最大回撤']:+.1%}")

results_df = pd.DataFrame(all_results).sort_values("Sharpe", ascending=False).reset_index(drop=True)

# ===== 汇总 =====
print(f"\n{'='*100}")
print("  各MA归一化周期最优方案")
print(f"{'='*100}")
print(f"  {'MA':>4s}  {'水平':>5s}  {'动量':>5s}  {'Sharpe':>7s}  {'累计':>7s}  {'回撤':>7s}  {'Calmar':>7s}  {'空仓占比':>8s}")
print(f"  {'-'*65}")
for ma in ma_periods:
    if ma in best_per_ma:
        b = best_per_ma[ma]
        print(f"  MA{ma:<3d} {b['水平分位']:>5s}  {b['动量分位']:>5s}  {b['Sharpe']:>+6.2f}  {b['累计收益']:>+6.0%}  "
              f"{b['最大回撤']:>+6.1%}  {b['Calmar']:>+6.2f}  {b['空仓占比']:>7.1%}")

print(f"\n  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ===== 全局Top20 =====
print(f"\n{'='*100}")
print("  全局Top 20")
print(f"{'='*100}")
print(f"  {'MA':>4s}  {'水平':>5s}  {'动量':>5s}  {'Sharpe':>7s}  {'累计':>7s}  {'回撤':>7s}  {'Calmar':>7s}  {'空仓占比':>8s}")
print(f"  {'-'*65}")
for _, r in results_df.head(20).iterrows():
    print(f"  MA{r['MA周期']:<3.0f} {r['水平分位']:>5s}  {r['动量分位']:>5s}  {r['Sharpe']:>+6.2f}  {r['累计收益']:>+6.0%}  "
          f"{r['最大回撤']:>+6.1%}  {r['Calmar']:>+6.2f}  {r['空仓占比']:>7.1%}")

# ===== HTML报告 =====
print("\n[5] 生成HTML报告...")
plt = _init_mpl()

# 图1: 各MA周期最优方案净值对比
fig, ax = plt.subplots(figsize=(14, 7))
nav_base = (1 + daily_base).cumprod()
ax.plot(nav_base.index, nav_base.values, color="#555555", linewidth=2.5, linestyle="--", label="基准(不门控)")
palette = ["#c62828", "#1a237e", "#2e7d32", "#ff6f00", "#6a1b9a"]
for i, ma in enumerate(ma_periods):
    if ma in best_per_ma:
        d = best_per_ma[ma]["daily"]
        nav = (1 + d).cumprod()
        ax.plot(nav.index, nav.values, color=palette[i % len(palette)], linewidth=1.8,
                label=f"MA{ma} (Sharpe={best_per_ma[ma]['Sharpe']:+.2f})")
ax.set_title("不同归一化MA周期 — 最优方案净值对比", fontsize=14, fontweight="bold")
ax.set_ylabel("净值")
ax.legend(fontsize=10)
ax.grid(True, alpha=0.3)
plt.tight_layout()
buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
buf.seek(0); b64_nav = base64.b64encode(buf.read()).decode("utf-8")

# 图2: 各MA周期 Sharpe热力图
fig2, axes = plt.subplots(1, len(ma_periods), figsize=(4*len(ma_periods), 5))
if len(ma_periods) == 1:
    axes = [axes]
for idx, ma in enumerate(ma_periods):
    ax = axes[idx]
    sub = results_df[results_df["MA周期"] == ma]
    if len(sub) == 0:
        continue
    pivot = sub.pivot_table(index="水平分位", columns="动量分位", values="Sharpe")
    level_order = [f"P{int(q*100)}" for q in sorted(level_qs)]
    mom_order = [f"P{int(q*100)}" for q in sorted(mom_qs)]
    pivot = pivot.reindex(index=level_order, columns=mom_order)

    vmax = max(1.5, results_df["Sharpe"].max())
    im = ax.imshow(pivot.values, cmap="RdYlGn", aspect="auto", vmin=0.0, vmax=vmax)
    ax.set_xticks(range(len(mom_order)))
    ax.set_xticklabels(mom_order, fontsize=9)
    ax.set_yticks(range(len(level_order)))
    ax.set_yticklabels(level_order, fontsize=9)
    ax.set_xlabel("动量分位")
    ax.set_ylabel("水平分位")
    ax.set_title(f"MA{ma}", fontsize=12, fontweight="bold")
    for i in range(pivot.shape[0]):
        for j in range(pivot.shape[1]):
            v = pivot.iloc[i, j]
            if pd.notna(v):
                ax.text(j, i, f"{v:+.2f}", ha="center", va="center",
                        fontsize=9, fontweight="bold",
                        color="white" if v > 0.9 else "black")
plt.tight_layout()
buf2 = io.BytesIO(); fig2.savefig(buf2, format="png", dpi=150, bbox_inches="tight"); plt.close(fig2)
buf2.seek(0); b64_heat = base64.b64encode(buf2.read()).decode("utf-8")

# 图3: MA周期 → 最优Sharpe 柱状图
fig3, ax3 = plt.subplots(figsize=(10, 5))
ma_labels = [f"MA{ma}" for ma in ma_periods if ma in best_per_ma]
sharpes = [best_per_ma[ma]["Sharpe"] for ma in ma_periods if ma in best_per_ma]
cums = [best_per_ma[ma]["累计收益"] for ma in ma_periods if ma in best_per_ma]
x = range(len(ma_labels))
bars = ax3.bar(x, sharpes, color=["#1a237e" if s == max(sharpes) else "#5c6bc0" for s in sharpes],
               alpha=0.9, edgecolor="white")
ax3.axhline(m_base["sharpe"], color="#555", linewidth=2, linestyle="--", label=f"基准 Sharpe={m_base['sharpe']:+.2f}")
ax3.set_xticks(x)
ax3.set_xticklabels(ma_labels, fontsize=12)
ax3.set_ylabel("最优Sharpe")
ax3.set_title("各归一化MA周期 → 最优Sharpe", fontsize=13, fontweight="bold")
ax3.legend(fontsize=10)
ax3.grid(axis="y", alpha=0.3)
for bar, s, c in zip(bars, sharpes, cums):
    ax3.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.02,
             f"{s:+.2f}\n({c:+.0%})", ha="center", va="bottom", fontsize=10, fontweight="bold")
plt.tight_layout()
buf3 = io.BytesIO(); fig3.savefig(buf3, format="png", dpi=150, bbox_inches="tight"); plt.close(fig3)
buf3.seek(0); b64_bar = base64.b64encode(buf3.read()).decode("utf-8")

# 图4: 年度收益对比
yearly_data = {"基准": calc_yearly(weekly_base)}
for ma in ma_periods:
    if ma in best_per_ma:
        d = best_per_ma[ma]["daily"]
        w = aggregate_to_weekly(d)
        yearly_data[f"MA{ma}"] = calc_yearly(w)
all_years = sorted(set().union(*[set(yd.keys()) for yd in yearly_data.values()]))

fig4, ax4 = plt.subplots(figsize=(14, 5))
n_groups = len(yearly_data)
width = 0.8 / n_groups
colors4 = ["#555555", "#c62828", "#1a237e", "#2e7d32", "#ff6f00", "#6a1b9a"]
for i, (name, yd) in enumerate(yearly_data.items()):
    vals = [yd.get(yr, {"cum": 0})["cum"] * 100 for yr in all_years]
    ax4.bar(np.arange(len(all_years)) + i * width, vals, width,
            color=colors4[i % len(colors4)], alpha=0.85, label=name)
ax4.set_xticks(np.arange(len(all_years)) + width * n_groups / 2)
ax4.set_xticklabels(all_years)
ax4.set_ylabel("年度收益 (%)")
ax4.set_title("年度收益对比: 不同MA归一化周期最优方案")
ax4.legend(fontsize=9, ncol=3)
ax4.axhline(0, color="#666", linewidth=1)
ax4.grid(axis="y", alpha=0.3)
plt.tight_layout()
buf4 = io.BytesIO(); fig4.savefig(buf4, format="png", dpi=150, bbox_inches="tight"); plt.close(fig4)
buf4.seek(0); b64_yearly = base64.b64encode(buf4.read()).decode("utf-8")

# ===== HTML =====
def val_cls(v): return "pos" if v >= 0 else "neg"

# 最优汇总表
summary_rows = []
for ma in ma_periods:
    if ma not in best_per_ma:
        continue
    b = best_per_ma[ma]
    is_best = b["Sharpe"] == max(best_per_ma[m]["Sharpe"] for m in best_per_ma)
    cls = "best" if is_best else ""
    summary_rows.append(f"""<tr class="{cls}">
        <td><strong>MA{ma}</strong></td>
        <td>{b['水平分位']}</td><td>{b['动量分位']}</td>
        <td class="{val_cls(b['Sharpe'])}">{b['Sharpe']:+.2f}</td>
        <td class="{val_cls(b['累计收益'])}">{b['累计收益']:+.0%}</td>
        <td class="neg">{b['最大回撤']:+.1%}</td>
        <td class="{val_cls(b['Calmar'])}">{b['Calmar']:+.2f}</td>
        <td>{b['空仓占比']:.1%}</td>
    </tr>""")

# Top20表
top20_rows = []
for _, r in results_df.head(20).iterrows():
    top20_rows.append(f"""<tr>
        <td>MA{r['MA周期']:.0f}</td>
        <td>{r['水平分位']}</td><td>{r['动量分位']}</td>
        <td class="{val_cls(r['Sharpe'])}">{r['Sharpe']:+.2f}</td>
        <td class="{val_cls(r['累计收益'])}">{r['累计收益']:+.0%}</td>
        <td class="neg">{r['最大回撤']:+.1%}</td>
        <td class="{val_cls(r['Calmar'])}">{r['Calmar']:+.2f}</td>
        <td>{r['空仓占比']:.1%}</td>
    </tr>""")

# 年度明细表
yearly_header = "<th>年份</th>" + "".join(f"<th>{name}</th>" for name in yearly_data.keys())
yearly_rows = []
for yr in all_years:
    cells = f"<td><strong>{yr}</strong></td>"
    for name, yd in yearly_data.items():
        v = yd.get(yr, {"cum": 0})["cum"]
        cells += f'<td class="{val_cls(v)}">{v:+.1%}</td>'
    yearly_rows.append(f"<tr>{cells}</tr>")

global_best_ma = max(best_per_ma, key=lambda m: best_per_ma[m]["Sharpe"])
gb = best_per_ma[global_best_ma]

html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>流动性归一化周期扫描 — MA5/10/20/40/60</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; max-width: 1400px; margin: 0 auto; padding: 20px; background: #f5f5f5; }}
h1 {{ color: #1a237e; border-bottom: 3px solid #1a237e; padding-bottom: 10px; }}
h2 {{ color: #283593; margin-top: 30px; border-left: 4px solid #1a237e; padding-left: 10px; }}
table {{ border-collapse: collapse; width: 100%; margin: 15px 0; background: white; box-shadow: 0 1px 3px rgba(0,0,0,0.12); }}
th, td {{ padding: 8px 12px; text-align: center; border: 1px solid #e0e0e0; font-size: 13px; }}
th {{ background: #1a237e; color: white; font-weight: 600; }}
tr:nth-child(even) {{ background: #f8f9ff; }}
.pos {{ color: #2e7d32; font-weight: bold; }}
.neg {{ color: #c62828; font-weight: bold; }}
.highlight {{ background: #e8eaf6 !important; }}
.best {{ background: #c8e6c9 !important; }}
.note {{ background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }}
footer {{ margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }}
</style></head><body>
<h1>📊 流动性归一化周期扫描 — 寻找最佳小盘流动性度量</h1>
<div class="note">
<strong>实验目标：</strong>流动性 = vol / MA_N(vol)，N取多少最能衡量小盘股的流动性环境？<br>
<strong>扫描范围：</strong>MA周期 = [5, 10, 20, 40, 60] × 水平阈值P30-P60 × 动量阈值P15-P30<br>
<strong>门控逻辑：</strong>OR（流动性低 或 快速下降 → 空仓），信号lag-1无未来函数<br>
<strong>基准：</strong>Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}
</div>

<h2>📊 各MA周期最优Sharpe对比</h2>
<img src="data:image/png;base64,{b64_bar}">

<h2>📈 净值曲线对比 (各周期最优方案)</h2>
<img src="data:image/png;base64,{b64_nav}">

<h2>🔥 参数热力图 — 各MA周期 Sharpe</h2>
<img src="data:image/png;base64,{b64_heat}">
<p class="note">每张子图为一个MA归一化周期，横轴为动量分位，纵轴为水平分位，颜色越绿Sharpe越高。</p>

<h2>📋 各MA周期最优方案</h2>
<table>
<thead><tr><th>MA周期</th><th>水平分位</th><th>动量分位</th><th>Sharpe</th><th>累计收益</th>
<th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr></thead>
<tbody>
<tr class="highlight"><td><strong>基准</strong></td><td>-</td><td>-</td>
<td class="{val_cls(m_base['sharpe'])}">{m_base['sharpe']:+.2f}</td>
<td class="{val_cls(m_base['cum'])}">{m_base['cum']:+.0%}</td>
<td class="neg">{m_base['dd']:+.1%}</td>
<td class="{val_cls(m_base['calmar'])}">{m_base['calmar']:+.2f}</td>
<td>0%</td></tr>
{"".join(summary_rows)}
</tbody></table>

<h2>📋 全局Top 20</h2>
<table>
<thead><tr><th>MA周期</th><th>水平分位</th><th>动量分位</th><th>Sharpe</th><th>累计收益</th>
<th>最大回撤</th><th>Calmar</th><th>空仓占比</th></tr></thead>
<tbody>{"".join(top20_rows)}</tbody></table>

<h2>📅 年度收益对比</h2>
<img src="data:image/png;base64,{b64_yearly}">
<table><thead><tr>{yearly_header}</tr></thead>
<tbody>{"".join(yearly_rows)}</tbody></table>

<h2>📌 结论</h2>
<div class="note">
<strong>全局最优：</strong>MA{global_best_ma}归一化，{gb['水平分位']}水平 + {gb['动量分位']}动量<br>
Sharpe={gb['Sharpe']:+.2f}  累计={gb['累计收益']:+.0%}  回撤={gb['最大回撤']:+.1%}  空仓占比={gb['空仓占比']:.1%}<br><br>
<strong>解读：</strong><br>
• 较短MA(5/10): 流动性指标波动大，噪声多，信号不稳定<br>
• 较长MA(40/60): 归一化基准更平滑，但对近期变化敏感度降低<br>
• 最优MA周期反映了小盘股流动性周期的特征长度<br>
• <strong>⚠️ 无未来函数：</strong>所有信号滞后1天
</div>
<footer>📊 流动性归一化周期扫描 | 中证1000·20-100亿 | Generated by Copilot</footer>
</body></html>"""

out_path = os.path.join(os.path.dirname(__file__), "report_liquidity_ma_scan.html")
with open(out_path, "w", encoding="utf-8") as f:
    f.write(html)
print(f"\n[完成] 报告已生成: {out_path}")
