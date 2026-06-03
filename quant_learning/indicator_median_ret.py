import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import io, base64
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

END_DATE = pd.Timestamp("2025-12-31")
REPORT_NAME = "report_indicator_median_ret.html"
REDUCED_POS = 0.3
NAVY = "#1a237e"
GREEN = "#2e7d32"
RED = "#c62828"
ORANGE = "#ef6c00"


def fig_to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    fig.clf()
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def val_cls(v):
    if pd.isna(v):
        return ""
    return "pos" if float(v) >= 0 else "neg"


def fmt_pct(v, digits=2, signed=True):
    if pd.isna(v):
        return "-"
    sign = "+" if signed else ""
    return f"{v:{sign}.{digits}%}"


def fmt_num(v, digits=2):
    if pd.isna(v):
        return "-"
    return f"{v:.{digits}f}"


def load_universe_data():
    print("[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df[df["trade_date"] <= END_DATE].copy()
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)

    comp = load_index_components("20190101", "20260501")
    comp = {k: v for k, v in comp.items() if pd.Timestamp(k) <= END_DATE}
    df_filtered = filter_stocks(df, comp)
    df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)
    return df_filtered


def build_indicator(df_filtered):
    print("[2] 计算中位数股票收益指标...")
    work = df_filtered[["ts_code", "trade_date", "close"]].copy()
    work = work.sort_values(["ts_code", "trade_date"])
    work["daily_ret"] = work.groupby("ts_code")["close"].pct_change()

    indicator = work.groupby("trade_date").agg(
        median_ret=("daily_ret", "median"),
        mean_ret=("daily_ret", "mean"),
        stock_count=("daily_ret", lambda s: s.notna().sum()),
    ).sort_index()
    indicator = indicator[indicator["stock_count"] > 0].copy()
    indicator["ma5"] = indicator["median_ret"].rolling(5).mean()
    indicator["ma10"] = indicator["median_ret"].rolling(10).mean()
    indicator["ma20"] = indicator["median_ret"].rolling(20).mean()
    indicator["median_index"] = indicator["median_ret"].cumsum()
    indicator["median_index_ma20"] = indicator["median_index"].rolling(20).mean()
    indicator["median_index_ma20_slope"] = indicator["median_index_ma20"].diff()
    indicator["median_index_ma20_slope_lag1"] = indicator["median_index_ma20_slope"].shift(1)
    indicator["ma5_lag1"] = indicator["ma5"].shift(1)
    indicator["ma10_lag1"] = indicator["ma10"].shift(1)
    indicator["ma20_lag1"] = indicator["ma20"].shift(1)
    indicator["year"] = indicator.index.year
    return indicator


def build_baseline_strategy(df_filtered):
    print("[3] 计算基准策略(日收益)...")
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

    daily_rets = pd.Series(daily_rets).sort_index()
    daily_rets.index = pd.to_datetime(daily_rets.index)
    daily_rets = daily_rets.groupby(level=0).mean()
    daily_rets = daily_rets[daily_rets.index <= END_DATE]

    context = {
        "normed": normed,
        "fwd": fwd,
        "rebal_dates": rebal_dates,
        "close_pivot": close_pivot,
        "all_dates_list": all_dates_list,
        "all_dates": all_dates,
    }
    return daily_rets, context


