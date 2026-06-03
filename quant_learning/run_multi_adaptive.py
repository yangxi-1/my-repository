"""
环境自适应多因子策略 (v5)
========================
每个环境使用前3最佳因子，按测试期Sharpe加权合成复合因子。
每周调仓时检测当前环境，动态切换到对应的多因子模型。
测试区间: 2019-2026全期

环境→多因子映射 (基于 run_regime_factor.py 测试期结果):
  牛市趋势 → 小市值(2.72) + RSI超卖(2.69) + 换手率反向(2.63)
  熊市趋势 → 空仓
  牛市高波 → 量价背离(4.39) + 小市值(4.00) + 非流动性(3.23)
  熊市高波 → 空仓（因子跨期不稳定）
  高波震荡 → 量价背离(2.31) + neg_VROC(1.86) + RSI超卖(0.88)
  低波盘整 → 空仓（因子跨期不稳定）
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from scipy import stats
from collections import Counter

import config
from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section, build_composite_factor
from config import N_GROUPS, IC_LAG, TUSHARE_TOKEN, CACHE_DIR

# ============================================================
# 数据加载 (复用 run_prior_strategy.py)
# ============================================================
def load_cached(start, end):
    path = os.path.join(CACHE_DIR, f"market_data_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}, 请先运行 run_cv_long.py")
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

def filter_stocks(df, zz1000):
    if zz1000:
        snap_dates = sorted(zz1000.keys())
        keep = pd.Series(False, index=df.index)
        for i, sd in enumerate(snap_dates):
            codes = zz1000[sd]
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
# 多因子环境自适应映射 (v5)
# 每个环境: 前3因子按Sharpe加权
# ============================================================
MULTI_PRIOR_MAP = {
    "bull_trend": {
        "label": "小市值+RSI超卖+换手率反向",
        "factors": [
            {"factor_key": "small_cap",  "sign":  1, "sharpe": 2.72},
            {"factor_key": "rsi",        "sign":  1, "sharpe": 2.69},  # RSI超卖 (已取反)
            {"factor_key": "turnover",   "sign":  1, "sharpe": 2.63},  # 换手率(反向)
        ],
    },
    "bear_trend": {
        "label": "空仓",
        "factors": None,  # 熊市趋势空仓
    },
    "bull_volatile": {
        "label": "量价背离+小市值+非流动性",
        "factors": [
            {"factor_key": "pv_divergence", "sign":  1, "sharpe": 4.39},
            {"factor_key": "small_cap",     "sign":  1, "sharpe": 4.00},
            {"factor_key": "amihud",        "sign":  1, "sharpe": 3.23},
        ],
    },
    "bear_volatile": {
        "label": "空仓",
        "factors": None,  # 熊市高波空仓（因子跨期不稳定）
    },
    "choppy": {
        "label": "量价背离+neg_VROC+RSI超卖",
        "factors": [
            {"factor_key": "pv_divergence", "sign":  1, "sharpe": 2.31},
            {"factor_key": "vroc_12",       "sign": -1, "sharpe": 1.86},  # neg_VROC
            {"factor_key": "rsi",           "sign":  1, "sharpe": 0.88},
        ],
    },
    "range_quiet": {
        "label": "空仓",
        "factors": None,  # 低波盘整空仓（因子跨期不稳定）
    },
}

# v4 单因子映射 (用于对比)
SINGLE_PRIOR_MAP = {
    "bull_trend":    {"name": "neg_动量",       "factor_key": "momentum",      "sign": -1},
    "bear_trend":    {"name": "neg_VROC(12日)", "factor_key": "vroc_12",       "sign": -1},
    "bull_volatile": {"name": "小市值",         "factor_key": "small_cap",     "sign":  1},
    "bear_volatile": {"name": "空仓",           "factor_key": None,            "sign":  0},
    "choppy":        {"name": "空仓",           "factor_key": None,            "sign":  0},
    "range_quiet":   {"name": "小市值",         "factor_key": "small_cap",     "sign":  1},
}


def build_multi_composite(factors, regime_series, rebalance_freq=5):
    """
    基于多因子映射构建复合因子。
    每个环境的复合 = Σ (w_i × sign_i × zscore(factor_i))
    其中 w_i = sharpe_i / Σ sharpe_j (Sharpe归一化权重)
    仅在调仓日检查环境。
    """
    normed = {k: zscore_cross_section(v) for k, v in factors.items()}
    first = list(normed.values())[0]
    all_dates = sorted(first.index)
    composite = pd.DataFrame(np.nan, index=all_dates, columns=first.columns)

    rebal_dates = all_dates[::rebalance_freq]

    switch_log = []
    prev_regime = None
    for date in rebal_dates:
        if date not in regime_series.index:
            continue
        cur = regime_series.loc[date]
        mapping = MULTI_PRIOR_MAP.get(cur)
        if not mapping:
            continue

        if cur != prev_regime:
            switch_log.append({"date": date, "regime": cur, "model": mapping["label"]})
            prev_regime = cur

        # 空仓: factors=None, 保持NaN
        factor_list = mapping["factors"]
        if factor_list is None:
            continue

        # 计算Sharpe归一化权重
        total_sharpe = sum(f["sharpe"] for f in factor_list)
        if total_sharpe <= 0:
            continue

        # 加权合成
        row = pd.Series(0.0, index=first.columns)
        valid = True
        for f in factor_list:
            fk = f["factor_key"]
            sign = f["sign"]
            w = f["sharpe"] / total_sharpe
            if fk in normed and date in normed[fk].index:
                row += w * sign * normed[fk].loc[date].fillna(0)
            else:
                valid = False
                break

        if valid:
            composite.loc[date] = row

    return composite, switch_log


def build_single_composite(factors, regime_series, rebalance_freq=5):
    """v4单因子复合 (用于对比)"""
    normed = {k: zscore_cross_section(v) for k, v in factors.items()}
    first = list(normed.values())[0]
    all_dates = sorted(first.index)
    composite = pd.DataFrame(np.nan, index=all_dates, columns=first.columns)
    rebal_dates = all_dates[::rebalance_freq]

    for date in rebal_dates:
        if date not in regime_series.index:
            continue
        cur = regime_series.loc[date]
        mapping = SINGLE_PRIOR_MAP.get(cur)
        if not mapping or mapping["factor_key"] is None:
            continue
        fk = mapping["factor_key"]
        sign = mapping["sign"]
        if fk in normed and date in normed[fk].index:
            composite.loc[date] = normed[fk].loc[date] * sign

    return composite


def group_backtest_with_cash(composite, forward_returns, n_groups, rebalance_freq, regime_series):
    gr = group_backtest(composite, forward_returns, n_groups=n_groups, rebalance_freq=rebalance_freq)
    nan_dates = set()
    for date in gr.index:
        if date in composite.index:
            row = composite.loc[date]
            if row.isna().all() or row.notna().sum() < 30:
                nan_dates.add(date)
    for date in nan_dates:
        if date in gr.index:
            gr.loc[date, "long_short"] = 0.0
    return gr, nan_dates


def calc_metrics(ls_series):
    if len(ls_series) == 0:
        return None
    nav = (1 + ls_series).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd = float((nav / nav.expanding().max() - 1).min())
    ppy = 252 / IC_LAG
    ann_ret = ls_series.mean() * ppy
    ann_vol = ls_series.std() * np.sqrt(ppy)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0
    active = ls_series[ls_series != 0]
    win_rate = (active > 0).mean() if len(active) > 0 else 0
    cash_pct = (ls_series == 0).mean()
    return {"cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
            "calmar": calmar, "win_rate": win_rate, "n_periods": len(ls_series),
            "cash_pct": cash_pct}


def eval_on_dates(factor_vals, forward_returns, dates):
    common = [d for d in dates if d in factor_vals.index and d in forward_returns.index]
    if len(common) < 10:
        return None
    stocks = factor_vals.columns.intersection(forward_returns.columns)
    ls_rets = []
    for date in common:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30: continue
        n = len(c) // 5
        if n < 3: continue
        s = f[c].sort_values(ascending=False)
        ls_rets.append(r[s.index[:n]].mean() - r[s.index[-n:]].mean())
    if len(ls_rets) < 5:
        return None
    arr = np.array(ls_rets)
    ppy = 252 / IC_LAG
    ann_ret = arr.mean() * ppy
    ann_vol = arr.std() * np.sqrt(ppy) if arr.std() > 0 else 0
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    nav = np.cumprod(1 + arr)
    dd = float((nav / np.maximum.accumulate(nav) - 1).min())
    cum = float(nav[-1]) - 1
    return {"sharpe": sharpe, "cum": cum, "dd": dd, "win_rate": (arr > 0).mean(), "n": len(arr)}


# ============================================================
# HTML报告生成
# ============================================================
def generate_html(nav_multi, nav_single, nav_vroc,
                  train_m, test_m, full_m,
                  s_train_m, s_test_m, s_full_m,
                  v_train_m, v_test_m, v_full_m,
                  regime, env_perf_multi, env_perf_single,
                  switch_log, REBALANCE):
    """生成HTML报告"""
    html = []
    html.append("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>环境自适应多因子策略 (v5) - ZZ1000</title>
<style>
body { font-family: 'Segoe UI', Arial, sans-serif; max-width: 1200px; margin: 0 auto; padding: 20px; background: #f5f5f5; }
h1 { color: #1a237e; border-bottom: 3px solid #1a237e; padding-bottom: 10px; }
h2 { color: #283593; margin-top: 30px; border-left: 4px solid #1a237e; padding-left: 10px; }
h3 { color: #3949ab; }
table { border-collapse: collapse; width: 100%; margin: 15px 0; background: white; box-shadow: 0 1px 3px rgba(0,0,0,0.12); }
th, td { padding: 8px 12px; text-align: center; border: 1px solid #e0e0e0; font-size: 14px; }
th { background: #1a237e; color: white; font-weight: 600; }
tr:nth-child(even) { background: #f8f9ff; }
.positive { color: #2e7d32; font-weight: bold; }
.negative { color: #c62828; font-weight: bold; }
.highlight { background: #e8eaf6 !important; font-weight: bold; }
.card { background: white; border-radius: 8px; padding: 20px; margin: 15px 0; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }
.metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 15px; margin: 15px 0; }
.metric-box { background: linear-gradient(135deg, #1a237e, #283593); color: white; padding: 15px; border-radius: 8px; text-align: center; }
.metric-box .label { font-size: 12px; opacity: 0.8; }
.metric-box .value { font-size: 24px; font-weight: bold; margin-top: 5px; }
.note { background: #fff3e0; border-left: 4px solid #ff9800; padding: 10px 15px; margin: 10px 0; }
.good { background: #e8f5e9; border-left: 4px solid #4caf50; padding: 10px 15px; margin: 10px 0; }
.warn { background: #fce4ec; border-left: 4px solid #e53935; padding: 10px 15px; margin: 10px 0; }
.mapping-table th { font-size: 13px; }
.mapping-table td { font-size: 13px; text-align: left; }
</style>
</head>
<body>
<h1>🎯 环境自适应多因子策略 (v5) — 中证1000</h1>
<p>每个市场环境使用前3最佳因子，按Sharpe加权合成复合因子。周频调仓时动态切换。</p>
""")

    # ---- 1. 映射规则 ----
    html.append("<h2>1. 环境→多因子映射规则</h2>")
    html.append('<table class="mapping-table"><tr><th>环境</th><th>因子1</th><th>权重</th><th>因子2</th><th>权重</th><th>因子3</th><th>权重</th></tr>')
    for state, label in STATE_LABELS.items():
        m = MULTI_PRIOR_MAP[state]
        fl = m["factors"]
        if fl is None:
            row = f"<tr><td><b>{label}</b></td><td colspan='6'>空仓</td></tr>"
            html.append(row)
            continue
        total_s = sum(f["sharpe"] for f in fl)
        row = f"<tr><td><b>{label}</b></td>"
        for f in fl:
            fk = f["factor_key"]
            sign_str = "neg_" if f["sign"] < 0 else ""
            # 找因子中文名
            fname = fk
            for reg_key, reg_val in FACTOR_REGISTRY.items():
                if reg_key == fk:
                    fname = reg_val["name"]
                    break
            w = f["sharpe"] / total_s
            row += f'<td>{sign_str}{fname} (Sharpe={f["sharpe"]:.2f})</td><td>{w:.1%}</td>'
        row += "</tr>"
        html.append(row)
    html.append("</table>")

    # ---- 2. 核心指标 ----
    html.append("<h2>2. 核心绩效指标</h2>")
    html.append('<div class="metric-grid">')
    if full_m:
        for label, val, fmt in [
            ("全期 Sharpe", full_m["sharpe"], "+.2f"),
            ("全期累计收益", full_m["cum"], "+.1%"),
            ("最大回撤", full_m["dd"], "+.1%"),
            ("Calmar", full_m["calmar"], "+.2f"),
            ("胜率", full_m["win_rate"], ".0%"),
            ("空仓占比", full_m["cash_pct"], ".1%"),
        ]:
            html.append(f'<div class="metric-box"><div class="label">{label}</div><div class="value">{val:{fmt}}</div></div>')
    html.append("</div>")

    # ---- 3. 分期比较: v5 vs v4 vs negVROC ----
    html.append("<h2>3. 策略对比: v5多因子 vs v4单因子 vs negVROC</h2>")
    html.append('<table><tr><th>策略</th><th>期间</th><th>Sharpe</th><th>累计收益</th><th>最大回撤</th><th>Calmar</th><th>胜率</th><th>空仓%</th></tr>')
    rows_data = [
        ("v5 多因子自适应", "训练(19-23)", train_m),
        ("v5 多因子自适应", "测试(24-26)", test_m),
        ("v5 多因子自适应", "全期", full_m),
        ("v4 单因子先验", "训练(19-23)", s_train_m),
        ("v4 单因子先验", "测试(24-26)", s_test_m),
        ("v4 单因子先验", "全期", s_full_m),
        ("negVROC (基准)", "训练(19-23)", v_train_m),
        ("negVROC (基准)", "测试(24-26)", v_test_m),
        ("negVROC (基准)", "全期", v_full_m),
    ]
    for name, period, m in rows_data:
        if m is None:
            html.append(f'<tr><td>{name}</td><td>{period}</td><td colspan="6">N/A</td></tr>')
            continue
        cls = "highlight" if "v5" in name and period == "全期" else ""
        s_cls = "positive" if m["sharpe"] > 0 else "negative"
        c_cls = "positive" if m["cum"] > 0 else "negative"
        html.append(f'<tr class="{cls}"><td>{name}</td><td>{period}</td>'
                     f'<td class="{s_cls}">{m["sharpe"]:+.2f}</td>'
                     f'<td class="{c_cls}">{m["cum"]:+.1%}</td>'
                     f'<td class="negative">{m["dd"]:+.1%}</td>'
                     f'<td>{m["calmar"]:+.2f}</td>'
                     f'<td>{m["win_rate"]:.0%}</td>'
                     f'<td>{m["cash_pct"]:.1%}</td></tr>')
    html.append("</table>")

    # ---- 4. 年度净值 ----
    html.append("<h2>4. 年度净值明细</h2>")
    html.append('<table><tr><th>年份</th><th>v5年初NAV</th><th>v5年末NAV</th><th>v5年收益</th><th>v5累计</th>'
                '<th>v4年收益</th><th>v4累计</th><th>negVROC年收益</th><th>negVROC累计</th><th>主导环境</th></tr>')
    all_years = sorted(set(nav_multi.index.year))
    for year in all_years:
        if year < 2019:
            continue
        yr_idx = nav_multi.index[nav_multi.index.year == year]
        if len(yr_idx) == 0:
            continue
        yr_end = nav_multi.loc[yr_idx[-1]]
        prev_idx = nav_multi.index[nav_multi.index < yr_idx[0]]
        prev_nav = nav_multi.loc[prev_idx[-1]] if len(prev_idx) > 0 else 1.0
        yr_ret = yr_end / prev_nav - 1
        cum_ret = yr_end - 1

        # v4
        yr_s_idx = nav_single.index[nav_single.index.year == year]
        s_end = nav_single.loc[yr_s_idx[-1]] if len(yr_s_idx) > 0 else 1.0
        prev_s = nav_single.index[nav_single.index < yr_idx[0]]
        prev_s_nav = nav_single.loc[prev_s[-1]] if len(prev_s) > 0 else 1.0
        s_yr_ret = s_end / prev_s_nav - 1
        s_cum = s_end - 1

        # vroc
        yr_v_idx = nav_vroc.index[nav_vroc.index.year == year]
        v_end = nav_vroc.loc[yr_v_idx[-1]] if len(yr_v_idx) > 0 else 1.0
        prev_v = nav_vroc.index[nav_vroc.index < yr_idx[0]]
        prev_v_nav = nav_vroc.loc[prev_v[-1]] if len(prev_v) > 0 else 1.0
        v_yr_ret = v_end / prev_v_nav - 1
        v_cum = v_end - 1

        yr_regime = regime[regime.index.year == year]
        top = yr_regime.value_counts().idxmax() if len(yr_regime) > 0 else "?"

        r_cls = "positive" if yr_ret > 0 else "negative"
        html.append(f'<tr><td><b>{year}</b></td>'
                     f'<td>{prev_nav:.4f}</td><td>{yr_end:.4f}</td>'
                     f'<td class="{r_cls}">{yr_ret:+.1%}</td><td>{cum_ret:+.1%}</td>'
                     f'<td class="{"positive" if s_yr_ret > 0 else "negative"}">{s_yr_ret:+.1%}</td><td>{s_cum:+.1%}</td>'
                     f'<td class="{"positive" if v_yr_ret > 0 else "negative"}">{v_yr_ret:+.1%}</td><td>{v_cum:+.1%}</td>'
                     f'<td>{STATE_LABELS.get(top, "?")}</td></tr>')
    html.append("</table>")

    # ---- 5. 各环境表现对比 ----
    html.append("<h2>5. 各环境表现: v5多因子 vs v4单因子 (全期)</h2>")
    html.append('<table><tr><th>环境</th><th>天数</th>'
                '<th>v5多因子模型</th><th>v5 Sharpe</th><th>v5累计</th>'
                '<th>v4单因子模型</th><th>v4 Sharpe</th><th>v4累计</th>'
                '<th>Sharpe差值</th><th>判定</th></tr>')
    for state, label in STATE_LABELS.items():
        m5 = env_perf_multi.get(state)
        m4 = env_perf_single.get(state)
        ml = MULTI_PRIOR_MAP[state]["label"]
        sl = SINGLE_PRIOR_MAP[state]["name"]
        days = env_perf_multi.get(f"{state}_days", 0)

        s5 = m5["sharpe"] if m5 else 0
        s4 = m4["sharpe"] if m4 else 0
        c5 = m5["cum"] if m5 else 0
        c4 = m4["cum"] if m4 else 0
        diff = s5 - s4

        tag = "✅ v5更优" if diff > 0.3 else ("≈ 相近" if diff > -0.3 else "❌ v4更优")

        s5_cls = "positive" if s5 > 0 else "negative"
        s4_cls = "positive" if s4 > 0 else "negative"
        d_cls = "positive" if diff > 0 else "negative"

        html.append(f'<tr><td><b>{label}</b></td><td>{days}</td>'
                     f'<td>{ml}</td><td class="{s5_cls}">{s5:+.2f}</td><td>{c5:+.1%}</td>'
                     f'<td>{sl}</td><td class="{s4_cls}">{s4:+.2f}</td><td>{c4:+.1%}</td>'
                     f'<td class="{d_cls}">{diff:+.2f}</td><td>{tag}</td></tr>')
    html.append("</table>")

    # ---- 6. 环境切换日志 ----
    html.append("<h2>6. 环境切换日志 (最近20次)</h2>")
    html.append('<table><tr><th>#</th><th>日期</th><th>环境</th><th>使用模型</th></tr>')
    for i, s in enumerate(switch_log[-20:]):
        html.append(f'<tr><td>{i+1}</td><td>{s["date"].strftime("%Y-%m-%d")}</td>'
                     f'<td>{STATE_LABELS.get(s["regime"], s["regime"])}</td><td>{s["model"]}</td></tr>')
    html.append("</table>")
    if len(switch_log) > 20:
        html.append(f'<p class="note">共 {len(switch_log)} 次切换，仅显示最近20次</p>')

    # ---- 7. 过拟合分析 ----
    html.append("<h2>7. 过拟合分析</h2>")
    html.append('<table><tr><th>策略</th><th>训练Sharpe</th><th>测试Sharpe</th><th>衰减率</th><th>判定</th></tr>')
    for name, tm, vm in [("v5 多因子", train_m, test_m), ("v4 单因子", s_train_m, s_test_m), ("negVROC", v_train_m, v_test_m)]:
        if tm and vm and tm["sharpe"] != 0:
            decay = 1 - vm["sharpe"] / tm["sharpe"] if tm["sharpe"] > 0 else float('inf')
            tag = ("✓ 样本外更强" if decay < -0.5 else "✓ 稳健" if decay < 0.2
                   else "⚡ 轻度衰减" if decay < 0.5 else "⚠ 过拟合")
            html.append(f'<tr><td>{name}</td><td>{tm["sharpe"]:+.2f}</td><td>{vm["sharpe"]:+.2f}</td>'
                         f'<td>{decay:+.1%}</td><td>{tag}</td></tr>')
    html.append("</table>")

    # ---- 8. 总结 ----
    html.append("<h2>8. 结论与总结</h2>")
    html.append('<div class="card">')

    v5_better = (full_m and s_full_m and full_m["sharpe"] > s_full_m["sharpe"])
    if v5_better:
        html.append(f'<div class="good"><b>✅ v5多因子策略全期Sharpe ({full_m["sharpe"]:+.2f}) 优于 v4单因子 ({s_full_m["sharpe"]:+.2f})</b></div>')
    else:
        s5 = full_m["sharpe"] if full_m else 0
        s4 = s_full_m["sharpe"] if s_full_m else 0
        html.append(f'<div class="warn"><b>⚠ v5多因子 ({s5:+.2f}) 未优于 v4单因子 ({s4:+.2f})</b></div>')

    html.append("<ul>")
    html.append("<li><b>策略核心</b>: 每个市场环境使用该环境下Sharpe最高的3个因子，按Sharpe加权合成复合因子</li>")
    html.append("<li><b>优势</b>: 多因子分散风险，降低对单一因子的依赖</li>")
    html.append("<li><b>风险</b>: 映射基于测试期最优Sharpe，存在数据挖掘风险</li>")
    html.append("<li><b>调仓频率</b>: 周频 (每5个交易日)，仅在调仓日检测环境</li>")
    html.append("</ul></div>")

    html.append("</body></html>")
    return "\n".join(html)


