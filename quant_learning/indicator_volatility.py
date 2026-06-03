import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import base64
import io
from html import escape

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


ANALYSIS_END = pd.Timestamp("2025-12-31")
REPORT_PATH = os.path.join(os.path.dirname(__file__), "report_indicator_volatility.html")
TITLE = "📊 市场环境指标分析 — 小盘波动率"
THEME = "#1a237e"


def fig_to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    fig.clf()
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def format_value(v, kind="pct"):
    if pd.isna(v):
        return "-"
    if kind == "pct":
        return f"{v:.2%}"
    if kind == "num":
        return f"{v:,.2f}"
    if kind == "int":
        return f"{int(v)}"
    return str(v)


def value_class(v):
    if pd.isna(v):
        return "neutral"
    if isinstance(v, (int, float, np.number)):
        if v > 0:
            return "pos"
        if v < 0:
            return "neg"
    return "neutral"


def dataframe_to_html(df, formatters=None, index_name=None):
    formatters = formatters or {}
    cols = list(df.columns)
    parts = ["<table class='data-table'>", "<thead><tr>"]
    if df.index.name or index_name is not None:
        parts.append(f"<th>{escape(index_name or str(df.index.name) or '')}</th>")
    for c in cols:
        parts.append(f"<th>{escape(str(c))}</th>")
    parts.append("</tr></thead><tbody>")
    for idx, row in df.iterrows():
        parts.append("<tr>")
        if df.index.name or index_name is not None:
            parts.append(f"<td class='row-head'>{escape(str(idx))}</td>")
        for c in cols:
            v = row[c]
            fmt = formatters.get(c)
            text = fmt(v) if fmt else escape(str(v))
            parts.append(f"<td class='{value_class(v)}'>{text}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table>")
    return "".join(parts)


def compute_future_cum_return(rets, horizon=IC_LAG):
    vals = rets.fillna(0.0).values
    out = np.full(len(vals), np.nan)
    for i in range(len(vals) - horizon):
        out[i] = np.prod(1.0 + vals[i + 1:i + 1 + horizon]) - 1.0
    return pd.Series(out, index=rets.index)


def apply_vol_gate(base_daily_rets, signal_lag1, threshold, full_pos=1.0, reduced_pos=0.3):
    sig = signal_lag1.reindex(base_daily_rets.index)
    pos = pd.Series(full_pos, index=base_daily_rets.index, dtype=float)
    pos.loc[sig > threshold] = reduced_pos
    gated = base_daily_rets * pos
    return gated, pos


