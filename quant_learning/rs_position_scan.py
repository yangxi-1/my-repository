"""
RS门控 — 不同减仓仓位对比 (MA15, lag-1修正)
==============================================
固定MA15，扫描减仓仓位: 0%, 10%, 20%, 30%, 50%, 70%, 100%(基准)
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

MA_PERIOD = 15

def compute_smb_signal_lagged(df, comp, ma_period=MA_PERIOD):
    """计算RS信号，带lag-1修正（用昨天信号决定今天仓位）"""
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
    # 关键: 滞后1天，避免未来函数
    rs_df["RS_MA_lag"] = rs_df["RS_MA"].shift(1)
    return rs_df


# ===== 主流程 =====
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

print(f"\n[3] 计算RS信号 (MA{MA_PERIOD}, lag-1)...")
rs_df = compute_smb_signal_lagged(df, comp, ma_period=MA_PERIOD)
rs_signal = rs_df["RS_MA_lag"]
print(f"  信号天数: {len(rs_signal.dropna())}")
print(f"  RS>0占比: {(rs_signal.dropna() > 0).mean():.1%}")

# ===== 扫描不同减仓仓位 =====
reduced_positions = [0.0, 0.1, 0.2, 0.3, 0.5, 0.7]
print(f"\n[4] 扫描减仓仓位: {reduced_positions}")

results = {}

# 基准: 不做门控
print("  运行: 无门控(基准)...")
daily_base, log_base = build_style_gated_portfolio(
    normed, fwd, rebal_dates, close_pivot, all_dates_list,
    rs_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
weekly_base = aggregate_to_weekly(daily_base)
m_base = calc_metrics(weekly_base)
active_wr_base = (weekly_base[weekly_base != 0] > 0).mean() if (weekly_base != 0).any() else 0
results["无门控(基准)"] = {
    "daily": daily_base, "weekly": weekly_base, "log": log_base,
    "metrics": m_base, "yearly": calc_yearly(weekly_base),
    "reduced_pos": 1.0, "low_pct": 0.0, "active_wr": active_wr_base
}
print(f"    Sharpe={m_base['sharpe']:+.2f}  累计={m_base['cum']:+.0%}  回撤={m_base['dd']:+.1%}")

for rp in reduced_positions:
    name = f"RS门控({rp:.0%})"
    print(f"  运行: {name}...")
    daily, log = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        rs_signal, gate_threshold=0.0, full_pos=1.0, reduced_pos=rp)
    weekly = aggregate_to_weekly(daily)
    m = calc_metrics(weekly)

    low_days = sum(1 for l in log if l["position"] < 1.0) if log else 0
    low_pct = low_days / len(log) if log else 0
    # 持仓期胜率: 排除空仓(收益=0)的期数
    active_periods = weekly[weekly != 0]
    active_wr = (active_periods > 0).mean() if len(active_periods) > 0 else 0

    results[name] = {
        "daily": daily, "weekly": weekly, "log": log,
        "metrics": m, "yearly": calc_yearly(weekly),
        "reduced_pos": rp, "low_pct": low_pct, "active_wr": active_wr
    }
    print(f"    Sharpe={m['sharpe']:+.2f}  累计={m['cum']:+.0%}  回撤={m['dd']:+.1%}  降仓占比={low_pct:.1%}  持仓胜率={active_wr:.1%}")

# ===== 生成HTML =====
print("\n[5] 生成HTML报告...")
plt = _init_mpl()

exp_names = ["无门控(基准)"] + [f"RS门控({rp:.0%})" for rp in reduced_positions]

# --- 图1: 净值曲线 ---
fig, axes = plt.subplots(3, 1, figsize=(14, 13), gridspec_kw={"height_ratios": [3, 1.5, 1.2]})
ax = axes[0]
cmap = plt.cm.RdYlGn_r
colors = {"无门控(基准)": "#555555"}
for i, rp in enumerate(reduced_positions):
    colors[f"RS门控({rp:.0%})"] = cmap(i / (len(reduced_positions) - 1))

for name in exp_names:
    daily = results[name]["daily"]
    nav = (1 + daily).cumprod()
    lw = 2.5 if "基准" in name else 1.5
    ls = "--" if "基准" in name else "-"
    ax.plot(nav.index, nav.values, label=name, color=colors[name], linewidth=lw, linestyle=ls)
ax.set_title(f"RS门控(MA{MA_PERIOD}, lag-1) — 不同减仓仓位净值对比", fontsize=14, fontweight="bold")
ax.set_ylabel("净值")
ax.legend(fontsize=10, ncol=2)
ax.grid(True, alpha=0.3)

# --- 图2: RS信号 ---
ax2 = axes[1]
rs_plot = rs_df["RS_MA"].dropna()
ax2.plot(rs_plot.index, rs_plot.values, color="#1a237e", linewidth=0.8, alpha=0.7)
ax2.axhline(0, color="red", linewidth=1.5, linestyle="--")
ax2.fill_between(rs_plot.index, rs_plot.values, 0,
                 where=rs_plot.values > 0, alpha=0.3, color="#2e7d32", label="小盘强势(满仓)")
ax2.fill_between(rs_plot.index, rs_plot.values, 0,
                 where=rs_plot.values <= 0, alpha=0.3, color="#c62828", label="大盘强势(减仓)")
ax2.set_title(f"RS_MA{MA_PERIOD} 信号 (lag-1: 用昨日信号决定今日仓位)", fontsize=12)
ax2.set_ylabel(f"RS_MA{MA_PERIOD}")
ax2.legend(fontsize=10)
ax2.grid(True, alpha=0.3)

# --- 图3: Sharpe/累计/回撤 柱状图 ---
ax3 = axes[2]
x_labels = [f"{rp:.0%}" for rp in reduced_positions]
sharpes = [results[f"RS门控({rp:.0%})"]["metrics"]["sharpe"] for rp in reduced_positions]
base_sharpe = results["无门控(基准)"]["metrics"]["sharpe"]

bar_colors = ["#2e7d32" if s > base_sharpe else "#c62828" for s in sharpes]
bars = ax3.bar(x_labels, sharpes, color=bar_colors, alpha=0.8, edgecolor="white", linewidth=0.5)
ax3.axhline(base_sharpe, color="#555555", linewidth=2, linestyle="--", label=f"基准 Sharpe={base_sharpe:+.2f}")
ax3.set_xlabel("减仓仓位")
ax3.set_ylabel("Sharpe")
ax3.set_title("各减仓仓位 Sharpe 对比", fontsize=12)
ax3.legend(fontsize=10)
ax3.grid(True, alpha=0.3, axis="y")
for bar, s in zip(bars, sharpes):
    ax3.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.02,
             f"{s:+.2f}", ha="center", va="bottom", fontsize=10, fontweight="bold")

plt.tight_layout()
buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
buf.seek(0); b64_main = base64.b64encode(buf.read()).decode("utf-8")

# --- 图2: 回撤对比 ---
fig2, ax4 = plt.subplots(figsize=(14, 5))
for name in exp_names:
    daily = results[name]["daily"]
    nav = (1 + daily).cumprod()
    peak = nav.cummax()
    dd = (nav - peak) / peak
    lw = 2.5 if "基准" in name else 1.2
    ls = "--" if "基准" in name else "-"
    ax4.fill_between(dd.index, dd.values, 0, alpha=0.15 if "基准" not in name else 0.3,
                     color=colors[name])
    ax4.plot(dd.index, dd.values, label=name, color=colors[name], linewidth=lw, linestyle=ls)
ax4.set_title(f"RS门控(MA{MA_PERIOD}) — 回撤曲线对比", fontsize=14, fontweight="bold")
ax4.set_ylabel("回撤")
ax4.legend(fontsize=9, ncol=2)
ax4.grid(True, alpha=0.3)
plt.tight_layout()
buf2 = io.BytesIO(); fig2.savefig(buf2, format="png", dpi=150, bbox_inches="tight"); plt.close(fig2)
buf2.seek(0); b64_dd = base64.b64encode(buf2.read()).decode("utf-8")

# --- 图3: 年度收益热力图 ---
all_years = sorted(set().union(*[set(results[n]["yearly"].keys()) for n in exp_names]))
yearly_data = []
for name in exp_names:
    row = [results[name]["yearly"].get(yr, {"cum": 0})["cum"] for yr in all_years]
    yearly_data.append(row)
yearly_arr = np.array(yearly_data)

fig3, ax5 = plt.subplots(figsize=(14, 4))
im = ax5.imshow(yearly_arr, cmap="RdYlGn", aspect="auto", vmin=-0.3, vmax=0.5)
ax5.set_xticks(range(len(all_years)))
ax5.set_xticklabels(all_years, fontsize=11)
ax5.set_yticks(range(len(exp_names)))
ax5.set_yticklabels(exp_names, fontsize=10)
for i in range(len(exp_names)):
    for j in range(len(all_years)):
        v = yearly_arr[i, j]
        ax5.text(j, i, f"{v:+.1%}", ha="center", va="center",
                 fontsize=9, fontweight="bold",
                 color="white" if abs(v) > 0.25 else "black")
ax5.set_title(f"年度收益热力图 (MA{MA_PERIOD}, lag-1)", fontsize=13, fontweight="bold")
plt.colorbar(im, ax=ax5, shrink=0.8, label="年度收益")
plt.tight_layout()
buf3 = io.BytesIO(); fig3.savefig(buf3, format="png", dpi=150, bbox_inches="tight"); plt.close(fig3)
buf3.seek(0); b64_heat = base64.b64encode(buf3.read()).decode("utf-8")


# ===== HTML =====
def val_cls(v): return "pos" if v >= 0 else "neg"

html = [f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>RS门控 — 减仓仓位对比 (MA{MA_PERIOD}, lag-1)</title>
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
<h1>📊 RS门控 — 减仓仓位对比 (MA{MA_PERIOD}, lag-1修正)</h1>
<div class="note">
<strong>实验设计：</strong>固定MA周期={MA_PERIOD}，信号滞后1天(无未来函数)，扫描不同减仓仓位<br>
<strong>信号：</strong>RS = R(小盘等权) - R(大盘Top300等权)，MA{MA_PERIOD}均值，lag-1<br>
<strong>门控规则：</strong>RS_MA{MA_PERIOD}_lag > 0 → 满仓(100%) | RS_MA{MA_PERIOD}_lag ≤ 0 → 降至指定仓位<br>
<strong>选股：</strong>中证1000成分·20-100亿·G10评分·Top{SELECT_N} | 调仓周期: {IC_LAG}天<br>
<strong>交易成本：</strong>双边 {COST_PER_SIDE*2:.2%}
</div>
"""]