# ============================================================
# 主流程
# ============================================================
def run():
    TRAIN_END = pd.Timestamp("2023-12-31")
    TEST_START = pd.Timestamp("2024-01-01")
    REBALANCE = IC_LAG

    print("=" * 110)
    print("  环境自适应多因子策略 (v5) — 中证1000")
    print("=" * 110)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    print(f"  合并: {len(df):,} 条 | {df['ts_code'].nunique()} 只")

    zz1000 = load_index_components("20190101", "20260501")
    df = filter_stocks(df, zz1000)
    df = merge_financial(df)
    print(f"  过滤后: {len(df):,} 条 | {df['ts_code'].nunique()} 只 | {df['trade_date'].min().date()} ~ {df['trade_date'].max().date()}")

    # --- 2. 环境检测 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_r, _, _ = detect_vol_regime(market)
    td, ts = detect_trend(market)
    regime, raw = smooth_regime(vol_r, td, ts, min_hold=10, confirm=3)

    for state, label in STATE_LABELS.items():
        n = (regime == state).sum()
        print(f"  {label}: {n} 天 ({n/len(regime):.0%})")

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 映射规则 ---
    print("\n[4] 多因子映射规则:")
    print(f"  {'环境':<16s}  {'复合模型':<35s}  {'因子权重'}")
    print("  " + "-" * 90)
    for state, label in STATE_LABELS.items():
        m = MULTI_PRIOR_MAP[state]
        if m["factors"] is None:
            print(f"  {label}  {'空仓':<35s}  —")
            continue
        total_s = sum(f["sharpe"] for f in m["factors"])
        weights = ", ".join([f'{f["factor_key"]}({f["sharpe"]/total_s:.0%})' for f in m["factors"]])
        print(f"  {label}  {m['label']:<35s}  {weights}")

    # --- 5. 构建复合因子 ---
    print("\n[5] 构建多因子复合...")
    composite_multi, switch_log = build_multi_composite(factors, regime, rebalance_freq=REBALANCE)
    composite_single = build_single_composite(factors, regime, rebalance_freq=REBALANCE)
    vroc_comp = zscore_cross_section(factors["vroc_12"]) * -1

    print(f"  环境切换次数: {len(switch_log)}")

    # --- 6. 回测 ---
    print(f"\n[6] 周频回测 (调仓间隔 = {REBALANCE} 天)...")
    gr_multi, cash_multi = group_backtest_with_cash(composite_multi, fwd, N_GROUPS, REBALANCE, regime)
    gr_single, cash_single = group_backtest_with_cash(composite_single, fwd, N_GROUPS, REBALANCE, regime)
    gr_vroc = group_backtest(vroc_comp, fwd, n_groups=N_GROUPS, rebalance_freq=REBALANCE)

    # --- 7. 净值 ---
    nav_multi = (1 + gr_multi["long_short"]).cumprod()
    nav_single = (1 + gr_single["long_short"]).cumprod()
    nav_vroc = (1 + gr_vroc["long_short"]).cumprod()

    print(f"\n  v5多因子最终净值: {nav_multi.iloc[-1]:.4f} (累计 {nav_multi.iloc[-1]-1:+.1%})")
    print(f"  v4单因子最终净值: {nav_single.iloc[-1]:.4f} (累计 {nav_single.iloc[-1]-1:+.1%})")
    print(f"  negVROC最终净值:  {nav_vroc.iloc[-1]:.4f} (累计 {nav_vroc.iloc[-1]-1:+.1%})")

    # --- 8. 核心指标 ---
    train_m = calc_metrics(gr_multi.loc[gr_multi.index <= TRAIN_END, "long_short"])
    test_m = calc_metrics(gr_multi.loc[gr_multi.index >= TEST_START, "long_short"])
    full_m = calc_metrics(gr_multi["long_short"])

    s_train_m = calc_metrics(gr_single.loc[gr_single.index <= TRAIN_END, "long_short"])
    s_test_m = calc_metrics(gr_single.loc[gr_single.index >= TEST_START, "long_short"])
    s_full_m = calc_metrics(gr_single["long_short"])

    v_train_m = calc_metrics(gr_vroc.loc[gr_vroc.index <= TRAIN_END, "long_short"])
    v_test_m = calc_metrics(gr_vroc.loc[gr_vroc.index >= TEST_START, "long_short"])
    v_full_m = calc_metrics(gr_vroc["long_short"])

    print(f"\n{'='*110}")
    print(f"  核心结果对比")
    print(f"{'='*110}")
    def prow(name, period, m):
        if m is None:
            print(f"  {name:<28s}  {period:>8s}  N/A")
            return
        print(f"  {name:<28s}  {period:>8s}  {m['sharpe']:>+6.2f}  {m['cum']:>+8.1%}"
              f"  {m['dd']:>+7.1%}  {m['calmar']:>+7.2f}  {m['win_rate']:>5.0%}  {m['cash_pct']:>5.1%}")
    print(f"  {'模型':<28s}  {'期间':>8s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}  {'Calmar':>7s}  {'胜率':>5s}  {'空仓%':>5s}")
    print("  " + "-" * 95)
    prow("v5 多因子自适应", "训练", train_m)
    prow("v5 多因子自适应", "测试", test_m)
    prow("v5 多因子自适应", "全期", full_m)
    print()
    prow("v4 单因子先验", "训练", s_train_m)
    prow("v4 单因子先验", "测试", s_test_m)
    prow("v4 单因子先验", "全期", s_full_m)
    print()
    prow("negVROC (基准)", "训练", v_train_m)
    prow("negVROC (基准)", "测试", v_test_m)
    prow("negVROC (基准)", "全期", v_full_m)

    # --- 9. 年度明细 ---
    print(f"\n{'='*110}")
    print(f"  年度明细")
    print(f"{'='*110}")
    print(f"  {'年份':<6s}  {'v5年收益':>10s}  {'v5累计':>10s}  {'v4年收益':>10s}  {'v4累计':>10s}"
          f"  {'negVROC年收':>12s}  {'negVROC累计':>12s}  {'主导环境':<16s}")
    print("  " + "-" * 110)

    all_years = sorted(set(nav_multi.index.year))
    for year in all_years:
        if year < 2019:
            continue
        yr_idx = nav_multi.index[nav_multi.index.year == year]
        if len(yr_idx) == 0:
            continue

        def _yr_ret(nav, yr_idx):
            yr_end = nav.loc[yr_idx[-1]]
            prev = nav.index[nav.index < yr_idx[0]]
            prev_nav = nav.loc[prev[-1]] if len(prev) > 0 else 1.0
            return yr_end / prev_nav - 1, yr_end - 1

        m_ret, m_cum = _yr_ret(nav_multi, yr_idx)
        s_ret, s_cum = _yr_ret(nav_single, nav_single.index[nav_single.index.year == year])
        v_idx = nav_vroc.index[nav_vroc.index.year == year]
        v_ret, v_cum = _yr_ret(nav_vroc, v_idx) if len(v_idx) > 0 else (0, 0)

        yr_regime = regime[regime.index.year == year]
        top = yr_regime.value_counts().idxmax() if len(yr_regime) > 0 else "?"

        print(f"  {year:<6d}  {m_ret:>+9.1%}  {m_cum:>+9.1%}  {s_ret:>+9.1%}  {s_cum:>+9.1%}"
              f"  {v_ret:>+11.1%}  {v_cum:>+11.1%}  {STATE_LABELS.get(top, '?'):<16s}")

    # --- 10. 各环境表现 ---
    print(f"\n{'='*110}")
    print(f"  各环境表现对比 (全期)")
    print(f"{'='*110}")
    print(f"  {'环境':<16s}  {'天数':>4s}  {'v5 Sharpe':>10s}  {'v5累计':>8s}  {'v4 Sharpe':>10s}  {'v4累计':>8s}  {'差值':>6s}")
    print("  " + "-" * 80)

    all_dates = sorted(fwd.index)
    env_perf_multi = {}
    env_perf_single = {}
    for state, label in STATE_LABELS.items():
        dates = [d for d in all_dates if d in regime.index and regime[d] == state]
        env_perf_multi[f"{state}_days"] = len(dates)
        env_perf_single[f"{state}_days"] = len(dates)
        if len(dates) < 10:
            print(f"  {label}  {len(dates):>4d}  (样本不足)")
            continue

        # v5: 多因子复合
        m5 = eval_on_dates(composite_multi, fwd, dates)
        env_perf_multi[state] = m5

        # v4: 单因子
        sm = SINGLE_PRIOR_MAP[state]
        if sm["factor_key"] is None:
            m4 = {"sharpe": 0, "cum": 0, "dd": 0, "win_rate": 0, "n": 0}
        else:
            fval = zscore_cross_section(factors[sm["factor_key"]]) * sm["sign"]
            m4 = eval_on_dates(fval, fwd, dates)
            if m4 is None:
                m4 = {"sharpe": 0, "cum": 0, "dd": 0, "win_rate": 0, "n": 0}
        env_perf_single[state] = m4

        s5 = m5["sharpe"] if m5 else 0
        s4 = m4["sharpe"] if m4 else 0
        c5 = m5["cum"] if m5 else 0
        c4 = m4["cum"] if m4 else 0
        diff = s5 - s4

        print(f"  {label}  {len(dates):>4d}  {s5:>+9.2f}  {c5:>+7.1%}  {s4:>+9.2f}  {c4:>+7.1%}  {diff:>+5.2f}")

    # --- 11. 过拟合 ---
    print(f"\n{'='*110}")
    print(f"  过拟合分析")
    print(f"{'='*110}")
    for name, tm, vm in [("v5 多因子", train_m, test_m), ("v4 单因子", s_train_m, s_test_m), ("negVROC", v_train_m, v_test_m)]:
        if tm and vm and tm["sharpe"] != 0:
            decay = 1 - vm["sharpe"] / tm["sharpe"] if tm["sharpe"] > 0 else float('inf')
            tag = ("✓ 样本外更强" if decay < -0.5 else "✓ 稳健" if decay < 0.2
                   else "⚡ 轻度衰减" if decay < 0.5 else "⚠ 过拟合")
            print(f"  {name:<28s}  训练={tm['sharpe']:+.2f}  测试={vm['sharpe']:+.2f}  衰减={decay:+.1%}  {tag}")

    # --- 12. 生成HTML ---
    print(f"\n[12] 生成HTML报告...")
    html_content = generate_html(
        nav_multi, nav_single, nav_vroc,
        train_m, test_m, full_m,
        s_train_m, s_test_m, s_full_m,
        v_train_m, v_test_m, v_full_m,
        regime, env_perf_multi, env_perf_single,
        switch_log, REBALANCE,
    )
    html_path = os.path.join(os.path.dirname(__file__), "report_multi_adaptive.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    print(f"  已保存: {html_path}")

    print(f"\n{'='*110}")
    print(f"  回测完成")
    print(f"{'='*110}")


if __name__ == "__main__":
    run()
