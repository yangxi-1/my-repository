import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')
import io, base64, html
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

REPORT_NAME = "report_indicator_breadth.html"
ROLLING_WINDOW = 60
BREADTH_THRESHOLDS = [0.30, 0.40, 0.50, 0.60]
GATE_SCAN_THRESHOLDS = [0.30, 0.35, 0.40, 0.45, 0.50, 0.55]
PLOT_GATE_THRESHOLDS = [0.30, 0.40, 0.50]
NAV_COLORS = ["#1a237e", "#3949ab", "#00897b", "#f9a825", "#c62828"]


def fig_to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    fig.clf()
    fig.canvas.draw_idle()
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def build_period_frame(daily_rets, breadth, breadth_ma5, chunk_size=IC_LAG):
    daily_rets = daily_rets.sort_index()
    breadth_lag1 = breadth.shift(1)
    breadth_ma5_lag1 = breadth_ma5.shift(1)
    records = []
    for i in range(0, len(daily_rets), chunk_size):
        chunk = daily_rets.iloc[i:i + chunk_size]
        if len(chunk) < chunk_size:
            continue
        start_date = chunk.index[0]
        end_date = chunk.index[-1]
        records.append({
            "period_start": start_date,
            "period_end": end_date,
            "period_ret": (1 + chunk).prod() - 1,
            "breadth_lag1": breadth_lag1.get(start_date, np.nan),
            "breadth_ma5_lag1": breadth_ma5_lag1.get(start_date, np.nan),
            "year": end_date.year,
        })
    period_df = pd.DataFrame(records)
    if period_df.empty:
        return period_df
    labels = [f"Q{i}" for i in range(1, 6)]
    period_df["breadth_quintile"] = pd.qcut(
        period_df["breadth_lag1"], q=5, labels=labels, duplicates="drop"
    )
    return period_df


def compute_breadth(close_pivot):
    daily_ret = close_pivot.pct_change()
    valid_count = daily_ret.notna().sum(axis=1)
    up_count = (daily_ret > 0).sum(axis=1)
    breadth = (up_count / valid_count.replace(0, np.nan)).rename("breadth")
    out = pd.DataFrame({
        "breadth": breadth,
        "up_count": up_count,
        "valid_count": valid_count,
    })
    out["breadth_ma5"] = out["breadth"].rolling(5).mean()
    out["breadth_ma10"] = out["breadth"].rolling(10).mean()
    out["breadth_ma20"] = out["breadth"].rolling(20).mean()
    return out


def make_time_series_chart(plt, breadth_df, base_nav):
    fig, ax1 = plt.subplots(figsize=(15, 6.5))
    ax1.plot(breadth_df.index, breadth_df["breadth"] * 100, color="#90caf9", linewidth=0.8, alpha=0.45, label="市场宽度")
    ax1.plot(breadth_df.index, breadth_df["breadth_ma5"] * 100, color="#1a237e", linewidth=1.5, label="宽度MA5")
    ax1.plot(breadth_df.index, breadth_df["breadth_ma20"] * 100, color="#00897b", linewidth=1.6, label="宽度MA20")
    ax1.axhline(50, color="#9e9e9e", linestyle="--", linewidth=0.9)
    ax1.set_ylabel("市场宽度 (%)", color="#1a237e")
    ax1.set_ylim(0, 100)
    ax1.grid(True, alpha=0.25)

    ax2 = ax1.twinx()
    ax2.plot(base_nav.index, base_nav.values, color="#c62828", linewidth=1.8, label="策略净值")
    ax2.set_ylabel("策略净值", color="#c62828")

    lines = ax1.get_lines() + ax2.get_lines()
    labels = [l.get_label() for l in lines]
    ax1.legend(lines, labels, loc="upper left", ncol=2, fontsize=10)
    ax1.set_title("市场宽度与策略净值走势（双轴）", fontsize=14, fontweight="bold")
    plt.tight_layout()
    return fig_to_base64(fig)


