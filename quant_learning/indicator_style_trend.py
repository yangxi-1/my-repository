import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import io
import base64
import numpy as np
import pandas as pd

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
REDUCED_POS = 0.30
GATING_MAS = [20, 40, 60, 120]
REPORT_PATH = os.path.join(os.path.dirname(__file__), "report_indicator_style_trend.html")


def fig_to_b64(fig, plt):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def fmt_pct(v, digits=1):
    if pd.isna(v):
        return "-"
    return f"{v:+.{digits}%}"


def fmt_num(v, digits=2):
    if pd.isna(v):
        return "-"
    return f"{v:.{digits}f}"


def val_cls(v):
    if pd.isna(v):
        return "neutral"
    if v > 0:
        return "pos"
    if v < 0:
        return "neg"
    return "neutral"


def to_table_html(df, formatters=None, class_rules=None, index_name=None):
    formatters = formatters or {}
    class_rules = class_rules or {}
    headers = []
    if index_name is not None:
        headers.append(f"<th>{index_name}</th>")
    headers.extend(f"<th>{col}</th>" for col in df.columns)
    rows = ["<table><thead><tr>", *headers, "</tr></thead><tbody>"]
    for idx, row in df.iterrows():
        rows.append("<tr>")
        if index_name is not None:
            rows.append(f"<td><strong>{idx}</strong></td>")
        for col in df.columns:
            val = row[col]
            formatter = formatters.get(col, lambda x: "-" if pd.isna(x) else str(x))
            cls = ""
            if col in class_rules:
                cls_name = class_rules[col](val)
                cls = f' class="{cls_name}"' if cls_name else ""
            rows.append(f"<td{cls}>{formatter(val)}</td>")
        rows.append("</tr>")
    rows.append("</tbody></table>")
    return "\n".join(rows)


def load_data():
    print("[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df[df["trade_date"] <= ANALYSIS_END]
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)

    comp = load_index_components("20190101", "20260501")
    comp = {k: v for k, v in comp.items() if k <= ANALYSIS_END}

    df_filtered = filter_stocks(df, comp)
    df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

    df_all_clean = filter_stocks(df.copy(), {})
    print(f"  全市场清洗后样本: {len(df_all_clean):,} 行")
    print(f"  小盘风格样本: {len(df_filtered):,} 行")
    return df, df_filtered, df_all_clean, comp


