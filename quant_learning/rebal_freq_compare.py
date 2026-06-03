"""
对比 5日 vs 10日 调仓频率 — G10 评分+止损 vs 级联+止损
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
from config import N_GROUPS, TUSHARE_TOKEN, CACHE_DIR
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _calc_stoploss_ret, _init_mpl,
                                calc_metrics, calc_yearly, CASCADE_FILTERS,
                                MCAP_LOW, MCAP_HIGH)

SELECT_N = 10
TOP_PCT = 0.1  # G10
STOP_LOSS_PCT = -0.03
TAKE_PROFIT_PCT = 0.40
COST_PER_SIDE = 0.0006


def run_one_freq(ic_lag, normed, df, close_pivot, all_dates_list):
    """运行一个调仓频率，返回各策略收益序列"""
    fwd = compute_forward_returns(df, periods=ic_lag)
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::ic_lag]
    sc_factor = normed["small_cap"]

    SCORING_FACTORS = [f["key"] for f in CASCADE_FILTERS]
    SCORING_SIGNS = [f["sign"] for f in CASCADE_FILTERS]

    results = {"cascade_sl": [], "scoring_sl": [], "pure_sl": [],
               "cascade_select": [], "scoring_select": [], "pure_smallcap": [],
               "g10_equal": [], "pool_equal": []}
    dates_used = []

    for date in rebal_dates:
        if date not in sc_factor.index or date not in fwd.index:
            continue
        sc = sc_factor.loc[date].dropna()
        ret = fwd.loc[date].dropna()
        common = sc.index.intersection(ret.index)
        if len(common) < 50:
            continue

        sc_vals = sc[common].sort_values(ascending=False)
        n_top = max(int(len(sc_vals) * TOP_PCT), SELECT_N + 5)
        g10_stocks = sc_vals.index[:n_top]

        # 基准
        g10_ret = ret[g10_stocks].mean()
        pool_ret = ret[common].mean()
        pure_top = sc_vals.index[:SELECT_N]
        pure_ret = ret[pure_top].mean()

        # A) 级联
        candidates = list(g10_stocks)
        cum_rank = pd.Series(0.0, index=candidates)
        for filt in CASCADE_FILTERS:
            fkey, fsign = filt["key"], filt["sign"]
            if fkey not in normed or date not in normed[fkey].index:
                continue
            alive = [s for s in candidates if s in normed[fkey].columns]
            fvals = normed[fkey].loc[date, alive].dropna() * fsign
            if len(fvals) < SELECT_N:
                continue
            pct_rank = fvals.rank(pct=True)
            cum_rank[pct_rank.index] += pct_rank
            if filt["keep_pct"] is not None:
                cum_alive = cum_rank[candidates].dropna().sort_values(ascending=False)
                n_keep = max(int(len(cum_alive) * filt["keep_pct"]), SELECT_N)
                candidates = list(cum_alive.index[:n_keep])
            else:
                cum_alive = cum_rank[candidates].dropna().sort_values(ascending=False)
                candidates = list(cum_alive.index[:SELECT_N])
        selected_cascade = candidates[:SELECT_N]
        cascade_ret = ret[selected_cascade].mean() if selected_cascade else 0.0

        # B) 评分
        score = pd.Series(0.0, index=g10_stocks)
        n_valid = 0
        for fkey, fsign in zip(SCORING_FACTORS, SCORING_SIGNS):
            if fkey not in normed or date not in normed[fkey].index:
                continue
            fvals = normed[fkey].loc[date].reindex(g10_stocks).dropna() * fsign
            if len(fvals) < SELECT_N:
                continue
            z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
            score[z.index] += z
            n_valid += 1
        selected_scoring = list(score.sort_values(ascending=False).index[:SELECT_N]) if n_valid > 0 else list(pure_top)
        scoring_ret = ret[selected_scoring].mean()

        # 止损版
        cascade_sl_ret = _calc_stoploss_ret(selected_cascade, date, close_pivot, all_dates_list,
                                             ic_lag, STOP_LOSS_PCT, tp_pct=TAKE_PROFIT_PCT, cost_per_side=COST_PER_SIDE)
        scoring_sl_ret = _calc_stoploss_ret(selected_scoring, date, close_pivot, all_dates_list,
                                             ic_lag, STOP_LOSS_PCT, tp_pct=TAKE_PROFIT_PCT, cost_per_side=COST_PER_SIDE)
        pure_sl_ret = _calc_stoploss_ret(list(pure_top), date, close_pivot, all_dates_list,
                                          ic_lag, STOP_LOSS_PCT, tp_pct=TAKE_PROFIT_PCT, cost_per_side=COST_PER_SIDE)

        dates_used.append(date)
        results["cascade_select"].append(cascade_ret)
        results["scoring_select"].append(scoring_ret)
        results["pure_smallcap"].append(pure_ret)
        results["g10_equal"].append(g10_ret)
        results["pool_equal"].append(pool_ret)
        results["cascade_sl"].append(cascade_sl_ret if cascade_sl_ret is not None else cascade_ret)
        results["scoring_sl"].append(scoring_sl_ret if scoring_sl_ret is not None else scoring_ret)
        results["pure_sl"].append(pure_sl_ret if pure_sl_ret is not None else pure_ret)

    df_results = pd.DataFrame(results, index=dates_used)
    return df_results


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
    print(f"  股票池: {df['ts_code'].nunique()} 只")

    print("[2] 计算因子...")
    factors = compute_all_factors(df)
    normed = {key: zscore_cross_section(factors[key]) for key in factors}

    close_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())

    print("[3] 回测 5日调仓...")
    res5 = run_one_freq(5, normed, df, close_pivot, all_dates_list)
    print("[4] 回测 10日调仓...")
    res10 = run_one_freq(10, normed, df, close_pivot, all_dates_list)

    # 汇总指标
    strategies = ["cascade_sl", "scoring_sl", "pure_sl"]
    labels = {"cascade_sl": "级联+止损", "scoring_sl": "评分+止损", "pure_sl": "纯小市值+止损"}

    print("\n" + "="*100)
    print("  G10 调仓频率对比: 5日 vs 10日")
    print("="*100)
    for s in strategies:
        m5 = calc_metrics(res5[s])
        m10 = calc_metrics(res10[s])
        print(f"\n  {labels[s]}:")
        print(f"    5日:  Sharpe={m5['sharpe']:+.2f}  累计={m5['cum']:+.0%}  年化={m5['ann_ret']:+.1%}  回撤={m5['dd']:+.1%}  Calmar={m5['calmar']:+.2f}  胜率={m5['win_rate']:.0%}")
        print(f"   10日:  Sharpe={m10['sharpe']:+.2f}  累计={m10['cum']:+.0%}  年化={m10['ann_ret']:+.1%}  回撤={m10['dd']:+.1%}  Calmar={m10['calmar']:+.2f}  胜率={m10['win_rate']:.0%}")

    # 年度明细
    y5_scoring = calc_yearly(res5["scoring_sl"])
    y10_scoring = calc_yearly(res10["scoring_sl"])
    y5_cascade = calc_yearly(res5["cascade_sl"])
    y10_cascade = calc_yearly(res10["cascade_sl"])

    print(f"\n  年度明细:")
    print(f"    {'年份':>6s}  {'评分5日':>10s}  {'评分10日':>10s}  {'级联5日':>10s}  {'级联10日':>10s}")
    print(f"    {'-'*60}")
    for year in sorted(y5_scoring.keys()):
        v5s = y5_scoring[year]["cum"]
        v10s = y10_scoring.get(year, {"cum": 0})["cum"]
        v5c = y5_cascade[year]["cum"]
        v10c = y10_cascade.get(year, {"cum": 0})["cum"]
        print(f"    {year:>6d}  {v5s:>+9.1%}  {v10s:>+9.1%}  {v5c:>+9.1%}  {v10c:>+9.1%}")

    # ============ HTML ============
    print("\n[5] 生成HTML...")
    plt = _init_mpl()

    # 净值曲线对比
    fig, axes = plt.subplots(1, 2, figsize=(16, 6))
    for ax, s, title in [(axes[0], "scoring_sl", "评分+止损"), (axes[1], "cascade_sl", "级联+止损")]:
        nav5 = (1 + res5[s]).cumprod()
        nav10 = (1 + res10[s]).cumprod()
        ax.plot(nav5.index, nav5.values, label="5日调仓", color="#1a237e", linewidth=2)
        ax.plot(nav10.index, nav10.values, label="10日调仓", color="#c62828", linewidth=2)
        ax.set_title(f"G10 {title} — 调仓频率对比", fontsize=13, fontweight="bold")
        ax.set_ylabel("净值")
        ax.legend(fontsize=11)
        ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_nav = base64.b64encode(buf.read()).decode("utf-8")

    # 年度柱状图
    years = sorted(y5_scoring.keys())
    fig, ax = plt.subplots(figsize=(14, 5.5))
    x = np.arange(len(years))
    width = 0.2
    vals_5s = [y5_scoring[y]["cum"] * 100 for y in years]
    vals_10s = [y10_scoring.get(y, {"cum": 0})["cum"] * 100 for y in years]
    vals_5c = [y5_cascade[y]["cum"] * 100 for y in years]
    vals_10c = [y10_cascade.get(y, {"cum": 0})["cum"] * 100 for y in years]
    ax.bar(x - 1.5*width, vals_5s, width, label="评分 5日", color="#1a237e", alpha=0.85)
    ax.bar(x - 0.5*width, vals_10s, width, label="评分 10日", color="#5c6bc0", alpha=0.85)
    ax.bar(x + 0.5*width, vals_5c, width, label="级联 5日", color="#c62828", alpha=0.85)
    ax.bar(x + 1.5*width, vals_10c, width, label="级联 10日", color="#ef5350", alpha=0.85)
    ax.set_xticks(x)
    ax.set_xticklabels([str(y) for y in years], fontsize=12)
    ax.set_ylabel("年收益 (%)")
    ax.set_title("G10 年度收益: 5日 vs 10日调仓", fontsize=14, fontweight="bold")
    ax.legend(fontsize=10)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.grid(True, alpha=0.3, axis="y")
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_bar = base64.b64encode(buf.read()).decode("utf-8")

    # HTML
    def val_cls(v): return "pos" if v >= 0 else "neg"

    html = []
    html.append(f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>调仓频率对比 — G10 5日 vs 10日</title>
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
.winner {{ background: #e8f5e9 !important; }}
.note {{ background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }}
footer {{ margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }}
</style></head><body>
<h1>⏱️ 调仓频率对比 — G10(Top10%) 5日 vs 10日</h1>
<div class="note">
<strong>测试目的：</strong>对比5日和10日调仓频率的策略表现<br>
<strong>因子组合：</strong>小市值 + 反转效应 + negVROC<br>
<strong>参数：</strong>G10(Top10%)精选10只 | 止损-3% | 止盈+40% | 单边成本0.06%<br>
<strong>股票池：</strong>中证1000 市值20-100亿
</div>
""")

    # 核心指标对比表
    html.append('<h2>📊 核心指标对比</h2>')
    html.append('<table><thead><tr><th>策略</th><th>调仓</th><th>Sharpe</th><th>累计收益</th><th>年化</th><th>最大回撤</th><th>Calmar</th><th>胜率</th><th>交易次数/年</th></tr></thead><tbody>')

    for s in strategies:
        m5 = calc_metrics(res5[s])
        m10 = calc_metrics(res10[s])
        trades5 = 252 / 5  # ~50
        trades10 = 252 / 10  # ~25
        # 判断赢家
        winner5 = m5["sharpe"] >= m10["sharpe"]
        cls5 = "winner" if winner5 else ""
        cls10 = "winner" if not winner5 else ""
        html.append(f'<tr class="{cls5}"><td><strong>{labels[s]}</strong></td><td>5日</td>')
        html.append(f'<td class="{val_cls(m5["sharpe"])}">{m5["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{val_cls(m5["cum"])}">{m5["cum"]:+.0%}</td>')
        html.append(f'<td class="{val_cls(m5["ann_ret"])}">{m5["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="neg">{m5["dd"]:+.1%}</td>')
        html.append(f'<td>{m5["calmar"]:+.2f}</td>')
        html.append(f'<td>{m5["win_rate"]:.0%}</td>')
        html.append(f'<td>~{trades5:.0f}</td></tr>')
        html.append(f'<tr class="{cls10}"><td><strong>{labels[s]}</strong></td><td>10日</td>')
        html.append(f'<td class="{val_cls(m10["sharpe"])}">{m10["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{val_cls(m10["cum"])}">{m10["cum"]:+.0%}</td>')
        html.append(f'<td class="{val_cls(m10["ann_ret"])}">{m10["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="neg">{m10["dd"]:+.1%}</td>')
        html.append(f'<td>{m10["calmar"]:+.2f}</td>')
        html.append(f'<td>{m10["win_rate"]:.0%}</td>')
        html.append(f'<td>~{trades10:.0f}</td></tr>')
    html.append('</tbody></table>')

    # 净值曲线
    html.append('<h2>📈 净值曲线对比</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_nav}">')

    # 年度柱状图
    html.append('<h2>📊 年度收益对比</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_bar}">')

    # 年度明细表
    html.append('<h2>📅 年度明细</h2>')
    html.append('<table><thead><tr><th>年份</th><th>评分5日</th><th>评分10日</th><th>Δ</th><th>级联5日</th><th>级联10日</th><th>Δ</th></tr></thead><tbody>')
    for year in years:
        v5s = y5_scoring[year]["cum"]
        v10s = y10_scoring.get(year, {"cum": 0})["cum"]
        v5c = y5_cascade[year]["cum"]
        v10c = y10_cascade.get(year, {"cum": 0})["cum"]
        ds = v10s - v5s
        dc = v10c - v5c
        html.append(f'<tr><td><strong>{year}</strong></td>')
        html.append(f'<td class="{val_cls(v5s)}">{v5s:+.1%}</td>')
        html.append(f'<td class="{val_cls(v10s)}">{v10s:+.1%}</td>')
        html.append(f'<td class="{val_cls(ds)}">{ds:+.1%}</td>')
        html.append(f'<td class="{val_cls(v5c)}">{v5c:+.1%}</td>')
        html.append(f'<td class="{val_cls(v10c)}">{v10c:+.1%}</td>')
        html.append(f'<td class="{val_cls(dc)}">{dc:+.1%}</td></tr>')
    # 全期
    m5s = calc_metrics(res5["scoring_sl"])
    m10s = calc_metrics(res10["scoring_sl"])
    m5c = calc_metrics(res5["cascade_sl"])
    m10c = calc_metrics(res10["cascade_sl"])
    html.append(f'<tr class="highlight"><td><strong>全期</strong></td>')
    html.append(f'<td class="{val_cls(m5s["cum"])}">{m5s["cum"]:+.0%}</td>')
    html.append(f'<td class="{val_cls(m10s["cum"])}">{m10s["cum"]:+.0%}</td>')
    html.append(f'<td class="{val_cls(m10s["cum"]-m5s["cum"])}">{m10s["cum"]-m5s["cum"]:+.0%}</td>')
    html.append(f'<td class="{val_cls(m5c["cum"])}">{m5c["cum"]:+.0%}</td>')
    html.append(f'<td class="{val_cls(m10c["cum"])}">{m10c["cum"]:+.0%}</td>')
    html.append(f'<td class="{val_cls(m10c["cum"]-m5c["cum"])}">{m10c["cum"]-m5c["cum"]:+.0%}</td></tr>')
    html.append('</tbody></table>')

    # 结论
    html.append("""
<h2>📌 结论</h2>
<div class="note">
<strong>对比总结：</strong><br>""")
    # 自动判断
    better_scoring = "5日" if m5s["sharpe"] >= m10s["sharpe"] else "10日"
    better_cascade = "5日" if m5c["sharpe"] >= m10c["sharpe"] else "10日"
    html.append(f'• 评分法: <strong>{better_scoring}</strong>更优 (Sharpe {m5s["sharpe"]:+.2f} vs {m10s["sharpe"]:+.2f})<br>')
    html.append(f'• 级联法: <strong>{better_cascade}</strong>更优 (Sharpe {m5c["sharpe"]:+.2f} vs {m10c["sharpe"]:+.2f})<br>')
    cost_save = (50 - 25) * 0.12  # 25 fewer trades × 0.12% round-trip
    html.append(f'• 10日调仓交易次数减半 (~25次/年 vs ~50次/年)，年节省成本约 {cost_save:.1f}%<br>')
    html.append(f'• 10日调仓回撤: 评分={m10s["dd"]:+.1%}, 级联={m10c["dd"]:+.1%}')
    html.append("""
</div>
<footer>⏱️ 调仓频率对比 — G10(Top10%) | 中证1000 市值20-100亿 | 小市值+反转效应+negVROC | Generated by Copilot</footer>
</body></html>""")

    out_path = os.path.join(os.path.dirname(__file__), "report_rebal_freq_compare.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"\n  已保存: {out_path}")


if __name__ == "__main__":
    main()