def make_bucket_chart(plt, bucket_df):
    fig, ax = plt.subplots(figsize=(10, 5))
    vals = bucket_df["平均下期收益"] * 100
    colors = ["#c62828" if v < 0 else "#1a237e" for v in vals]
    bars = ax.bar(bucket_df.index.astype(str), vals, color=colors, alpha=0.9)
    ax.axhline(0, color="#666", linewidth=0.8)
    ax.set_ylabel("平均5日收益 (%)")
    ax.set_title("不同市场宽度分位下的策略平均收益", fontsize=14, fontweight="bold")
    ax.grid(True, axis="y", alpha=0.25)
    for bar, val in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, val + (0.02 if val >= 0 else -0.08), f"{val:+.2f}%",
                ha="center", va="bottom" if val >= 0 else "top", fontsize=10, fontweight="bold")
    plt.tight_layout()
    return fig_to_base64(fig)


def make_heatmap_chart(plt, heatmap_df):
    plot_df = heatmap_df.copy()
    fig, ax = plt.subplots(figsize=(12, 4.8))
    arr = plot_df.values * 100
    im = ax.imshow(arr, cmap="RdYlGn", aspect="auto", vmin=np.nanmin(arr), vmax=np.nanmax(arr))
    ax.set_xticks(range(plot_df.shape[1]))
    ax.set_xticklabels(plot_df.columns)
    ax.set_yticks(range(plot_df.shape[0]))
    ax.set_yticklabels(plot_df.index)
    for i in range(plot_df.shape[0]):
        for j in range(plot_df.shape[1]):
            val = arr[i, j]
            if np.isnan(val):
                txt = "-"
                color = "black"
            else:
                txt = f"{val:+.2f}%"
                color = "white" if abs(val) > max(1.5, np.nanmax(np.abs(arr)) * 0.45) else "black"
            ax.text(j, i, txt, ha="center", va="center", fontsize=9, fontweight="bold", color=color)
    ax.set_title("宽度分位 × 年度：平均下期收益热力图", fontsize=14, fontweight="bold")
    cbar = plt.colorbar(im, ax=ax, shrink=0.9)
    cbar.set_label("平均5日收益 (%)")
    plt.tight_layout()
    return fig_to_base64(fig)


