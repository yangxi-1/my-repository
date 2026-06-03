"""
小市值因子回测 — 中证1000 市值筛选(20-100亿)
=============================================
仅使用小市值因子，在20-100亿市值区间做多空回测。
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
import io, base64

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import group_backtest, compute_forward_returns
from multi_factor import zscore_cross_section
from config import N_GROUPS, IC_LAG, TUSHARE_TOKEN, CACHE_DIR

MCAP_LOW  = 20_0000
MCAP_HIGH = 100_0000

# ============================================================
# 数据加载 (复用)
# ============================================================
def load_cached(start, end):
    path = os.path.join(CACHE_DIR, f"market_data_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}")
    return pd.read_parquet(path)

def load_index_components(start, end, index_code="000852.SH", index_name="zz1000"):
    path = os.path.join(CACHE_DIR, f"{index_name}_components_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}")
    df = pd.read_parquet(path)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    result = {}
    for d, grp in df.groupby("trade_date"):
        result[d] = set(grp["ts_code"].tolist())
    return result

def filter_stocks(df, comp):
    if comp:
        snap_dates = sorted(comp.keys())
        keep = pd.Series(False, index=df.index)
        for i, sd in enumerate(snap_dates):
            codes = comp[sd]
            nd = snap_dates[i+1] if i+1 < len(snap_dates) else pd.Timestamp("2099-12-31")
            keep |= ((df["trade_date"] >= sd) & (df["trade_date"] < nd) & df["ts_code"].isin(codes))
        df = df[keep]
    df = df[~df["ts_code"].str.startswith("688")]
    df = df[~df["ts_code"].str.startswith("300")]
    df = df[~(df["ts_code"].str.endswith(".BJ") | df["ts_code"].str.startswith("4") | df["ts_code"].str.startswith("8"))]
    try:
        import tushare as ts
        ts.set_token(TUSHARE_TOKEN)
        pro = ts.pro_api()
        st = pro.stock_basic(fields="ts_code,name")
        st_codes = st[st["name"].str.contains(r"ST|退", case=False, na=False)]["ts_code"].tolist()
        df = df[~df["ts_code"].isin(st_codes)]
    except Exception:
        pass
    return df.reset_index(drop=True)

def filter_by_mcap(df, low=MCAP_LOW, high=MCAP_HIGH):
    if "total_mv" not in df.columns:
        return df
    before = df["ts_code"].nunique()
    df = df[(df["total_mv"] >= low) & (df["total_mv"] <= high)].reset_index(drop=True)
    after = df["ts_code"].nunique()
    print(f"  市值筛选 [{low/10000:.0f}亿, {high/10000:.0f}亿]: {before} → {after} 只")
    return df


# ============================================================
# 回测核心
# ============================================================
def calc_metrics(ls_series):
    if len(ls_series) == 0:
        return None
    nav = (1 + ls_series).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd_series = nav / nav.expanding().max() - 1
    dd = float(dd_series.min())
    ppy = 252 / IC_LAG
    ann_ret = ls_series.mean() * ppy
    ann_vol = ls_series.std() * np.sqrt(ppy)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0
    win_rate = (ls_series > 0).mean()
    return {"cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
            "calmar": calmar, "win_rate": win_rate, "n": len(ls_series)}


def calc_yearly_metrics(ls_series):
    """逐年计算指标"""
    years = sorted(set(d.year for d in ls_series.index))
    results = {}
    for year in years:
        mask = [d.year == year for d in ls_series.index]
        yr = ls_series[mask]
        if len(yr) < 3:
            continue
        nav = (1 + yr).cumprod()
        cum = float(nav.iloc[-1]) - 1
        dd_s = nav / nav.expanding().max() - 1
        dd = float(dd_s.min())
        ppy = 252 / IC_LAG
        ann_ret = yr.mean() * ppy
        ann_vol = yr.std() * np.sqrt(ppy)
        sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
        calmar = ann_ret / abs(dd) if dd != 0 else 0
        win_rate = (yr > 0).mean()
        results[year] = {
            "cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
            "calmar": calmar, "win_rate": win_rate, "n": len(yr),
        }
    return results


def calc_group_yearly(gr, n_groups):
    """每组分年度收益 (group_backtest returns integer column keys 1..n_groups)"""
    years = sorted(set(d.year for d in gr.index))
    result = {}
    for year in years:
        mask = [d.year == year for d in gr.index]
        yr = gr[mask]
        if len(yr) < 3:
            continue
        row = {}
        for g in range(1, n_groups + 1):
            if g in yr.columns:
                nav = (1 + yr[g]).cumprod()
                row[f"G{g}"] = float(nav.iloc[-1]) - 1
        if "long_short" in yr.columns:
            nav = (1 + yr["long_short"]).cumprod()
            row["多空"] = float(nav.iloc[-1]) - 1
        result[year] = row
    return result


# ============================================================
# HTML报告
# ============================================================
def generate_html(nav_sc, nav_vroc, gr, full_m, vroc_m,
                  yearly_m, yearly_groups, mcap_stats):
    html = []
    html.append("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>小市值因子回测 — 中证1000 市值20-100亿</title>
<style>
body { font-family: 'Segoe UI', Arial, sans-serif; max-width: 1400px; margin: 0 auto; padding: 20px; background: #f5f5f5; }
h1 { color: #1a237e; border-bottom: 3px solid #1a237e; padding-bottom: 10px; }
h2 { color: #283593; margin-top: 30px; border-left: 4px solid #1a237e; padding-left: 10px; }
.summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 20px 0; }
.card { background: white; border-radius: 8px; padding: 16px; box-shadow: 0 2px 6px rgba(0,0,0,0.1); text-align: center; }
.card .label { font-size: 12px; color: #666; margin-bottom: 4px; }
.card .value { font-size: 24px; font-weight: bold; }
.card .value.pos { color: #2e7d32; }
.card .value.neg { color: #c62828; }
table { border-collapse: collapse; width: 100%; margin: 15px 0; background: white; box-shadow: 0 1px 3px rgba(0,0,0,0.12); }
th, td { padding: 8px 12px; text-align: center; border: 1px solid #e0e0e0; font-size: 13px; }
th { background: #1a237e; color: white; font-weight: 600; }
tr:nth-child(even) { background: #f8f9ff; }
.pos { color: #2e7d32; font-weight: bold; }
.neg { color: #c62828; font-weight: bold; }
.highlight { background: #e8eaf6 !important; font-weight: bold; }
.note { background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; color: #333; }
img { max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }
footer { margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }
</style>
</head>
<body>
""")

    html.append('<h1>📊 小市值因子回测 — 中证1000 市值20-100亿</h1>')

    html.append(f"""
<div class="note">
<strong>策略说明：</strong>在中证1000成分股中，仅保留总市值20-100亿的股票（日均{mcap_stats['avg_stocks']:.0f}只），
使用小市值因子(−log(总市值))做分组回测。Top组做多、Bottom组做空，周频调仓(5天)。<br>
<strong>回测区间：</strong>2019-01 ~ 2026-05 | <strong>分组数：</strong>{N_GROUPS}组
</div>
""")

    # ---- 核心指标卡片 ----
    def val_cls(v):
        return "pos" if v >= 0 else "neg"

    html.append('<h2>📈 核心指标</h2>')
    html.append('<div class="summary">')
    cards = [
        ("Sharpe Ratio", f"{full_m['sharpe']:+.2f}", val_cls(full_m['sharpe'])),
        ("累计收益", f"{full_m['cum']:+.1%}", val_cls(full_m['cum'])),
        ("年化收益", f"{full_m['ann_ret']:+.1%}", val_cls(full_m['ann_ret'])),
        ("最大回撤", f"{full_m['dd']:+.1%}", val_cls(full_m['dd'])),
        ("Calmar", f"{full_m['calmar']:+.2f}", val_cls(full_m['calmar'])),
        ("胜率", f"{full_m['win_rate']:.0%}", val_cls(full_m['win_rate'] - 0.5)),
        ("调仓次数", f"{full_m['n']}", "pos"),
    ]
    for label, value, cls in cards:
        html.append(f'<div class="card"><div class="label">{label}</div><div class="value {cls}">{value}</div></div>')
    html.append('</div>')

    # ---- 净值曲线 ----
    html.append('<h2>📉 净值曲线</h2>')
    b64 = generate_nav_chart(nav_sc, nav_vroc)
    html.append(f'<img src="data:image/png;base64,{b64}">')

    # ---- 年度回撤曲线 ----
    html.append('<h2>📉 回撤曲线</h2>')
    b64_dd = generate_dd_chart(nav_sc)
    html.append(f'<img src="data:image/png;base64,{b64_dd}">')

    # ---- 年度明细表 ----
    html.append('<h2>📅 年度明细</h2>')
    html.append('<table><thead><tr>')
    html.append('<th>年份</th><th>年收益</th><th>年化收益</th><th>最大回撤</th><th>Sharpe</th><th>Calmar</th><th>胜率</th><th>调仓次数</th>')
    html.append('</tr></thead><tbody>')

    years = sorted(yearly_m.keys())
    for year in years:
        m = yearly_m[year]
        cls_ret = "pos" if m["cum"] >= 0 else "neg"
        cls_dd = "neg"
        html.append(f'<tr>')
        html.append(f'<td><strong>{year}</strong></td>')
        html.append(f'<td class="{cls_ret}">{m["cum"]:+.1%}</td>')
        html.append(f'<td class="{cls_ret}">{m["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="{cls_dd}">{m["dd"]:+.1%}</td>')
        html.append(f'<td class="{cls_ret}">{m["sharpe"]:+.2f}</td>')
        html.append(f'<td>{m["calmar"]:+.2f}</td>')
        html.append(f'<td>{m["win_rate"]:.0%}</td>')
        html.append(f'<td>{m["n"]}</td>')
        html.append('</tr>')

    # 全期汇总行
    html.append(f'<tr class="highlight">')
    html.append(f'<td><strong>全期</strong></td>')
    html.append(f'<td class="{val_cls(full_m["cum"])}">{full_m["cum"]:+.1%}</td>')
    html.append(f'<td class="{val_cls(full_m["ann_ret"])}">{full_m["ann_ret"]:+.1%}</td>')
    html.append(f'<td class="neg">{full_m["dd"]:+.1%}</td>')
    html.append(f'<td class="{val_cls(full_m["sharpe"])}">{full_m["sharpe"]:+.2f}</td>')
    html.append(f'<td>{full_m["calmar"]:+.2f}</td>')
    html.append(f'<td>{full_m["win_rate"]:.0%}</td>')
    html.append(f'<td>{full_m["n"]}</td>')
    html.append('</tr>')
    html.append('</tbody></table>')

    # ---- 年度分组收益 ----
    html.append('<h2>📊 年度分组收益</h2>')
    html.append('<div class="note">G1=因子值最高(最小市值), G5=因子值最低(最大市值), 多空=G1-G5</div>')
    html.append('<table><thead><tr><th>年份</th>')
    for g in range(1, N_GROUPS + 1):
        html.append(f'<th>G{g}</th>')
    html.append('<th>多空</th></tr></thead><tbody>')

    for year in years:
        row = yearly_groups.get(year, {})
        html.append('<tr>')
        html.append(f'<td><strong>{year}</strong></td>')
        for g in range(1, N_GROUPS + 1):
            v = row.get(f"G{g}")
            if v is not None:
                cls = "pos" if v >= 0 else "neg"
                html.append(f'<td class="{cls}">{v:+.1%}</td>')
            else:
                html.append('<td>—</td>')
        ls = row.get("多空")
        if ls is not None:
            cls = "pos" if ls >= 0 else "neg"
            html.append(f'<td class="{cls}"><strong>{ls:+.1%}</strong></td>')
        else:
            html.append('<td>—</td>')
        html.append('</tr>')
    html.append('</tbody></table>')

    # ---- 分组累计净值图 ----
    html.append('<h2>📈 分组累计净值</h2>')
    b64_groups = generate_group_chart(gr)
    html.append(f'<img src="data:image/png;base64,{b64_groups}">')

    # ---- 年度收益柱状图 ----
    html.append('<h2>📊 年度收益柱状图</h2>')
    b64_bar = generate_yearly_bar(yearly_m)
    html.append(f'<img src="data:image/png;base64,{b64_bar}">')

    # ---- vs 基准 ----
    html.append('<h2>⚡ vs negVROC 基准</h2>')
    html.append('<table><thead><tr><th>指标</th><th>小市值因子</th><th>negVROC基准</th></tr></thead><tbody>')
    pairs = [
        ("Sharpe", full_m["sharpe"], vroc_m["sharpe"], "+.2f"),
        ("累计收益", full_m["cum"], vroc_m["cum"], "+.1%"),
        ("最大回撤", full_m["dd"], vroc_m["dd"], "+.1%"),
        ("Calmar", full_m["calmar"], vroc_m["calmar"], "+.2f"),
        ("胜率", full_m["win_rate"], vroc_m["win_rate"], ".0%"),
    ]
    for label, v1, v2, fmt in pairs:
        c1 = "pos" if v1 > v2 else ("neg" if v1 < v2 else "")
        c2 = "pos" if v2 > v1 else ("neg" if v2 < v1 else "")
        if "回撤" in label:
            c1 = "pos" if v1 > v2 else "neg"
            c2 = "pos" if v2 > v1 else "neg"
        html.append(f'<tr><td><strong>{label}</strong></td>')
        html.append(f'<td class="{c1}">{v1:{fmt}}</td>')
        html.append(f'<td class="{c2}">{v2:{fmt}}</td></tr>')
    html.append('</tbody></table>')

    html.append("""
<footer>
📊 小市值因子回测 — 中证1000 市值20-100亿 | 数据: Tushare 2019-2026 | Generated by Copilot
</footer>
</body></html>""")

    path = os.path.join(os.path.dirname(__file__), "report_mcap_smallcap.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    return path


# ============================================================
# 图表生成
# ============================================================
def _init_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Microsoft YaHei", "SimHei", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def generate_nav_chart(nav_sc, nav_vroc):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 5))
    ax.plot(nav_sc.index, nav_sc.values, label="小市值因子", color="#1a237e", linewidth=2)
    ax.plot(nav_vroc.index, nav_vroc.values, label="negVROC基准", color="#999", linewidth=1.2, linestyle="--")
    ax.axhline(1, color="#ccc", linewidth=0.8)
    ax.fill_between(nav_sc.index, 1, nav_sc.values,
                    where=nav_sc.values >= 1, alpha=0.15, color="#2e7d32")
    ax.fill_between(nav_sc.index, 1, nav_sc.values,
                    where=nav_sc.values < 1, alpha=0.15, color="#c62828")
    ax.set_title("净值曲线: 小市值因子 vs negVROC", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.legend(fontsize=11)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_dd_chart(nav):
    plt = _init_mpl()
    dd = nav / nav.expanding().max() - 1
    fig, ax = plt.subplots(figsize=(14, 3.5))
    ax.fill_between(dd.index, 0, dd.values, color="#c62828", alpha=0.5)
    ax.plot(dd.index, dd.values, color="#c62828", linewidth=0.8)
    ax.set_title("回撤曲线", fontsize=14, fontweight="bold")
    ax.set_ylabel("回撤 (%)")
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_group_chart(gr):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 5))
    colors = ["#1a237e", "#283593", "#3949ab", "#5c6bc0", "#9fa8da"]
    for g in range(1, N_GROUPS + 1):
        if g in gr.columns:
            nav = (1 + gr[g]).cumprod()
            ax.plot(nav.index, nav.values, label=f"G{g}", color=colors[g-1], linewidth=1.5)
    if "long_short" in gr.columns:
        nav_ls = (1 + gr["long_short"]).cumprod()
        ax.plot(nav_ls.index, nav_ls.values, label="多空(G1-G5)", color="#c62828",
                linewidth=2.5, linestyle="--")
    ax.axhline(1, color="#ccc", linewidth=0.8)
    ax.set_title("分组累计净值", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.legend(fontsize=10)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_yearly_bar(yearly_m):
    plt = _init_mpl()
    years = sorted(yearly_m.keys())
    rets = [yearly_m[y]["cum"] for y in years]
    dds = [yearly_m[y]["dd"] for y in years]

    fig, ax = plt.subplots(figsize=(12, 5))
    x = np.arange(len(years))
    width = 0.35

    bars1 = ax.bar(x - width/2, [r * 100 for r in rets], width, label="年收益(%)",
                   color=["#2e7d32" if r >= 0 else "#c62828" for r in rets], alpha=0.8)
    bars2 = ax.bar(x + width/2, [d * 100 for d in dds], width, label="最大回撤(%)",
                   color="#ff8a80", alpha=0.6)

    ax.set_xticks(x)
    ax.set_xticklabels([str(y) for y in years], fontsize=12)
    ax.set_ylabel("百分比 (%)")
    ax.set_title("年度收益 & 回撤", fontsize=14, fontweight="bold")
    ax.legend(fontsize=11)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.grid(True, alpha=0.3, axis="y")

    for bar, val in zip(bars1, rets):
        ax.text(bar.get_x() + bar.get_width()/2, bar.get_height(),
                f"{val:+.0%}", ha="center", va="bottom" if val >= 0 else "top",
                fontsize=10, fontweight="bold")

    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


# ============================================================
# 主流程
# ============================================================
def run():
    print("=" * 110)
    print("  小市值因子回测 — 中证1000 市值20-100亿")
    print("=" * 110)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)

    comp = load_index_components("20190101", "20260501")
    df = filter_stocks(df, comp)
    print(f"  ZZ1000过滤后: {df['ts_code'].nunique()} 只 | {len(df):,} 条")

    # --- 市值筛选 ---
    print("\n[1.5] 市值筛选...")
    df = filter_by_mcap(df, MCAP_LOW, MCAP_HIGH)
    n_stocks = df["ts_code"].nunique()
    print(f"  最终股票池: {n_stocks} 只 | {len(df):,} 条")

    mcap_per_day = df.groupby("trade_date")["ts_code"].nunique()
    mcap_stats = {
        "avg_stocks": mcap_per_day.mean(),
        "min_stocks": mcap_per_day.min(),
        "max_stocks": mcap_per_day.max(),
    }
    print(f"  日均: {mcap_stats['avg_stocks']:.0f} 只  范围: [{mcap_stats['min_stocks']}, {mcap_stats['max_stocks']}]")

    # --- 2. 因子 ---
    print("\n[2] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    # 小市值因子
    sc_factor = zscore_cross_section(factors["small_cap"])
    print(f"  小市值因子: {sc_factor.shape}")

    # negVROC基准
    vroc_factor = zscore_cross_section(factors["vroc_12"]) * (-1)

    # --- 3. 分组回测 ---
    print("\n[3] 分组回测...")
    gr_sc = group_backtest(sc_factor, fwd, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
    gr_vroc = group_backtest(vroc_factor, fwd, n_groups=N_GROUPS, rebalance_freq=IC_LAG)

    ls_sc = gr_sc["long_short"]
    ls_vroc = gr_vroc["long_short"]

    # 净值
    nav_sc = (1 + ls_sc).cumprod()
    nav_vroc = (1 + ls_vroc).cumprod()

    # --- 4. 指标 ---
    print("\n[4] 计算指标...")
    full_m = calc_metrics(ls_sc)
    vroc_m = calc_metrics(ls_vroc)
    yearly_m = calc_yearly_metrics(ls_sc)
    yearly_groups = calc_group_yearly(gr_sc, N_GROUPS)

    # 打印
    print(f"\n  小市值最终净值: {nav_sc.iloc[-1]:.4f} (累计 {full_m['cum']:+.1%})")
    print(f"  negVROC最终净值: {nav_vroc.iloc[-1]:.4f} (累计 {vroc_m['cum']:+.1%})")

    print(f"\n{'='*110}")
    print(f"  核心结果")
    print(f"{'='*110}")
    print(f"  小市值因子  Sharpe={full_m['sharpe']:+.2f}  累计={full_m['cum']:+.1%}  "
          f"回撤={full_m['dd']:+.1%}  Calmar={full_m['calmar']:+.2f}  胜率={full_m['win_rate']:.0%}")
    print(f"  negVROC     Sharpe={vroc_m['sharpe']:+.2f}  累计={vroc_m['cum']:+.1%}  "
          f"回撤={vroc_m['dd']:+.1%}  Calmar={vroc_m['calmar']:+.2f}  胜率={vroc_m['win_rate']:.0%}")

    # 年度明细
    print(f"\n{'='*110}")
    print(f"  年度明细")
    print(f"{'='*110}")
    print(f"  {'年份':>6s}  {'年收益':>10s}  {'最大回撤':>10s}  {'Sharpe':>8s}  {'Calmar':>8s}  {'胜率':>6s}  {'调仓':>5s}")
    print(f"  {'-'*65}")
    cum_acc = 0
    for year in sorted(yearly_m.keys()):
        m = yearly_m[year]
        cum_acc = (1 + cum_acc) * (1 + m["cum"]) - 1
        print(f"  {year:>6d}  {m['cum']:>+9.1%}  {m['dd']:>+9.1%}  {m['sharpe']:>+7.2f}  "
              f"{m['calmar']:>+7.2f}  {m['win_rate']:>5.0%}  {m['n']:>5d}")

    # 分组收益
    print(f"\n  年度分组收益:")
    print(f"  {'年份':>6s}", end="")
    for g in range(1, N_GROUPS + 1):
        print(f"  {'G'+str(g):>8s}", end="")
    print(f"  {'多空':>8s}")
    print(f"  {'-'*60}")
    for year in sorted(yearly_groups.keys()):
        row = yearly_groups[year]
        print(f"  {year:>6d}", end="")
        for g in range(1, N_GROUPS + 1):
            v = row.get(f"G{g}", 0)
            print(f"  {v:>+7.1%}", end="")
        ls = row.get("多空", 0)
        print(f"  {ls:>+7.1%}")

    # --- 5. HTML ---
    print(f"\n[5] 生成HTML报告...")
    path = generate_html(nav_sc, nav_vroc, gr_sc, full_m, vroc_m,
                         yearly_m, yearly_groups, mcap_stats)
    print(f"  已保存: {path}")

    print(f"\n{'='*110}")
    print(f"  回测完成")
    print(f"{'='*110}")


if __name__ == "__main__":
    run()
