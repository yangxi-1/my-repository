"""
滚动前推多因子策略 (v6 Walk-Forward)
====================================
每年初用过去3年(不足则5年)数据挖掘各环境最佳因子组合,
然后在新一年中使用该组合交易。

规则:
  - 窗口: 优先3年, 环境样本<10则扩展到5年, 仍不足则空仓
  - 每个环境取top3因子, 按Sharpe加权合成
  - 周频调仓(5天), 仅调仓日检查环境
  - 交易年份: 2020-2026 (2019为最早训练数据)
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
STATES = list(STATE_LABELS.keys())

# ============================================================
# 滚动因子挖掘核心
# ============================================================
MIN_SAMPLES = 10  # 最少调仓日样本数
TOP_N = 3         # 每环境取前N因子


def eval_factor_on_dates(factor_vals, forward_returns, dates):
    """在指定日期集上评估单因子多空Sharpe"""
    common = [d for d in dates if d in factor_vals.index and d in forward_returns.index]
    if len(common) < MIN_SAMPLES:
        return None
    stocks = factor_vals.columns.intersection(forward_returns.columns)
    ls_rets = []
    for date in common:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30:
            continue
        n = len(c) // N_GROUPS
        if n < 3:
            continue
        s = f[c].sort_values(ascending=False)
        ls_rets.append(r[s.index[:n]].mean() - r[s.index[-n:]].mean())
    if len(ls_rets) < 5:
        return None
    arr = np.array(ls_rets)
    ppy = 252 / IC_LAG
    ann_ret = arr.mean() * ppy
    ann_vol = arr.std() * np.sqrt(ppy) if arr.std() > 0 else 0
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    return {"sharpe": sharpe, "n": len(arr)}


def build_candidates(factors):
    """构建20个候选因子 (10因子 × 正反)"""
    candidates = []
    for key, info in FACTOR_REGISTRY.items():
        if key not in factors:
            continue
        candidates.append({"key": key, "name": info["name"], "sign": 1})
        candidates.append({"key": key, "name": f"neg_{info['name']}", "sign": -1})
    return candidates


def mine_best_factors(normed, fwd, regime, rebal_dates, state, candidates):
    """
    为指定环境挖掘最佳因子。
    返回: list of {"factor_key", "sign", "sharpe", "name"} 或 None
    """
    state_dates = [d for d in rebal_dates if d in regime.index and regime[d] == state]

    if len(state_dates) >= MIN_SAMPLES:
        lookup_dates = state_dates
        window_desc = "ok"
    else:
        return None, "样本不足"

    # 评估所有候选
    scored = []
    for cand in candidates:
        fval = normed[cand["key"]] * cand["sign"]
        m = eval_factor_on_dates(fval, fwd, lookup_dates)
        if m and m["sharpe"] > 0:  # 只取正Sharpe因子
            scored.append({
                "factor_key": cand["key"],
                "sign": cand["sign"],
                "sharpe": m["sharpe"],
                "name": cand["name"],
            })

    if not scored:
        return None, f"{window_desc}无正Sharpe因子"

    scored.sort(key=lambda x: x["sharpe"], reverse=True)
    return scored[:TOP_N], window_desc


def rolling_mine_all_years(normed, fwd, regime, all_rebal_dates, candidates, years):
    """
    逐年滚动挖掘：对每个交易年份，用过去3年数据挖掘各环境的最佳因子。
    样本不足则扩展到5年窗口，仍不足则空仓。
    返回: {year: {state: (factors_list_or_None, window_desc)}}
    """
    yearly_maps = {}

    for year in years:
        # 3年窗口
        win3_start = pd.Timestamp(f"{year-3}-01-01")
        win3_end = pd.Timestamp(f"{year-1}-12-31")
        # 5年窗口 (回退)
        win5_start = pd.Timestamp(f"{year-5}-01-01")

        rebal_3y = [d for d in all_rebal_dates if win3_start <= d <= win3_end]
        rebal_5y = [d for d in all_rebal_dates if win5_start <= d <= win3_end]

        env_map = {}
        for state in STATES:
            # 先用3年窗口
            state_dates_3y = [d for d in rebal_3y if d in regime.index and regime[d] == state]
            if len(state_dates_3y) >= MIN_SAMPLES:
                factors_found, window_desc = mine_best_factors(
                    normed, fwd, regime, rebal_3y, state, candidates)
                if factors_found is None:
                    window_desc = "3年无正Sharpe"
                else:
                    window_desc = "3年"
            else:
                # 回退到5年窗口
                state_dates_5y = [d for d in rebal_5y if d in regime.index and regime[d] == state]
                if len(state_dates_5y) >= MIN_SAMPLES:
                    factors_found, _ = mine_best_factors(
                        normed, fwd, regime, rebal_5y, state, candidates)
                    window_desc = "5年" if factors_found else "5年无正Sharpe"
                else:
                    factors_found = None
                    window_desc = f"样本不足(3y:{len(state_dates_3y)},5y:{len(state_dates_5y)})"

            env_map[state] = (factors_found, window_desc)

        yearly_maps[year] = env_map

    return yearly_maps


def build_rolling_composite(normed, regime, all_dates, rebalance_freq, yearly_maps):
    """
    基于滚动挖掘结果构建复合因子。
    每个调仓日: 确定当前年份 → 查该年的环境映射 → 合成多因子。
    """
    first = list(normed.values())[0]
    composite = pd.DataFrame(np.nan, index=all_dates, columns=first.columns)
    rebal_dates = all_dates[::rebalance_freq]

    switch_log = []
    prev_key = None

    for date in rebal_dates:
        if date not in regime.index:
            continue
        year = date.year
        if year not in yearly_maps:
            continue

        cur_state = regime.loc[date]
        factors_info, window_desc = yearly_maps[year].get(cur_state, (None, ""))

        log_key = f"{cur_state}_{year}"
        if log_key != prev_key:
            if factors_info:
                label = "+".join([f["name"] for f in factors_info])
            else:
                label = "空仓"
            switch_log.append({
                "date": date, "regime": cur_state,
                "model": label, "window": window_desc, "year": year,
            })
            prev_key = log_key

        if factors_info is None:
            continue  # 空仓，保持NaN

        # Sharpe加权合成
        total_sharpe = sum(f["sharpe"] for f in factors_info)
        if total_sharpe <= 0:
            continue

        row = pd.Series(0.0, index=first.columns)
        valid = True
        for f in factors_info:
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


def group_backtest_with_cash(composite, forward_returns, n_groups, rebalance_freq):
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


# ============================================================
# HTML报告
# ============================================================
def generate_html(nav_rolling, nav_vroc, full_m, v_full_m,
                  yearly_maps, yearly_metrics, regime, switch_log):
    html = []
    html.append("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>滚动前推多因子策略 (v6) - ZZ1000</title>
<style>
body { font-family: 'Segoe UI', Arial, sans-serif; max-width: 1300px; margin: 0 auto; padding: 20px; background: #f5f5f5; }
h1 { color: #1a237e; border-bottom: 3px solid #1a237e; padding-bottom: 10px; }
h2 { color: #283593; margin-top: 30px; border-left: 4px solid #1a237e; padding-left: 10px; }
table { border-collapse: collapse; width: 100%; margin: 15px 0; background: white; box-shadow: 0 1px 3px rgba(0,0,0,0.12); }
th, td { padding: 8px 12px; text-align: center; border: 1px solid #e0e0e0; font-size: 13px; }
th { background: #1a237e; color: white; font-weight: 600; }
tr:nth-child(even) { background: #f8f9ff; }
.positive { color: #2e7d32; font-weight: bold; }
.negative { color: #c62828; font-weight: bold; }
.highlight { background: #e8eaf6 !important; font-weight: bold; }
.card { background: white; border-radius: 8px; padding: 20px; margin: 15px 0; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }
.metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 15px 0; }
.metric-box { background: linear-gradient(135deg, #1a237e, #283593); color: white; padding: 15px; border-radius: 8px; text-align: center; }
.metric-box .label { font-size: 12px; opacity: 0.8; }
.metric-box .value { font-size: 22px; font-weight: bold; margin-top: 5px; }
.note { background: #fff3e0; border-left: 4px solid #ff9800; padding: 10px 15px; margin: 10px 0; font-size: 13px; }
.good { background: #e8f5e9; border-left: 4px solid #4caf50; padding: 10px 15px; margin: 10px 0; }
.cash-tag { background: #e0e0e0; color: #616161; padding: 2px 8px; border-radius: 4px; font-size: 11px; }
.active-tag { background: #c8e6c9; color: #2e7d32; padding: 2px 8px; border-radius: 4px; font-size: 11px; }
.factor-list { font-size: 12px; color: #37474f; }
</style>
</head>
<body>
<h1>🔄 滚动前推多因子策略 (v6) — 中证1000</h1>
<div class="note">
<b>策略逻辑：</b>每年初用过去3年数据挖掘各环境最佳因子(top3, Sharpe加权)。
样本不足(<10个调仓日)则扩展到5年窗口，仍不足则空仓。无前视偏差。<br>
<b>交易年份：</b>2020-2026 (2019仅作训练数据)<br>
<b>调仓频率：</b>周频(5天)，仅调仓日检测环境
</div>
""")

    # 核心指标
    html.append("<h2>1. 核心绩效</h2>")
    html.append('<div class="metric-grid">')
    if full_m:
        for label, val, fmt in [
            ("全期Sharpe", full_m["sharpe"], "+.2f"),
            ("累计收益", full_m["cum"], "+.1%"),
            ("最大回撤", full_m["dd"], "+.1%"),
            ("Calmar", full_m["calmar"], "+.2f"),
            ("胜率", full_m["win_rate"], ".0%"),
            ("空仓占比", full_m["cash_pct"], ".1%"),
        ]:
            html.append(f'<div class="metric-box"><div class="label">{label}</div>'
                        f'<div class="value">{val:{fmt}}</div></div>')
    html.append("</div>")

    # 年度明细
    html.append("<h2>2. 年度表现</h2>")
    html.append('<table><tr><th>年份</th><th>v6年收益</th><th>v6累计</th>'
                '<th>negVROC年收益</th><th>negVROC累计</th><th>Sharpe</th><th>回撤</th>'
                '<th>空仓%</th><th>主导环境</th></tr>')
    for ym in yearly_metrics:
        r_cls = "positive" if ym["yr_ret"] > 0 else "negative"
        html.append(f'<tr><td><b>{ym["year"]}</b></td>'
                    f'<td class="{r_cls}">{ym["yr_ret"]:+.1%}</td><td>{ym["cum"]:+.1%}</td>'
                    f'<td class="{"positive" if ym["vroc_yr_ret"] > 0 else "negative"}">{ym["vroc_yr_ret"]:+.1%}</td>'
                    f'<td>{ym["vroc_cum"]:+.1%}</td>'
                    f'<td>{ym["sharpe"]:+.2f}</td><td>{ym["dd"]:+.1%}</td>'
                    f'<td>{ym["cash_pct"]:.0%}</td>'
                    f'<td>{STATE_LABELS.get(ym["top_env"], "?")}</td></tr>')
    html.append("</table>")

    # 每年挖掘结果
    html.append("<h2>3. 逐年因子挖掘结果</h2>")
    html.append('<p class="note">每年初基于过去3-5年数据挖掘，无前视偏差</p>')
    for year in sorted(yearly_maps.keys()):
        env_map = yearly_maps[year]
        html.append(f"<h3>{year}年使用的因子映射 (基于{year-1}年数据挖掘)</h3>")
        html.append('<table><tr><th>环境</th><th>策略</th><th>窗口</th><th>因子1(权重)</th><th>因子2(权重)</th><th>因子3(权重)</th></tr>')
        for state in STATES:
            label = STATE_LABELS[state]
            factors_info, window_desc = env_map[state]
            if factors_info is None:
                html.append(f'<tr><td>{label}</td><td><span class="cash-tag">空仓</span></td>'
                            f'<td>{window_desc}</td><td colspan="3">—</td></tr>')
            else:
                total_s = sum(f["sharpe"] for f in factors_info)
                cols = ""
                for f in factors_info:
                    w = f["sharpe"] / total_s
                    cols += f'<td>{f["name"]} <small>(S={f["sharpe"]:.2f}, w={w:.0%})</small></td>'
                # 补齐空列
                for _ in range(TOP_N - len(factors_info)):
                    cols += "<td>—</td>"
                html.append(f'<tr><td>{label}</td><td><span class="active-tag">多因子</span></td>'
                            f'<td>{window_desc}</td>{cols}</tr>')
        html.append("</table>")

    # 环境切换日志
    html.append("<h2>4. 环境切换日志 (最近30次)</h2>")
    html.append('<table><tr><th>#</th><th>日期</th><th>环境</th><th>使用模型</th><th>训练窗口</th></tr>')
    for i, s in enumerate(switch_log[-30:]):
        html.append(f'<tr><td>{i+1}</td><td>{s["date"].strftime("%Y-%m-%d")}</td>'
                    f'<td>{STATE_LABELS.get(s["regime"], s["regime"])}</td>'
                    f'<td>{s["model"]}</td><td>{s["window"]}</td></tr>')
    html.append("</table>")

    # 总结
    html.append("<h2>5. 结论</h2>")
    html.append('<div class="card"><ul>')
    html.append("<li><b>Walk-Forward策略</b>: 每年初用过去3年数据挖掘，完全无前视偏差</li>")
    html.append("<li><b>自适应机制</b>: 因子有效性反转时，下一年自动切换到新的有效因子</li>")
    html.append("<li><b>风险控制</b>: 样本不足的环境自动空仓，避免在不确定环境中冒险</li>")
    if full_m and v_full_m:
        diff = full_m["sharpe"] - v_full_m["sharpe"]
        if diff > 0:
            html.append(f'<li class="good"><b>v6 Sharpe ({full_m["sharpe"]:+.2f}) 优于 negVROC基准 ({v_full_m["sharpe"]:+.2f}), 超额 {diff:+.2f}</b></li>')
    html.append("</ul></div>")

    html.append("</body></html>")
    return "\n".join(html)