def make_gate_chart(plt, nav_map):
    fig, ax = plt.subplots(figsize=(14, 5.8))
    for i, (name, nav) in enumerate(nav_map.items()):
        ax.plot(nav.index, nav.values, label=name, linewidth=2 if i == 0 else 1.5,
                linestyle="--" if i == 0 else "-", color=NAV_COLORS[i % len(NAV_COLORS)])
    ax.set_title("宽度MA5(lag1)门控阈值回测净值对比", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.grid(True, alpha=0.25)
    ax.legend(fontsize=10, ncol=2)
    plt.tight_layout()
    return fig_to_base64(fig)


def make_hist_chart(plt, breadth):
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.hist(breadth.dropna() * 100, bins=30, color="#3949ab", alpha=0.88, edgecolor="white")
    ax.axvline(breadth.mean() * 100, color="#c62828", linestyle="--", linewidth=2, label=f"均值 {breadth.mean():.1%}")
    ax.axvline(breadth.median() * 100, color="#00897b", linestyle="--", linewidth=2, label=f"中位数 {breadth.median():.1%}")
    ax.set_title("市场宽度分布直方图", fontsize=14, fontweight="bold")
    ax.set_xlabel("市场宽度 (%)")
    ax.set_ylabel("频数")
    ax.grid(True, axis="y", alpha=0.25)
    ax.legend(fontsize=10)
    plt.tight_layout()
    return fig_to_base64(fig)


def make_corr_chart(plt, rolling_corr):
    fig, ax = plt.subplots(figsize=(14, 4.2))
    ax.plot(rolling_corr.index, rolling_corr.values, color="#1a237e", linewidth=1.3)
    ax.axhline(0, color="#666", linewidth=0.9, linestyle="--")
    ax.set_title(f"市场宽度(lag1) 与策略日收益的{ROLLING_WINDOW}日滚动相关", fontsize=13, fontweight="bold")
    ax.set_ylabel("相关系数")
    ax.grid(True, alpha=0.25)
    plt.tight_layout()
    return fig_to_base64(fig)


def fmt_pct(v, digits=2):
    if pd.isna(v):
        return "-"
    return f"{v:+.{digits}%}" if v < 0 else f"{v:.{digits}%}"


def fmt_num(v, digits=2):
    if pd.isna(v):
        return "-"
    return f"{v:.{digits}f}"


def cls_val(v):
    if pd.isna(v):
        return ""
    return "neg" if v < 0 else "pos"


def render_table(df, pct_cols=None, num_cols=None, title=None, index_name=None):
    pct_cols = pct_cols or []
    num_cols = num_cols or []
    html_parts = []
    if title:
        html_parts.append(f"<h3>{html.escape(title)}</h3>")
    html_parts.append('<div class="table-wrap"><table>')
    html_parts.append("<thead><tr>")
    if index_name is not None:
        html_parts.append(f"<th>{html.escape(index_name)}</th>")
    for col in df.columns:
        html_parts.append(f"<th>{html.escape(str(col))}</th>")
    html_parts.append("</tr></thead><tbody>")
    for idx, row in df.iterrows():
        html_parts.append("<tr>")
        if index_name is not None:
            html_parts.append(f"<td class=\"left strong\">{html.escape(str(idx))}</td>")
        for col, val in row.items():
            classes = []
            if col in pct_cols or col in num_cols:
                classes.append("num")
            if isinstance(val, (int, float, np.floating)) and col in (pct_cols + num_cols):
                classes.append(cls_val(val))
            if col in pct_cols:
                text = fmt_pct(val)
            elif col in num_cols:
                text = fmt_num(val)
            else:
                text = "-" if pd.isna(val) else str(val)
            html_parts.append(f"<td class=\"{' '.join(c for c in classes if c)}\">{html.escape(text)}</td>")
        html_parts.append("</tr>")
    html_parts.append("</tbody></table></div>")
    return "".join(html_parts)


def build_html(summary_cards, chart_map, table_sections, note_html):
    cards_html = "".join(
        f'<div class="card"><div class="label">{html.escape(label)}</div><div class="value {cls_name}">{html.escape(value)}</div></div>'
        for label, value, cls_name in summary_cards
    )
    sections = []
    for title, img, desc in chart_map:
        sections.append(f'''
        <section class="section">
            <h2>{html.escape(title)}</h2>
            <p class="desc">{html.escape(desc)}</p>
            <img src="data:image/png;base64,{img}" alt="{html.escape(title)}">
        </section>
        ''')
    for title, content in table_sections:
        sections.append(f'<section class="section"><h2>{html.escape(title)}</h2>{content}</section>')

    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>📊 市场环境指标分析 — 市场宽度(上涨家数比)</title>
<style>
:root {{
    --navy: #1a237e;
    --navy2: #283593;
    --bg: #f4f7fb;
    --surface: #ffffff;
    --text: #1f2937;
    --muted: #5f6b7a;
    --border: #dbe4f0;
    --green: #1b8a5a;
    --red: #c62828;
    --shadow: 0 10px 30px rgba(26,35,126,0.08);
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif; background: var(--bg); color: var(--text); }}
.container {{ max-width: 1480px; margin: 0 auto; padding: 28px 24px 48px; }}
.hero {{ background: linear-gradient(135deg, var(--navy), #3949ab); color: white; padding: 28px 32px; border-radius: 18px; box-shadow: var(--shadow); }}
.hero h1 {{ margin: 0 0 10px; font-size: 32px; }}
.hero p {{ margin: 6px 0; color: rgba(255,255,255,0.9); line-height: 1.7; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin: 22px 0 30px; }}
.card {{ background: var(--surface); border-radius: 14px; padding: 16px 18px; border: 1px solid var(--border); box-shadow: var(--shadow); }}
.card .label {{ color: var(--muted); font-size: 12px; letter-spacing: 0.3px; margin-bottom: 8px; }}
.card .value {{ font-size: 26px; font-weight: 700; color: var(--navy); }}
.card .value.pos {{ color: var(--green); }}
.card .value.neg {{ color: var(--red); }}
.section {{ background: var(--surface); border: 1px solid var(--border); border-radius: 18px; padding: 22px 24px; margin-top: 22px; box-shadow: var(--shadow); }}
.section h2 {{ margin: 0 0 8px; color: var(--navy); font-size: 22px; }}
.section h3 {{ margin: 18px 0 10px; color: var(--navy2); font-size: 17px; }}
.desc {{ margin: 0 0 16px; color: var(--muted); line-height: 1.7; }}
.note {{ background: #e8eaf6; color: #263238; border-left: 5px solid var(--navy); padding: 16px 18px; border-radius: 10px; line-height: 1.75; margin-top: 18px; }}
img {{ width: 100%; border-radius: 12px; border: 1px solid var(--border); background: white; }}
.table-wrap {{ overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); font-size: 13px; text-align: center; }}
th {{ background: var(--navy); color: white; position: sticky; top: 0; }}
tr:nth-child(even) {{ background: #f8faff; }}
td.left {{ text-align: left; }}
td.strong {{ font-weight: 700; }}
td.num {{ font-variant-numeric: tabular-nums; }}
td.pos {{ color: var(--green); font-weight: 700; }}
td.neg {{ color: var(--red); font-weight: 700; }}
.footer {{ margin-top: 28px; color: var(--muted); text-align: center; font-size: 12px; }}
</style>
</head>
<body>
<div class="container">
    <div class="hero">
        <h1>📊 市场环境指标分析 — 市场宽度(上涨家数比)</h1>
        <p>研究对象：中证1000成分股中总市值20-100亿的A股股票池；策略为每5个交易日选10只小盘股等权持有。</p>
        <p>目标：识别市场宽度收窄时的环境恶化，并评估以宽度MA5(lag1)进行门控降仓/空仓的有效性。</p>
    </div>
    <div class="note">{note_html}</div>
    <div class="cards">{cards_html}</div>
    {''.join(sections)}
    <div class="footer">生成文件：{REPORT_NAME}</div>
</div>
</body>
</html>'''


def main():
    print("[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    comp = load_index_components("20190101", "20260501")
    df_filtered = filter_stocks(df, comp)
    df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

    print("[2] 计算市场宽度...")
    close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    breadth_df = compute_breadth(close_pivot)
    print(f"  宽度有效天数: {breadth_df['breadth'].notna().sum():,}")
    print(f"  宽度均值: {breadth_df['breadth'].mean():.2%}")

    print("[3] 计算因子与基准策略收益...")
    factors = compute_all_factors(df_filtered)
    fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    dummy_signal = pd.Series(1.0, index=pd.DatetimeIndex(all_dates_list))
    daily_rets, _ = build_style_gated_portfolio(
        normed, fwd, rebal_dates, close_pivot, all_dates_list,
        dummy_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
    daily_rets = daily_rets.sort_index()
    weekly_rets = aggregate_to_weekly(daily_rets)
    base_metrics = calc_metrics(weekly_rets)
    yearly_metrics = calc_yearly(weekly_rets)
    base_nav = (1 + daily_rets).cumprod()
    print(f"  基准策略: Sharpe={base_metrics['sharpe']:+.2f} 累计={base_metrics['cum']:+.0%} 回撤={base_metrics['dd']:+.1%}")

    print("[4] 构建宽度条件分析...")
    period_df = build_period_frame(daily_rets, breadth_df["breadth"], breadth_df["breadth_ma5"])
    period_df = period_df.dropna(subset=["breadth_lag1", "breadth_ma5_lag1", "period_ret", "breadth_quintile"]).reset_index(drop=True)

    bucket_df = (
        period_df.groupby("breadth_quintile", observed=False)
        .agg(平均下期收益=("period_ret", "mean"), 胜率=("period_ret", lambda s: (s > 0).mean()), 样本数=("period_ret", "size"), 宽度均值=("breadth_lag1", "mean"))
        .reindex([f"Q{i}" for i in range(1, 6)])
    )
    bucket_df.index = ["Q1(最窄)", "Q2", "Q3", "Q4", "Q5(最宽)"]

    cond_rows = []
    for threshold in BREADTH_THRESHOLDS:
        sample = period_df[period_df["breadth_lag1"] < threshold]
        cond_rows.append({
            "条件": f"宽度 < {threshold:.0%}",
            "样本数": len(sample),
            "占比": len(sample) / len(period_df) if len(period_df) else np.nan,
            "平均下期收益": sample["period_ret"].mean(),
            "胜率": (sample["period_ret"] > 0).mean() if len(sample) else np.nan,
        })
    conditional_df = pd.DataFrame(cond_rows).set_index("条件")

    rolling_corr = breadth_df["breadth"].shift(1).reindex(daily_rets.index).rolling(ROLLING_WINDOW).corr(daily_rets)
    corr_summary = pd.DataFrame({
        "指标": [f"{ROLLING_WINDOW}日相关均值", f"{ROLLING_WINDOW}日相关中位数", f"{ROLLING_WINDOW}日相关最小值", f"{ROLLING_WINDOW}日相关最大值"],
        "数值": [rolling_corr.mean(), rolling_corr.median(), rolling_corr.min(), rolling_corr.max()],
    }).set_index("指标")

    heatmap_df = period_df.pivot_table(index="breadth_quintile", columns="year", values="period_ret", aggfunc="mean")
    heatmap_df = heatmap_df.reindex([f"Q{i}" for i in range(1, 6)])
    heatmap_df.index = ["Q1(最窄)", "Q2", "Q3", "Q4", "Q5(最宽)"]

    print("[5] 扫描宽度MA5(lag1)门控阈值...")
    breadth_ma5_lag1 = breadth_df["breadth_ma5"].shift(1)
    gating_results = []
    plot_navs = {"无门控(基准)": base_nav}
    for threshold in GATE_SCAN_THRESHOLDS:
        name = f"阈值 {threshold:.0%} 空仓"
        gated_daily, gated_log = build_style_gated_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            breadth_ma5_lag1, gate_threshold=threshold, full_pos=1.0, reduced_pos=0.0)
        gated_daily = gated_daily.sort_index()
        gated_weekly = aggregate_to_weekly(gated_daily)
        m = calc_metrics(gated_weekly)
        low_days = sum(1 for row in gated_log if row["position"] < 1.0) if gated_log else 0
        low_pct = low_days / len(gated_log) if gated_log else 0
        gating_results.append({
            "规则": name,
            "阈值": threshold,
            "累计收益": m["cum"],
            "年化收益": m["ann_ret"],
            "最大回撤": m["dd"],
            "Sharpe": m["sharpe"],
            "Calmar": m["calmar"],
            "空仓占比": low_pct,
        })
        if threshold in PLOT_GATE_THRESHOLDS:
            plot_navs[name] = (1 + gated_daily).cumprod()
        print(f"  {name}: Sharpe={m['sharpe']:+.2f} 累计={m['cum']:+.0%} 空仓占比={low_pct:.1%}")

    gating_df = pd.DataFrame(gating_results).sort_values("阈值").set_index("规则")
    best_gate_row = gating_df.sort_values("Sharpe", ascending=False).iloc[0]

    print("[6] 生成图表...")
    plt = _init_mpl()
    chart_time = make_time_series_chart(plt, breadth_df, base_nav)
    chart_bucket = make_bucket_chart(plt, bucket_df)
    chart_heat = make_heatmap_chart(plt, heatmap_df)
    chart_gate = make_gate_chart(plt, plot_navs)
    chart_hist = make_hist_chart(plt, breadth_df["breadth"])
    chart_corr = make_corr_chart(plt, rolling_corr.dropna())

    print("[7] 生成HTML报告...")
    yearly_df = pd.DataFrame(yearly_metrics).T
    yearly_df.index = yearly_df.index.astype(str)

    summary_cards = [
        ("宽度均值", f"{breadth_df['breadth'].mean():.1%}", ""),
        ("宽度<40%占比", f"{(breadth_df['breadth'] < 0.40).mean():.1%}", "neg" if (breadth_df['breadth'] < 0.40).mean() > 0.35 else ""),
        ("基准累计收益", f"{base_metrics['cum']:+.0%}", "pos" if base_metrics["cum"] >= 0 else "neg"),
        ("基准Sharpe", f"{base_metrics['sharpe']:+.2f}", "pos" if base_metrics["sharpe"] >= 0 else "neg"),
        ("滚动相关均值", f"{rolling_corr.mean():+.2f}", "pos" if rolling_corr.mean() >= 0 else "neg"),
        ("最佳门控阈值", f"{best_gate_row['阈值']:.0%}", ""),
    ]

    note_html = (
        f"<strong>方法说明：</strong>宽度 = 当日上涨股票数 / 有效股票总数；有效股票池为中证1000成分中总市值20-100亿股票。"
        f"策略基准完全复用 <code>build_style_gated_portfolio</code>，仅将门控阈值设为 -999 以关闭门控。"
        f"门控测试使用 <code>breadth_MA5.shift(1)</code>，即用前一交易日信号决定当日仓位，避免前视偏差。"
        f"<br><strong>参数摘要：</strong>每{IC_LAG}日调仓，选股数={SELECT_N}，小盘初筛Top={TOP_PCT:.0%}，单边成本={COST_PER_SIDE:.2%}，评分因子={', '.join(SCORING_FACTORS)}。"
    )

    chart_map = [
        ("时间序列：市场宽度 + 策略净值", chart_time, "左轴展示宽度原始值及均线，右轴展示无门控基准策略净值。"),
        ("分桶分析：宽度分位对应的平均策略收益", chart_bucket, "将宽度(lag1)划分为5个分位，观察未来一个调仓周期(5日)收益差异。"),
        ("年度交叉分析：宽度分位 × 年度平均收益", chart_heat, "用于识别宽度环境在不同年份对策略表现的影响是否稳定。"),
        ("门控回测：不同宽度阈值的净值曲线", chart_gate, "若 breadth_MA5_lag1 < 阈值，则当日空仓；对比不同阈值下的净值路径。"),
        ("宽度分布直方图", chart_hist, "查看历史上宽度收窄与扩散出现的频率。"),
        ("滚动相关：宽度与策略日收益", chart_corr, f"使用{ROLLING_WINDOW}日滚动窗口，观察市场环境与策略收益的同步性。"),
    ]

    table_sections = [
        ("宽度分位统计表", render_table(bucket_df, pct_cols=["平均下期收益", "胜率", "宽度均值"], num_cols=["样本数"], index_name="宽度分位")),
        ("条件分析：低宽度下的未来收益", render_table(conditional_df, pct_cols=["占比", "平均下期收益", "胜率"], num_cols=["样本数"], index_name="条件")),
        ("滚动相关摘要", render_table(corr_summary, num_cols=["数值"], index_name="统计项")),
        ("门控阈值扫描结果", render_table(gating_df, pct_cols=["阈值", "累计收益", "年化收益", "最大回撤", "空仓占比"], num_cols=["Sharpe", "Calmar"], index_name="门控规则")),
        ("基准策略年度表现", render_table(yearly_df, pct_cols=["cum", "ann_ret", "dd", "win_rate"], num_cols=["sharpe", "calmar", "n"], index_name="年份")),
        ("宽度分位 × 年度均值表", render_table(heatmap_df, pct_cols=list(heatmap_df.columns), index_name="宽度分位")),
    ]

    html_text = build_html(summary_cards, chart_map, table_sections, note_html)
    output_path = os.path.join(os.path.dirname(__file__), REPORT_NAME)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_text)
    print(f"  HTML报告已生成: {output_path}")


if __name__ == "__main__":
    main()