def build_chart_timeseries(data):
    plt = _init_mpl()
    fig, ax1 = plt.subplots(figsize=(15, 6))
    ax2 = ax1.twinx()
    ax1.plot(data.index, data["vol"], color="#3949ab", linewidth=1.2, alpha=0.75, label="横截面波动率")
    ax1.plot(data.index, data["vol_ma20"], color="#ef6c00", linewidth=1.6, label="波动率MA20")
    ax1.plot(data.index, data["realized_vol20"], color="#00897b", linewidth=1.2, alpha=0.9, label="组合实现波动率20日")
    ax2.plot(data.index, data["strategy_nav"], color="#c62828", linewidth=2.0, label="策略净值")
    ax1.set_title("小盘波动率与策略净值", fontsize=15, fontweight="bold")
    ax1.set_ylabel("波动率")
    ax2.set_ylabel("策略净值")
    ax1.grid(True, alpha=0.25)
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="upper left", ncol=2)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_chart_quintile(bucket_df):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(10, 5))
    colors = ["#cfd8dc" if v < 0 else "#5c6bc0" for v in bucket_df["avg_ret"]]
    ax.bar(bucket_df.index.astype(str), bucket_df["avg_ret"] * 100, color=colors)
    ax.axhline(0, color="#444", linewidth=0.8)
    ax.set_title("波动率分位数与策略平均日收益", fontsize=14, fontweight="bold")
    ax.set_xlabel("波动率分位组（基于前一日指标）")
    ax.set_ylabel("平均日收益 (%)")
    ax.grid(True, axis="y", alpha=0.25)
    for i, v in enumerate(bucket_df["avg_ret"]):
        ax.text(i, v * 100, f"{v:.2%}", ha="center", va="bottom" if v >= 0 else "top", fontsize=10)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_chart_heatmap(heatmap_df):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(12, 5))
    arr = heatmap_df.values.astype(float)
    vmax = np.nanmax(np.abs(arr)) if np.isfinite(arr).any() else 0.01
    vmax = max(vmax, 0.0001)
    im = ax.imshow(arr, cmap="RdYlGn", aspect="auto", vmin=-vmax, vmax=vmax)
    ax.set_title("波动率分位 × 年度平均日收益热力图", fontsize=14, fontweight="bold")
    ax.set_xticks(np.arange(len(heatmap_df.columns)))
    ax.set_xticklabels([str(c) for c in heatmap_df.columns])
    ax.set_yticks(np.arange(len(heatmap_df.index)))
    ax.set_yticklabels([str(i) for i in heatmap_df.index])
    for i in range(arr.shape[0]):
        for j in range(arr.shape[1]):
            text = "-" if pd.isna(arr[i, j]) else f"{arr[i, j]:.2%}"
            ax.text(j, i, text, ha="center", va="center", fontsize=9, color="#111")
    cbar = fig.colorbar(im, ax=ax)
    cbar.set_label("平均日收益")
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_chart_gating(nav_map):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(15, 6))
    colors = ["#c62828", "#3949ab", "#00897b", "#ef6c00", "#6a1b9a"]
    for (label, nav), color in zip(nav_map.items(), colors):
        ax.plot(nav.index, nav.values, label=label, linewidth=2 if "基线" in label else 1.6, color=color)
    ax.set_title("基于波动率MA20(滞后1日)的仓位门控回测", fontsize=15, fontweight="bold")
    ax.set_ylabel("净值")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="upper left")
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_chart_regime(regime_df):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(10, 5))
    ordered = regime_df.sort_values("future_5d", ascending=False)
    colors = ["#5c6bc0" if v >= 0 else "#b0bec5" for v in ordered["future_5d"]]
    ax.barh(ordered.index.astype(str), ordered["future_5d"] * 100, color=colors)
    ax.axvline(0, color="#444", linewidth=0.8)
    ax.set_title("波动率状态切换后的未来5日策略收益", fontsize=14, fontweight="bold")
    ax.set_xlabel("未来5日收益 (%)")
    ax.grid(True, axis="x", alpha=0.25)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_chart_rolling_corr(rolling_corr):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(15, 4.2))
    ax.plot(rolling_corr.index, rolling_corr.values, color="#3949ab", linewidth=1.4)
    ax.axhline(0, color="#444", linewidth=0.8)
    ax.set_title("波动率与策略日收益的60日滚动相关", fontsize=14, fontweight="bold")
    ax.set_ylabel("相关系数")
    ax.grid(True, alpha=0.25)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_html_report(summary_cards, sections):
    css = f"""
    <style>
    body {{ font-family: 'Microsoft YaHei', Arial, sans-serif; background:#f5f7fb; color:#1f2937; margin:0; }}
    .wrap {{ max-width: 1440px; margin: 0 auto; padding: 28px; }}
    .hero {{ background: linear-gradient(135deg, {THEME}, #283593); color:white; border-radius:18px; padding:28px 32px; box-shadow:0 10px 30px rgba(26,35,126,.18); }}
    .hero h1 {{ margin:0 0 8px; font-size:32px; }}
    .hero p {{ margin:6px 0; opacity:.92; }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:14px; margin:22px 0; }}
    .card {{ background:white; border-radius:14px; padding:18px; box-shadow:0 4px 18px rgba(15,23,42,.08); border-top:4px solid {THEME}; }}
    .card .label {{ color:#546e7a; font-size:13px; margin-bottom:6px; }}
    .card .value {{ color:{THEME}; font-size:26px; font-weight:700; }}
    .section {{ background:white; border-radius:16px; padding:22px; margin:18px 0; box-shadow:0 4px 18px rgba(15,23,42,.08); }}
    .section h2 {{ margin:0 0 12px; color:{THEME}; font-size:22px; }}
    .section p {{ color:#455a64; line-height:1.7; }}
    .chart {{ margin:16px 0 10px; }}
    .chart img {{ width:100%; border-radius:10px; border:1px solid #e8eaf6; }}
    .grid2 {{ display:grid; grid-template-columns:1.05fr .95fr; gap:18px; }}
    .data-table {{ width:100%; border-collapse:collapse; margin-top:12px; font-size:14px; }}
    .data-table th {{ background:{THEME}; color:white; padding:10px; text-align:center; }}
    .data-table td {{ padding:9px 10px; border-bottom:1px solid #e8eaf6; text-align:center; }}
    .data-table tr:nth-child(even) {{ background:#fafbff; }}
    .row-head {{ font-weight:700; color:{THEME}; }}
    .pos {{ color:#1b5e20; font-weight:700; }}
    .neg {{ color:#b71c1c; font-weight:700; }}
    .neutral {{ color:#263238; }}
    .foot {{ color:#607d8b; font-size:13px; margin:18px 0 8px; }}
    ul {{ margin-top:8px; color:#455a64; }}
    @media (max-width: 1100px) {{ .grid2 {{ grid-template-columns:1fr; }} }}
    </style>
    """
    cards_html = "".join(
        f"<div class='card'><div class='label'>{escape(k)}</div><div class='value'>{escape(v)}</div></div>"
        for k, v in summary_cards
    )
    body = [
        "<html><head><meta charset='utf-8'><title>", TITLE, "</title>", css, "</head><body><div class='wrap'>",
        f"<div class='hero'><h1>{TITLE}</h1>",
        "<p>研究对象：中证1000成分股中总市值 20-100 亿的小盘组合；策略每 5 日选 10 只股票。</p>",
        "<p>目标：检验‘小盘横截面波动率升高’是否意味着市场环境转弱，以及是否适合作为仓位门控信号。</p></div>",
        f"<div class='cards'>{cards_html}</div>"
    ]
    body.extend(sections)
    body.append("<div class='foot'>说明：所有用于预测/门控的波动率信号均采用滞后 1 日处理，避免未来函数。门控规则定义为：波动率MA20(滞后1日)高于阈值时降低仓位。</div>")
    body.append("</div></body></html>")
    return "".join(body)