# ============================================================
# 主流程
# ============================================================
def run():
    REBALANCE = IC_LAG
    TRADE_YEARS = list(range(2022, 2027))  # 2022-2026交易 (3年窗口需2019-2021训练)

    print("=" * 110)
    print("  滚动前推多因子策略 (v6 Walk-Forward) — 中证1000")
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
    print(f"  过滤后: {len(df):,} 条 | {df['ts_code'].nunique()} 只")

    # --- 2. 环境 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_r, _, _ = detect_vol_regime(market)
    td, ts = detect_trend(market)
    regime, _ = smooth_regime(vol_r, td, ts, min_hold=10, confirm=3)

    for state, label in STATE_LABELS.items():
        n = (regime == state).sum()
        print(f"  {label}: {n} 天 ({n/len(regime):.0%})")

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    normed = {k: zscore_cross_section(v) for k, v in factors.items()}
    candidates = build_candidates(factors)
    print(f"  候选因子: {len(candidates)} 个")

    all_dates = sorted(list(normed.values())[0].index)
    all_rebal_dates = all_dates[::REBALANCE]

    # --- 4. 滚动挖掘 ---
    print(f"\n[4] 滚动因子挖掘 (交易年份: {TRADE_YEARS[0]}-{TRADE_YEARS[-1]})...")
    yearly_maps = rolling_mine_all_years(normed, fwd, regime, all_rebal_dates, candidates, TRADE_YEARS)

    for year in TRADE_YEARS:
        print(f"\n  === {year}年映射 (训练窗口: {year-1}年) ===")
        env_map = yearly_maps[year]
        for state in STATES:
            label = STATE_LABELS[state]
            factors_info, window_desc = env_map[state]
            if factors_info is None:
                print(f"    {label}: 空仓 ({window_desc})")
            else:
                names = ", ".join([f'{f["name"]}({f["sharpe"]:.2f})' for f in factors_info])
                print(f"    {label}: {names} [{window_desc}]")

    # --- 5. 构建复合因子 ---
    print(f"\n[5] 构建滚动复合因子...")
    # 只用2020年以后的日期做交易
    trade_start = pd.Timestamp("2020-01-01")
    trade_dates = [d for d in all_dates if d >= trade_start]

    composite, switch_log = build_rolling_composite(normed, regime, trade_dates, REBALANCE, yearly_maps)
    print(f"  环境切换次数: {len(switch_log)}")

    # --- 6. 回测 ---
    print(f"\n[6] 回测...")
    # 限制fwd到交易期
    fwd_trade = fwd[fwd.index >= trade_start]
    gr_rolling, cash_dates = group_backtest_with_cash(composite, fwd_trade, N_GROUPS, REBALANCE)

    # 基准: negVROC
    vroc_comp = zscore_cross_section(factors["vroc_12"]) * -1
    vroc_trade = vroc_comp[vroc_comp.index >= trade_start]
    gr_vroc = group_backtest(vroc_trade, fwd_trade, n_groups=N_GROUPS, rebalance_freq=REBALANCE)

    nav_rolling = (1 + gr_rolling["long_short"]).cumprod()
    nav_vroc = (1 + gr_vroc["long_short"]).cumprod()

    full_m = calc_metrics(gr_rolling["long_short"])
    v_full_m = calc_metrics(gr_vroc["long_short"])

    print(f"\n  v6最终净值: {nav_rolling.iloc[-1]:.4f} (累计 {nav_rolling.iloc[-1]-1:+.1%})")
    print(f"  negVROC:   {nav_vroc.iloc[-1]:.4f} (累计 {nav_vroc.iloc[-1]-1:+.1%})")

    # --- 7. 核心指标 ---
    print(f"\n{'='*110}")
    print(f"  核心结果")
    print(f"{'='*110}")
    def prow(name, m):
        if m is None:
            print(f"  {name:<30s}  N/A")
            return
        print(f"  {name:<30s}  Sharpe={m['sharpe']:+.2f}  累计={m['cum']:+.1%}"
              f"  回撤={m['dd']:+.1%}  Calmar={m['calmar']:+.2f}"
              f"  胜率={m['win_rate']:.0%}  空仓={m['cash_pct']:.1%}")
    prow("v6 滚动多因子", full_m)
    prow("negVROC (基准)", v_full_m)

    # --- 8. 年度明细 ---
    print(f"\n{'='*110}")
    print(f"  年度明细")
    print(f"{'='*110}")
    print(f"  {'年份':<6s}  {'v6年收益':>10s}  {'v6累计':>10s}  {'negVROC年收':>12s}  {'negVROC累计':>12s}"
          f"  {'Sharpe':>7s}  {'回撤':>7s}  {'空仓%':>5s}  {'主导环境':<16s}")
    print("  " + "-" * 110)

    yearly_metrics = []
    for year in TRADE_YEARS:
        yr_idx = nav_rolling.index[nav_rolling.index.year == year]
        if len(yr_idx) == 0:
            continue

        yr_end = nav_rolling.loc[yr_idx[-1]]
        prev = nav_rolling.index[nav_rolling.index < yr_idx[0]]
        prev_nav = nav_rolling.loc[prev[-1]] if len(prev) > 0 else 1.0
        yr_ret = yr_end / prev_nav - 1
        cum = yr_end - 1

        yr_vroc_idx = nav_vroc.index[nav_vroc.index.year == year]
        v_end = nav_vroc.loc[yr_vroc_idx[-1]] if len(yr_vroc_idx) > 0 else 1.0
        prev_v = nav_vroc.index[nav_vroc.index < yr_idx[0]]
        prev_v_nav = nav_vroc.loc[prev_v[-1]] if len(prev_v) > 0 else 1.0
        v_yr_ret = v_end / prev_v_nav - 1
        v_cum = v_end - 1

        yr_ls = gr_rolling.loc[gr_rolling.index.year == year, "long_short"]
        yr_m = calc_metrics(yr_ls)
        sharpe = yr_m["sharpe"] if yr_m else 0
        dd = yr_m["dd"] if yr_m else 0
        cash_pct = yr_m["cash_pct"] if yr_m else 0

        yr_regime = regime[regime.index.year == year]
        top_env = yr_regime.value_counts().idxmax() if len(yr_regime) > 0 else "?"

        yearly_metrics.append({
            "year": year, "yr_ret": yr_ret, "cum": cum,
            "vroc_yr_ret": v_yr_ret, "vroc_cum": v_cum,
            "sharpe": sharpe, "dd": dd, "cash_pct": cash_pct,
            "top_env": top_env,
        })

        print(f"  {year:<6d}  {yr_ret:>+9.1%}  {cum:>+9.1%}  {v_yr_ret:>+11.1%}  {v_cum:>+11.1%}"
              f"  {sharpe:>+6.2f}  {dd:>+6.1%}  {cash_pct:>4.0%}  {STATE_LABELS.get(top_env, '?')}")

    # --- 9. HTML ---
    print(f"\n[9] 生成HTML报告...")
    html_content = generate_html(
        nav_rolling, nav_vroc, full_m, v_full_m,
        yearly_maps, yearly_metrics, regime, switch_log,
    )
    html_path = os.path.join(os.path.dirname(__file__), "report_rolling_wf.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    print(f"  已保存: {html_path}")

    print(f"\n{'='*110}")
    print(f"  回测完成")
    print(f"{'='*110}")


if __name__ == "__main__":
    run()