html.append('<h2>📈 净值曲线 & RS信号 & Sharpe对比</h2>')
html.append(f'<img src="data:image/png;base64,{b64_main}">')

html.append('<h2>📉 回撤曲线对比</h2>')
html.append(f'<img src="data:image/png;base64,{b64_dd}">')

# 核心指标表
best_name = max(exp_names[1:], key=lambda n: results[n]["metrics"]["sharpe"])
html.append('<h2>📋 核心指标对比</h2>')
html.append('<table><thead><tr><th>策略</th><th>减仓仓位</th><th>Sharpe</th><th>累计收益</th>'
            '<th>年化</th><th>最大回撤</th><th>Calmar</th><th>持仓胜率</th><th>总胜率</th><th>降仓占比</th></tr></thead><tbody>')
for name in exp_names:
    m = results[name]["metrics"]
    rp = results[name]["reduced_pos"]
    lp = results[name]["low_pct"]
    awr = results[name]["active_wr"]
    cls = "highlight" if "基准" in name else ("best" if name == best_name else "")
    html.append(f'<tr class="{cls}"><td><strong>{name}</strong></td>')
    html.append(f'<td>{rp:.0%}</td>')
    html.append(f'<td class="{val_cls(m["sharpe"])}">{m["sharpe"]:+.2f}</td>')
    html.append(f'<td class="{val_cls(m["cum"])}">{m["cum"]:+.0%}</td>')
    html.append(f'<td class="{val_cls(m["ann_ret"])}">{m["ann_ret"]:+.1%}</td>')
    html.append(f'<td class="neg">{m["dd"]:+.1%}</td>')
    html.append(f'<td class="{val_cls(m["calmar"])}">{m["calmar"]:+.2f}</td>')
    html.append(f'<td class="pos">{awr:.0%}</td>')
    html.append(f'<td>{m["win_rate"]:.0%}</td>')
    html.append(f'<td>{lp:.1%}</td></tr>')