def run_gating_scan(context, indicator, ma_periods=(5, 10, 20, 40),
                    thresholds=(-0.01, -0.005, -0.0025, 0.0, 0.0025), reduced_pos=REDUCED_POS):
    print("[4] 扫描门控参数...")
    results = []
    nav_map = {}

    baseline_daily, _ = build_style_gated_portfolio(
        context["normed"], context["fwd"], context["rebal_dates"], context["close_pivot"], context["all_dates_list"],
        pd.Series(1.0, index=pd.DatetimeIndex(context["all_dates_list"])),
        gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
    baseline_daily = pd.Series(baseline_daily).sort_index().groupby(level=0).mean()
    baseline_nav = (1 + baseline_daily).cumprod()
    nav_map["基准(不门控)"] = baseline_nav

    for ma in ma_periods:
        signal = indicator["median_ret"].rolling(ma).mean().shift(1)
        signal = signal.reindex(pd.DatetimeIndex(context["all_dates_list"]))
        for threshold in thresholds:
            daily, log = build_style_gated_portfolio(
                context["normed"], context["fwd"], context["rebal_dates"], context["close_pivot"], context["all_dates_list"],
                signal, gate_threshold=threshold, full_pos=1.0, reduced_pos=reduced_pos)
            daily = pd.Series(daily).sort_index().groupby(level=0).mean()
            weekly = aggregate_to_weekly(daily)
            metrics = calc_metrics(weekly)
            yearly = calc_yearly(weekly)
            low_pct = np.mean([x["position"] < 1.0 for x in log]) if log else 0.0
            label = f"MA{ma}<{threshold:+.2%}"
            nav_map[label] = (1 + daily).cumprod()
            results.append({
                "ma": ma,
                "threshold": threshold,
                "label": label,
                "daily": daily,
                "weekly": weekly,
                "metrics": metrics,
                "yearly": yearly,
                "low_pct": low_pct,
            })

    scan_df = pd.DataFrame([{
        "ma": r["ma"],
        "threshold": r["threshold"],
        "label": r["label"],
        "sharpe": r["metrics"]["sharpe"],
        "cum": r["metrics"]["cum"],
        "ann_ret": r["metrics"]["ann_ret"],
        "dd": r["metrics"]["dd"],
        "calmar": r["metrics"]["calmar"],
        "win_rate": r["metrics"]["win_rate"],
        "low_pct": r["low_pct"],
    } for r in results]).sort_values(["sharpe", "cum"], ascending=[False, False]).reset_index(drop=True)

    best_by_ma = []
    for ma in ma_periods:
        tmp = scan_df[scan_df["ma"] == ma]
        if not tmp.empty:
            best_by_ma.append(tmp.iloc[0]["label"])

    selected_labels = ["基准(不门控)"]
    for label in best_by_ma:
        if label not in selected_labels:
            selected_labels.append(label)
    if not scan_df.empty and scan_df.iloc[0]["label"] not in selected_labels:
        selected_labels.append(scan_df.iloc[0]["label"])

    return results, scan_df, nav_map, selected_labels


def build_analysis_tables(indicator, strategy_daily):
    print("[5] 生成分析表...")
    joined = indicator.join(strategy_daily.rename("strategy_ret"), how="inner").copy()
    joined["strategy_nav"] = (1 + joined["strategy_ret"]).cumprod()
    joined["rolling_corr_60"] = joined["median_ret"].rolling(60).corr(joined["strategy_ret"])

    slope_rank = joined["median_index_ma20_slope_lag1"].rank(method="first")
    bucket = pd.qcut(slope_rank, 5, labels=["Q1", "Q2", "Q3", "Q4", "Q5"])
    joined["slope_bucket"] = bucket
    bucket_df = joined.dropna(subset=["slope_bucket"]).groupby("slope_bucket", observed=False).agg(
        avg_ret=("strategy_ret", "mean"),
        win_rate=("strategy_ret", lambda s: (s > 0).mean()),
        obs=("strategy_ret", "size"),
        median_signal=("median_index_ma20_slope_lag1", "median"),
    ).reset_index()

    condition_defs = {
        "MA5<0": joined["ma5_lag1"] < 0,
        "MA5<-0.5%": joined["ma5_lag1"] < -0.005,
        "MA5<-1.0%": joined["ma5_lag1"] < -0.01,
    }
    cond_rows = []
    for name, mask in condition_defs.items():
        sample = joined[mask].copy()
        cond_rows.append({
            "condition": name,
            "avg_ret": sample["strategy_ret"].mean(),
            "win_rate": (sample["strategy_ret"] > 0).mean() if len(sample) else np.nan,
            "cum": (1 + sample["strategy_ret"]).prod() - 1 if len(sample) else np.nan,
            "ann_ret": sample["strategy_ret"].mean() * 252 if len(sample) else np.nan,
            "obs": len(sample),
            "sample_ratio": len(sample) / len(joined) if len(joined) else np.nan,
        })
    cond_df = pd.DataFrame(cond_rows)

    crosstab = pd.DataFrame(index=condition_defs.keys(), columns=sorted(joined["year"].unique()), dtype=float)
    for cond_name, mask in condition_defs.items():
        for year, grp in joined[mask].groupby("year"):
            crosstab.loc[cond_name, year] = grp["strategy_ret"].mean()

    rolling_stats = {
        "mean": joined["rolling_corr_60"].mean(),
        "min": joined["rolling_corr_60"].min(),
        "max": joined["rolling_corr_60"].max(),
        "latest": joined["rolling_corr_60"].dropna().iloc[-1] if joined["rolling_corr_60"].notna().any() else np.nan,
    }
    return joined, bucket_df, cond_df, crosstab, rolling_stats


def chart_indicator_vs_nav(joined):
    plt = _init_mpl()
    fig, ax1 = plt.subplots(figsize=(14, 5.5))
    ax2 = ax1.twinx()
    ax1.plot(joined.index, joined["median_index"], color=NAVY, linewidth=2.2, label="中位数股票指数")
    ax2.plot(joined.index, joined["strategy_nav"], color=RED, linewidth=1.8, label="策略净值")
    ax1.set_title("中位数股票指数 vs 策略净值", fontsize=14, fontweight="bold")
    ax1.set_ylabel("中位数股票指数(累计和)", color=NAVY)
    ax2.set_ylabel("策略净值", color=RED)
    ax1.grid(True, alpha=0.3)
    lines = ax1.get_lines() + ax2.get_lines()
    ax1.legend(lines, [l.get_label() for l in lines], loc="upper left")
    plt.tight_layout()
    b64 = fig_to_base64(fig)
    plt.close(fig)
    return b64


def chart_bucket_bar(bucket_df):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(10, 4.8))
    vals = bucket_df["avg_ret"].values * 100
    colors = [GREEN if v >= 0 else RED for v in vals]
    bars = ax.bar(bucket_df["slope_bucket"].astype(str), vals, color=colors, alpha=0.85)
    for bar, val in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, val, f"{val:+.2f}%", ha="center", va="bottom" if val >= 0 else "top", fontsize=10)
    ax.axhline(0, color="#444", linewidth=0.8)
    ax.set_title("中位数指数MA斜率分位数 vs 策略平均日收益", fontsize=14, fontweight="bold")
    ax.set_ylabel("平均日收益 (%)")
    ax.grid(True, axis="y", alpha=0.25)
    plt.tight_layout()
    b64 = fig_to_base64(fig)
    plt.close(fig)
    return b64


