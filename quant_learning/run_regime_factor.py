"""
中证1000 环境×因子 热力图分析
=============================
对每个市场环境，测试所有因子（原始+取反）的夏普比率，
生成热力图HTML报告。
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

# ============================================================
# 数据加载（复用 run_prior_strategy 的逻辑）
# ============================================================
def load_cached(start, end):
    path = os.path.join(CACHE_DIR, f"market_data_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}")
    return pd.read_parquet(path)

def load_index_components(start, end, index_code="000852.SH", index_name="zz1000"):
    path = os.path.join(CACHE_DIR, f"{index_name}_components_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}, 请先运行 run_prior_strategy.py")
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
# 环境检测（同 run_prior_strategy）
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
    """在指定日期上评估因子的多空夏普"""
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


def run():
    print("=" * 110)
    print("  中证1000 环境×因子 热力图分析")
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
    df = merge_financial(df)
    print(f"  股票数: {df['ts_code'].nunique()} | 记录: {len(df):,}")

    # --- 2. 环境 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_r, _, _ = detect_vol_regime(market)
    td, ts = detect_trend(market)
    regime, _ = smooth_regime(vol_r, td, ts, min_hold=10, confirm=3)

    # 统计
    for state, label in STATE_LABELS.items():
        cnt = (regime == state).sum()
        pct = cnt / len(regime)
        print(f"  {label}: {cnt} 天 ({pct:.0%})")

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 候选因子列表 (原始 + 取反) ---
    candidates = []
    for key, info in FACTOR_REGISTRY.items():
        if key not in factors:
            continue
        candidates.append({"key": key, "name": info["name"], "sign": 1, "label": info["name"]})
        candidates.append({"key": key, "name": f"neg_{info['name']}", "sign": -1, "label": f"neg_{info['name']}"})
    print(f"\n[4] 候选因子: {len(candidates)} 个 ({len(candidates)//2} 因子 × 正反)")

    # --- 5. 分期间 ---
    TRAIN_END = pd.Timestamp("2023-12-31")
    TEST_START = pd.Timestamp("2024-01-01")
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]
    periods = {
        "全期": rebal_dates,
        "训练(19-23)": [d for d in rebal_dates if d <= TRAIN_END],
        "测试(24-26)": [d for d in rebal_dates if d >= TEST_START],
    }

    # --- 6. 计算热力图 ---
    states = list(STATE_LABELS.keys())
    results = {}  # {period: {candidate_label: {state: sharpe}}}

    for period_name, period_dates in periods.items():
        print(f"\n[5] 计算 {period_name} ...")
        results[period_name] = {}
        for cand in candidates:
            fval = zscore_cross_section(factors[cand["key"]]) * cand["sign"]
            row = {}
            # 全环境
            all_m = eval_factor_on_dates(fval, fwd, period_dates)
            row["全环境"] = all_m["sharpe"] if all_m else 0

            for state in states:
                state_dates = [d for d in period_dates if d in regime.index and regime[d] == state]
                m = eval_factor_on_dates(fval, fwd, state_dates)
                row[state] = m["sharpe"] if m else None
            results[period_name][cand["label"]] = row

    # --- 7. 打印热力图 ---
    for period_name in periods:
        print(f"\n{'='*130}")
        print(f"  热力图: {period_name}")
        print(f"{'='*130}")
        cols = ["全环境"] + states
        header = f"  {'因子':<20s}" + "".join(f"  {STATE_LABELS.get(c, c):>14s}" for c in cols)
        print(header)
        print("  " + "-" * 125)
        for cand in candidates:
            row = results[period_name][cand["label"]]
            parts = [f"  {cand['label']:<20s}"]
            for c in cols:
                v = row.get(c)
                if v is None:
                    parts.append(f"  {'—':>14s}")
                else:
                    parts.append(f"  {v:>+13.2f}")
            print("".join(parts))

    # --- 8. 找每个环境最佳因子 ---
    print(f"\n{'='*130}")
    print(f"  各环境最佳因子 (测试期)")
    print(f"{'='*130}")
    test_res = results["测试(24-26)"]
    print(f"  {'环境':<16s}  {'最佳因子':<20s}  {'夏普':>8s}  {'第二':<20s}  {'夏普':>8s}  {'第三':<20s}  {'夏普':>8s}")
    print("  " + "-" * 105)

    best_map = {}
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
            print(f"  {label}  {scored[0][0]:<20s}  {scored[0][1]:>+7.2f}"
                  f"  {scored[1][0]:<20s}  {scored[1][1]:>+7.2f}"
                  f"  {scored[2][0]:<20s}  {scored[2][1]:>+7.2f}")

    # --- 9. 生成HTML ---
    print(f"\n[6] 生成热力图 & HTML报告...")
    generate_html(results, candidates, states, periods, best_map)
    print(f"  已保存: report_regime_factor.html")
    print(f"\n{'='*130}")
    print(f"  分析完成")
    print(f"{'='*130}")


def sharpe_color(v):
    """返回热力图颜色"""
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


def generate_heatmap_image(results, period_name, candidates, states):
    """用matplotlib/seaborn生成色阶热力图，返回base64编码的PNG"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    import io, base64

    # matplotlib列标签用纯文字（避免emoji字体缺失）
    PLOT_LABELS = {
        "全环境": "全环境",
        "bull_trend": "牛市趋势",
        "bear_trend": "熊市趋势",
        "bull_volatile": "牛市高波",
        "bear_volatile": "熊市高波",
        "choppy": "高波震荡",
        "range_quiet": "低波盘整",
    }
    cols = ["全环境"] + states
    col_names = [PLOT_LABELS.get(c, c) for c in cols]

    # 只取正向因子（每对正反只保留Sharpe更高的那个，或者全部保留）
    # 这里保留全部20个候选
    row_names = [c["label"] for c in candidates]
    data = results[period_name]

    matrix = []
    for cand in candidates:
        row = data[cand["label"]]
        vals = []
        for c in cols:
            v = row.get(c)
            vals.append(v if v is not None else float("nan"))
        matrix.append(vals)

    import numpy as np
    arr = np.array(matrix, dtype=float)

    # 自定义红绿色阶 (红=负, 白=0, 绿=正)
    colors_list = [
        (0.0,  "#c62828"),   # -5 深红
        (0.3,  "#ef5350"),   # -2 红
        (0.4,  "#ffcdd2"),   # -1 浅红
        (0.5,  "#ffffff"),   # 0  白
        (0.6,  "#c8e6c9"),   # +1 浅绿
        (0.7,  "#66bb6a"),   # +2 绿
        (1.0,  "#1b5e20"),   # +5 深绿
    ]
    cmap = mcolors.LinearSegmentedColormap.from_list(
        "sharpe_rg",
        [(pos, color) for pos, color in colors_list],
    )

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

    # 标注数值
    for i in range(len(row_names)):
        for j in range(len(col_names)):
            v = arr[i, j]
            if np.isnan(v):
                txt = "—"
                color = "#999"
            else:
                txt = f"{v:+.2f}"
                color = "white" if abs(v) > 2.0 else "black"
            ax.text(j, i, txt, ha="center", va="center", fontsize=9,
                    color=color, fontweight="bold")

    ax.set_title(f"夏普热力图: {period_name}", fontsize=14, fontweight="bold", pad=15,
                 fontfamily=["Microsoft YaHei", "SimHei", "sans-serif"])

    cbar = fig.colorbar(im, ax=ax, shrink=0.8, pad=0.02)
    cbar.set_label("Sharpe Ratio", fontsize=11)

    ax.set_xlim(-0.5, len(col_names) - 0.5)
    ax.set_ylim(len(row_names) - 0.5, -0.5)

    # 网格线
    for i in range(len(row_names) + 1):
        ax.axhline(i - 0.5, color="white", linewidth=0.5)
    for j in range(len(col_names) + 1):
        ax.axvline(j - 0.5, color="white", linewidth=0.5)

    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    b64 = base64.b64encode(buf.read()).decode("utf-8")
    return b64