html.append('</tbody></table>')

# 年度收益热力图
html.append('<h2>🔥 年度收益热力图</h2>')
html.append(f'<img src="data:image/png;base64,{b64_heat}">')

# 年度明细表
html.append('<h2>📅 年度收益明细</h2>')
html.append('<table><thead><tr><th>年份</th>')
for name in exp_names:
    html.append(f'<th>{name}</th>')
html.append('</tr></thead><tbody>')
for yr in all_years:
    html.append(f'<tr><td><strong>{yr}</strong></td>')
    for name in exp_names:
        v = results[name]["yearly"].get(yr, {"cum": 0})["cum"]
        html.append(f'<td class="{val_cls(v)}">{v:+.1%}</td>')
    html.append('</tr>')
html.append(f'<tr class="highlight"><td><strong>全期</strong></td>')
for name in exp_names:
    v = results[name]["metrics"]["cum"]
    html.append(f'<td class="{val_cls(v)}">{v:+.0%}</td>')
html.append('</tr></tbody></table>')

# 分析
best_m = results[best_name]["metrics"]
base_m = results["无门控(基准)"]["metrics"]
html.append(f"""
<h2>📌 分析与结论</h2>
<div class="note">
<strong>最优配置：</strong>{best_name} (Sharpe {best_m['sharpe']:+.2f}，累计 {best_m['cum']:+.0%}，回撤 {best_m['dd']:+.1%})<br>
<strong>vs 基准：</strong>Sharpe从 {base_m['sharpe']:+.2f} → {best_m['sharpe']:+.2f}，
回撤从 {base_m['dd']:+.1%} → {best_m['dd']:+.1%}<br><br>
<strong>规律：</strong><br>
• 减仓仓位越低，对RS信号的"信任度"越高<br>
• 0%空仓 = 完全信任RS信号（不利时彻底退出）<br>
• 70%仓位 = 轻度降仓（仅小幅减少敞口）<br>
• 需要在"避险效果"与"错过行情"之间权衡<br>
• <strong>持仓胜率</strong>排除了空仓期(收益=0)，反映真实入场命中率<br>
• <strong>总胜率</strong>包含空仓期，空仓期0收益被计为非胜<br><br>
<strong>⚠️ 无未来函数：</strong>所有信号滞后1天 (shift(1))，用昨日RS_MA{MA_PERIOD}决定今日仓位
</div>
<footer>📊 RS门控减仓仓位对比 | MA{MA_PERIOD} lag-1 | 中证1000·20-100亿 | Generated by Copilot</footer>
</body></html>""")

out_path = os.path.join(os.path.dirname(__file__), "report_rs_position_scan.html")
with open(out_path, "w", encoding="utf-8") as f:
    f.write("\n".join(html))
print(f"\n  已保存: {out_path}")
print("完成!")