def chart_condition_heatmap(crosstab):
    plt = _init_mpl()
    data = crosstab.astype(float).values * 100
    fig, ax = plt.subplots(figsize=(12, 4.8))
    vmax = np.nanmax(np.abs(data)) if np.isfinite(data).any() else 1.0
    vmax = max(vmax, 0.01)
    im = ax.imshow(data, cmap="RdYlGn", aspect="auto", vmin=-vmax, vmax=vmax)
    ax.set_xticks(np.arange(len(crosstab.columns)))
    ax.set_xticklabels([str(x) for x in crosstab.columns])
    ax.set_yticks(np.arange(len(crosstab.index)))
    ax.set_yticklabels(crosstab.index.tolist())
    ax.set_title("条件 × 年份 平均策略日收益热力图", fontsize=14, fontweight="bold")
    for i in range(data.shape[0]):
        for j in range(data.shape[1]):
            val = data[i, j]
            txt = "-" if pd.isna(val) else f"{val:+.2f}%"
            ax.text(j, i, txt, ha="center", va="center", color="black", fontsize=9)
    fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02, label="平均日收益(%)")
    plt.tight_layout()
    b64 = fig_to_base64(fig)
    plt.close(fig)
    return b64


def chart_gating_nav(nav_map, selected_labels):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 5.2))
    palette = [NAVY, RED, GREEN, ORANGE, "#6a1b9a", "#00838f"]
    for i, label in enumerate(selected_labels):
        nav = nav_map[label]
        lw = 2.5 if i == 0 else 1.6
        ax.plot(nav.index, nav.values, label=label, linewidth=lw, color=palette[i % len(palette)])
    ax.set_title(f"门控回测净值曲线（降仓至 {REDUCED_POS:.0%}）", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=10, ncol=2)
    plt.tight_layout()
    b64 = fig_to_base64(fig)
    plt.close(fig)
    return b64


