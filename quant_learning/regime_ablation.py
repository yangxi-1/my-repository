"""
市场环境消融实验 — 每次屏蔽一种环境保持空仓
6种环境: bull_trend, bear_trend, bull_volatile, bear_volatile, range_quiet, choppy
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
import io, base64

from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from regime_aware_model import detect_vol_regime, detect_trend_regime, classify_market_regime
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _calc_stoploss_ret, _init_mpl,
                                CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)

SELECT_N = 10
TOP_PCT = 0.1  # G10
SL_PCT = -0.03
COST = 0.0006

SCORING_FACTORS = [f['key'] for f in CASCADE_FILTERS]
SCORING_SIGNS = [f['sign'] for f in CASCADE_FILTERS]

REGIME_NAMES = {
    "bull_trend":     "牛市趋势",
    "bear_trend":     "熊市趋势",
    "bull_volatile":  "牛市高波",
    "bear_volatile":  "熊市高波",
    "range_quiet":    "低波震荡",
    "choppy":         "高波震荡",
}
ALL_REGIMES = list(REGIME_NAMES.keys())


def run_with_skip(regime_series, normed, fwd, rebal_dates, sc_factor,
                  close_pivot, all_dates_list, skip_regime=None):
    """跑回测，skip_regime指定哪种/哪些环境空仓。可以是str或list。None表示不跳过(基准)"""
    if isinstance(skip_regime, str):
        skip_set = {skip_regime}
    elif isinstance(skip_regime, (list, set)):
        skip_set = set(skip_regime)
    else:
        skip_set = set()
    rets = []
    dates_used = []
    regime_log = []

    for date in rebal_dates:
        if date not in sc_factor.index or date not in fwd.index:
            continue
        # 获取当日环境
        r = regime_series.get(date, "range_quiet")
        regime_log.append(r)

        # 如果是要跳过的环境，收益=0（空仓）
        if r in skip_set:
            rets.append(0.0)
            dates_used.append(date)
            continue

        sc = sc_factor.loc[date].dropna()
        ret = fwd.loc[date].dropna()
        common = sc.index.intersection(ret.index)
        if len(common) < 50:
            rets.append(0.0)
            dates_used.append(date)
            continue

        sc_vals = sc[common].sort_values(ascending=False)
        n_top = max(int(len(sc_vals) * TOP_PCT), SELECT_N + 5)
        g10 = sc_vals.index[:n_top]

        # 评分
        score = pd.Series(0.0, index=g10)
        nv = 0
        for fkey, fsign in zip(SCORING_FACTORS, SCORING_SIGNS):
            if fkey not in normed or date not in normed[fkey].index:
                continue
            fvals = normed[fkey].loc[date].reindex(g10).dropna() * fsign
            if len(fvals) < SELECT_N:
                continue
            z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
            score[z.index] += z
            nv += 1
        if nv == 0:
            rets.append(0.0)
            dates_used.append(date)
            continue

        selected = list(score.sort_values(ascending=False).index[:SELECT_N])

        # 理想止损
        sl_ret = _calc_stoploss_ret(selected, date, close_pivot, all_dates_list,
                                     IC_LAG, SL_PCT, cost_per_side=COST)
        rets.append(sl_ret if sl_ret is not None else 0.0)
        dates_used.append(date)

    return pd.Series(rets, index=dates_used), regime_log


def main():
    print("[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    comp = load_index_components("20190101", "20260501")
    df = filter_stocks(df, comp)
    df = filter_by_mcap(df, MCAP_LOW, MCAP_HIGH)

    print("[2] 计算因子和环境...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}
    sc_factor = normed["small_cap"]

    close_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    # 市场环境
    market = df.groupby("trade_date")["close"].mean().sort_index()
    vol_regime, _, _ = detect_vol_regime(market)
    trend_dir, trend_str, _, _ = detect_trend_regime(market)
    regime_series = classify_market_regime(vol_regime, trend_dir, trend_str)
    regime_dict = regime_series.to_dict()

    # 统计环境分布
    regime_counts = regime_series.value_counts()
    print("\n  环境分布:")
    for r in ALL_REGIMES:
        cnt = regime_counts.get(r, 0)
        pct = cnt / len(regime_series)
        print(f"    {REGIME_NAMES[r]:>8s} ({r:>16s}): {cnt:>5d} 天 ({pct:.1%})")

    print("\n[3] 消融实验 (8组)...")
    results = {}

    # 基准: 不跳过任何环境
    base_series, base_log = run_with_skip(regime_dict, normed, fwd, rebal_dates,
                                           sc_factor, close_pivot, all_dates_list, skip_regime=None)
    results["baseline"] = base_series

    # 6组消融: 每次跳过一种环境
    for regime in ALL_REGIMES:
        s, _ = run_with_skip(regime_dict, normed, fwd, rebal_dates,
                              sc_factor, close_pivot, all_dates_list, skip_regime=regime)
        results[regime] = s
        print(f"    跳过 {REGIME_NAMES[regime]:>8s}: 完成")

    # 第8组: 同时跳过牛市趋势+牛市高波
    SKIP_BULL = ["bull_trend", "bull_volatile"]
    s, _ = run_with_skip(regime_dict, normed, fwd, rebal_dates,
                          sc_factor, close_pivot, all_dates_list, skip_regime=SKIP_BULL)
    results["skip_bull_both"] = s
    print(f"    跳过 牛市趋势+牛市高波: 完成")

    ALL_KEYS = ["baseline"] + ALL_REGIMES + ["skip_bull_both"]

    # 统计每个实验组的年度收益
    def yearly_cum(series):
        yearly = {}
        for yr in sorted(set(d.year for d in series.index)):
            mask = [d.year == yr for d in series.index]
            yearly[yr] = (1 + series[mask]).prod() - 1
        return yearly

    def calc_stats(series):
        cum = (1 + series).prod() - 1
        n_years = len(series) / (252 / IC_LAG)
        ann = (1 + cum) ** (1 / n_years) - 1 if n_years > 0 else 0
        nav = (1 + series).cumprod()
        dd = (nav / nav.expanding().max() - 1).min()
        sharpe = series.mean() / series.std() * np.sqrt(252 / IC_LAG) if series.std() > 0 else 0
        return {"cum": cum, "ann": ann, "dd": dd, "sharpe": sharpe}

    # 打印结果
    print(f"\n{'='*100}")
    print(f"  消融实验结果 — G10 评分+理想止损-3%")
    print(f"{'='*100}")

    all_yearly = {}
    all_stats = {}
    labels = {"baseline": "基准(全环境)", "skip_bull_both": "跳过牛市趋势+牛市高波"}
    labels.update({r: f"跳过{REGIME_NAMES[r]}" for r in ALL_REGIMES})

    for key in ALL_KEYS:
        s = results[key]
        st = calc_stats(s)
        yl = yearly_cum(s)
        all_yearly[key] = yl
        all_stats[key] = st
        print(f"\n  {labels[key]:>20s}:  Sharpe={st['sharpe']:+.2f}  累计={st['cum']:+.0%}  年化={st['ann']:+.1%}  回撤={st['dd']:+.1%}")
        years = sorted(yl.keys())
        print(f"    年度: " + "  ".join(f"{y}:{yl[y]:+.1%}" for y in years))

    # 环境内收益贡献 = 基准 - 跳过该环境
    print(f"\n  环境收益贡献 (基准 vs 跳过):")
    print(f"    {'环境':>10s}  {'基准Sharpe':>10s}  {'跳过Sharpe':>10s}  {'ΔSharpe':>10s}  {'结论':>10s}")
    print(f"    {'-'*55}")
    for r in ALL_REGIMES + ["skip_bull_both"]:
        base_sh = all_stats["baseline"]["sharpe"]
        skip_sh = all_stats[r]["sharpe"]
        delta = skip_sh - base_sh
        conclusion = "✅有利(跳过更差)" if delta < -0.05 else ("⚠️有害(跳过更好)" if delta > 0.05 else "➡️中性")
        lbl = labels[r]
        print(f"    {lbl:>20s}  {base_sh:>+10.2f}  {skip_sh:>+10.2f}  {delta:>+10.2f}  {conclusion}")

    # ============ HTML ============
    print("\n[4] 生成HTML报告...")
    plt = _init_mpl()

    # 净值曲线
    fig, ax = plt.subplots(figsize=(14, 6))
    colors = {"baseline": "#1a237e", "bull_trend": "#2e7d32", "bear_trend": "#c62828",
              "bull_volatile": "#00838f", "bear_volatile": "#e65100",
              "range_quiet": "#6a1b9a", "choppy": "#795548", "skip_bull_both": "#ff6f00"}
    for key in ALL_KEYS:
        nav = (1 + results[key]).cumprod()
        lw = 2.5 if key == "baseline" else 1.2
        ls = "-" if key == "baseline" else "--"
        ax.plot(nav.index, nav.values, label=labels[key],
                color=colors[key], linewidth=lw, linestyle=ls, alpha=0.85)
    ax.set_title("消融实验: 跳过各环境后的净值曲线", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.legend(fontsize=9, ncol=2)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_nav = base64.b64encode(buf.read()).decode("utf-8")

    # 环境分布饼图
    fig, ax = plt.subplots(figsize=(8, 8))
    regime_on_rebal = pd.Series([regime_dict.get(d, "range_quiet") for d in rebal_dates])
    counts = regime_on_rebal.value_counts()
    pie_labels = [f"{REGIME_NAMES.get(r, r)}\n{counts[r]}期({counts[r]/len(regime_on_rebal):.0%})" for r in counts.index]
    pie_colors = [colors.get(r, "#999") for r in counts.index]
    ax.pie(counts.values, labels=pie_labels, colors=pie_colors, autopct="", startangle=90,
           textprops={"fontsize": 11})
    ax.set_title("调仓日环境分布", fontsize=14, fontweight="bold")
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_pie = base64.b64encode(buf.read()).decode("utf-8")

    # ΔSharpe柱状图
    fig, ax = plt.subplots(figsize=(12, 5))
    base_sh = all_stats["baseline"]["sharpe"]
    bar_keys = ALL_REGIMES + ["skip_bull_both"]
    bar_labels = [REGIME_NAMES.get(r, labels.get(r, r)) for r in bar_keys]
    deltas = [all_stats[r]["sharpe"] - base_sh for r in bar_keys]
    bar_colors = ["#2e7d32" if d < 0 else "#c62828" for d in deltas]
    x = np.arange(len(bar_keys))
    ax.bar(x, deltas, color=bar_colors, alpha=0.85)
    ax.set_xticks(x)
    ax.set_xticklabels(bar_labels, fontsize=11)
    ax.set_ylabel("ΔSharpe (跳过 - 基准)")
    ax.set_title("跳过各环境对Sharpe的影响 (负值=该环境有正贡献)", fontsize=14, fontweight="bold")
    ax.axhline(0, color="black", linewidth=0.8)
    ax.grid(True, alpha=0.3, axis="y")
    for i, d in enumerate(deltas):
        ax.text(i, d + 0.02 * (1 if d >= 0 else -1), f"{d:+.2f}", ha='center', fontsize=11, fontweight='bold')
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_delta = base64.b64encode(buf.read()).decode("utf-8")

    # HTML
    def val_cls(v): return "pos" if v >= 0 else "neg"

    html = []
    html.append(f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>市场环境消融实验 — G10</title>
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
.good {{ background: #e8f5e9 !important; }}
.bad {{ background: #fce4ec !important; }}
.note {{ background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }}
footer {{ margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }}
</style></head><body>
<h1>🔬 市场环境消融实验 — G10 评分+理想止损-3%</h1>
<div class="note">
<strong>实验设计：</strong>共8组实验（1个基准 + 6个单环境消融 + 1个双环境消融），每次屏蔽指定环境保持空仓<br>
<strong>6种环境：</strong>牛市趋势、熊市趋势、牛市高波、熊市高波、低波震荡、高波震荡<br>
<strong>特别组：</strong>同时跳过牛市趋势+牛市高波<br>
<strong>判断时机：</strong>每次调仓时检查当前环境<br>
<strong>目的：</strong>找出哪种环境贡献正收益（跳过后变差）、哪种环境拖累收益（跳过后变好）
</div>
""")

    # 环境分布
    html.append('<h2>🌐 调仓日环境分布</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_pie}">')

    # ΔSharpe图
    html.append('<h2>📊 跳过各环境对Sharpe的影响</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_delta}">')

    # 核心指标表
    html.append('<h2>📋 各实验组核心指标</h2>')
    html.append('<table><thead><tr><th>实验组</th><th>Sharpe</th><th>累计收益</th><th>年化</th><th>最大回撤</th><th>ΔSharpe</th><th>结论</th></tr></thead><tbody>')
    for key in ALL_KEYS:
        st = all_stats[key]
        delta = st["sharpe"] - all_stats["baseline"]["sharpe"]
        if key == "baseline":
            cls = "highlight"
            conclusion = "基准"
        elif key == "skip_bull_both":
            cls = "good" if delta > 0.05 else ("bad" if delta < -0.05 else "")
            conclusion = "🔥组合跳过" if delta > 0.05 else "➡️影响微弱"
        elif delta < -0.05:
            cls = "good"
            conclusion = "✅该环境有正贡献"
        elif delta > 0.05:
            cls = "bad"
            conclusion = "⚠️该环境拖累收益"
        else:
            cls = ""
            conclusion = "➡️影响微弱"
        html.append(f'<tr class="{cls}"><td><strong>{labels[key]}</strong></td>')
        html.append(f'<td class="{val_cls(st["sharpe"])}">{st["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{val_cls(st["cum"])}">{st["cum"]:+.0%}</td>')
        html.append(f'<td class="{val_cls(st["ann"])}">{st["ann"]:+.1%}</td>')
        html.append(f'<td class="neg">{st["dd"]:+.1%}</td>')
        html.append(f'<td class="{val_cls(delta)}">{delta:+.2f}</td>' if key != "baseline" else '<td>—</td>')
        html.append(f'<td>{conclusion}</td></tr>')
    html.append('</tbody></table>')

    # 净值曲线
    html.append('<h2>📈 净值曲线对比</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_nav}">')

    # 年度明细
    years = sorted(all_yearly["baseline"].keys())
    html.append('<h2>📅 年度收益明细</h2>')
    html.append('<table><thead><tr><th>年份</th>')
    for key in ALL_KEYS:
        html.append(f'<th>{labels[key]}</th>')
    html.append('</tr></thead><tbody>')
    for year in years:
        html.append(f'<tr><td><strong>{year}</strong></td>')
        base_v = all_yearly["baseline"].get(year, 0)
        for key in ALL_KEYS:
            v = all_yearly[key].get(year, 0)
            delta_v = v - base_v
            suffix = ""
            if key != "baseline" and abs(delta_v) > 0.03:
                suffix = f" ({delta_v:+.0%})"
            html.append(f'<td class="{val_cls(v)}">{v:+.1%}{suffix}</td>')
        html.append('</tr>')
    # 全期
    html.append(f'<tr class="highlight"><td><strong>全期</strong></td>')
    for key in ALL_KEYS:
        v = all_stats[key]["cum"]
        html.append(f'<td class="{val_cls(v)}">{v:+.0%}</td>')
    html.append('</tr></tbody></table>')

    # 结论
    best_skip = max(ALL_REGIMES, key=lambda r: all_stats[r]["sharpe"] - all_stats["baseline"]["sharpe"])
    worst_skip = min(ALL_REGIMES, key=lambda r: all_stats[r]["sharpe"] - all_stats["baseline"]["sharpe"])
    bull_both_st = all_stats["skip_bull_both"]
    bull_both_delta = bull_both_st["sharpe"] - all_stats["baseline"]["sharpe"]
    html.append(f"""
<h2>📌 结论</h2>
<div class="note">
<strong>最大正贡献环境：</strong>{REGIME_NAMES[worst_skip]}（跳过后Sharpe下降最多 {all_stats[worst_skip]["sharpe"]-all_stats["baseline"]["sharpe"]:+.2f}）<br>
<strong>最大拖累环境：</strong>{REGIME_NAMES[best_skip]}（跳过后Sharpe上升最多 {all_stats[best_skip]["sharpe"]-all_stats["baseline"]["sharpe"]:+.2f}）<br><br>
<strong>🔥 组合跳过牛市趋势+牛市高波：</strong><br>
Sharpe={bull_both_st["sharpe"]:+.2f} (Δ={bull_both_delta:+.2f}), 累计={bull_both_st["cum"]:+.0%}, 年化={bull_both_st["ann"]:+.1%}, 回撤={bull_both_st["dd"]:+.1%}<br><br>
<strong>策略建议：</strong><br>
• 若{REGIME_NAMES[best_skip]}环境拖累明显，可考虑在该环境下降低仓位或空仓<br>
• {REGIME_NAMES[worst_skip]}环境是策略主要盈利区间，应保持满仓<br>
• 同时跳过两种牛市环境的效果：ΔSharpe={bull_both_delta:+.2f}
</div>
<footer>🔬 市场环境消融实验 — G10 评分+理想止损-3% | 中证1000 市值20-100亿 | Generated by Copilot</footer>
</body></html>""")

    out_path = os.path.join(os.path.dirname(__file__), "report_regime_ablation.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"  已保存: {out_path}")


if __name__ == "__main__":
    main()
