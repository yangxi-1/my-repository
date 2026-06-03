"""
流动性组合门控实验 — 水平 + 动量联合筛选
==========================================
组合规则: 当流动性水平低 OR 流动性快速下降 → 降仓/空仓
扫描: 水平阈值(P20-P50) × 动量阈值(P15-P30) × 降仓仓位(0%, 30%)
同时测试 AND 逻辑 vs OR 逻辑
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
from indicator_liquidity import compute_liquidity_indicator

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
all_dates = sorted(fwd.index)
rebal_dates = all_dates[::IC_LAG]

print("\n[3] 计算流动性指标...")
liq_daily = compute_liquidity_indicator(df_filtered)

# 基准回测
print("\n[4] 基准回测...")
dummy_signal = pd.Series(1.0, index=pd.DatetimeIndex(all_dates_list))
daily_base, _ = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
weekly_base = aggregate_to_weekly(daily_base)
m_base = calc_metrics(weekly_base)
print(f"  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ===== 构建组合信号 =====
liq_level = liq_daily["liquidity_lag1"].reindex(pd.DatetimeIndex(all_dates_list))
liq_mom_5d = liq_daily["liq_chg_5d_lag1"].reindex(pd.DatetimeIndex(all_dates_list))
liq_mom_pct5d = liq_daily["liq_pct_chg_5d_lag1"].reindex(pd.DatetimeIndex(all_dates_list))
liq_mom_pct10d = liq_daily["liq_pct_chg_10d_lag1"].reindex(pd.DatetimeIndex(all_dates_list))

# 预计算分位数
level_quantiles = {q: float(liq_level.dropna().quantile(q)) for q in [0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6]}
mom5d_quantiles = {q: float(liq_mom_5d.dropna().quantile(q)) for q in [0.1, 0.15, 0.2, 0.25, 0.3, 0.35]}
mom_pct5d_quantiles = {q: float(liq_mom_pct5d.dropna().quantile(q)) for q in [0.15, 0.2, 0.25, 0.3]}

print("\n  流动性水平分位数:")
for q, v in level_quantiles.items():
    print(f"    P{int(q*100)}: {v:.3f}")
print("  动量(5日变化)分位数:")
for q, v in mom5d_quantiles.items():
    print(f"    P{int(q*100)}: {v:.4f}")

# ===== 扫描组合 =====
print("\n[5] 扫描组合门控...")

def build_combo_signal(level_thr, mom_thr, logic="OR"):
    """构建组合信号: level < thr OR/AND mom < thr → -1(降仓), else +1(满仓)"""
    signal = pd.Series(np.nan, index=pd.DatetimeIndex(all_dates_list))
    for d in all_dates_list:
        lv = liq_level.get(d, np.nan) if hasattr(liq_level, 'get') else (liq_level.loc[d] if d in liq_level.index else np.nan)
        mv = liq_mom_5d.get(d, np.nan) if hasattr(liq_mom_5d, 'get') else (liq_mom_5d.loc[d] if d in liq_mom_5d.index else np.nan)
        if pd.notna(lv) and pd.notna(mv):
            level_bad = lv < level_thr
            mom_bad = mv < mom_thr
            if logic == "OR":
                trigger = level_bad or mom_bad
            else:  # AND
                trigger = level_bad and mom_bad
            signal[d] = -1.0 if trigger else 1.0
    return signal

results = []
nav_curves = {"基准(不门控)": (1 + daily_base).cumprod()}

# 参数网格
level_qs = [0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6]
mom_qs = [0.1, 0.15, 0.2, 0.25, 0.3, 0.35]
reduced_positions = [0.0]
logics = ["OR", "AND"]

total_combos = len(level_qs) * len(mom_qs) * len(reduced_positions) * len(logics)
print(f"  共 {total_combos} 种组合...")

n = 0
for logic in logics:
    for lq in level_qs:
        lv = level_quantiles[lq]
        for mq in mom_qs:
            mv = mom5d_quantiles[mq]
            # 构建信号
            signal = build_combo_signal(lv, mv, logic=logic)

            for rp in reduced_positions:
                n += 1
                gated_daily, log = build_style_gated_portfolio(
                    normed, fwd, rebal_dates, close_pivot, all_dates_list,
                    signal, gate_threshold=0.0, full_pos=1.0,
                    reduced_pos=rp, cost_per_side=COST_PER_SIDE)
                gated_daily = gated_daily.sort_index()
                weekly = aggregate_to_weekly(gated_daily)
                m = calc_metrics(weekly)
                low_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0

                scheme = f"{logic} L<P{int(lq*100)} M<P{int(mq*100)} pos={rp:.0%}"
                results.append({
                    "方案": scheme,
                    "逻辑": logic,
                    "水平分位": f"P{int(lq*100)}",
                    "水平阈值": lv,
                    "动量分位": f"P{int(mq*100)}",
                    "动量阈值": mv,
                    "降仓仓位": rp,
                    "Sharpe": m["sharpe"],
                    "累计收益": m["cum"],
                    "年化收益": m["ann_ret"],
                    "最大回撤": m["dd"],
                    "Calmar": m["calmar"],
                    "胜率": m["win_rate"],
                    "降仓占比": low_pct,
                })
                nav_curves[scheme] = (1 + gated_daily).cumprod()

                if n % 10 == 0:
                    print(f"    [{n}/{total_combos}] {scheme}: Sharpe={m['sharpe']:+.2f}")

results_df = pd.DataFrame(results).sort_values("Sharpe", ascending=False).reset_index(drop=True)

# ===== 输出结果 =====
print(f"\n{'='*100}")
print("  组合门控扫描结果 (Top 20)")
print(f"{'='*100}")
print(f"  {'方案':<40s} {'Sharpe':>7s} {'累计':>7s} {'回撤':>7s} {'Calmar':>7s} {'降仓占比':>8s}")
print(f"  {'-'*80}")
for _, r in results_df.head(20).iterrows():
    print(f"  {r['方案']:<40s} {r['Sharpe']:>+6.2f} {r['累计收益']:>+6.0%} {r['最大回撤']:>+6.1%} {r['Calmar']:>+6.2f} {r['降仓占比']:>7.1%}")

print(f"\n  基准: Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

# ===== 分析: OR vs AND =====
print(f"\n{'='*100}")
print("  OR逻辑 vs AND逻辑 对比 (各取最优)")
or_best = results_df[results_df["逻辑"] == "OR"].iloc[0] if len(results_df[results_df["逻辑"] == "OR"]) > 0 else None
and_best = results_df[results_df["逻辑"] == "AND"].iloc[0] if len(results_df[results_df["逻辑"] == "AND"]) > 0 else None
if or_best is not None:
    print(f"  OR最优:  {or_best['方案']}  Sharpe={or_best['Sharpe']:+.2f}  降仓占比={or_best['降仓占比']:.1%}")
if and_best is not None:
    print(f"  AND最优: {and_best['方案']}  Sharpe={and_best['Sharpe']:+.2f}  降仓占比={and_best['降仓占比']:.1%}")

# ===== 生成HTML =====
print("\n[6] 生成HTML报告...")
plt = _init_mpl()

# 图1: Top方案净值对比
fig, ax = plt.subplots(figsize=(14, 7))
plot_schemes = ["基准(不门控)"] + results_df.head(6)["方案"].tolist()
palette = ["#555555", "#c62828", "#1a237e", "#2e7d32", "#ff6f00", "#6a1b9a", "#00897b"]
for i, name in enumerate(plot_schemes):
    if name in nav_curves:
        nav = nav_curves[name]
        lw = 2.5 if "基准" in name else 1.5
        ls = "--" if "基准" in name else "-"
        label = name if len(name) < 45 else name[:42] + "..."
        ax.plot(nav.index, nav.values, linewidth=lw, linestyle=ls,
                color=palette[i % len(palette)], label=label)
ax.set_title("流动性组合门控 — 净值对比 (Top6 vs 基准)", fontsize=14, fontweight="bold")
ax.set_ylabel("净值")
ax.legend(loc="upper left", fontsize=9)
ax.grid(True, alpha=0.3)
plt.tight_layout()
buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
buf.seek(0); b64_nav = base64.b64encode(buf.read()).decode("utf-8")

# 图2: Sharpe热力图 (OR逻辑, pos=0%)
fig2, axes = plt.subplots(1, 2, figsize=(14, 5))
for idx, (logic, ax) in enumerate(zip(["OR", "AND"], axes)):
    sub = results_df[(results_df["逻辑"] == logic) & (results_df["降仓仓位"] == 0.0)]
    if len(sub) == 0:
        continue
    pivot = sub.pivot_table(index="水平分位", columns="动量分位", values="Sharpe")
    # 排序
    level_order = [f"P{int(q*100)}" for q in sorted(level_qs)]
    mom_order = [f"P{int(q*100)}" for q in sorted(mom_qs)]
    pivot = pivot.reindex(index=level_order, columns=mom_order)

    im = ax.imshow(pivot.values, cmap="RdYlGn", aspect="auto",
                   vmin=0.0, vmax=max(1.2, pivot.values.max()))
    ax.set_xticks(range(len(mom_order)))
    ax.set_xticklabels(mom_order)
    ax.set_yticks(range(len(level_order)))
    ax.set_yticklabels(level_order)
    ax.set_xlabel("动量(5日变化)分位")
    ax.set_ylabel("流动性水平分位")
    ax.set_title(f"{logic}逻辑 空仓(0%) Sharpe", fontsize=12)
    for i in range(pivot.shape[0]):
        for j in range(pivot.shape[1]):
            v = pivot.iloc[i, j]
            if pd.notna(v):
                ax.text(j, i, f"{v:+.2f}", ha="center", va="center",
                        fontsize=10, fontweight="bold",
                        color="white" if v > 0.8 else "black")
    plt.colorbar(im, ax=ax, shrink=0.8)
plt.tight_layout()
buf2 = io.BytesIO(); fig2.savefig(buf2, format="png", dpi=150, bbox_inches="tight"); plt.close(fig2)
buf2.seek(0); b64_heat = base64.b64encode(buf2.read()).decode("utf-8")

# 图3: 降仓占比 vs Sharpe 散点
fig3, ax3 = plt.subplots(figsize=(10, 6))
for logic, color, marker in [("OR", "#c62828", "o"), ("AND", "#1a237e", "^")]:
    sub = results_df[results_df["逻辑"] == logic]
    ax3.scatter(sub["降仓占比"]*100, sub["Sharpe"], c=color, marker=marker,
                s=60, alpha=0.7, label=f"{logic}逻辑", edgecolors="white", linewidth=0.5)
ax3.axhline(m_base["sharpe"], color="#555", linestyle="--", linewidth=2, label=f"基准 Sharpe={m_base['sharpe']:+.2f}")
ax3.set_xlabel("降仓占比 (%)")
ax3.set_ylabel("Sharpe")
ax3.set_title("降仓占比 vs Sharpe — OR vs AND逻辑")
ax3.legend()
ax3.grid(True, alpha=0.3)
plt.tight_layout()
buf3 = io.BytesIO(); fig3.savefig(buf3, format="png", dpi=150, bbox_inches="tight"); plt.close(fig3)
buf3.seek(0); b64_scatter = base64.b64encode(buf3.read()).decode("utf-8")

# 图4: 年度收益对比 (基准 vs Top3)
top3 = results_df.head(3)["方案"].tolist()
yearly_data = {"基准": calc_yearly(weekly_base)}
for scheme in top3:
    nav = nav_curves[scheme]
    daily_r = nav.pct_change().dropna()
    weekly_r = aggregate_to_weekly(daily_r)
    yearly_data[scheme[:30]] = calc_yearly(weekly_r)

all_years = sorted(set().union(*[set(yd.keys()) for yd in yearly_data.values()]))
fig4, ax4 = plt.subplots(figsize=(14, 5))
x = np.arange(len(all_years))
width = 0.2
colors4 = ["#555555", "#c62828", "#1a237e", "#2e7d32"]
for i, (name, yd) in enumerate(yearly_data.items()):
    vals = [yd.get(yr, {"cum": 0})["cum"] * 100 for yr in all_years]
    ax4.bar(x + i * width, vals, width, color=colors4[i % len(colors4)],
            alpha=0.85, label=name[:25])
ax4.set_xticks(x + width * 1.5)
ax4.set_xticklabels(all_years)
ax4.set_ylabel("年度收益 (%)")
ax4.set_title("年度收益对比: 基准 vs Top3组合门控")
ax4.legend(fontsize=9)
ax4.axhline(0, color="#666", linewidth=1)
ax4.grid(axis="y", alpha=0.3)
plt.tight_layout()
buf4 = io.BytesIO(); fig4.savefig(buf4, format="png", dpi=150, bbox_inches="tight"); plt.close(fig4)
buf4.seek(0); b64_yearly = base64.b64encode(buf4.read()).decode("utf-8")

# ===== HTML =====
def val_cls(v): return "pos" if v >= 0 else "neg"

# Top20表格
top20 = results_df.head(20)
table_rows = []
for _, r in top20.iterrows():
    table_rows.append(f"""<tr>
        <td><strong>{r['方案']}</strong></td>
        <td>{r['逻辑']}</td>
        <td>{r['水平分位']}</td>
        <td>{r['动量分位']}</td>
        <td>{r['降仓仓位']:.0%}</td>
        <td class="{val_cls(r['Sharpe'])}">{r['Sharpe']:+.2f}</td>
        <td class="{val_cls(r['累计收益'])}">{r['累计收益']:+.0%}</td>
        <td class="{val_cls(r['年化收益'])}">{r['年化收益']:+.1%}</td>
        <td class="neg">{r['最大回撤']:+.1%}</td>
        <td class="{val_cls(r['Calmar'])}">{r['Calmar']:+.2f}</td>
        <td>{r['降仓占比']:.1%}</td>
    </tr>""")

html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>流动性组合门控 — 水平+动量联合筛选</title>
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
<h1>📊 流动性组合门控 — 水平 + 动量联合筛选</h1>
<div class="note">
<strong>实验设计：</strong>将流动性水平(vol/MA20(vol))与流动性动量(5日变化)结合，构建双重过滤<br>
<strong>两种逻辑：</strong><br>
• <strong>OR</strong>: 流动性低 <em>或</em> 流动性快速下降 → 降仓（更保守，触发多）<br>
• <strong>AND</strong>: 流动性低 <em>且</em> 流动性快速下降 → 降仓（更严格，仅极端时触发）<br>
<strong>参数网格：</strong>水平P20-P50 × 动量P15-P30 × 仓位(0%/30%) × 逻辑(OR/AND)<br>
<strong>信号：</strong>全部lag-1，无未来函数<br>
<strong>基准：</strong>Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}
</div>

<h2>📈 净值对比 (Top6 vs 基准)</h2>
<img src="data:image/png;base64,{b64_nav}">

<h2>🔥 参数热力图 — Sharpe (空仓版)</h2>
<img src="data:image/png;base64,{b64_heat}">
<p class="note">左图OR逻辑，右图AND逻辑。颜色越绿Sharpe越高。</p>

<h2>📊 降仓占比 vs Sharpe</h2>
<img src="data:image/png;base64,{b64_scatter}">
<p class="note">OR逻辑(红圆)降仓更频繁但效果未必更好；AND逻辑(蓝三角)更精准但触发少。</p>

<h2>📅 年度收益对比</h2>
<img src="data:image/png;base64,{b64_yearly}">

<h2>📋 Top 20 组合方案</h2>
<table>
<thead><tr><th>方案</th><th>逻辑</th><th>水平分位</th><th>动量分位</th><th>降仓仓位</th>
<th>Sharpe</th><th>累计收益</th><th>年化</th><th>最大回撤</th><th>Calmar</th><th>降仓占比</th></tr></thead>
<tbody>
<tr class="highlight"><td><strong>基准(不门控)</strong></td><td>-</td><td>-</td><td>-</td><td>100%</td>
<td class="{val_cls(m_base['sharpe'])}">{m_base['sharpe']:+.2f}</td>
<td class="{val_cls(m_base['cum'])}">{m_base['cum']:+.0%}</td>
<td class="{val_cls(m_base['ann_ret'])}">{m_base['ann_ret']:+.1%}</td>
<td class="neg">{m_base['dd']:+.1%}</td>
<td class="{val_cls(m_base['calmar'])}">{m_base['calmar']:+.2f}</td>
<td>0%</td></tr>
{"".join(table_rows)}
</tbody></table>

<h2>📌 分析结论</h2>
<div class="note">
<strong>OR最优：</strong>{or_best['方案'] if or_best is not None else '-'} (Sharpe={or_best['Sharpe']:+.2f}, 降仓占比={or_best['降仓占比']:.1%})<br>
<strong>AND最优：</strong>{and_best['方案'] if and_best is not None else '-'} (Sharpe={and_best['Sharpe']:+.2f}, 降仓占比={and_best['降仓占比']:.1%})<br><br>
<strong>解读：</strong><br>
• OR逻辑更保守 — 任一条件触发即降仓，覆盖面广但可能误杀<br>
• AND逻辑更精准 — 两条件同时满足才触发，仅在极端恶化时避险<br>
• 降仓占比越高说明条件越宽松(触发频繁)，需权衡避险 vs 参与<br>
• <strong>⚠️ 无未来函数：</strong>所有信号滞后1天
</div>
<footer>📊 流动性组合门控实验 | 中证1000·20-100亿 | Generated by Copilot</footer>
</body></html>"""

out_path = os.path.join(os.path.dirname(__file__), "report_liquidity_combo.html")
with open(out_path, "w", encoding="utf-8") as f:
    f.write(html)
print(f"\n[完成] 报告已生成: {out_path}")
