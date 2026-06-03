import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')
import base64
import io
from datetime import datetime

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

REPORT_NAME = "report_indicator_liquidity.html"
N_BUCKETS = 5
ROLLING_CORR_WINDOW = 60
REDUCED_POS = 0.3


def fig_to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    fig.clf()
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def pct_text(x, digits=2):
    if pd.isna(x):
        return "-"
    return f"{x * 100:.{digits}f}%"


def num_text(x, digits=3):
    if pd.isna(x):
        return "-"
    return f"{x:.{digits}f}"


def signed_class(x):
    if pd.isna(x):
        return ""
    return "pos" if x > 0 else ("neg" if x < 0 else "")


def series_nav(rets):
    return (1 + rets.fillna(0)).cumprod()


def metric_table_html(df, pct_cols=None, float_cols=None, title=None, index_name=None):
    pct_cols = pct_cols or []
    float_cols = float_cols or []
    show_df = df.copy()
    if index_name is not None:
        show_df.index.name = index_name

    cols = []
    if show_df.index.name is not None:
        cols.append(f"<th>{show_df.index.name}</th>")
    cols.extend(f"<th>{c}</th>" for c in show_df.columns)
    head = "<tr>" + "".join(cols) + "</tr>"

    body_rows = []
    for idx, row in show_df.iterrows():
        cells = []
        if show_df.index.name is not None:
            cells.append(f"<td>{idx}</td>")
        for c, v in row.items():
            cls = signed_class(v) if c in pct_cols + float_cols else ""
            if c in pct_cols:
                txt = pct_text(v)
                cells.append(f'<td class="num {cls}">{txt}</td>')
            elif c in float_cols:
                txt = num_text(v)
                cells.append(f'<td class="num {cls}">{txt}</td>')
            else:
                txt = "-" if pd.isna(v) else str(v)
                cells.append(f"<td>{txt}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")

    title_html = f"<h3>{title}</h3>" if title else ""
    return title_html + "<table>" + head + "".join(body_rows) + "</table>"


def heatmap_table_html(df, title):
    rows = [f"<h3>{title}</h3>", "<table>"]
    header = ["<tr><th>流动性分桶</th>"] + [f"<th>{c}</th>" for c in df.columns] + ["</tr>"]
    rows.append("".join(header))
    for idx, row in df.iterrows():
        tds = [f"<td>{idx}</td>"]
        for v in row:
            cls = signed_class(v)
            tds.append(f'<td class="num {cls}">{pct_text(v)}</td>')
        rows.append("<tr>" + "".join(tds) + "</tr>")
    rows.append("</table>")
    return "".join(rows)


def compute_liquidity_indicator(df_filtered):
    print("[2] 计算微盘流动性指标...")
    liq_df = df_filtered[["ts_code", "trade_date", "vol"]].copy()
    liq_df = liq_df.sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    liq_df["vol_ma20"] = (
        liq_df.groupby("ts_code")["vol"]
        .transform(lambda s: s.rolling(20, min_periods=20).mean())
    )
    liq_df["liq_ratio"] = liq_df["vol"] / liq_df["vol_ma20"]
    daily = liq_df.groupby("trade_date")["liq_ratio"].median().to_frame("liquidity")
    daily["liquidity_ma5"] = daily["liquidity"].rolling(5, min_periods=1).mean()
    daily["liquidity_ma10"] = daily["liquidity"].rolling(10, min_periods=1).mean()
    daily["liquidity_lag1"] = daily["liquidity"].shift(1)
    daily["liquidity_ma5_lag1"] = daily["liquidity_ma5"].shift(1)
    daily["liquidity_ma10_lag1"] = daily["liquidity_ma10"].shift(1)
    # 流动性动量: 流动性的变化速度
    daily["liq_chg_1d"] = daily["liquidity"].diff(1)       # 1日变化
    daily["liq_chg_3d"] = daily["liquidity"].diff(3)       # 3日变化
    daily["liq_chg_5d"] = daily["liquidity"].diff(5)       # 5日变化
    daily["liq_pct_chg_5d"] = daily["liquidity"].pct_change(5)  # 5日变化率
    daily["liq_pct_chg_10d"] = daily["liquidity"].pct_change(10)  # 10日变化率
    # lag-1 版本用于门控
    daily["liq_chg_3d_lag1"] = daily["liq_chg_3d"].shift(1)
    daily["liq_chg_5d_lag1"] = daily["liq_chg_5d"].shift(1)
    daily["liq_pct_chg_5d_lag1"] = daily["liq_pct_chg_5d"].shift(1)
    daily["liq_pct_chg_10d_lag1"] = daily["liq_pct_chg_10d"].shift(1)
    return daily