def chart_distribution(indicator):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(10.5, 4.8))
    vals = indicator["median_ret"].dropna() * 100
    ax.hist(vals, bins=60, color=NAVY, alpha=0.78, edgecolor="white")
    ax.axvline(vals.mean(), color=RED, linestyle="--", linewidth=1.5, label=f"均值 {vals.mean():+.2f}%")
    ax.axvline(vals.median(), color=GREEN, linestyle="-.", linewidth=1.5, label=f"中位数 {vals.median():+.2f}%")
    ax.set_title("日度中位数股票收益分布", fontsize=14, fontweight="bold")
    ax.set_xlabel("中位数股票收益 (%)")
    ax.set_ylabel("频数")
    ax.grid(True, alpha=0.2)
    ax.legend()
    plt.tight_layout()
    b64 = fig_to_base64(fig)
    plt.close(fig)
    return b64


def chart_rolling_corr(joined):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 4.4))
    ser = joined["rolling_corr_60"].dropna()
    ax.plot(ser.index, ser.values, color=NAVY, linewidth=1.3)
    ax.axhline(0, color=RED, linestyle="--", linewidth=1.0)
    ax.fill_between(ser.index, ser.values, 0, where=ser.values >= 0, color=GREEN, alpha=0.2)
    ax.fill_between(ser.index, ser.values, 0, where=ser.values < 0, color=RED, alpha=0.2)
    ax.set_title("60日滚动相关性：中位数收益 vs 策略收益", fontsize=14, fontweight="bold")
    ax.set_ylabel("相关系数")
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    b64 = fig_to_base64(fig)
    plt.close(fig)
    return b64


def html_table_from_df(df, columns, formatters=None, index=False):
    formatters = formatters or {}
    parts = ["<table><thead><tr>"]
    if index:
        parts.append("<th>项</th>")
    for col in columns:
        parts.append(f"<th>{col}</th>")
    parts.append("</tr></thead><tbody>")

    work = df.copy()
    if index:
        work = work.reset_index()
        idx_name = work.columns[0]
        for _, row in work.iterrows():
            parts.append("<tr>")
            parts.append(f"<td><strong>{row[idx_name]}</strong></td>")
            for col in columns:
                val = row[col]
                txt = formatters.get(col, lambda x: x)(val)
                cls = val_cls(val) if isinstance(val, (int, float, np.floating)) else ""
                parts.append(f'<td class="{cls}">{txt}</td>')
            parts.append("</tr>")
    else:
        for _, row in work.iterrows():
            parts.append("<tr>")
            for col in columns:
                val = row[col]
                txt = formatters.get(col, lambda x: x)(val)
                cls = val_cls(val) if isinstance(val, (int, float, np.floating)) else ""
                parts.append(f'<td class="{cls}">{txt}</td>')
            parts.append("</tr>")
    parts.append("</tbody></table>")
    return "".join(parts)