def compute_smallcap_index(df_filtered):
    print("[2] 计算小盘风格指数...")
    data = df_filtered[["ts_code", "trade_date", "close"]].copy()
    data = data.sort_values(["ts_code", "trade_date"])
    data["stock_ret"] = data.groupby("ts_code")["close"].pct_change()

    daily = data.groupby("trade_date").agg(
        small_ret=("stock_ret", "mean"),
        stock_count=("stock_ret", lambda x: x.notna().sum())
    ).sort_index()
    daily["small_ret"] = daily["small_ret"].fillna(0.0)
    daily["small_index"] = (1 + daily["small_ret"]).cumprod()

    for win in GATING_MAS:
        daily[f"ma{win}"] = daily["small_index"].rolling(win, min_periods=max(5, win // 2)).mean()
    daily["above_ma20"] = daily["small_index"] > daily["ma20"]
    daily["above_ma60"] = daily["small_index"] > daily["ma60"]
    daily["above_ma120"] = daily["small_index"] > daily["ma120"]
    daily["golden_cross"] = daily["ma20"] > daily["ma60"]
    return daily


def compute_rs_series(df_all_clean, style_df):
    print("[3] 计算大小盘相对强弱(RS)...")
    data = df_all_clean[["ts_code", "trade_date", "close", "total_mv"]].dropna(subset=["close", "total_mv"]).copy()
    data = data.sort_values(["ts_code", "trade_date"])
    data["large_ret_src"] = data.groupby("ts_code")["close"].pct_change()

    def top300_mean_ret(grp):
        grp = grp.dropna(subset=["large_ret_src", "total_mv"])
        if len(grp) < 50:
            return np.nan
        return grp.nlargest(300, "total_mv")["large_ret_src"].mean()

    large = data.groupby("trade_date").apply(top300_mean_ret).rename("large_ret").sort_index()
    rs = style_df.join(large, how="left")
    rs["large_ret"] = rs["large_ret"].fillna(0.0)
    rs["large_index"] = (1 + rs["large_ret"]).cumprod()
    rs["rs_line"] = rs["small_index"] / rs["large_index"]
    for win in [20, 60, 120]:
        rs[f"rs_ma{win}"] = rs["rs_line"].rolling(win, min_periods=max(5, win // 2)).mean()
    return rs


def prepare_backtest_inputs(df_filtered):
    print("[4] 计算因子并准备回测对象...")
    factors = compute_all_factors(df_filtered)
    fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}
    close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]
    return {
        "factors": factors,
        "fwd": fwd,
        "normed": normed,
        "close_pivot": close_pivot,
        "all_dates_list": all_dates_list,
        "all_dates": all_dates,
        "rebal_dates": rebal_dates,
    }


def run_portfolio(bt_inputs, signal, gate_threshold, full_pos=1.0, reduced_pos=REDUCED_POS):
    daily_rets, log = build_style_gated_portfolio(
        bt_inputs["normed"], bt_inputs["fwd"], bt_inputs["rebal_dates"],
        bt_inputs["close_pivot"], bt_inputs["all_dates_list"],
        signal, gate_threshold=gate_threshold, full_pos=full_pos, reduced_pos=reduced_pos,
    )
    daily_rets = daily_rets.sort_index()
    weekly = aggregate_to_weekly(daily_rets)
    metrics = calc_metrics(weekly) if len(weekly) else None
    yearly = calc_yearly(weekly) if len(weekly) else {}
    low_days = sum(1 for l in log if l["position"] < 1.0)
    low_pct = low_days / len(log) if log else 0.0
    return {
        "daily": daily_rets,
        "weekly": weekly,
        "metrics": metrics,
        "yearly": yearly,
        "log": log,
        "low_pct": low_pct,
    }


def build_analysis_frames(style_df, base_daily):
    aligned = pd.DataFrame({"strategy_ret": base_daily}).join(
        style_df[["small_index", "rs_line", "ma20", "ma40", "ma60", "ma120", "rs_ma20", "rs_ma60", "golden_cross"]],
        how="left"
    )
    for win in [20, 60, 120]:
        aligned[f"lag_above_ma{win}"] = aligned["small_index"].shift(1) > aligned[f"ma{win}"].shift(1)
    aligned["quadrant"] = np.select(
        [
            aligned["lag_above_ma20"] & aligned["lag_above_ma60"],
            aligned["lag_above_ma20"] & (~aligned["lag_above_ma60"]),
            (~aligned["lag_above_ma20"]) & aligned["lag_above_ma60"],
            (~aligned["lag_above_ma20"]) & (~aligned["lag_above_ma60"]),
        ],
        ["MA20上方 × MA60上方", "MA20上方 × MA60下方", "MA20下方 × MA60上方", "MA20下方 × MA60下方"],
        default="",
    )
    aligned.loc[aligned["quadrant"] == "", "quadrant"] = np.nan
    aligned["year"] = aligned.index.year
    return aligned


def conditional_analysis(aligned):
    rows = []
    for win in [20, 60, 120]:
        flag_col = f"lag_above_ma{win}"
        for label, flag in [("高于均线", True), ("低于均线", False)]:
            sub = aligned.loc[aligned[flag_col] == flag, "strategy_ret"].dropna()
            if len(sub) == 0:
                continue
            nav = (1 + sub).cumprod()
            dd = (nav / nav.cummax() - 1).min()
            rows.append({
                "均线": f"MA{win}",
                "状态": label,
                "样本天数": len(sub),
                "日均收益": sub.mean(),
                "年化收益": sub.mean() * 252,
                "波动率": sub.std() * np.sqrt(252),
                "胜率": (sub > 0).mean(),
                "累计收益": nav.iloc[-1] - 1,
                "最大回撤": dd,
            })
    return pd.DataFrame(rows)


def grid_analysis(aligned):
    ordered_cols = ["MA20上方 × MA60上方", "MA20上方 × MA60下方", "MA20下方 × MA60上方", "MA20下方 × MA60下方"]
    grid_year = aligned.dropna(subset=["quadrant", "strategy_ret"]).groupby(["year", "quadrant"])["strategy_ret"].mean().unstack()
    grid_year = grid_year.reindex(columns=ordered_cols) * 252

    summary = aligned.dropna(subset=["quadrant", "strategy_ret"]).groupby("quadrant")["strategy_ret"].agg(["count", "mean", "std"])
    summary = summary.reindex(ordered_cols)
    summary["年化收益"] = summary["mean"] * 252
    summary["年化波动"] = summary["std"] * np.sqrt(252)
    return grid_year, summary


def gating_scan(bt_inputs, style_df):
    print("[5] 扫描基于均线的门控规则...")
    results = {}
    dummy_signal = pd.Series(1.0, index=pd.DatetimeIndex(bt_inputs["all_dates_list"]))
    results["基准(不门控)"] = run_portfolio(bt_inputs, dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)

    for win in GATING_MAS:
        signal = (style_df["small_index"] - style_df[f"ma{win}"]).shift(1)
        signal = signal.reindex(pd.DatetimeIndex(bt_inputs["all_dates_list"]))
        name = f"MA{win}跌破降至30%"
        results[name] = run_portfolio(bt_inputs, signal, gate_threshold=0.0, full_pos=1.0, reduced_pos=REDUCED_POS)
        m = results[name]["metrics"]
        if m is not None:
            print(f"  {name:<16s}: Sharpe={m['sharpe']:+.2f} 累计={m['cum']:+.0%} 回撤={m['dd']:+.1%} 降仓占比={results[name]['low_pct']:.1%}")
    return results


def drawdown_analysis(aligned, base_daily):
    nav = (1 + base_daily).cumprod()
    dd = nav / nav.cummax() - 1
    dd_df = pd.DataFrame({"drawdown": dd}).join(aligned[["lag_above_ma20", "lag_above_ma60", "lag_above_ma120"]], how="left")

    rows = []
    for win in [20, 60, 120]:
        col = f"lag_above_ma{win}"
        for regime, flag in [("上升趋势", True), ("下行趋势", False)]:
            sub = dd_df.loc[dd_df[col] == flag, "drawdown"].dropna()
            if len(sub) == 0:
                continue
            rows.append({
                "均线": f"MA{win}",
                "状态": regime,
                "样本天数": len(sub),
                "平均回撤": sub.mean(),
                "中位回撤": sub.median(),
                "95%分位回撤": sub.quantile(0.05),
                "最大回撤": sub.min(),
            })
    return pd.DataFrame(rows)


def latest_state_table(style_df):
    latest = style_df.dropna(subset=["small_index"]).iloc[-1]
    rows = [
        {"指标": "小盘指数", "数值": latest["small_index"], "说明": "全样本等权累计指数"},
        {"指标": "MA20", "数值": latest["ma20"], "说明": "短期趋势"},
        {"指标": "MA60", "数值": latest["ma60"], "说明": "中期趋势"},
        {"指标": "MA120", "数值": latest["ma120"], "说明": "长期趋势"},
        {"指标": "RS累计线", "数值": latest["rs_line"], "说明": "相对大盘风格强弱"},
        {"指标": "RS-MA20", "数值": latest["rs_ma20"], "说明": "RS短期均线"},
        {"指标": "短上中金叉", "数值": 1.0 if bool(latest["golden_cross"]) else -1.0, "说明": "MA20 > MA60 为金叉"},
    ]
    return pd.DataFrame(rows)


def plot_time_series(style_df, base_daily):
    plt = _init_mpl()
    fig, axes = plt.subplots(2, 1, figsize=(15, 10), gridspec_kw={"height_ratios": [3, 2]})

    ax = axes[0]
    ax.plot(style_df.index, style_df["small_index"], color="#1a237e", linewidth=2.3, label="小盘等权指数")
    ax.plot(style_df.index, style_df["ma20"], color="#ef6c00", linewidth=1.2, label="MA20")
    ax.plot(style_df.index, style_df["ma60"], color="#00897b", linewidth=1.2, label="MA60")
    ax.plot(style_df.index, style_df["ma120"], color="#c62828", linewidth=1.2, label="MA120")
    ax.set_title("小盘风格指数 vs 长期均线 + 策略净值", fontsize=14, fontweight="bold")
    ax.set_ylabel("风格指数")
    ax.grid(True, alpha=0.25)

    nav = (1 + base_daily).cumprod()
    ax_nav = ax.twinx()
    ax_nav.plot(nav.index, nav.values, color="#7b1fa2", linewidth=1.8, alpha=0.75, label="策略净值")
    ax_nav.set_ylabel("策略净值")

    lines, labels = ax.get_legend_handles_labels()
    lines2, labels2 = ax_nav.get_legend_handles_labels()
    ax.legend(lines + lines2, labels + labels2, loc="upper left", ncol=5, fontsize=10)

    ax2 = axes[1]
    ax2.plot(style_df.index, style_df["rs_line"], color="#3949ab", linewidth=2.0, label="RS累计线")
    ax2.plot(style_df.index, style_df["rs_ma20"], color="#43a047", linewidth=1.2, label="RS-MA20")
    ax2.plot(style_df.index, style_df["rs_ma60"], color="#fb8c00", linewidth=1.2, label="RS-MA60")
    ax2.fill_between(style_df.index, style_df["rs_line"], style_df["rs_ma20"],
                     where=(style_df["rs_line"] >= style_df["rs_ma20"]), color="#81c784", alpha=0.25)
    ax2.fill_between(style_df.index, style_df["rs_line"], style_df["rs_ma20"],
                     where=(style_df["rs_line"] < style_df["rs_ma20"]), color="#ef9a9a", alpha=0.25)
    ax2.set_title("相对大盘强弱(RS)累计线", fontsize=13, fontweight="bold")
    ax2.set_ylabel("RS")
    ax2.grid(True, alpha=0.25)
    ax2.legend(loc="upper left", fontsize=10)

    plt.tight_layout()
    return fig_to_b64(fig, plt)


def plot_conditional_bar(cond_df):
    plt = _init_mpl()
    pivot = cond_df.pivot(index="均线", columns="状态", values="年化收益").reindex(["MA20", "MA60", "MA120"])
    fig, ax = plt.subplots(figsize=(11, 5))
    x = np.arange(len(pivot.index))
    width = 0.34
    above = pivot.get("高于均线", pd.Series(index=pivot.index, dtype=float)).values * 100
    below = pivot.get("低于均线", pd.Series(index=pivot.index, dtype=float)).values * 100
    ax.bar(x - width/2, above, width=width, color="#1a237e", alpha=0.88, label="高于均线")
    ax.bar(x + width/2, below, width=width, color="#c62828", alpha=0.82, label="低于均线")
    ax.axhline(0, color="#666", linewidth=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels(pivot.index)
    ax.set_ylabel("策略年化收益 (%)")
    ax.set_title("条件收益：风格指数在均线上方 vs 下方", fontsize=14, fontweight="bold")
    ax.legend()
    ax.grid(True, axis="y", alpha=0.25)
    plt.tight_layout()
    return fig_to_b64(fig, plt)


def plot_grid_heatmap(grid_year):
    plt = _init_mpl()
    data = grid_year.copy() * 100
    vmax = np.nanmax(np.abs(data.values)) if np.isfinite(data.values).any() else 1
    vmax = max(vmax, 5)
    fig, ax = plt.subplots(figsize=(12, 6))
    im = ax.imshow(data.values, cmap="RdYlGn", aspect="auto", vmin=-vmax, vmax=vmax)
    ax.set_xticks(np.arange(len(data.columns)))
    ax.set_xticklabels(data.columns, rotation=15)
    ax.set_yticks(np.arange(len(data.index)))
    ax.set_yticklabels([str(int(y)) for y in data.index])
    ax.set_title("四象限分析：MA20 × MA60 下策略年化均值收益", fontsize=14, fontweight="bold")
    for i in range(data.shape[0]):
        for j in range(data.shape[1]):
            val = data.iloc[i, j]
            text = "-" if pd.isna(val) else f"{val:+.1f}%"
            ax.text(j, i, text, ha="center", va="center", fontsize=9, color="black")
    cbar = fig.colorbar(im, ax=ax, shrink=0.9)
    cbar.set_label("年化收益 (%)")
    plt.tight_layout()
    return fig_to_b64(fig, plt)


def plot_gating_navs(gating_results):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 6))
    colors = {
        "基准(不门控)": "#1a237e",
        "MA20跌破降至30%": "#ef6c00",
        "MA40跌破降至30%": "#00897b",
        "MA60跌破降至30%": "#6a1b9a",
        "MA120跌破降至30%": "#c62828",
    }
    for name, result in gating_results.items():
        nav = (1 + result["daily"]).cumprod()
        lw = 2.6 if "基准" in name else 1.7
        ax.plot(nav.index, nav.values, label=name, linewidth=lw, color=colors.get(name, None))
    ax.set_title("门控回测：跌破均线后仓位降至30%", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.grid(True, alpha=0.25)
    ax.legend(ncol=3, fontsize=10)
    plt.tight_layout()
    return fig_to_b64(fig, plt)


def plot_drawdown_compare(dd_stats):
    plt = _init_mpl()
    ma_order = ["MA20", "MA60", "MA120"]
    fig, axes = plt.subplots(1, 2, figsize=(14, 5.5))
    x = np.arange(len(ma_order))
    width = 0.32

    for ax, metric, title in [
        (axes[0], "平均回撤", "平均回撤比较"),
        (axes[1], "最大回撤", "最大回撤比较"),
    ]:
        up = []
        down = []
        for ma in ma_order:
            up_val = dd_stats.loc[(dd_stats["均线"] == ma) & (dd_stats["状态"] == "上升趋势"), metric]
            down_val = dd_stats.loc[(dd_stats["均线"] == ma) & (dd_stats["状态"] == "下行趋势"), metric]
            up.append(up_val.iloc[0] * 100 if len(up_val) else np.nan)
            down.append(down_val.iloc[0] * 100 if len(down_val) else np.nan)
        ax.bar(x - width/2, up, width=width, color="#1a237e", alpha=0.88, label="上升趋势")
        ax.bar(x + width/2, down, width=width, color="#c62828", alpha=0.82, label="下行趋势")
        ax.set_xticks(x)
        ax.set_xticklabels(ma_order)
        ax.set_title(title, fontsize=13, fontweight="bold")
        ax.set_ylabel("回撤 (%)")
        ax.grid(True, axis="y", alpha=0.25)
    axes[1].legend(fontsize=10)
    fig.suptitle("策略回撤在不同趋势环境中的差异", fontsize=14, fontweight="bold")
    plt.tight_layout()
    return fig_to_b64(fig, plt)


def build_gating_table(gating_results):
    rows = []
    for name, result in gating_results.items():
        m = result["metrics"]
        if m is None:
            continue
        rows.append({
            "方案": name,
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "Sharpe": m["sharpe"],
            "最大回撤": m["dd"],
            "Calmar": m["calmar"],
            "胜率": m["win_rate"],
            "降仓占比": result["low_pct"],
        })
    return pd.DataFrame(rows).set_index("方案")


def build_html(style_df, cond_df, grid_year, grid_summary, gating_results, dd_stats,
               latest_df, chart_main, chart_cond, chart_grid, chart_gating, chart_dd):
    latest_date = style_df.dropna(subset=["small_index"]).index.max().strftime("%Y-%m-%d")
    gating_table = build_gating_table(gating_results)

    latest_show = latest_df.copy().set_index("指标")
    latest_show["数值显示"] = latest_show["数值"].map(lambda x: fmt_num(x, 3) if abs(x) >= 2 else fmt_num(x, 4))
    latest_show = latest_show[["数值显示", "说明"]]

    cond_show = cond_df.copy()
    cond_show = cond_show.set_index(["均线", "状态"])

    grid_summary_show = grid_summary[["count", "年化收益", "年化波动"]].rename(columns={"count": "样本天数"})
    dd_show = dd_stats.set_index(["均线", "状态"])

    html = [f"""<!DOCTYPE html>
<html lang=\"zh-CN\">
<head>
<meta charset=\"utf-8\">
<title>📊 市场环境指标分析 — 小盘风格趋势</title>
<style>
body {{ font-family: 'Segoe UI', 'Microsoft YaHei', Arial, sans-serif; margin: 0; background: #f4f7fb; color: #1f2937; }}
.container {{ max-width: 1480px; margin: 0 auto; padding: 24px; }}
h1 {{ color: #1a237e; border-bottom: 4px solid #1a237e; padding-bottom: 12px; margin-bottom: 10px; }}
h2 {{ color: #1a237e; border-left: 5px solid #1a237e; padding-left: 12px; margin-top: 34px; }}
h3 {{ color: #283593; margin-top: 24px; }}
.note {{ background: linear-gradient(135deg, #e8eaf6, #f8fbff); border: 1px solid #c5cae9; border-left: 6px solid #1a237e; border-radius: 10px; padding: 14px 18px; margin: 14px 0; line-height: 1.7; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin: 16px 0 10px; }}
.card {{ background: white; border-radius: 12px; padding: 16px; box-shadow: 0 4px 14px rgba(26,35,126,0.08); border-top: 4px solid #1a237e; }}
.card .k {{ font-size: 13px; color: #5c6b8a; margin-bottom: 8px; }}
.card .v {{ font-size: 24px; font-weight: 700; color: #1a237e; }}
img {{ width: 100%; border-radius: 12px; box-shadow: 0 4px 16px rgba(0,0,0,0.12); background: white; }}
table {{ width: 100%; border-collapse: collapse; margin: 14px 0 24px; background: white; box-shadow: 0 2px 10px rgba(26,35,126,0.08); }}
th, td {{ border: 1px solid #dfe4f2; padding: 9px 12px; text-align: center; font-size: 13px; }}
th {{ background: #1a237e; color: white; font-weight: 700; }}
tr:nth-child(even) td {{ background: #f8faff; }}
.pos {{ color: #2e7d32; font-weight: 700; }}
.neg {{ color: #c62828; font-weight: 700; }}
.neutral {{ color: #455a64; }}
footer {{ margin: 36px 0 12px; text-align: center; color: #6b7280; font-size: 12px; }}
.small {{ font-size: 12px; color: #64748b; }}
</style>
</head>
<body>
<div class=\"container\">
<h1>📊 市场环境指标分析 — 小盘风格趋势</h1>
<div class=\"note\">
<strong>研究目标：</strong>用中证1000内 20-100 亿市值股票构建小盘等权风格指数，观察其是否跌破长期均线，并评估该环境信号对 G10 小盘因子策略的解释力与门控价值。<br>
<strong>样本区间：</strong>2019-01-01 至 {latest_date}（报告聚焦 2019-2025）<br>
<strong>关键约束：</strong>所有条件收益、四象限分析、回撤分组与门控回测均使用 <code>shift(1)</code> 的滞后信号，避免前视偏差。<br>
<strong>门控测试：</strong>当小盘指数前一日跌破对应均线时，次日仓位从 100% 降至 30%。
</div>
"""]

    latest_signal = style_df.dropna(subset=["small_index"]).iloc[-1]
    html.append("<div class='cards'>")
    html.append(f"<div class='card'><div class='k'>最新小盘指数</div><div class='v'>{latest_signal['small_index']:.3f}</div></div>")
    html.append(f"<div class='card'><div class='k'>最新RS累计线</div><div class='v'>{latest_signal['rs_line']:.3f}</div></div>")
    html.append(f"<div class='card'><div class='k'>MA20 上方占比</div><div class='v'>{(style_df['above_ma20']).mean():.1%}</div></div>")
    html.append(f"<div class='card'><div class='k'>MA60 上方占比</div><div class='v'>{(style_df['above_ma60']).mean():.1%}</div></div>")
    html.append(f"<div class='card'><div class='k'>MA120 上方占比</div><div class='v'>{(style_df['above_ma120']).mean():.1%}</div></div>")
    html.append(f"<div class='card'><div class='k'>MA20>MA60 金叉占比</div><div class='v'>{(style_df['golden_cross']).mean():.1%}</div></div>")
    html.append("</div>")

    html.append("<h2>一、指标总览</h2>")
    html.append("<img src='data:image/png;base64," + chart_main + "'>")
    html.append("<div class='small'>上图同时展示：小盘等权风格指数与 MA20/60/120、策略净值，以及相对大盘 RS 累计线及其均线。</div>")
    html.append(to_table_html(latest_show, index_name="指标"))

    html.append("<h2>二、条件收益：指数在均线之上/之下</h2>")
    html.append("<img src='data:image/png;base64," + chart_cond + "'>")
    html.append(to_table_html(
        cond_show,
        formatters={
            "样本天数": lambda x: f"{int(x)}",
            "日均收益": lambda x: fmt_pct(x, 3),
            "年化收益": lambda x: fmt_pct(x, 1),
            "波动率": lambda x: fmt_pct(x, 1),
            "胜率": lambda x: fmt_pct(x, 1),
            "累计收益": lambda x: fmt_pct(x, 1),
            "最大回撤": lambda x: fmt_pct(x, 1),
        },
        class_rules={
            "日均收益": val_cls,
            "年化收益": val_cls,
            "累计收益": val_cls,
            "最大回撤": val_cls,
        },
        index_name="均线 / 状态"
    ))

    html.append("<h2>三、四象限分析：MA20 × MA60</h2>")
    html.append("<img src='data:image/png;base64," + chart_grid + "'>")
    html.append(to_table_html(
        grid_summary_show,
        formatters={
            "样本天数": lambda x: f"{int(x)}",
            "年化收益": lambda x: fmt_pct(x, 1),
            "年化波动": lambda x: fmt_pct(x, 1),
        },
        class_rules={"年化收益": val_cls},
        index_name="象限"
    ))

    html.append("<h2>四、门控回测：跌破均线后降仓</h2>")
    html.append("<img src='data:image/png;base64," + chart_gating + "'>")
    html.append(to_table_html(
        gating_table,
        formatters={
            "累计收益": lambda x: fmt_pct(x, 1),
            "年化收益": lambda x: fmt_pct(x, 1),
            "Sharpe": lambda x: fmt_num(x, 2),
            "最大回撤": lambda x: fmt_pct(x, 1),
            "Calmar": lambda x: fmt_num(x, 2),
            "胜率": lambda x: fmt_pct(x, 1),
            "降仓占比": lambda x: fmt_pct(x, 1),
        },
        class_rules={
            "累计收益": val_cls,
            "年化收益": val_cls,
            "Sharpe": val_cls,
            "最大回撤": val_cls,
            "Calmar": val_cls,
        },
        index_name="方案"
    ))

    html.append("<h2>五、回撤分析：上升趋势 vs 下行趋势</h2>")
    html.append("<img src='data:image/png;base64," + chart_dd + "'>")
    html.append(to_table_html(
        dd_show,
        formatters={
            "样本天数": lambda x: f"{int(x)}",
            "平均回撤": lambda x: fmt_pct(x, 1),
            "中位回撤": lambda x: fmt_pct(x, 1),
            "95%分位回撤": lambda x: fmt_pct(x, 1),
            "最大回撤": lambda x: fmt_pct(x, 1),
        },
        class_rules={
            "平均回撤": val_cls,
            "中位回撤": val_cls,
            "95%分位回撤": val_cls,
            "最大回撤": val_cls,
        },
        index_name="均线 / 状态"
    ))

    html.append("""
<h2>六、结论提示</h2>
<div class="note">
1. 若小盘风格指数位于 MA20、MA60、MA120 上方，通常意味着短中长期风格顺风，策略收益与净值表现更有支撑。<br>
2. 当指数跌破长期均线，尤其是 MA60 / MA120 时，往往对应更差的条件收益、更深的策略回撤和更高的防守需求。<br>
3. 门控规则并不一定提升绝对收益，但若能明显降低回撤、改善 Calmar 或提高收益/回撤比，则可视为有效的市场环境过滤器。<br>
4. RS 累计线用于辅助判断“小盘相对大盘”的风格强弱，适合和绝对趋势指标一起观察。
</div>
<footer>报告文件：report_indicator_style_trend.html ｜ Generated by Copilot</footer>
</div>
</body>
</html>
""")
    return "\n".join(html)


def main():
    df, df_filtered, df_all_clean, _ = load_data()
    style_df = compute_smallcap_index(df_filtered)
    style_df = compute_rs_series(df_all_clean, style_df)
    bt_inputs = prepare_backtest_inputs(df_filtered)

    print("[5] 运行基准策略(无门控)...")
    dummy_signal = pd.Series(1.0, index=pd.DatetimeIndex(bt_inputs["all_dates_list"]))
    baseline = run_portfolio(bt_inputs, dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)

    aligned = build_analysis_frames(style_df, baseline["daily"])
    cond_df = conditional_analysis(aligned)
    grid_year, grid_summary = grid_analysis(aligned)
    gating_results = gating_scan(bt_inputs, style_df)
    dd_stats = drawdown_analysis(aligned, baseline["daily"])
    latest_df = latest_state_table(style_df)

    print("[6] 生成图表...")
    chart_main = plot_time_series(style_df, baseline["daily"])
    chart_cond = plot_conditional_bar(cond_df)
    chart_grid = plot_grid_heatmap(grid_year)
    chart_gating = plot_gating_navs(gating_results)
    chart_dd = plot_drawdown_compare(dd_stats)

    print("[7] 生成HTML报告...")
    html = build_html(style_df, cond_df, grid_year, grid_summary, gating_results, dd_stats,
                      latest_df, chart_main, chart_cond, chart_grid, chart_gating, chart_dd)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  已保存: {REPORT_PATH}")


if __name__ == "__main__":
    main()