def prepare_backtest_inputs():
    print("[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    comp = load_index_components("20190101", "20260501")
    df_filtered = filter_stocks(df, comp)
    df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

    print("[3] 计算因子与基准策略收益...")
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

    return {
        "df": df,
        "comp": comp,
        "df_filtered": df_filtered,
        "factors": factors,
        "fwd": fwd,
        "normed": normed,
        "close_pivot": close_pivot,
        "all_dates_list": all_dates_list,
        "all_dates": all_dates,
        "rebal_dates": rebal_dates,
        "baseline_daily_rets": daily_rets.sort_index(),
    }


def build_analysis_frame(liquidity_daily, baseline_daily_rets):
    analysis = pd.DataFrame(index=liquidity_daily.index)
    analysis = analysis.join(liquidity_daily)
    analysis["strategy_ret"] = baseline_daily_rets.reindex(analysis.index)
    analysis = analysis.dropna(subset=["strategy_ret"]).copy()
    analysis["strategy_nav"] = series_nav(analysis["strategy_ret"])
    analysis["year"] = analysis.index.year
    analysis["rolling_corr_60"] = analysis["liquidity_lag1"].rolling(ROLLING_CORR_WINDOW).corr(analysis["strategy_ret"])
    return analysis


def bucket_analysis(analysis):
    pred = analysis.dropna(subset=["liquidity_lag1"]).copy()
    bucket_num = pd.qcut(pred["liquidity_lag1"].rank(method="first"), q=N_BUCKETS, labels=False) + 1
    pred["bucket_num"] = bucket_num.astype(int)
    pred["bucket"] = pred["bucket_num"].map({
        1: "Q1 最差流动性",
        2: "Q2 偏弱",
        3: "Q3 中性",
        4: "Q4 偏强",
        5: "Q5 最强流动性",
    })

    bucket_stats = pred.groupby("bucket_num").agg(
        流动性下限=("liquidity_lag1", "min"),
        流动性上限=("liquidity_lag1", "max"),
        平均策略日收益=("strategy_ret", "mean"),
        胜率=("strategy_ret", lambda s: (s > 0).mean()),
        样本数=("strategy_ret", "size"),
    )
    bucket_stats["分桶标签"] = bucket_stats.index.map({
        1: "Q1 最差流动性",
        2: "Q2 偏弱",
        3: "Q3 中性",
        4: "Q4 偏强",
        5: "Q5 最强流动性",
    })
    bucket_stats = bucket_stats[["分桶标签", "流动性下限", "流动性上限", "平均策略日收益", "胜率", "样本数"]]

    bucket_year = pred.groupby(["bucket", "year"])["strategy_ret"].mean().unstack()
    bucket_order = ["Q1 最差流动性", "Q2 偏弱", "Q3 中性", "Q4 偏强", "Q5 最强流动性"]
    bucket_year = bucket_year.reindex(bucket_order)
    return pred, bucket_stats, bucket_year


def conditional_analysis(analysis):
    pred = analysis.dropna(subset=["liquidity_lag1"]).copy()
    quantile_grid = [0.1, 0.2, 0.3, 0.4, 0.5]
    records = []
    for q in quantile_grid:
        thr = pred["liquidity_lag1"].quantile(q)
        sub = pred[pred["liquidity_lag1"] < thr]
        records.append({
            "阈值分位": f"P{int(q * 100)}",
            "流动性阈值": thr,
            "触发占比": len(sub) / len(pred) if len(pred) else np.nan,
            "平均策略日收益": sub["strategy_ret"].mean(),
            "胜率": (sub["strategy_ret"] > 0).mean() if len(sub) else np.nan,
            "样本数": len(sub),
        })
    return pd.DataFrame(records)


def scan_gating_rules(inputs, liquidity_daily):
    print("[4] 扫描流动性门控阈值...")
    liq_signal = liquidity_daily["liquidity_lag1"].reindex(pd.DatetimeIndex(inputs["all_dates_list"]))
    valid_signal = liq_signal.dropna()
    threshold_levels = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
    thresholds = [(f"P{int(q * 100)}", float(valid_signal.quantile(q))) for q in threshold_levels]

    baseline_daily = inputs["baseline_daily_rets"].sort_index()
    nav_curves = {"基准(不门控)": series_nav(baseline_daily)}
    weekly_baseline = aggregate_to_weekly(baseline_daily)
    base_metrics = calc_metrics(weekly_baseline)

    scan_rows = [{
        "方案": "基准(不门控)",
        "阈值标签": "-",
        "阈值": np.nan,
        "降仓仓位": 1.0,
        "累计收益": base_metrics["cum"],
        "年化收益": base_metrics["ann_ret"],
        "最大回撤": base_metrics["dd"],
        "夏普": base_metrics["sharpe"],
        "卡玛": base_metrics["calmar"],
        "胜率": base_metrics["win_rate"],
        "样本数": base_metrics["n"],
    }]
    yearly_detail = {"基准(不门控)": calc_yearly(weekly_baseline)}

    for label, threshold in thresholds:
        gated_daily, _ = build_style_gated_portfolio(
            inputs["normed"], inputs["fwd"], inputs["rebal_dates"], inputs["close_pivot"], inputs["all_dates_list"],
            liq_signal, gate_threshold=threshold, full_pos=1.0, reduced_pos=REDUCED_POS, cost_per_side=COST_PER_SIDE)
        gated_daily = gated_daily.sort_index()
        weekly = aggregate_to_weekly(gated_daily)
        metrics = calc_metrics(weekly)
        scheme_name = f"{label} / 阈值<{threshold:.3f} 降至{REDUCED_POS:.0%}"
        nav_curves[scheme_name] = series_nav(gated_daily)
        yearly_detail[scheme_name] = calc_yearly(weekly)
        scan_rows.append({
            "方案": scheme_name,
            "阈值标签": label,
            "阈值": threshold,
            "降仓仓位": REDUCED_POS,
            "累计收益": metrics["cum"],
            "年化收益": metrics["ann_ret"],
            "最大回撤": metrics["dd"],
            "夏普": metrics["sharpe"],
            "卡玛": metrics["calmar"],
            "胜率": metrics["win_rate"],
            "样本数": metrics["n"],
        })

    scan_df = pd.DataFrame(scan_rows)
    scan_df = scan_df.sort_values(["夏普", "累计收益"], ascending=False).reset_index(drop=True)

    plot_names = ["基准(不门控)"]
    best_candidates = [x for x in scan_df["方案"].tolist() if x != "基准(不门控)"][:4]
    plot_names.extend(best_candidates)
    plot_navs = {k: nav_curves[k] for k in plot_names if k in nav_curves}
    return scan_df, plot_navs, yearly_detail


def momentum_analysis(analysis):
    """分析流动性快速下降时策略表现"""
    pred = analysis.dropna(subset=["liq_chg_5d_lag1", "strategy_ret"]).copy()

    # 5日变化分桶
    pred["mom_bucket"] = pd.qcut(pred["liq_chg_5d_lag1"].rank(method="first"), q=5, labels=False) + 1
    mom_bucket_labels = {1: "Q1 快速下降", 2: "Q2 缓慢下降", 3: "Q3 平稳",
                         4: "Q4 缓慢上升", 5: "Q5 快速上升"}
    pred["mom_label"] = pred["mom_bucket"].map(mom_bucket_labels)

    mom_stats = pred.groupby("mom_bucket").agg(
        分桶标签=("mom_label", "first"),
        流动性5日变化均值=("liq_chg_5d_lag1", "mean"),
        平均策略日收益=("strategy_ret", "mean"),
        胜率=("strategy_ret", lambda s: (s > 0).mean()),
        样本数=("strategy_ret", "size"),
    )

    # 条件分析: 不同下降速度阈值
    records = []
    for pct_label, col in [("5日变化", "liq_chg_5d_lag1"), ("3日变化", "liq_chg_3d_lag1"),
                            ("5日变化率", "liq_pct_chg_5d_lag1"), ("10日变化率", "liq_pct_chg_10d_lag1")]:
        col_data = pred[col].dropna() if col in pred.columns else analysis[col].dropna()
        for q in [0.1, 0.2, 0.3]:
            thr = analysis[col].dropna().quantile(q) if col in analysis.columns else 0
            sub = pred[pred[col] < thr] if col in pred.columns else pd.DataFrame()
            if len(sub) > 10:
                records.append({
                    "指标": pct_label,
                    "分位": f"P{int(q*100)}",
                    "阈值": thr,
                    "触发占比": len(sub) / len(pred),
                    "平均策略日收益": sub["strategy_ret"].mean(),
                    "胜率": (sub["strategy_ret"] > 0).mean(),
                    "样本数": len(sub),
                })
    mom_cond_df = pd.DataFrame(records)

    # 按年度分析: 流动性快速下降 vs 其他
    pred["is_declining"] = pred["liq_chg_5d_lag1"] < pred["liq_chg_5d_lag1"].quantile(0.2)
    year_decline = pred.groupby(["year", "is_declining"])["strategy_ret"].mean().unstack()
    year_decline.columns = ["流动性正常/上升", "流动性快速下降(P20)"]

    return mom_stats, mom_cond_df, year_decline, pred


def scan_momentum_gating(inputs, liquidity_daily):
    """扫描流动性动量门控: 当流动性快速下降时降仓"""
    print("[4b] 扫描流动性动量门控...")
    baseline_daily = inputs["baseline_daily_rets"].sort_index()
    weekly_baseline = aggregate_to_weekly(baseline_daily)
    base_metrics = calc_metrics(weekly_baseline)

    results = []
    nav_curves = {"基准(不门控)": series_nav(baseline_daily)}

    # 扫描不同动量指标 × 阈值
    momentum_configs = [
        ("5日变化", "liq_chg_5d_lag1", [0.10, 0.15, 0.20, 0.25, 0.30]),
        ("5日变化率", "liq_pct_chg_5d_lag1", [0.10, 0.15, 0.20, 0.25, 0.30]),
        ("10日变化率", "liq_pct_chg_10d_lag1", [0.10, 0.15, 0.20, 0.25, 0.30]),
    ]

    for mom_name, col, quantiles in momentum_configs:
        signal_full = liquidity_daily[col].reindex(pd.DatetimeIndex(inputs["all_dates_list"]))
        valid = signal_full.dropna()
        if len(valid) < 100:
            continue
        for q in quantiles:
            thr = float(valid.quantile(q))
            # 当动量信号 < 阈值(快速下降) → 降仓
            gated_daily, _ = build_style_gated_portfolio(
                inputs["normed"], inputs["fwd"], inputs["rebal_dates"],
                inputs["close_pivot"], inputs["all_dates_list"],
                signal_full, gate_threshold=thr, full_pos=1.0,
                reduced_pos=REDUCED_POS, cost_per_side=COST_PER_SIDE)
            gated_daily = gated_daily.sort_index()
            weekly = aggregate_to_weekly(gated_daily)
            metrics = calc_metrics(weekly)
            scheme = f"{mom_name} P{int(q*100)}"
            results.append({
                "方案": scheme,
                "动量指标": mom_name,
                "分位": f"P{int(q*100)}",
                "阈值": thr,
                "累计收益": metrics["cum"],
                "年化收益": metrics["ann_ret"],
                "最大回撤": metrics["dd"],
                "夏普": metrics["sharpe"],
                "卡玛": metrics["calmar"],
                "胜率": metrics["win_rate"],
            })
            nav_curves[scheme] = series_nav(gated_daily)

    mom_scan_df = pd.DataFrame(results).sort_values("夏普", ascending=False).reset_index(drop=True)

    # 选择最佳几条净值曲线
    plot_names = ["基准(不门控)"]
    if len(mom_scan_df) > 0:
        plot_names.extend(mom_scan_df.head(4)["方案"].tolist())
    plot_navs = {k: nav_curves[k] for k in plot_names if k in nav_curves}

    # 组合门控: 阈值 + 动量双条件
    print("[4c] 组合门控: 低流动性 OR 快速下降...")
    combo_results = []
    liq_level_signal = liquidity_daily["liquidity_lag1"].reindex(pd.DatetimeIndex(inputs["all_dates_list"]))
    liq_mom_signal = liquidity_daily["liq_chg_5d_lag1"].reindex(pd.DatetimeIndex(inputs["all_dates_list"]))

    level_q_vals = [(0.3, float(liq_level_signal.dropna().quantile(0.3)))]
    mom_q_vals = [(0.2, float(liq_mom_signal.dropna().quantile(0.2))),
                  (0.25, float(liq_mom_signal.dropna().quantile(0.25)))]

    for lq, lv in level_q_vals:
        for mq, mv in mom_q_vals:
            # 组合信号: 当流动性低 OR 流动性快速下降 → 降仓
            combo_signal = pd.Series(np.nan, index=pd.DatetimeIndex(inputs["all_dates_list"]))
            for d in inputs["all_dates_list"]:
                ll = liq_level_signal.get(d, np.nan)
                mm = liq_mom_signal.get(d, np.nan)
                if pd.notna(ll) and pd.notna(mm):
                    # 信号值: 如果满足降仓条件 → 设为低于0 (会触发gate_threshold=0)
                    if ll < lv or mm < mv:
                        combo_signal[d] = -1.0
                    else:
                        combo_signal[d] = 1.0

            gated_daily, log = build_style_gated_portfolio(
                inputs["normed"], inputs["fwd"], inputs["rebal_dates"],
                inputs["close_pivot"], inputs["all_dates_list"],
                combo_signal, gate_threshold=0.0, full_pos=1.0,
                reduced_pos=REDUCED_POS, cost_per_side=COST_PER_SIDE)
            gated_daily = gated_daily.sort_index()
            weekly = aggregate_to_weekly(gated_daily)
            metrics = calc_metrics(weekly)
            low_pct = sum(1 for l in log if l["position"] < 1.0) / len(log) if log else 0
            scheme = f"组合: 流动性<P{int(lq*100)} OR 动量<P{int(mq*100)}"
            combo_results.append({
                "方案": scheme,
                "累计收益": metrics["cum"],
                "年化收益": metrics["ann_ret"],
                "最大回撤": metrics["dd"],
                "夏普": metrics["sharpe"],
                "卡玛": metrics["calmar"],
                "降仓占比": low_pct,
            })
            nav_curves[scheme] = series_nav(gated_daily)
            plot_navs[scheme] = nav_curves[scheme]

    combo_df = pd.DataFrame(combo_results).sort_values("夏普", ascending=False).reset_index(drop=True)
    return mom_scan_df, plot_navs, combo_df


def plot_momentum_bucket(mom_stats):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(10, 5))
    x = mom_stats["分桶标签"].tolist()
    y = mom_stats["平均策略日收益"].values * 100
    colors = ["#c62828" if v < 0 else "#1a237e" for v in y]
    ax.bar(range(len(x)), y, color=colors, alpha=0.9)
    ax.set_xticks(range(len(x)))
    ax.set_xticklabels(x, fontsize=10)
    ax.axhline(0, color="#666", linewidth=1)
    ax.set_ylabel("平均策略日收益 (%)")
    ax.set_title("流动性动量(5日变化)分桶 → 策略收益")
    ax.grid(axis="y", alpha=0.25)
    for i, v in enumerate(y):
        ax.text(i, v + (0.005 if v >= 0 else -0.015), f"{v:.3f}%", ha="center",
                va="bottom" if v >= 0 else "top", fontsize=10)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_momentum_gating_navs(plot_navs):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 6))
    palette = ["#1a237e", "#c62828", "#2e7d32", "#ff6f00", "#6a1b9a", "#00897b", "#d84315"]
    for i, (name, nav) in enumerate(plot_navs.items()):
        lw = 2.5 if "基准" in name else 1.5
        ls = "--" if "基准" in name else "-"
        ax.plot(nav.index, nav.values, linewidth=lw, linestyle=ls,
                color=palette[i % len(palette)], label=name)
    ax.axhline(1.0, color="#999", linewidth=1)
    ax.set_title("流动性动量门控 — 净值对比")
    ax.set_ylabel("净值")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_momentum_timeseries(analysis):
    """流动性动量时序图"""
    plt = _init_mpl()
    fig, axes = plt.subplots(2, 1, figsize=(14, 8), gridspec_kw={"height_ratios": [1, 1]})

    ax1 = axes[0]
    ax1.plot(analysis.index, analysis["liquidity"], color="#1a237e", linewidth=1.2, alpha=0.7, label="流动性")
    ax1.plot(analysis.index, analysis["liquidity_ma5"], color="#3949ab", linewidth=1.5, label="MA5")
    ax1.set_ylabel("流动性")
    ax1.set_title("流动性水平 & 5日变化")
    ax1.legend(loc="upper left", fontsize=9)
    ax1.grid(True, alpha=0.25)

    ax2 = axes[1]
    chg = analysis["liq_chg_5d"].dropna()
    ax2.fill_between(chg.index, chg.values, 0,
                     where=chg.values >= 0, alpha=0.4, color="#2e7d32", label="流动性上升")
    ax2.fill_between(chg.index, chg.values, 0,
                     where=chg.values < 0, alpha=0.4, color="#c62828", label="流动性下降")
    ax2.axhline(0, color="#666", linewidth=1)
    # 标记P20阈值
    p20 = chg.quantile(0.2)
    ax2.axhline(p20, color="#c62828", linewidth=1.5, linestyle="--", label=f"P20阈值={p20:.3f}")
    ax2.set_ylabel("5日变化量")
    ax2.set_title("流动性5日动量 (快速下降 = 红色区域)")
    ax2.legend(loc="upper left", fontsize=9)
    ax2.grid(True, alpha=0.25)

    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_time_series(analysis):
    plt = _init_mpl()
    fig, ax1 = plt.subplots(figsize=(14, 6))
    ax1.plot(analysis.index, analysis["liquidity"], color="#1a237e", linewidth=1.6, label="流动性中位数")
    ax1.plot(analysis.index, analysis["liquidity_ma5"], color="#3949ab", linewidth=1.2, linestyle="--", label="MA5")
    ax1.plot(analysis.index, analysis["liquidity_ma10"], color="#7986cb", linewidth=1.2, linestyle=":", label="MA10")
    ax1.set_ylabel("流动性 = vol / MA20(vol)", color="#1a237e")
    ax1.tick_params(axis="y", labelcolor="#1a237e")
    ax1.grid(True, alpha=0.25)

    ax2 = ax1.twinx()
    ax2.plot(analysis.index, analysis["strategy_nav"], color="#00897b", linewidth=1.8, label="策略净值")
    ax2.set_ylabel("策略净值", color="#00897b")
    ax2.tick_params(axis="y", labelcolor="#00897b")

    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="upper left", ncol=4, fontsize=10)
    ax1.set_title("微盘流动性指标与策略净值")
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_bucket_bar(bucket_stats):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(10, 5))
    x = bucket_stats["分桶标签"]
    y = bucket_stats["平均策略日收益"] * 100
    colors = ["#c62828" if v < 0 else "#1a237e" for v in y]
    ax.bar(x, y, color=colors, alpha=0.9)
    ax.axhline(0, color="#666", linewidth=1)
    ax.set_ylabel("平均策略日收益 (%)")
    ax.set_title("不同流动性分桶下的策略平均收益")
    ax.grid(axis="y", alpha=0.25)
    for i, v in enumerate(y):
        ax.text(i, v + (0.01 if v >= 0 else -0.03), f"{v:.3f}%", ha="center", va="bottom" if v >= 0 else "top", fontsize=10)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_scatter(analysis):
    plt = _init_mpl()
    pred = analysis.dropna(subset=["liquidity_lag1", "strategy_ret"]).copy()
    fig, ax = plt.subplots(figsize=(8.5, 6))
    ax.scatter(pred["liquidity_lag1"], pred["strategy_ret"] * 100, s=12, alpha=0.35, color="#3949ab", edgecolors="none")
    if len(pred) >= 20:
        x = pred["liquidity_lag1"].values
        y = (pred["strategy_ret"] * 100).values
        k, b = np.polyfit(x, y, 1)
        xs = np.linspace(np.nanmin(x), np.nanmax(x), 200)
        ax.plot(xs, k * xs + b, color="#c62828", linewidth=2, label=f"线性拟合 slope={k:.3f}")
        ax.legend(loc="upper right")
    ax.set_xlabel("前一日流动性指标")
    ax.set_ylabel("当日策略收益 (%)")
    ax.set_title("流动性 vs 下一期策略收益（使用 lag1 避免前视）")
    ax.grid(True, alpha=0.25)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_bucket_year_heatmap(bucket_year):
    plt = _init_mpl()
    data = bucket_year.copy() * 100
    fig, ax = plt.subplots(figsize=(12, 4.8))
    vals = data.values
    vmax = np.nanmax(np.abs(vals)) if np.isfinite(vals).any() else 1.0
    im = ax.imshow(vals, aspect="auto", cmap="RdYlGn", vmin=-vmax, vmax=vmax)
    ax.set_xticks(np.arange(len(data.columns)))
    ax.set_xticklabels(data.columns)
    ax.set_yticks(np.arange(len(data.index)))
    ax.set_yticklabels(data.index)
    ax.set_title("流动性分桶 × 年度平均策略日收益")
    for i in range(data.shape[0]):
        for j in range(data.shape[1]):
            val = data.iloc[i, j]
            txt = "-" if pd.isna(val) else f"{val:.2f}%"
            ax.text(j, i, txt, ha="center", va="center", color="black", fontsize=9)
    fig.colorbar(im, ax=ax, shrink=0.9, label="平均策略日收益 (%)")
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_gating_navs(plot_navs):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 6))
    palette = ["#1a237e", "#283593", "#3949ab", "#5c6bc0", "#00897b"]
    for i, (name, nav) in enumerate(plot_navs.items()):
        ax.plot(nav.index, nav.values, linewidth=2 if i == 0 else 1.6, color=palette[i % len(palette)], label=name)
    ax.axhline(1.0, color="#999", linewidth=1)
    ax.set_title("流动性门控回测净值曲线")
    ax.set_ylabel("净值")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def plot_rolling_corr(analysis):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 3.8))
    ax.plot(analysis.index, analysis["rolling_corr_60"], color="#6a1b9a", linewidth=1.4)
    ax.axhline(0, color="#777", linewidth=1)
    ax.set_title(f"{ROLLING_CORR_WINDOW}日滚动相关：流动性(lag1) vs 策略收益")
    ax.set_ylabel("相关系数")
    ax.grid(True, alpha=0.25)
    fig.tight_layout()
    img = fig_to_base64(fig)
    plt.close(fig)
    return img