def main():
    print("[1/6] 加载并筛选数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df[df["trade_date"] <= ANALYSIS_END].copy()
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    comp = load_index_components("20190101", "20260501")
    comp = {d: codes for d, codes in comp.items() if d <= ANALYSIS_END}
    df_filtered = filter_stocks(df, comp)
    df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

    print("[2/6] 计算小盘波动率指标...")
    df_filtered = df_filtered.sort_values(["ts_code", "trade_date"]).copy()
    df_filtered["daily_ret"] = df_filtered.groupby("ts_code")["close"].pct_change()
    daily_env = df_filtered.groupby("trade_date").agg(
        vol=("daily_ret", "std"),
        ew_ret=("daily_ret", "mean"),
        n_stocks=("ts_code", "nunique")
    ).sort_index()
    daily_env["vol_ma5"] = daily_env["vol"].rolling(5).mean()
    daily_env["vol_ma10"] = daily_env["vol"].rolling(10).mean()
    daily_env["vol_ma20"] = daily_env["vol"].rolling(20).mean()
    daily_env["realized_vol20"] = daily_env["ew_ret"].rolling(20).std()

    print("[3/6] 计算基线策略收益（无门控）...")
    factors = compute_all_factors(df_filtered)
    fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}
    close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    dummy_signal = pd.Series(1.0, index=pd.DatetimeIndex(all_dates_list))
    daily_rets, _ = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
    daily_rets = daily_rets.sort_index()

    print("[4/6] 生成分析结果...")
    analysis = pd.concat([
        daily_env,
        daily_rets.rename("strategy_ret")
    ], axis=1).sort_index()
    analysis["strategy_nav"] = (1.0 + analysis["strategy_ret"].fillna(0.0)).cumprod()
    analysis["vol_lag1"] = analysis["vol"].shift(1)
    analysis["vol_ma20_lag1"] = analysis["vol_ma20"].shift(1)
    analysis["vol_ma10_lag1"] = analysis["vol_ma10"].shift(1)
    analysis["year"] = analysis.index.year

    predict_df = analysis.dropna(subset=["strategy_ret", "vol_lag1"]).copy()
    predict_df["vol_quintile"] = pd.qcut(predict_df["vol_lag1"].rank(method="first"), 5, labels=["Q1 最低", "Q2", "Q3", "Q4", "Q5 最高"])
    bucket_df = predict_df.groupby("vol_quintile", observed=False).agg(
        avg_ret=("strategy_ret", "mean"),
        win_rate=("strategy_ret", lambda x: (x > 0).mean()),
        obs=("strategy_ret", "size")
    )
    heatmap_df = predict_df.pivot_table(index="vol_quintile", columns="year", values="strategy_ret", aggfunc="mean")

    cond_rows = []
    for p in [0.8, 0.9, 0.95]:
        thr = predict_df["vol_lag1"].quantile(p)
        mask = predict_df["vol_lag1"] > thr
        cond_rows.append({
            "条件": f"前1日波动率 > {int(p*100)}分位",
            "阈值": thr,
            "平均日收益": predict_df.loc[mask, "strategy_ret"].mean(),
            "胜率": (predict_df.loc[mask, "strategy_ret"] > 0).mean(),
            "样本数": int(mask.sum())
        })
    cond_df = pd.DataFrame(cond_rows).set_index("条件")

    rolling_corr = predict_df["vol_lag1"].rolling(60).corr(predict_df["strategy_ret"])
    corr_summary = pd.DataFrame({
        "指标": ["均值", "中位数", "最大值", "最小值", "最新值"],
        "60日滚动相关": [rolling_corr.mean(), rolling_corr.median(), rolling_corr.max(), rolling_corr.min(), rolling_corr.dropna().iloc[-1] if rolling_corr.notna().any() else np.nan]
    }).set_index("指标")

    gate_signal = analysis["vol_ma20_lag1"]
    gate_quantiles = [0.6, 0.7, 0.8, 0.9]
    gate_results = []
    gate_nav_map = {"基线（不门控）": (1.0 + daily_rets).cumprod()}
    for p in gate_quantiles:
        thr = gate_signal.dropna().quantile(p)
        gated_rets, pos = apply_vol_gate(daily_rets, gate_signal, thr, full_pos=1.0, reduced_pos=0.3)
        weekly = aggregate_to_weekly(gated_rets)
        metrics = calc_metrics(weekly) or {}
        label = f"阈值={int(p*100)}分位"
        gate_nav_map[label] = (1.0 + gated_rets).cumprod()
        gate_results.append({
            "方案": label,
            "阈值": thr,
            "降仓日占比": (pos < 1.0).mean(),
            "累计收益": metrics.get("cum", np.nan),
            "年化收益": metrics.get("ann_ret", np.nan),
            "最大回撤": metrics.get("dd", np.nan),
            "夏普": metrics.get("sharpe", np.nan),
            "胜率": metrics.get("win_rate", np.nan)
        })
    gate_df = pd.DataFrame(gate_results).set_index("方案").sort_values("夏普", ascending=False)

    regime_signal = analysis["vol_ma20_lag1"]
    low_thr = regime_signal.dropna().quantile(0.2)
    high_thr = regime_signal.dropna().quantile(0.8)
    regime = pd.Series("中", index=analysis.index)
    regime.loc[regime_signal <= low_thr] = "低"
    regime.loc[regime_signal >= high_thr] = "高"
    transition = regime.shift(1).fillna("起始") + "→" + regime
    future_5d = compute_future_cum_return(analysis["strategy_ret"].fillna(0.0), IC_LAG)
    regime_df = pd.DataFrame({
        "transition": transition,
        "future_5d": future_5d
    }).dropna()
    regime_stats = regime_df.groupby("transition").agg(
        future_5d=("future_5d", "mean"),
        obs=("future_5d", "size")
    )
    regime_stats = regime_stats[regime_stats["obs"] >= 10].sort_values("future_5d", ascending=False)

    weekly_base = aggregate_to_weekly(daily_rets)
    base_metrics = calc_metrics(weekly_base) or {}
    yearly = pd.DataFrame(calc_yearly(weekly_base)).T
    if not yearly.empty:
        yearly.index = yearly.index.astype(str)

    print("[5/6] 绘制图表...")
    charts = {
        "timeseries": build_chart_timeseries(analysis.dropna(subset=["strategy_nav"])),
        "quintile": build_chart_quintile(bucket_df),
        "heatmap": build_chart_heatmap(heatmap_df),
        "gating": build_chart_gating(gate_nav_map),
        "regime": build_chart_regime(regime_stats),
        "rolling_corr": build_chart_rolling_corr(rolling_corr.dropna())
    }

    summary_cards = [
        ("样本区间", f"{analysis.index.min():%Y-%m-%d} ~ {analysis.index.max():%Y-%m-%d}"),
        ("交易日数", format_value(analysis["strategy_ret"].dropna().shape[0], "int")),
        ("平均横截面波动率", format_value(analysis["vol"].mean(), "pct")),
        ("波动率MA20最新", format_value(analysis["vol_ma20"].dropna().iloc[-1], "pct")),
        ("基线累计收益", format_value(base_metrics.get("cum", np.nan), "pct")),
        ("基线夏普", f"{base_metrics.get('sharpe', np.nan):.2f}"),
        ("策略胜率", format_value(base_metrics.get("win_rate", np.nan), "pct")),
        ("选股数 / 调仓频率", f"{SELECT_N}只 / 每{IC_LAG}日")
    ]

    overview_items = "".join([
        f"<li>横截面波动率定义：当日小盘股收益截面的标准差 <code>Vol = std(R_small)</code>。</li>",
        f"<li>实现波动率定义：小盘等权组合收益的 20 日滚动标准差。</li>",
        f"<li>基线策略：沿用现有风格门控框架，但设置 <code>gate_threshold=-999</code> 关闭门控。</li>",
        f"<li>评分因子：{escape(', '.join(SCORING_FACTORS))}；筛选比例 {TOP_PCT:.0%}，最终持有 {SELECT_N} 只。</li>",
        f"<li>交易成本：双边 {COST_PER_SIDE*2:.2%}；门控测试使用波动率MA20滞后1日，超过阈值后仓位降至 30%。</li>"
    ])

    sections = [
        "<div class='section'><h2>研究设定</h2><ul>" + overview_items + "</ul></div>",
        "<div class='section'><h2>图1：波动率时间序列与策略净值</h2><p>左轴展示横截面小盘波动率、波动率MA20及小盘等权组合的20日实现波动率；右轴为策略净值。可直观看到高波动阶段与净值回撤是否同步。</p><div class='chart'><img src='data:image/png;base64," + charts["timeseries"] + "'/></div></div>",
        "<div class='section grid2'><div><h2>图2：波动率分位桶分析</h2><p>将前一日波动率分为五组，观察次日策略平均日收益。若高波动分位显著转弱，则说明波动率具备环境识别价值。</p><div class='chart'><img src='data:image/png;base64," + charts["quintile"] + "'/></div></div><div><h2>分桶统计表</h2>" + dataframe_to_html(bucket_df, {
            "avg_ret": lambda v: format_value(v, "pct"),
            "win_rate": lambda v: format_value(v, "pct"),
            "obs": lambda v: format_value(v, "int")
        }, index_name="波动率分位") + "</div></div>",
        "<div class='section'><h2>图3：波动率分位 × 年度收益热力图</h2><p>该图用于判断‘高波动不利’是否具有跨年度稳定性。如果负向影响只集中在少数年份，则门控规则需要更谨慎。</p><div class='chart'><img src='data:image/png;base64," + charts["heatmap"] + "'/></div>" + dataframe_to_html(heatmap_df, {c: (lambda x, _c=c: format_value(x, "pct")) for c in heatmap_df.columns}, index_name="波动率分位") + "</div>",
        "<div class='section grid2'><div><h2>条件收益分析</h2><p>直接检验高波动阈值条件下的策略收益表现，例如前一日波动率处于前20%、前10%、前5%时的日收益均值与胜率。</p>" + dataframe_to_html(cond_df, {
            "阈值": lambda v: format_value(v, "pct"),
            "平均日收益": lambda v: format_value(v, "pct"),
            "胜率": lambda v: format_value(v, "pct"),
            "样本数": lambda v: format_value(v, "int")
        }, index_name="条件") + "</div><div><h2>滚动相关分析</h2><p>展示前一日波动率与策略日收益之间的 60 日滚动相关。当相关系数持续为负时，说明高波动更可能对应策略逆风环境。</p><div class='chart'><img src='data:image/png;base64," + charts["rolling_corr"] + "'/></div>" + dataframe_to_html(corr_summary, {"60日滚动相关": lambda v: format_value(v, "num")}, index_name="统计量") + "</div></div>",
        "<div class='section'><h2>图4：波动率门控回测</h2><p>规则：若波动率MA20（滞后1日）超过阈值，则次日仓位降至 30%；否则维持满仓。下图展示不同阈值的净值曲线。</p><div class='chart'><img src='data:image/png;base64," + charts["gating"] + "'/></div>" + dataframe_to_html(gate_df, {
            "阈值": lambda v: format_value(v, "pct"),
            "降仓日占比": lambda v: format_value(v, "pct"),
            "累计收益": lambda v: format_value(v, "pct"),
            "年化收益": lambda v: format_value(v, "pct"),
            "最大回撤": lambda v: format_value(v, "pct"),
            "夏普": lambda v: format_value(v, "num"),
            "胜率": lambda v: format_value(v, "pct")
        }, index_name="门控方案") + "</div>",
        "<div class='section'><h2>图5：波动率状态切换预测</h2><p>将波动率MA20（滞后1日）按 20%/80% 分位划分为低/中/高状态，统计状态切换后未来 5 个交易日的策略收益，观察‘低→高’、‘高→低’等转换是否具备预测意义。</p><div class='chart'><img src='data:image/png;base64," + charts["regime"] + "'/></div>" + dataframe_to_html(regime_stats, {
            "future_5d": lambda v: format_value(v, "pct"),
            "obs": lambda v: format_value(v, "int")
        }, index_name="状态切换") + "</div>"
    ]

    if not yearly.empty:
        sections.append("<div class='section'><h2>年度表现（基线策略，按5日收益聚合）</h2>" + dataframe_to_html(yearly[["cum", "ann_ret", "dd", "sharpe", "win_rate"]], {
            "cum": lambda v: format_value(v, "pct"),
            "ann_ret": lambda v: format_value(v, "pct"),
            "dd": lambda v: format_value(v, "pct"),
            "sharpe": lambda v: format_value(v, "num"),
            "win_rate": lambda v: format_value(v, "pct")
        }, index_name="年份") + "</div>")

    html = build_html_report(summary_cards, sections)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    print("[6/6] 完成")
    print(f"报告已生成：{REPORT_PATH}")


if __name__ == "__main__":
    main()
