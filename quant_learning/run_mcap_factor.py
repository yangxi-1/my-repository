"""
中证1000 市值筛选(20-100亿) 环境×因子 热力图分析
=================================================
在中证1000股票池基础上，仅保留总市值20-100亿的股票，
分析因子有效性是否仍存在反转，是否有长期有效因子。
增加逐年分析以观察因子稳定性。
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from collections import Counter

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import group_backtest, compute_forward_returns
from multi_factor import zscore_cross_section
from config import N_GROUPS, IC_LAG, TUSHARE_TOKEN, CACHE_DIR

# 市值筛选阈值 (tushare total_mv 单位: 万元)
MCAP_LOW  = 20_0000   # 20亿 = 200000万
MCAP_HIGH = 100_0000   # 100亿 = 1000000万

# ============================================================
# 数据加载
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
    # 剔除双创、北交所
    df = df[~df["ts_code"].str.startswith("688")]
    df = df[~df["ts_code"].str.startswith("300")]
    df = df[~(df["ts_code"].str.endswith(".BJ") | df["ts_code"].str.startswith("4") | df["ts_code"].str.startswith("8"))]
    # 剔除ST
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
    """按总市值筛选: 仅保留 low <= total_mv <= high 的记录"""
    if "total_mv" not in df.columns:
        print("  ⚠️ 数据中无 total_mv 列，跳过市值筛选")
        return df
    before = df["ts_code"].nunique()
    df = df[(df["total_mv"] >= low) & (df["total_mv"] <= high)].reset_index(drop=True)
    after = df["ts_code"].nunique()
    print(f"  市值筛选 [{low/10000:.0f}亿, {high/10000:.0f}亿]: {before} → {after} 只")
    return df

def merge_financial(df):
    path = os.path.join(CACHE_DIR, "financial_basic.parquet")
    if not os.path.exists(path):
        return df
    fb = pd.read_parquet(path)
    fb["trade_date"] = pd.to_datetime(fb["trade_date"])
    df = df.sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    fb = fb.sort_values(["ts_code", "trade_date"])
    for col in ["pe_ttm", "pb"]:
        if col in fb.columns:
            sub = fb[["ts_code", "trade_date", col]].dropna(subset=[col])
            left = df[["ts_code", "trade_date"]].copy()
            left["_idx"] = left.index
            left = left.sort_values("trade_date")
            m = pd.merge_asof(left, sub.sort_values("trade_date"),
                              on="trade_date", by="ts_code", direction="backward")
            m = m.set_index("_idx").sort_index()
            df[col] = m[col].values
    return df


# ============================================================
# 环境检测
# ============================================================
def build_market_index(df):
    close = df.pivot(index="trade_date", columns="ts_code", values="close")
    return close.mean(axis=1).sort_index()

def detect_vol_regime(market, rw=20, es=20, lb=120):
    ret = market.pct_change()
    rvol = ret.rolling(rw).std() * np.sqrt(252)
    evol = np.sqrt(ret.ewm(span=es).var()) * np.sqrt(252)
    rm = rvol.rolling(lb, min_periods=60).median()
    em = evol.rolling(lb, min_periods=60).median()
    regime = pd.Series("low_vol", index=market.index)
    regime[evol > em] = "high_vol"
    regime[(rvol > rm) & (evol > em)] = "high_vol"
    regime[(rvol <= rm) & (evol <= em)] = "low_vol"
    return regime, rvol, evol

def calc_adx(market, p=14):
    high = market.rolling(2).max()
    low = market.rolling(2).min()
    pdm = high.diff().clip(lower=0)
    mdm = (-low.diff()).clip(lower=0)
    mask = pdm < mdm; pdm[mask] = 0; mdm[~mask] = 0
    tr = pd.concat([high-low, (high-market.shift(1)).abs(), (low-market.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=p).mean()
    pdi = 100 * pdm.ewm(span=p).mean() / atr
    mdi = 100 * mdm.ewm(span=p).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(span=p).mean(), pdi, mdi

def calc_er(market, p=10):
    net = (market - market.shift(p)).abs()
    path = market.diff().abs().rolling(p).sum()
    return net / path.replace(0, np.nan)

def detect_trend(market):
    ma_s, ma_l = market.rolling(20).mean(), market.rolling(60).mean()
    adx, _, _ = calc_adx(market, 14)
    er = calc_er(market, 10)
    d = pd.Series("neutral", index=market.index)
    d[(ma_s > ma_l) & (market > ma_s)] = "up"
    d[(ma_s < ma_l) & (market < ma_s)] = "down"
    s = pd.Series("weak", index=market.index)
    s[(adx > 25) & (er > 0.5)] = "strong"
    s[(adx < 20) & (er < 0.3)] = "none"
    return d, s

def _raw_regime(vol, td, ts):
    r = pd.Series("range_quiet", index=vol.index)
    for i in r.index:
        v, d, s = vol.get(i, "low_vol"), td.get(i, "neutral"), ts.get(i, "none")
        if d == "up" and s in ("strong", "weak"):
            r[i] = "bull_volatile" if v == "high_vol" else "bull_trend"
        elif d == "down" and s in ("strong", "weak"):
            r[i] = "bear_volatile" if v == "high_vol" else "bear_trend"
        elif v == "high_vol":
            r[i] = "choppy"
    return r

def smooth_regime(vol, td, ts, min_hold=10, confirm=3):
    raw = _raw_regime(vol, td, ts)
    dates = raw.index
    out = pd.Series("range_quiet", index=dates)
    cur = raw.iloc[0]; hold = 0; cand = None; cc = 0
    for i, date in enumerate(dates):
        r = raw.iloc[i]; hold += 1
        if r != cur:
            if hold < min_hold:
                out.iloc[i] = cur; cand, cc = None, 0; continue
            if r == cand: cc += 1
            else: cand, cc = r, 1
            if cc >= confirm:
                cur = cand; hold, cand, cc = 0, None, 0
        else:
            cand, cc = None, 0
        out.iloc[i] = cur
    return out, raw

STATE_LABELS = {
    "bull_trend":    "🐂📈 牛市趋势",
    "bear_trend":    "🐻📉 熊市趋势",
    "bull_volatile": "🐂💥 牛市高波",
    "bear_volatile": "🐻💥 熊市高波",
    "choppy":        "💥🔀 高波震荡",
    "range_quiet":   "😴🔀 低波盘整",
}


# ============================================================
# 因子评估
# ============================================================
def eval_factor_on_dates(factor_vals, forward_returns, dates, n_groups=5):
    common = [d for d in dates if d in factor_vals.index and d in forward_returns.index]
    if len(common) < 10:
        return None
    stocks = factor_vals.columns.intersection(forward_returns.columns)
    ls_rets = []
    for date in common:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30:
            continue
        n = len(c) // n_groups
        if n < 3:
            continue
        s = f[c].sort_values(ascending=False)
        ls_rets.append(r[s.index[:n]].mean() - r[s.index[-n:]].mean())
    if len(ls_rets) < 5:
        return None
    arr = np.array(ls_rets)
    ppy = 252 / IC_LAG
    ann_ret = arr.mean() * ppy
    ann_vol = arr.std() * np.sqrt(ppy) if arr.std() > 0 else 1e-9
    sharpe = ann_ret / ann_vol
    nav = np.cumprod(1 + arr)
    dd = float((nav / np.maximum.accumulate(nav) - 1).min())
    cum = float(nav[-1]) - 1
    win_rate = (arr > 0).mean()
    return {"sharpe": sharpe, "cum": cum, "dd": dd, "win_rate": win_rate, "n": len(arr)}


# ============================================================
# 因子稳定性分析 (逐年)
# ============================================================
def compute_yearly_sharpe(candidates, factors, fwd, regime, rebal_dates, states):
    """计算每个因子在每年×每个环境下的Sharpe，用于判断长期有效性"""
    years = sorted(set(d.year for d in rebal_dates))
    # {year: {cand_label: {state: sharpe}}}
    yearly = {}
    for year in years:
        year_dates = [d for d in rebal_dates if d.year == year]
        if len(year_dates) < 5:
            continue
        yearly[year] = {}
        for cand in candidates:
            fval = zscore_cross_section(factors[cand["key"]]) * cand["sign"]
            row = {}
            for state in ["全环境"] + states:
                if state == "全环境":
                    sd = year_dates
                else:
                    sd = [d for d in year_dates if d in regime.index and regime[d] == state]
                m = eval_factor_on_dates(fval, fwd, sd)
                row[state] = m["sharpe"] if m else None
            yearly[year][cand["label"]] = row
    return yearly


def find_stable_factors(yearly, candidates, states):
    """找出长期有效的因子: 全环境Sharpe在多数年份为正"""
    stability = {}
    years = sorted(yearly.keys())
    for cand in candidates:
        label = cand["label"]
        yearly_sharpes = []
        for year in years:
            if label in yearly[year]:
                s = yearly[year][label].get("全环境")
                if s is not None:
                    yearly_sharpes.append(s)
        if len(yearly_sharpes) < 3:
            continue
        arr = np.array(yearly_sharpes)
        stability[label] = {
            "mean_sharpe": float(arr.mean()),
            "min_sharpe": float(arr.min()),
            "max_sharpe": float(arr.max()),
            "pos_years": int((arr > 0).sum()),
            "total_years": len(arr),
            "pos_rate": float((arr > 0).mean()),
            "std": float(arr.std()),
            "yearly": yearly_sharpes,
        }
    return stability


# ============================================================
# 热力图 & HTML
# ============================================================
def sharpe_color(v):
    if v is None:
        return "#161b22", "#8b949e"
    if v >= 2.0:
        return "#0d4429", "#3fb950"
    elif v >= 1.0:
        return "#1a3a1a", "#56d364"
    elif v >= 0.5:
        return "#1a2d1a", "#7ee787"
    elif v >= 0:
        return "#1a1f1a", "#aff5b4"
    elif v >= -0.5:
        return "#2d1a1a", "#ffa198"
    elif v >= -1.0:
        return "#3a1a1a", "#f85149"
    else:
        return "#4a1010", "#ff7b72"


def generate_heatmap_image(data_dict, title, candidates, cols, col_labels):
    """用matplotlib生成色阶热力图，返回base64编码PNG"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    import io, base64

    col_names = [col_labels.get(c, c) for c in cols]
    row_names = [c["label"] for c in candidates]

    matrix = []
    for cand in candidates:
        row = data_dict.get(cand["label"], {})
        vals = []
        for c in cols:
            v = row.get(c)
            vals.append(v if v is not None else float("nan"))
        matrix.append(vals)

    arr = np.array(matrix, dtype=float)

    colors_list = [
        (0.0,  "#c62828"),
        (0.3,  "#ef5350"),
        (0.4,  "#ffcdd2"),
        (0.5,  "#ffffff"),
        (0.6,  "#c8e6c9"),
        (0.7,  "#66bb6a"),
        (1.0,  "#1b5e20"),
    ]
    cmap = mcolors.LinearSegmentedColormap.from_list(
        "sharpe_rg", [(pos, color) for pos, color in colors_list])

    vmax = max(5.0, float(np.nanmax(np.abs(arr))))
    vmin = -vmax

    fig_h = max(8, len(row_names) * 0.42 + 2)
    fig_w = max(10, len(col_names) * 1.6 + 3)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))

    im = ax.imshow(arr, cmap=cmap, aspect="auto", vmin=vmin, vmax=vmax)

    ax.set_xticks(range(len(col_names)))
    ax.set_xticklabels(col_names, fontsize=11, fontweight="bold", rotation=30, ha="right",
                       fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])
    ax.set_yticks(range(len(row_names)))
    ax.set_yticklabels(row_names, fontsize=10,
                       fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])

    for i in range(len(row_names)):
        for j in range(len(col_names)):
            v = arr[i, j]
            if np.isnan(v):
                txt, color = "—", "#999"
            else:
                txt = f"{v:+.2f}"
                color = "white" if abs(v) > 2.0 else "black"
            ax.text(j, i, txt, ha="center", va="center", fontsize=9,
                    color=color, fontweight="bold")

    ax.set_title(title, fontsize=14, fontweight="bold", pad=15,
                 fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])

    cbar = fig.colorbar(im, ax=ax, shrink=0.8, pad=0.02)
    cbar.set_label("Sharpe Ratio", fontsize=11)

    ax.set_xlim(-0.5, len(col_names) - 0.5)
    ax.set_ylim(len(row_names) - 0.5, -0.5)

    for i in range(len(row_names) + 1):
        ax.axhline(i - 0.5, color="white", linewidth=0.5)
    for j in range(len(col_names) + 1):
        ax.axvline(j - 0.5, color="white", linewidth=0.5)

    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_yearly_heatmap(yearly, candidates, years):
    """生成因子×年份的全环境Sharpe热力图"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    import io, base64

    row_names = [c["label"] for c in candidates]
    col_names = [str(y) for y in years]

    matrix = []
    for cand in candidates:
        vals = []
        for y in years:
            v = yearly.get(y, {}).get(cand["label"], {}).get("全环境")
            vals.append(v if v is not None else float("nan"))
        matrix.append(vals)

    arr = np.array(matrix, dtype=float)

    colors_list = [
        (0.0, "#c62828"), (0.3, "#ef5350"), (0.4, "#ffcdd2"),
        (0.5, "#ffffff"),
        (0.6, "#c8e6c9"), (0.7, "#66bb6a"), (1.0, "#1b5e20"),
    ]
    cmap = mcolors.LinearSegmentedColormap.from_list(
        "sharpe_rg", [(p, c) for p, c in colors_list])

    vmax = max(5.0, float(np.nanmax(np.abs(arr))))
    fig_h = max(8, len(row_names) * 0.42 + 2)
    fig_w = max(8, len(col_names) * 1.2 + 3)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))

    im = ax.imshow(arr, cmap=cmap, aspect="auto", vmin=-vmax, vmax=vmax)

    ax.set_xticks(range(len(col_names)))
    ax.set_xticklabels(col_names, fontsize=12, fontweight="bold",
                       fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])
    ax.set_yticks(range(len(row_names)))
    ax.set_yticklabels(row_names, fontsize=10,
                       fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])

    for i in range(len(row_names)):
        for j in range(len(col_names)):
            v = arr[i, j]
            if np.isnan(v):
                txt, color = "—", "#999"
            else:
                txt = f"{v:+.2f}"
                color = "white" if abs(v) > 2.0 else "black"
            ax.text(j, i, txt, ha="center", va="center", fontsize=10,
                    color=color, fontweight="bold")

    ax.set_title("因子×年份 全环境Sharpe (市值20-100亿)", fontsize=14, fontweight="bold", pad=15,
                 fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])
    fig.colorbar(im, ax=ax, shrink=0.8, pad=0.02).set_label("Sharpe", fontsize=11)

    ax.set_xlim(-0.5, len(col_names) - 0.5)
    ax.set_ylim(len(row_names) - 0.5, -0.5)
    for i in range(len(row_names) + 1):
        ax.axhline(i - 0.5, color="white", linewidth=0.5)
    for j in range(len(col_names) + 1):
        ax.axvline(j - 0.5, color="white", linewidth=0.5)

    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_html(results, candidates, states, periods, best_map,
                  yearly, stability, mcap_stats):
    PLOT_LABELS = {
        "全环境": "全环境",
        "bull_trend": "牛市趋势", "bear_trend": "熊市趋势",
        "bull_volatile": "牛市高波", "bear_volatile": "熊市高波",
        "choppy": "高波震荡", "range_quiet": "低波盘整",
    }
    lines = []
    lines.append(f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>中证1000 市值筛选(20-100亿) 因子分析</title>
<style>
:root{{--bg:#0d1117;--surface:#161b22;--border:#30363d;--text:#c9d1d9;--text2:#8b949e;--accent:#58a6ff;--green:#3fb950;--red:#f85149;--orange:#d29922;--purple:#bc8cff}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:'Segoe UI',system-ui,sans-serif;background:var(--bg);color:var(--text);line-height:1.6;padding:20px 40px}}
h1{{font-size:1.8em;color:var(--accent);border-bottom:2px solid var(--accent);padding-bottom:12px;margin-bottom:24px}}
h2{{font-size:1.3em;color:var(--purple);margin:32px 0 16px;padding:8px 14px;background:var(--surface);border-left:4px solid var(--purple);border-radius:4px}}
h3{{font-size:1.1em;color:var(--orange);margin:20px 0 12px}}
table{{width:100%;border-collapse:collapse;margin:12px 0;font-size:.85em}}
th{{background:var(--surface);color:var(--accent);padding:8px 10px;text-align:center;border:1px solid var(--border);position:sticky;top:0;z-index:1}}
td{{padding:6px 10px;border:1px solid var(--border);text-align:center;font-weight:600;font-size:.9em}}
td.factor-name{{text-align:left;font-weight:400;color:var(--text);background:var(--surface)}}
.note{{background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:14px 18px;margin:16px 0;font-size:.9em;color:var(--text2)}}
.note strong{{color:var(--text)}}
.tag{{display:inline-block;padding:2px 8px;border-radius:4px;font-size:.8em;font-weight:600}}
.tag-green{{background:rgba(63,185,80,.15);color:var(--green)}}
.tag-red{{background:rgba(248,81,73,.15);color:var(--red)}}
.tag-blue{{background:rgba(88,166,255,.15);color:var(--accent)}}
.best-table td,.best-table th{{padding:10px 14px}}
.stable-table td{{font-size:.85em}}
.legend{{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}}
.legend-item{{display:flex;align-items:center;gap:4px;font-size:.8em}}
.legend-box{{width:20px;height:14px;border-radius:2px;border:1px solid var(--border)}}
footer{{margin-top:40px;padding:16px 0;border-top:1px solid var(--border);color:var(--text2);font-size:.8em;text-align:center}}
</style>
</head>
<body>

<h1>📊 中证1000 市值筛选(20-100亿) 因子有效性分析</h1>

<div class="note">
<strong>分析说明：</strong>在中证1000成分股基础上，仅保留总市值在20-100亿区间的股票，观察因子有效性。<br>
<strong>目的：</strong>控制市值因素后，检验因子反转是否仍存在，寻找长期有效因子。<br>
<strong>股票池：</strong>中证1000 → 剔除双创/北交所/ST → 市值筛选20-100亿<br>
<strong>市值统计：</strong>筛选后日均 {mcap_stats['avg_stocks']:.0f} 只股票（原池约1511只）<br>
<strong>调仓频率：</strong>周频（5天）
</div>
""")

    # ---- 逐年因子稳定性热力图 ----
    years = sorted(yearly.keys())
    print(f"  绘制逐年稳定性热力图...")
    b64_yearly = generate_yearly_heatmap(yearly, candidates, years)
    lines.append('<h2>📈 因子×年份 全环境Sharpe 逐年变化</h2>')
    lines.append(f'<img src="data:image/png;base64,{b64_yearly}" style="max-width:100%;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,0.5);margin:10px 0">')

    # ---- 因子稳定性排名表 ----
    lines.append('<h2>🏆 因子长期稳定性排名 (全环境)</h2>')
    lines.append('<div class="note">按"正Sharpe年份占比"排序。稳定因子 = 多数年份Sharpe>0，且均值为正。</div>')
    lines.append('<table class="stable-table"><thead><tr>')
    lines.append('<th>排名</th><th>因子</th><th>均值Sharpe</th><th>正年份/总年份</th><th>正比率</th><th>最小</th><th>最大</th><th>波动</th><th>评价</th>')
    lines.append('</tr></thead><tbody>')

    ranked = sorted(stability.items(), key=lambda x: (-x[1]["pos_rate"], -x[1]["mean_sharpe"]))
    for rank, (label, info) in enumerate(ranked, 1):
        ms = info["mean_sharpe"]
        pr = info["pos_rate"]
        bg_ms, fg_ms = sharpe_color(ms)
        # 评价
        if pr >= 0.8 and ms >= 0.5:
            tag = '<span class="tag tag-green">⭐ 长期有效</span>'
        elif pr >= 0.6 and ms > 0:
            tag = '<span class="tag tag-blue">✅ 较稳定</span>'
        elif pr < 0.5 or ms < 0:
            tag = '<span class="tag tag-red">⚠️ 不稳定/反转</span>'
        else:
            tag = '<span class="tag tag-blue">中等</span>'

        lines.append(f'<tr>')
        lines.append(f'<td>{rank}</td>')
        lines.append(f'<td class="factor-name">{label}</td>')
        lines.append(f'<td style="background:{bg_ms};color:{fg_ms}">{ms:+.2f}</td>')
        lines.append(f'<td>{info["pos_years"]}/{info["total_years"]}</td>')
        lines.append(f'<td>{pr:.0%}</td>')
        lines.append(f'<td>{info["min_sharpe"]:+.2f}</td>')
        lines.append(f'<td>{info["max_sharpe"]:+.2f}</td>')
        lines.append(f'<td>{info["std"]:.2f}</td>')
        lines.append(f'<td>{tag}</td>')
        lines.append('</tr>')
    lines.append('</tbody></table>')

    # ---- 环境×因子热力图 (训练/测试/全期) ----
    col_headers = ["全环境"] + states
    for period_name in periods:
        print(f"  绘制热力图: {period_name} ...")
        b64 = generate_heatmap_image(
            results[period_name], f"夏普热力图: {period_name} (市值20-100亿)",
            candidates, col_headers, PLOT_LABELS)
        lines.append(f'<h2>🎨 环境×因子热力图: {period_name}</h2>')
        lines.append(f'<img src="data:image/png;base64,{b64}" style="max-width:100%;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,0.5);margin:10px 0">')

    # ---- 数据明细表 ----
    lines.append('<h2>📋 数据明细表</h2>')
    col_labels_map = {"全环境": "全环境"}
    col_labels_map.update(STATE_LABELS)
    for period_name in periods:
        lines.append(f'<h3>{period_name}</h3>')
        lines.append('<table><thead><tr><th>因子</th>')
        for c in col_headers:
            lines.append(f'<th>{col_labels_map.get(c, c)}</th>')
        lines.append('</tr></thead><tbody>')
        data = results[period_name]
        for cand in candidates:
            row = data[cand["label"]]
            lines.append(f'<tr><td class="factor-name">{cand["label"]}</td>')
            for c in col_headers:
                v = row.get(c)
                bg, fg = sharpe_color(v)
                if v is None:
                    lines.append(f'<td style="background:{bg};color:{fg}">—</td>')
                else:
                    lines.append(f'<td style="background:{bg};color:{fg}">{v:+.2f}</td>')
            lines.append('</tr>')
        lines.append('</tbody></table>')

    # ---- 最佳因子表 ----
    lines.append('<h2>各环境最佳因子 (测试期 2024-2026)</h2>')
    lines.append('<table class="best-table"><thead><tr><th>环境</th><th>🥇</th><th>夏普</th><th>🥈</th><th>夏普</th><th>🥉</th><th>夏普</th></tr></thead><tbody>')
    for state in states:
        label = STATE_LABELS[state]
        top3 = best_map.get(state, [])
        lines.append(f'<tr><td class="factor-name">{label}</td>')
        for i in range(3):
            if i < len(top3):
                name, sharpe = top3[i]
                bg, fg = sharpe_color(sharpe)
                lines.append(f'<td>{name}</td><td style="background:{bg};color:{fg}">{sharpe:+.2f}</td>')
            else:
                lines.append('<td>—</td><td>—</td>')
        lines.append('</tr>')
    lines.append('</tbody></table>')

    # ---- 因子反转对比 ----
    lines.append('<h2>🔄 因子反转分析: 训练 vs 测试</h2>')
    lines.append('<div class="note">对比训练期(19-23)和测试期(24-26)全环境Sharpe的变化幅度。变化越大=越不稳定。</div>')
    lines.append('<table><thead><tr><th>因子</th><th>训练Sharpe</th><th>测试Sharpe</th><th>变化</th><th>评价</th></tr></thead><tbody>')

    train_data = results.get("训练(19-23)", {})
    test_data = results.get("测试(24-26)", {})
    reversals = []
    for cand in candidates:
        tr_s = train_data.get(cand["label"], {}).get("全环境")
        te_s = test_data.get(cand["label"], {}).get("全环境")
        if tr_s is not None and te_s is not None:
            reversals.append((cand["label"], tr_s, te_s, te_s - tr_s))

    reversals.sort(key=lambda x: abs(x[3]), reverse=True)
    for label, tr_s, te_s, delta in reversals:
        bg_tr, fg_tr = sharpe_color(tr_s)
        bg_te, fg_te = sharpe_color(te_s)
        # 反转判定
        if tr_s > 0.5 and te_s < -0.5:
            tag = '<span class="tag tag-red">❌ 严重反转</span>'
        elif tr_s < -0.5 and te_s > 0.5:
            tag = '<span class="tag tag-red">❌ 严重反转</span>'
        elif abs(delta) > 1.5:
            tag = '<span class="tag tag-red">⚠️ 大幅变化</span>'
        elif abs(delta) < 0.5 and tr_s * te_s > 0:
            tag = '<span class="tag tag-green">✅ 稳定</span>'
        else:
            tag = '<span class="tag tag-blue">变化中等</span>'

        lines.append(f'<tr><td class="factor-name">{label}</td>')
        lines.append(f'<td style="background:{bg_tr};color:{fg_tr}">{tr_s:+.2f}</td>')
        lines.append(f'<td style="background:{bg_te};color:{fg_te}">{te_s:+.2f}</td>')
        lines.append(f'<td>{delta:+.2f}</td>')
        lines.append(f'<td>{tag}</td></tr>')
    lines.append('</tbody></table>')

    lines.append("""
<div class="note">
<strong>📌 结论指引：</strong><br>
• "⭐ 长期有效" 因子: 在多数年份Sharpe>0且均值>0.5，可作为核心因子<br>
• "❌ 严重反转" 因子: 训练期和测试期Sharpe符号相反，不可靠<br>
• 市值筛选(20-100亿)后若小市值因子仍有效，说明存在市值内部分化<br>
• 若反转现象减轻，说明原始池中的反转部分源于市值结构变化
</div>

<footer>
📊 中证1000 市值筛选(20-100亿) 因子分析 | 数据: Tushare 2019-2026 | Generated by Copilot
</footer>
</body>
</html>""")

    path = os.path.join(os.path.dirname(__file__), "report_mcap_factor.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


# ============================================================
# 主流程
# ============================================================
def run():
    print("=" * 110)
    print(f"  中证1000 市值筛选({MCAP_LOW//10000}-{MCAP_HIGH//10000}亿) 环境×因子 热力图分析")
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
    df = merge_financial(df)
    n_stocks = df["ts_code"].nunique()
    print(f"  最终股票池: {n_stocks} 只 | {len(df):,} 条")

    # 市值统计
    mcap_per_day = df.groupby("trade_date")["ts_code"].nunique()
    mcap_stats = {
        "avg_stocks": mcap_per_day.mean(),
        "min_stocks": mcap_per_day.min(),
        "max_stocks": mcap_per_day.max(),
    }
    print(f"  日均: {mcap_stats['avg_stocks']:.0f} 只  范围: [{mcap_stats['min_stocks']}, {mcap_stats['max_stocks']}]")

    if "total_mv" in df.columns:
        avg_mv = df["total_mv"].mean() / 10000
        med_mv = df["total_mv"].median() / 10000
        print(f"  平均市值: {avg_mv:.1f}亿  中位数: {med_mv:.1f}亿")

    # --- 2. 环境 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_r, _, _ = detect_vol_regime(market)
    td, ts = detect_trend(market)
    regime, _ = smooth_regime(vol_r, td, ts, min_hold=10, confirm=3)

    for state, label in STATE_LABELS.items():
        cnt = (regime == state).sum()
        pct = cnt / len(regime)
        print(f"  {label}: {cnt} 天 ({pct:.0%})")

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 候选 ---
    candidates = []
    for key, info in FACTOR_REGISTRY.items():
        if key not in factors:
            continue
        candidates.append({"key": key, "name": info["name"], "sign": 1, "label": info["name"]})
        candidates.append({"key": key, "name": f"neg_{info['name']}", "sign": -1, "label": f"neg_{info['name']}"})
    print(f"\n[4] 候选因子: {len(candidates)} 个")

    # --- 5. 分期间评估 ---
    TRAIN_END = pd.Timestamp("2023-12-31")
    TEST_START = pd.Timestamp("2024-01-01")
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]
    periods = {
        "全期": rebal_dates,
        "训练(19-23)": [d for d in rebal_dates if d <= TRAIN_END],
        "测试(24-26)": [d for d in rebal_dates if d >= TEST_START],
    }

    states = list(STATE_LABELS.keys())
    results = {}

    for period_name, period_dates in periods.items():
        print(f"\n[5] 计算 {period_name} ...")
        results[period_name] = {}
        for cand in candidates:
            fval = zscore_cross_section(factors[cand["key"]]) * cand["sign"]
            row = {}
            all_m = eval_factor_on_dates(fval, fwd, period_dates)
            row["全环境"] = all_m["sharpe"] if all_m else 0

            for state in states:
                state_dates = [d for d in period_dates if d in regime.index and regime[d] == state]
                m = eval_factor_on_dates(fval, fwd, state_dates)
                row[state] = m["sharpe"] if m else None
            results[period_name][cand["label"]] = row

    # --- 6. 逐年分析 ---
    print(f"\n[6] 逐年因子评估 (2019-2026)...")
    yearly = compute_yearly_sharpe(candidates, factors, fwd, regime, rebal_dates, states)
    stability = find_stable_factors(yearly, candidates, states)

    # 打印长期有效因子
    ranked = sorted(stability.items(), key=lambda x: (-x[1]["pos_rate"], -x[1]["mean_sharpe"]))
    print(f"\n  {'因子':<24s} {'均值Sharpe':>10s} {'正年份':>8s} {'正比率':>8s} {'评价'}")
    print("  " + "-" * 70)
    for label, info in ranked[:15]:
        ms = info["mean_sharpe"]
        pr = info["pos_rate"]
        if pr >= 0.8 and ms >= 0.5:
            tag = "⭐ 长期有效"
        elif pr >= 0.6 and ms > 0:
            tag = "✅ 较稳定"
        elif pr < 0.5 or ms < 0:
            tag = "⚠️ 不稳定"
        else:
            tag = "中等"
        print(f"  {label:<24s} {ms:>+9.2f} {info['pos_years']}/{info['total_years']:>5d} {pr:>7.0%}  {tag}")

    # --- 7. 最佳因子 ---
    best_map = {}
    test_res = results["测试(24-26)"]
    print(f"\n  各环境最佳因子 (测试期 24-26):")
    for state in states:
        label = STATE_LABELS[state]
        scored = []
        for cand in candidates:
            v = test_res[cand["label"]].get(state)
            if v is not None:
                scored.append((cand["label"], v))
        scored.sort(key=lambda x: x[1], reverse=True)
        best_map[state] = scored[:3]
        if len(scored) >= 3:
            print(f"  {label}  {scored[0][0]:<20s} {scored[0][1]:>+.2f}"
                  f"  {scored[1][0]:<20s} {scored[1][1]:>+.2f}"
                  f"  {scored[2][0]:<20s} {scored[2][1]:>+.2f}")

    # --- 8. HTML ---
    print(f"\n[7] 生成HTML报告...")
    path = generate_html(results, candidates, states, periods, best_map,
                         yearly, stability, mcap_stats)
    print(f"  已保存: {path}")

    print(f"\n{'='*110}")
    print(f"  分析完成")
    print(f"{'='*110}")


if __name__ == "__main__":
    run()