def build_summary_cards(analysis, liquidity_daily, scan_df):
    best_row = scan_df.iloc[0]
    cards = [
        ("样本区间", f"{analysis.index.min():%Y-%m-%d} ~ {analysis.index.max():%Y-%m-%d}", ""),
        ("日度样本数", f"{len(analysis):,}", ""),
        ("流动性均值", num_text(liquidity_daily['liquidity'].mean()), ""),
        ("流动性P20", num_text(liquidity_daily['liquidity'].quantile(0.2)), ""),
        ("滚动相关均值", num_text(analysis['rolling_corr_60'].mean()), signed_class(analysis['rolling_corr_60'].mean())),
        ("最佳门控方案", best_row['阈值标签'] if best_row['方案'] != '基准(不门控)' else '基准', ""),
        ("最佳方案夏普", num_text(best_row['夏普']), signed_class(best_row['夏普'])),
        ("最佳方案累计收益", pct_text(best_row['累计收益']), signed_class(best_row['累计收益'])),
    ]
    html = ['<div class="cards">']
    for label, value, cls in cards:
        html.append(f'<div class="card"><div class="label">{label}</div><div class="value {cls}">{value}</div></div>')
    html.append("</div>")
    return "".join(html)


def generate_html_report(output_path, analysis, bucket_stats, cond_df, bucket_year, scan_df,
                         timeseries_img, bucket_img, scatter_img, heatmap_img, gating_img,
                         rolling_corr_img,
                         mom_stats=None, mom_cond_df=None, year_decline=None,
                         mom_scan_df=None, combo_df=None,
                         mom_bucket_img=None, mom_gating_img=None, mom_ts_img=None):
    bucket_show = bucket_stats.copy()
    bucket_show.index = bucket_show["分桶标签"]
    bucket_show = bucket_show.drop(columns=["分桶标签"])

    cond_show = cond_df.copy().set_index("阈值分位")
    gating_show = scan_df.copy().set_index("方案")
    gating_show = gating_show[["阈值标签", "阈值", "降仓仓位", "累计收益", "年化收益", "最大回撤", "夏普", "卡玛", "胜率", "样本数"]]

    rolling_stats = pd.DataFrame([
        {
            "指标": f"{ROLLING_CORR_WINDOW}日滚动相关",
            "均值": analysis["rolling_corr_60"].mean(),
            "最新值": analysis["rolling_corr_60"].dropna().iloc[-1] if analysis["rolling_corr_60"].dropna().shape[0] else np.nan,
            "最小值": analysis["rolling_corr_60"].min(),
            "最大值": analysis["rolling_corr_60"].max(),
        }
    ]).set_index("指标")

    # 动量展示数据
    mom_stats_show = mom_stats.copy() if mom_stats is not None else pd.DataFrame()
    if not mom_stats_show.empty:
        mom_stats_show.index = mom_stats_show["分桶标签"]
        mom_stats_show = mom_stats_show.drop(columns=["分桶标签"])
    mom_cond_show = mom_cond_df.copy().set_index(mom_cond_df.columns[0]) if mom_cond_df is not None and not mom_cond_df.empty else pd.DataFrame()
    year_decline_show = year_decline.copy() if year_decline is not None else pd.DataFrame()
    mom_scan_show = mom_scan_df.copy().set_index("方案") if mom_scan_df is not None and not mom_scan_df.empty else pd.DataFrame()
    if not mom_scan_show.empty:
        mom_scan_show = mom_scan_show[["动量指标", "分位", "阈值", "累计收益", "年化收益", "最大回撤", "夏普", "卡玛", "胜率"]].head(15)
    combo_show = combo_df.copy().set_index("方案") if combo_df is not None and not combo_df.empty else pd.DataFrame()

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>📊 市场环境指标分析 — 微盘流动性</title>
<style>
:root {{
    --navy: #1a237e;
    --navy2: #283593;
    --navy3: #5c6bc0;
    --bg: #f4f6fb;
    --card: #ffffff;
    --text: #1f2937;
    --muted: #6b7280;
    --border: #d7def5;
    --pos: #1b5e20;
    --neg: #c62828;
    --teal: #00897b;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; padding: 0; background: var(--bg); color: var(--text); font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif; }}
.container {{ max-width: 1450px; margin: 0 auto; padding: 24px; }}
.hero {{ background: linear-gradient(135deg, var(--navy), var(--navy2)); color: white; border-radius: 16px; padding: 28px 32px; box-shadow: 0 10px 28px rgba(26,35,126,0.2); }}
h1 {{ margin: 0 0 8px; font-size: 34px; }}
.subtitle {{ color: rgba(255,255,255,0.88); font-size: 15px; line-height: 1.7; }}
.note {{ margin-top: 18px; background: rgba(255,255,255,0.12); border-left: 4px solid #c5cae9; padding: 14px 16px; border-radius: 8px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 14px; margin: 22px 0; }}
.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; box-shadow: 0 4px 12px rgba(26,35,126,0.05); }}
.card .label {{ color: var(--muted); font-size: 12px; letter-spacing: .4px; text-transform: uppercase; }}
.card .value {{ margin-top: 8px; font-size: 24px; font-weight: 700; color: var(--navy); }}
.section {{ background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 22px; margin: 22px 0; box-shadow: 0 4px 12px rgba(26,35,126,0.05); }}
h2 {{ color: var(--navy); margin: 0 0 12px; font-size: 24px; border-left: 5px solid var(--navy); padding-left: 12px; }}
h3 {{ color: var(--navy2); margin: 16px 0 10px; font-size: 18px; }}
p {{ line-height: 1.75; }}
.grid-2 {{ display: grid; grid-template-columns: 1.35fr 1fr; gap: 18px; }}
.chart {{ background: #fff; border-radius: 12px; padding: 8px; border: 1px solid #e8ecfb; }}
.chart img {{ width: 100%; display: block; border-radius: 10px; }}
table {{ width: 100%; border-collapse: collapse; margin: 10px 0 18px; overflow: hidden; border-radius: 12px; }}
th, td {{ border: 1px solid #e4e9fb; padding: 10px 12px; font-size: 13px; }}
th {{ background: var(--navy); color: white; text-align: center; }}
td {{ background: #fff; }}
tr:nth-child(even) td {{ background: #f8faff; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
.pos {{ color: var(--pos); font-weight: 700; }}
.neg {{ color: var(--neg); font-weight: 700; }}
.footer {{ color: var(--muted); text-align: center; font-size: 12px; padding: 20px 0 30px; }}
.small {{ color: var(--muted); font-size: 13px; }}
@media (max-width: 1100px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<div class="container">
    <div class="hero">
        <h1>📊 市场环境指标分析 — 微盘流动性</h1>
        <div class="subtitle">研究对象：中证1000成分中 20-100 亿市值区间的微盘股票。<br>
        指标定义：个股流动性 = 当日成交量 / 20日均量；市场级指标取截面中位数，并计算 MA5 / MA10。<br>
        策略基准：每 5 天调仓、选 10 只小盘股、多因子评分，回测收益使用 <code>build_style_gated_portfolio</code> 且不启用门控。</div>
        <div class="note"><strong>避免前视：</strong>所有条件分析、滚动相关、散点图与门控测试均使用 <strong>liquidity_lag1</strong>（前一交易日流动性）预测/控制当日策略收益。</div>
    </div>

    {build_summary_cards(analysis, analysis[["liquidity"]], scan_df)}

    <div class="section">
        <h2>一、核心结论概览</h2>
        <p>若流动性指标明显下滑，通常代表微盘环境变差、交易拥挤度提升或资金承接减弱。下方分别从分桶收益、极低流动性条件、滚动相关与门控回测几个角度验证这一关系。</p>
        {metric_table_html(rolling_stats, float_cols=["均值", "最新值", "最小值", "最大值"], index_name="指标")}
    </div>

    <div class="section">
        <h2>二、时间序列观察</h2>
        <div class="chart"><img src="data:image/png;base64,{timeseries_img}" alt="时间序列"></div>
        <p class="small">左轴为流动性中位数及其 MA5 / MA10，右轴为策略净值。可直观看到流动性收缩阶段与策略表现承压阶段是否同步出现。</p>
    </div>

    <div class="section">
        <h2>三、分桶与条件收益分析</h2>
        <div class="grid-2">
            <div>
                <div class="chart"><img src="data:image/png;base64,{bucket_img}" alt="分桶柱状图"></div>
            </div>
            <div>
                <div class="chart"><img src="data:image/png;base64,{scatter_img}" alt="散点图"></div>
            </div>
        </div>
        {metric_table_html(bucket_show, pct_cols=["平均策略日收益", "胜率"], float_cols=["流动性下限", "流动性上限"], index_name="流动性分桶")}
        {metric_table_html(cond_show, pct_cols=["触发占比", "平均策略日收益", "胜率"], float_cols=["流动性阈值"], index_name="阈值分位")}
    </div>

    <div class="section">
        <h2>四、年度异质性</h2>
        <div class="chart"><img src="data:image/png;base64,{heatmap_img}" alt="年度热力图"></div>
        {heatmap_table_html(bucket_year, "流动性分桶 × 年度平均策略日收益表")}
    </div>

    <div class="section">
        <h2>五、滚动相关</h2>
        <div class="chart"><img src="data:image/png;base64,{rolling_corr_img}" alt="滚动相关"></div>
        <p class="small">滚动窗口 = {ROLLING_CORR_WINDOW} 个交易日。若相关系数持续为正，说明流动性提升往往对应更好的策略环境；若阶段性转负，则可能存在风格切换或极端事件扰动。</p>
    </div>

    <div class="section">
        <h2>六、流动性门控回测</h2>
        <p>测试规则：若 <code>liquidity_lag1 &lt; threshold</code>，则将仓位从 100% 降至 {REDUCED_POS:.0%}；否则维持满仓。阈值在历史分位点上扫描。</p>
        <div class="chart"><img src="data:image/png;base64,{gating_img}" alt="门控净值"></div>
        {metric_table_html(gating_show, pct_cols=["累计收益", "年化收益", "最大回撤", "胜率", "降仓仓位"], float_cols=["阈值", "夏普", "卡玛"], index_name="方案")}
    </div>

    <div class="section">
        <h2>七、流动性动量分析 — 快速下降预警</h2>
        <p>除了流动性绝对水平，流动性的<strong>变化速度</strong>也很重要。当流动性快速下降时，往往意味着市场环境即将恶化。</p>
        <div class="chart"><img src="data:image/png;base64,{mom_ts_img}" alt="动量时序"></div>
        <p class="small">上图为流动性水平及MA5；下图为5日动量(变化量)，红色区域为流动性快速下降期。</p>
    </div>

    <div class="section">
        <h2>八、动量分桶收益分析</h2>
        <div class="chart"><img src="data:image/png;base64,{mom_bucket_img}" alt="动量分桶"></div>
        {metric_table_html(mom_stats_show, pct_cols=["平均策略日收益", "胜率"], float_cols=["流动性5日变化均值"], index_name="动量分桶")}
        <p class="small">Q1=流动性快速下降（5日变化最负），Q5=流动性快速上升。观察策略收益在不同动量桶中的差异。</p>
    </div>

    <div class="section">
        <h2>九、动量条件分析</h2>
        <p>当不同动量指标低于特定分位时，策略平均收益如何？</p>
        {metric_table_html(mom_cond_show, pct_cols=["触发占比", "平均策略日收益", "胜率"], float_cols=["阈值"], index_name="条件")}
    </div>

    <div class="section">
        <h2>十、流动性快速下降 vs 正常 — 年度对比</h2>
        {metric_table_html(year_decline_show, pct_cols=list(year_decline_show.columns), index_name="年份")}
        <p class="small">对比流动性5日变化低于P20(快速下降)时策略收益 vs 其他时段。</p>
    </div>

    <div class="section">
        <h2>十一、动量门控回测</h2>
        <p>测试规则：若流动性动量(5日/10日变化率) lag1 低于阈值(快速下降) → 降仓至 {REDUCED_POS:.0%}。</p>
        <div class="chart"><img src="data:image/png;base64,{mom_gating_img}" alt="动量门控净值"></div>
        {metric_table_html(mom_scan_show, pct_cols=["累计收益", "年化收益", "最大回撤", "胜率"], float_cols=["阈值", "夏普", "卡玛"], index_name="方案")}
    </div>

    <div class="section">
        <h2>十二、组合门控 — 低流动性 OR 快速下降</h2>
        <p>组合规则：当流动性水平低于P30 <strong>或</strong> 流动性5日动量低于P20/P25 → 降仓。双重保护。</p>
        {metric_table_html(combo_show, pct_cols=["累计收益", "年化收益", "最大回撤", "降仓占比"], float_cols=["夏普", "卡玛"], index_name="方案")}
    </div>

    <div class="section">
        <h2>十三、研究设定</h2>
        <table>
            <tr><th>项目</th><th>说明</th></tr>
            <tr><td>股票池</td><td>中证1000成分股，市值过滤 20-100 亿</td></tr>
            <tr><td>样本区间</td><td>{analysis.index.min():%Y-%m-%d} ~ {analysis.index.max():%Y-%m-%d}</td></tr>
            <tr><td>调仓频率</td><td>每 {IC_LAG} 个交易日</td></tr>
            <tr><td>持股数量</td><td>{SELECT_N} 只</td></tr>
            <tr><td>小盘预筛</td><td>small_cap Top {TOP_PCT:.0%}</td></tr>
            <tr><td>打分因子</td><td>{', '.join(SCORING_FACTORS)}</td></tr>
            <tr><td>交易成本</td><td>单边 {COST_PER_SIDE:.2%}</td></tr>
            <tr><td>门控扫描</td><td>P10 ~ P70 阈值，触发后仓位降至 {REDUCED_POS:.0%}</td></tr>
        </table>
    </div>

    <div class="footer">生成时间：{datetime.now():%Y-%m-%d %H:%M:%S} ｜ 文件：{os.path.basename(output_path)}</div>
</div>
</body>
</html>
"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def main():
    inputs = prepare_backtest_inputs()
    liquidity_daily = compute_liquidity_indicator(inputs["df_filtered"])
    analysis = build_analysis_frame(liquidity_daily, inputs["baseline_daily_rets"])
    pred, bucket_stats, bucket_year = bucket_analysis(analysis)
    cond_df = conditional_analysis(analysis)
    scan_df, plot_navs_level, yearly_detail = scan_gating_rules(inputs, liquidity_daily)

    # 流动性动量分析
    mom_stats, mom_cond_df, year_decline, _ = momentum_analysis(analysis)
    mom_scan_df, plot_navs_mom, combo_df = scan_momentum_gating(inputs, liquidity_daily)

    print("[5] 生成图表...")
    timeseries_img = plot_time_series(analysis)
    bucket_img = plot_bucket_bar(bucket_stats)
    scatter_img = plot_scatter(analysis)
    heatmap_img = plot_bucket_year_heatmap(bucket_year)
    gating_img = plot_gating_navs(plot_navs_level)
    rolling_corr_img = plot_rolling_corr(analysis)
    # 动量图表
    mom_bucket_img = plot_momentum_bucket(mom_stats)
    mom_gating_img = plot_momentum_gating_navs(plot_navs_mom)
    mom_ts_img = plot_momentum_timeseries(analysis)

    output_path = os.path.join(os.path.dirname(__file__), REPORT_NAME)
    print("[6] 生成HTML报告...")
    generate_html_report(output_path, analysis, bucket_stats, cond_df, bucket_year, scan_df,
                         timeseries_img, bucket_img, scatter_img, heatmap_img, gating_img,
                         rolling_corr_img,
                         mom_stats, mom_cond_df, year_decline, mom_scan_df, combo_df,
                         mom_bucket_img, mom_gating_img, mom_ts_img)
    print(f"[完成] 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