def generate_html(results, candidates, states, periods, best_map):
    lines = []
    lines.append("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>中证1000 环境×因子 热力图分析</title>
<style>
:root{--bg:#0d1117;--surface:#161b22;--border:#30363d;--text:#c9d1d9;--text2:#8b949e;--accent:#58a6ff;--green:#3fb950;--red:#f85149;--orange:#d29922;--purple:#bc8cff}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',system-ui,sans-serif;background:var(--bg);color:var(--text);line-height:1.6;padding:20px 40px}
h1{font-size:1.8em;color:var(--accent);border-bottom:2px solid var(--accent);padding-bottom:12px;margin-bottom:24px}
h2{font-size:1.3em;color:var(--purple);margin:32px 0 16px;padding:8px 14px;background:var(--surface);border-left:4px solid var(--purple);border-radius:4px}
h3{font-size:1.1em;color:var(--orange);margin:20px 0 12px}
table{width:100%;border-collapse:collapse;margin:12px 0;font-size:.85em}
th{background:var(--surface);color:var(--accent);padding:8px 10px;text-align:center;border:1px solid var(--border);position:sticky;top:0;z-index:1}
td{padding:6px 10px;border:1px solid var(--border);text-align:center;font-weight:600;font-size:.9em}
td.factor-name{text-align:left;font-weight:400;color:var(--text);background:var(--surface)}
.note{background:var(--surface);border:1px solid var(--border);border-radius:6px;padding:14px 18px;margin:16px 0;font-size:.9em;color:var(--text2)}
.note strong{color:var(--text)}
.tag{display:inline-block;padding:2px 8px;border-radius:4px;font-size:.8em;font-weight:600}
.tag-green{background:rgba(63,185,80,.15);color:var(--green)}
.tag-red{background:rgba(248,81,73,.15);color:var(--red)}
.tag-blue{background:rgba(88,166,255,.15);color:var(--accent)}
.best-table{font-size:.9em}
.best-table td,.best-table th{padding:10px 14px}
.legend{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}
.legend-item{display:flex;align-items:center;gap:4px;font-size:.8em}
.legend-box{width:20px;height:14px;border-radius:2px;border:1px solid var(--border)}
footer{margin-top:40px;padding:16px 0;border-top:1px solid var(--border);color:var(--text2);font-size:.8em;text-align:center}
</style>
</head>
<body>

<h1>📊 中证1000 环境×因子 夏普热力图</h1>

<div class="note">
<strong>分析说明：</strong>对10个因子（原始+取反=20个候选）在6种市场环境下分别计算多空夏普比率。<br>
<strong>股票池：</strong>中证1000成分股，剔除双创/北交所/ST，约1511只<br>
<strong>回测区间：</strong>训练 2019-2023 / 测试 2024-2026 / 全期 2019-2026<br>
<strong>调仓频率：</strong>周频（5天）
</div>

<h3>色阶说明</h3>
<div class="legend">
<div class="legend-item"><div class="legend-box" style="background:#0d4429"></div>≥2.0 极强</div>
<div class="legend-item"><div class="legend-box" style="background:#1a3a1a"></div>1.0~2.0 强</div>
<div class="legend-item"><div class="legend-box" style="background:#1a2d1a"></div>0.5~1.0 中等</div>
<div class="legend-item"><div class="legend-box" style="background:#1a1f1a"></div>0~0.5 弱</div>
<div class="legend-item"><div class="legend-box" style="background:#2d1a1a"></div>-0.5~0 微亏</div>
<div class="legend-item"><div class="legend-box" style="background:#3a1a1a"></div>-1.0~-0.5 亏</div>
<div class="legend-item"><div class="legend-box" style="background:#4a1010"></div><-1.0 严重</div>
</div>
""")

    col_headers = ["全环境"] + states
    col_labels = {"全环境": "全环境"}
    col_labels.update(STATE_LABELS)

    # 生成matplotlib色阶热力图
    for period_name in periods:
        print(f"  绘制热力图: {period_name} ...")
        b64 = generate_heatmap_image(results, period_name, candidates, states)
        lines.append(f'<h2>🎨 色阶热力图: {period_name}</h2>')
        lines.append(f'<img src="data:image/png;base64,{b64}" style="max-width:100%;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,0.5);margin:10px 0">')

    # 数据表格（保留原始表格供查看精确值）
    lines.append('<h2>📋 数据明细表</h2>')
    for period_name in periods:
        lines.append(f'<h2>热力图: {period_name}</h2>')
        lines.append('<table><thead><tr><th>因子</th>')
        for c in col_headers:
            lines.append(f'<th>{col_labels.get(c, c)}</th>')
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

    # 最佳因子表
    lines.append('<h2>各环境最佳因子 (测试期 2024-2026)</h2>')
    lines.append('<table class="best-table"><thead><tr><th>环境</th><th>🥇 第一</th><th>夏普</th><th>🥈 第二</th><th>夏普</th><th>🥉 第三</th><th>夏普</th></tr></thead><tbody>')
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

    # 分析注释
    lines.append("""
<div class="note">
<strong>📌 如何使用热力图：</strong><br>
• 绿色越深 = 因子在该环境下夏普越高，越适合使用<br>
• 红色越深 = 因子在该环境下亏损越严重，应避免<br>
• 对比训练期和测试期同一格的颜色可判断因子稳健性<br>
• "最佳因子"表格可直接用于构建环境自适应策略的映射规则
</div>

<footer>
📊 中证1000 环境×因子 夏普热力图 | 数据: Tushare 2019-2026 | Generated by Copilot
</footer>
</body>
</html>""")

    with open(os.path.join(os.path.dirname(__file__), "report_regime_factor.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    run()