def generate_html_report(indicator, joined, baseline_daily, bucket_df, cond_df, crosstab,
                         rolling_stats, scan_df, selected_labels, nav_map, output_path):
    print("[6] 生成HTML报告...")
    baseline_weekly = aggregate_to_weekly(baseline_daily)
    baseline_metrics = calc_metrics(baseline_weekly)
    baseline_yearly = calc_yearly(baseline_weekly)

    img_main = chart_indicator_vs_nav(joined)
    img_bucket = chart_bucket_bar(bucket_df)
    img_heatmap = chart_condition_heatmap(crosstab)
    img_gating = chart_gating_nav(nav_map, selected_labels)
    img_dist = chart_distribution(indicator)
    img_corr = chart_rolling_corr(joined)

    years = sorted(baseline_yearly.keys())
    yearly_rows = []
    for year in years:
        yearly_rows.append({
            "年份": year,
            "策略累计收益": baseline_yearly[year]["cum"],
            "条件天数(MA5<0)": int((joined["year"].eq(year) & (joined["ma5_lag1"] < 0)).sum()),
            "平均中位数收益": joined.loc[joined["year"] == year, "median_ret"].mean(),
        })
    yearly_df = pd.DataFrame(yearly_rows)

    top_scan = scan_df.head(12).copy()
    top_scan.rename(columns={
        "ma": "均线周期", "threshold": "阈值", "label": "规则", "sharpe": "Sharpe",
        "cum": "累计收益", "ann_ret": "年化收益", "dd": "最大回撤", "calmar": "Calmar",
        "win_rate": "胜率", "low_pct": "降仓占比"
    }, inplace=True)

    crosstab_display = crosstab.copy()
    crosstab_display.index = [f"条件: {idx}" for idx in crosstab_display.index]

    html = [f"""<!DOCTYPE html>
<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">
<title>📊 市场环境指标分析 — 中位数股票收益</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; max-width: 1440px; margin: 0 auto; padding: 20px; background: #f5f7fb; color: #1f2937; }}
h1 {{ color: {NAVY}; border-bottom: 3px solid {NAVY}; padding-bottom: 10px; margin-bottom: 12px; }}
h2 {{ color: #283593; margin-top: 32px; border-left: 5px solid {NAVY}; padding-left: 10px; }}
h3 {{ color: {NAVY}; margin-top: 20px; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 16px 0 24px; }}
.card {{ background: white; border-radius: 10px; padding: 16px; box-shadow: 0 2px 8px rgba(26,35,126,0.08); border-top: 4px solid {NAVY}; }}
.card .k {{ color: #5f6b7a; font-size: 12px; }}
.card .v {{ font-size: 24px; font-weight: 700; margin-top: 6px; }}
.note {{ background: #e8eaf6; border-left: 4px solid {NAVY}; padding: 14px 16px; border-radius: 6px; margin: 16px 0; line-height: 1.7; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 10px rgba(0,0,0,0.14); margin: 10px 0; background: white; }}
table {{ border-collapse: collapse; width: 100%; margin: 14px 0; background: white; box-shadow: 0 1px 4px rgba(0,0,0,0.10); }}
th, td {{ padding: 8px 10px; text-align: center; border: 1px solid #e4e7ef; font-size: 13px; }}
th {{ background: {NAVY}; color: white; font-weight: 600; }}
tr:nth-child(even) {{ background: #f8f9ff; }}
.pos {{ color: {GREEN}; font-weight: 700; }}
.neg {{ color: {RED}; font-weight: 700; }}
.footer {{ margin-top: 36px; padding: 18px 0; border-top: 1px solid #d7dbe7; color: #6b7280; text-align: center; font-size: 12px; }}
.small {{ font-size: 12px; color: #6b7280; }}
</style></head><body>
<h1>📊 市场环境指标分析 — 中位数股票收益</h1>
<div class=\"note\">
<strong>研究对象：</strong>中证1000成分、20-100亿市值、2019-2025。<br>
<strong>市场环境指标：</strong>每日个股收益横截面中位数 + MA5/10/20 + 累计和“中位数股票指数”。<br>
<strong>策略：</strong>沿用 style_gate_strategy.py 的 G10 评分法回测，<strong>基准仓位不门控</strong>；门控扫描使用 <code>MA(中位数收益).shift(1)</code>，跌破阈值后降仓至 {REDUCED_POS:.0%}，避免未来函数。<br>
<strong>选股参数：</strong>每 {IC_LAG} 个交易日调仓，选 {SELECT_N} 只；TopPct={TOP_PCT:.0%}；双边成本={COST_PER_SIDE*2:.2%}。<br>
<strong>评分因子：</strong>{' / '.join(SCORING_FACTORS)}
</div>
"""]

    html.append("<div class='cards'>")
    html.append(f"<div class='card'><div class='k'>样本交易日</div><div class='v'>{len(indicator):,}</div></div>")
    html.append(f"<div class='card'><div class='k'>日均覆盖股票数</div><div class='v'>{indicator['stock_count'].mean():.0f}</div></div>")
    html.append(f"<div class='card'><div class='k'>中位数收益均值</div><div class='v {val_cls(indicator['median_ret'].mean())}'>{fmt_pct(indicator['median_ret'].mean(), 3)}</div></div>")
    html.append(f"<div class='card'><div class='k'>基准策略Sharpe</div><div class='v {val_cls(baseline_metrics['sharpe'])}'>{fmt_num(baseline_metrics['sharpe'])}</div></div>")
    html.append(f"<div class='card'><div class='k'>基准累计收益</div><div class='v {val_cls(baseline_metrics['cum'])}'>{fmt_pct(baseline_metrics['cum'], 1)}</div></div>")
    html.append(f"<div class='card'><div class='k'>60日滚动相关均值</div><div class='v {val_cls(rolling_stats['mean'])}'>{fmt_num(rolling_stats['mean'], 3)}</div></div>")
    html.append("</div>")

    html.append("<h2>1. 指标主图：中位数股票指数 vs 策略净值</h2>")
    html.append(f"<img src='data:image/png;base64,{img_main}'>")

    html.append("<h2>2. 分桶分析：中位数指数MA斜率五分位</h2>")
    html.append(f"<img src='data:image/png;base64,{img_bucket}'>")
    html.append(html_table_from_df(
        bucket_df.rename(columns={"slope_bucket": "分位", "avg_ret": "平均日收益", "win_rate": "胜率", "obs": "样本数", "median_signal": "信号中位数"}),
        ["分位", "平均日收益", "胜率", "样本数", "信号中位数"],
        {
            "平均日收益": lambda x: fmt_pct(x, 3),
            "胜率": lambda x: fmt_pct(x, 1, signed=False),
            "样本数": lambda x: f"{int(x)}",
            "信号中位数": lambda x: fmt_pct(x, 3),
        }
    ))

    html.append("<h2>3. 条件分析：当 MA5(中位数收益) 转弱时</h2>")
    html.append(html_table_from_df(
        cond_df.rename(columns={"condition": "条件", "avg_ret": "平均日收益", "win_rate": "胜率", "cum": "条件样本累计收益", "ann_ret": "年化近似", "obs": "样本数", "sample_ratio": "样本占比"}),
        ["条件", "平均日收益", "胜率", "条件样本累计收益", "年化近似", "样本数", "样本占比"],
        {
            "平均日收益": lambda x: fmt_pct(x, 3),
            "胜率": lambda x: fmt_pct(x, 1, signed=False),
            "条件样本累计收益": lambda x: fmt_pct(x, 1),
            "年化近似": lambda x: fmt_pct(x, 1),
            "样本数": lambda x: f"{int(x)}",
            "样本占比": lambda x: fmt_pct(x, 1, signed=False),
        }
    ))

    html.append("<h2>4. 滚动相关性</h2>")
    html.append(f"<img src='data:image/png;base64,{img_corr}'>")
    rolling_df = pd.DataFrame([{
        "统计量": "均值", "60日滚动相关": rolling_stats["mean"]
    }, {
        "统计量": "最小值", "60日滚动相关": rolling_stats["min"]
    }, {
        "统计量": "最大值", "60日滚动相关": rolling_stats["max"]
    }, {
        "统计量": "最新值", "60日滚动相关": rolling_stats["latest"]
    }])
    html.append(html_table_from_df(rolling_df, ["统计量", "60日滚动相关"], {"60日滚动相关": lambda x: fmt_num(x, 3)}))

    html.append("<h2>5. 年份 × 条件 热力图</h2>")
    html.append(f"<img src='data:image/png;base64,{img_heatmap}'>")
    html.append(html_table_from_df(crosstab_display, list(crosstab_display.columns), {c: (lambda x: fmt_pct(x, 3)) for c in crosstab_display.columns}, index=True))

    html.append("<h2>6. 门控规则扫描</h2>")
    html.append(f"<img src='data:image/png;base64,{img_gating}'>")
    html.append("<div class='small'>展示基准与各 MA 周期 Sharpe 最优组合；完整扫描结果见下表。</div>")
    html.append(html_table_from_df(
        top_scan,
        ["规则", "均线周期", "阈值", "Sharpe", "累计收益", "年化收益", "最大回撤", "Calmar", "胜率", "降仓占比"],
        {
            "均线周期": lambda x: f"{int(x)}",
            "阈值": lambda x: fmt_pct(x, 2),
            "Sharpe": lambda x: fmt_num(x, 2),
            "累计收益": lambda x: fmt_pct(x, 1),
            "年化收益": lambda x: fmt_pct(x, 1),
            "最大回撤": lambda x: fmt_pct(x, 1),
            "Calmar": lambda x: fmt_num(x, 2),
            "胜率": lambda x: fmt_pct(x, 1, signed=False),
            "降仓占比": lambda x: fmt_pct(x, 1, signed=False),
        }
    ))

    html.append("<h2>7. 日度中位数收益分布</h2>")
    html.append(f"<img src='data:image/png;base64,{img_dist}'>")

    html.append("<h2>8. 年度概览</h2>")
    html.append(html_table_from_df(
        yearly_df,
        ["年份", "策略累计收益", "条件天数(MA5<0)", "平均中位数收益"],
        {
            "年份": lambda x: str(int(x)),
            "策略累计收益": lambda x: fmt_pct(x, 1),
            "条件天数(MA5<0)": lambda x: f"{int(x)}",
            "平均中位数收益": lambda x: fmt_pct(x, 3),
        }
    ))

    best_rule = scan_df.iloc[0] if not scan_df.empty else None
    if best_rule is not None:
        html.append(f"""
<div class='note'>
<strong>结论摘要：</strong><br>
• 中位数股票收益均值为 <strong class='{val_cls(indicator['median_ret'].mean())}'>{fmt_pct(indicator['median_ret'].mean(), 3)}</strong>，说明小票环境大多数时间偏中性到温和向上。<br>
• 当 <code>MA5.shift(1)</code> 低于更负阈值时，策略平均收益通常更弱，适合作为环境风控参考。<br>
• 本次扫描最优门控规则为 <strong>{best_rule['label']}</strong>，Sharpe={best_rule['sharpe']:.2f}，累计收益={best_rule['cum']:+.1%}，降仓占比={best_rule['low_pct']:.1%}。<br>
• 若后续要实盘应用，建议把该指标与风格/成交额/跌停扩散等风险因子组合成多维环境评分，而非单指标硬切换。
</div>
""")

    html.append(f"<div class='footer'>📊 市场环境指标分析 | 中证1000 20-100亿 | 评分因子: {' / '.join(SCORING_FACTORS)} / 方向: {' / '.join(map(str, SCORING_SIGNS))}</div>")
    html.append("</body></html>")

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"  已保存: {output_path}")


def main():
    df_filtered = load_universe_data()
    indicator = build_indicator(df_filtered)
    baseline_daily, context = build_baseline_strategy(df_filtered)
    _, scan_df, nav_map, selected_labels = run_gating_scan(context, indicator)
    joined, bucket_df, cond_df, crosstab, rolling_stats = build_analysis_tables(indicator, baseline_daily)
    output_path = os.path.join(os.path.dirname(__file__), REPORT_NAME)
    generate_html_report(
        indicator, joined, baseline_daily, bucket_df, cond_df, crosstab,
        rolling_stats, scan_df, selected_labels, nav_map, output_path
    )


if __name__ == "__main__":
    main()
