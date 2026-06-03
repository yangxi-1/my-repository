"""
先验策略回测: 基于经验的环境→因子映射 (v3)
==========================================
映射规则:
  牛市趋势 → neg_动量
  熊市趋势 → neg_VROC(12日)
  牛市高波 → 小市值
  熊市高波 → neg_VROC(12日)
  高波震荡 → 小市值
  低波盘整 → 小市值

调仓频率: 周频 (每5个交易日)
环境检测: 仅在调仓日检查, 持仓期内保持不变
收益展示: 累计净值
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
# 数据加载 (复用 run_cv_long 的缓存)
# ============================================================
def load_cached(start, end):
    path = os.path.join(CACHE_DIR, f"market_data_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}, 请先运行 run_cv_long.py")
    return pd.read_parquet(path)

def load_index_components(start, end, index_code="000852.SH", index_name="zz1000"):
    """加载指数成分股，优先从缓存读取，否则从tushare下载（按月末快照）"""
    path = os.path.join(CACHE_DIR, f"{index_name}_components_{start}_{end}.parquet")
    if not os.path.exists(path):
        print(f"  缓存不存在，从tushare下载 {index_name} 成分股...")
        import tushare as tus
        tus.set_token(TUSHARE_TOKEN)
        pro = tus.pro_api()
        import time
        sd = pd.Timestamp(start)
        ed = pd.Timestamp(end)
        all_rows = []
        cur = sd
        while cur <= ed:
            # 查询整月范围，API返回月末快照
            m_start = cur.strftime("%Y%m01")
            m_end = cur.strftime("%Y%m") + "31"
            try:
                comp = pro.index_weight(index_code=index_code, start_date=m_start, end_date=m_end)
                if comp is not None and len(comp) > 0:
                    all_rows.append(comp[["con_code", "trade_date"]].rename(columns={"con_code": "ts_code"}))
                    print(f"    {cur.strftime('%Y-%m')}: {len(comp)} 只")
            except Exception as e:
                print(f"    ⚠ {cur.strftime('%Y-%m')}: {e}")
            # 下一月
            if cur.month == 12:
                cur = pd.Timestamp(f"{cur.year+1}-01-01")
            else:
                cur = pd.Timestamp(f"{cur.year}-{cur.month+1:02d}-01")
            time.sleep(0.35)
        if all_rows:
            df_comp = pd.concat(all_rows, ignore_index=True)
            df_comp["trade_date"] = pd.to_datetime(df_comp["trade_date"])
            df_comp = df_comp.drop_duplicates()
            os.makedirs(CACHE_DIR, exist_ok=True)
            df_comp.to_parquet(path)
            print(f"  已缓存: {path} ({len(df_comp)} 条, {df_comp['trade_date'].nunique()} 个月)")
        else:
            raise RuntimeError(f"无法获取 {index_name} 成分股数据")
    df = pd.read_parquet(path)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    result = {}
    for d, grp in df.groupby("trade_date"):
        result[d] = set(grp["ts_code"].tolist())
    return result

def filter_stocks(df, zz500):
    if zz500:
        snap_dates = sorted(zz500.keys())
        keep = pd.Series(False, index=df.index)
        for i, sd in enumerate(snap_dates):
            codes = zz500[sd]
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
# 环境检测 (同 run_cv_long)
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
# 先验策略映射
# ============================================================
PRIOR_MAP = {
    "bull_trend":    {"name": "neg_动量",       "factor_key": "momentum",      "sign": -1},
    "bear_trend":    {"name": "neg_VROC(12日)", "factor_key": "vroc_12",       "sign": -1},
    "bull_volatile": {"name": "小市值",         "factor_key": "small_cap",     "sign":  1},
    "bear_volatile": {"name": "空仓",           "factor_key": None,            "sign":  0},
    "choppy":        {"name": "空仓",           "factor_key": None,            "sign":  0},
    "range_quiet":   {"name": "小市值",         "factor_key": "small_cap",     "sign":  1},
}


def build_prior_composite(factors, regime_series, rebalance_freq=5):
    """
    基于先验映射构建复合因子。
    仅在调仓日(每rebalance_freq天)检查环境并选择因子，
    持仓期内(调仓日之间)保持同一因子不变。
    """
    normed = {k: zscore_cross_section(v) for k, v in factors.items()}
    first = list(normed.values())[0]
    all_dates = sorted(first.index)
    composite = pd.DataFrame(np.nan, index=all_dates, columns=first.columns)

    # 确定调仓日: 与 group_backtest 中 common_dates[::rebalance_freq] 一致
    rebal_dates = all_dates[::rebalance_freq]

    switch_log = []
    prev_regime = None
    for date in rebal_dates:
        if date not in regime_series.index:
            continue
        cur = regime_series.loc[date]
        mapping = PRIOR_MAP.get(cur)
        if not mapping:
            continue

        if cur != prev_regime:
            switch_log.append({"date": date, "regime": cur, "model": mapping["name"]})
            prev_regime = cur

        # 空仓: 保持NaN (factor_key=None)
        if mapping["factor_key"] is None:
            continue

        fk = mapping["factor_key"]
        sign = mapping["sign"]
        if fk in normed and date in normed[fk].index:
            composite.loc[date] = normed[fk].loc[date] * sign

    return composite, switch_log


def group_backtest_with_cash(composite, forward_returns, n_groups, rebalance_freq, regime_series):
    """
    分组回测，支持空仓:
    - 有因子值的日期: 正常多空
    - NaN日期(空仓): 多空收益=0
    """
    # 先做正常回测
    gr = group_backtest(composite, forward_returns, n_groups=n_groups, rebalance_freq=rebalance_freq)

    # 标记空仓日期: composite全NaN的日期
    nan_dates = set()
    for date in gr.index:
        if date in composite.index:
            row = composite.loc[date]
            if row.isna().all() or row.notna().sum() < 30:
                nan_dates.add(date)

    # 空仓日期的多空收益设为0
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
    # 空仓日不算胜率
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
# 主流程
# ============================================================
def run():
    TRAIN_END = pd.Timestamp("2021-12-31")
    TEST_START = pd.Timestamp("2022-01-01")
    REBALANCE = IC_LAG  # 5天 ≈ 周频

    print("=" * 110)
    print("  先验策略回测 (周频调仓, 累计收益)")
    print("=" * 110)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    print(f"  合并: {len(df):,} 条 | {df['ts_code'].nunique()} 只")

    zz1000 = load_index_components("20190101", "20260501", index_code="000852.SH", index_name="zz1000")
    df = filter_stocks(df, zz1000)
    df = merge_financial(df)
    print(f"  过滤后: {len(df):,} 条 | {df['ts_code'].nunique()} 只 | {df['trade_date'].min().date()} ~ {df['trade_date'].max().date()}")

    # --- 2. 环境 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_r, _, _ = detect_vol_regime(market)
    td, ts = detect_trend(market)
    regime, raw = smooth_regime(vol_r, td, ts, min_hold=10, confirm=3)

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 映射 ---
    print("\n[4] 先验映射规则:")
    print(f"  {'环境':<16s}  {'模型':<20s}  {'因子键':<16s}  {'方向'}")
    print("  " + "-" * 65)
    for state, label in STATE_LABELS.items():
        m = PRIOR_MAP[state]
        sign_str = {-1: "取反", 1: "原始", 0: "空仓"}.get(m["sign"], "?")
        fk = m["factor_key"] or "—"
        print(f"  {label}  {m['name']:<20s}  {fk:<16s}  {sign_str}")

    # --- 5. 构建复合因子 ---
    print("\n[5] 构建先验复合因子...")
    composite, switch_log = build_prior_composite(factors, regime, rebalance_freq=REBALANCE)

    # --- 6. 回测 (周频) ---
    print(f"\n[6] 周频回测 (调仓间隔 = {REBALANCE} 天)...")
    gr, cash_dates = group_backtest_with_cash(composite, fwd, N_GROUPS, REBALANCE, regime)
    vroc_comp = zscore_cross_section(factors["vroc_12"]) * -1
    gr_vroc = group_backtest(vroc_comp, fwd, n_groups=N_GROUPS, rebalance_freq=REBALANCE)

    # --- 7. 构建累计净值 ---
    print("\n[7] 计算累计净值...")
    nav_prior = (1 + gr["long_short"]).cumprod()
    nav_vroc = (1 + gr_vroc["long_short"]).cumprod()

    print(f"  净值数据点: {len(nav_prior)} 周")
    print(f"  先验最终净值: {nav_prior.iloc[-1]:.4f} (累计 {nav_prior.iloc[-1]-1:+.1%})")
    print(f"  negVROC最终净值: {nav_vroc.iloc[-1]:.4f} (累计 {nav_vroc.iloc[-1]-1:+.1%})")

    # --- 8. 核心结果 ---
    train_mask = gr.index <= TRAIN_END
    test_mask = gr.index >= TEST_START
    train_m = calc_metrics(gr.loc[train_mask, "long_short"])
    test_m = calc_metrics(gr.loc[test_mask, "long_short"])
    vroc_train = calc_metrics(gr_vroc.loc[gr_vroc.index <= TRAIN_END, "long_short"])
    vroc_test = calc_metrics(gr_vroc.loc[gr_vroc.index >= TEST_START, "long_short"])

    print(f"\n{'='*110}")
    print(f"  核心结果 (周频调仓)")
    print(f"{'='*110}")
    def prow(name, period, m):
        if m is None:
            print(f"  {name:<28s}  {period:>4s}  N/A")
            return
        print(f"  {name:<28s}  {period:>4s}  {m['sharpe']:>+6.2f}  {m['cum']:>+8.1%}"
              f"  {m['dd']:>+7.1%}  {m['calmar']:>+7.2f}  {m['win_rate']:>5.0%}")
    print(f"  {'模型':<28s}  {'期间':>4s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}  {'Calmar':>7s}  {'胜率':>5s}")
    print("  " + "-" * 85)
    prow("先验策略", "训练", train_m)
    prow("先验策略", "测试", test_m)
    print()
    prow("negVROC (基准)", "训练", vroc_train)
    prow("negVROC (基准)", "测试", vroc_test)

    # --- 9. 年度明细 (累计净值) ---
    print(f"\n{'='*110}")
    print(f"  年度明细 (累计净值)")
    print(f"{'='*110}")
    print(f"\n  {'年份':<6s}  {'先验年初NAV':>10s}  {'先验年末NAV':>10s}  {'先验年收益':>10s}"
          f"  {'先验累计收益':>12s}  {'negVROC年收益':>14s}  {'negVROC累计':>12s}  {'主导环境':<16s}")
    print("  " + "-" * 120)

    all_years = sorted(set(nav_prior.index.year))
    for year in all_years:
        if year < 2019:
            continue
        yr_idx = nav_prior.index[nav_prior.index.year == year]
        if len(yr_idx) == 0:
            continue
        yr_end_nav = nav_prior.loc[yr_idx[-1]]
        prev_idx = nav_prior.index[nav_prior.index < yr_idx[0]]
        prev_nav = nav_prior.loc[prev_idx[-1]] if len(prev_idx) > 0 else 1.0
        yr_ret = yr_end_nav / prev_nav - 1
        cum_ret = yr_end_nav - 1

        yr_vroc_idx = nav_vroc.index[nav_vroc.index.year == year]
        yr_vroc_end = nav_vroc.loc[yr_vroc_idx[-1]] if len(yr_vroc_idx) > 0 else 1.0
        prev_vroc_idx = nav_vroc.index[nav_vroc.index < yr_idx[0]]
        prev_vroc = nav_vroc.loc[prev_vroc_idx[-1]] if len(prev_vroc_idx) > 0 else 1.0
        yr_vroc_ret = yr_vroc_end / prev_vroc - 1
        vroc_cum = yr_vroc_end - 1

        yr_regime = regime[regime.index.year == year]
        top = yr_regime.value_counts().idxmax() if len(yr_regime) > 0 else "?"

        print(f"  {year:<6d}  {prev_nav:>10.4f}  {yr_end_nav:>10.4f}  {yr_ret:>+9.1%}"
              f"  {cum_ret:>+11.1%}  {yr_vroc_ret:>+13.1%}  {vroc_cum:>+11.1%}"
              f"  {STATE_LABELS.get(top, '?'):<16s}")

    # --- 10. 季度累计净值 ---
    print(f"\n{'='*110}")
    print(f"  季度累计净值")
    print(f"{'='*110}")
    print(f"  {'季度':<10s}  {'先验NAV':>10s}  {'先验累计':>10s}  {'negVROC NAV':>12s}  {'negVROC累计':>12s}"
          f"  {'超额累计':>10s}  {'主导环境':<16s}")
    print("  " + "-" * 95)

    for year in all_years:
        if year < 2019:
            continue
        for q in range(1, 5):
            qs, qe = (q - 1) * 3 + 1, q * 3
            q_idx = nav_prior.index[(nav_prior.index.year == year) &
                                     (nav_prior.index.month >= qs) & (nav_prior.index.month <= qe)]
            if len(q_idx) == 0:
                continue
            last = q_idx[-1]
            pnav = nav_prior.loc[last]
            vnav = nav_vroc.loc[last] if last in nav_vroc.index else float('nan')
            pcum = pnav - 1
            vcum = vnav - 1
            excess = pcum - vcum

            q_regime = regime[(regime.index.year == year) &
                               (regime.index.month >= qs) & (regime.index.month <= qe)]
            top_q = q_regime.value_counts().idxmax() if len(q_regime) > 0 else "?"

            print(f"  {year}Q{q}      {pnav:>10.4f}  {pcum:>+9.1%}  {vnav:>12.4f}  {vcum:>+11.1%}"
                  f"  {excess:>+9.1%}  {STATE_LABELS.get(top_q, '?'):<16s}")

    # --- 11. 各环境表现 ---
    print(f"\n{'='*110}")
    print(f"  各环境表现 (测试期)")
    print(f"{'='*110}")
    print(f"  {'环境':<16s}  {'天数':>4s}  {'使用模型':<18s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}  {'胜率':>5s}")
    print("  " + "-" * 75)
    test_dates = [d for d in sorted(fwd.index) if d >= TEST_START]
    for state, label in STATE_LABELS.items():
        m = PRIOR_MAP[state]
        dates = [d for d in test_dates if d in regime.index and regime[d] == state]
        if len(dates) < 5:
            print(f"  {label}  {len(dates):>4d}  {m['name']:<18s}  (样本不足)")
            continue
        if m["factor_key"] is None:
            print(f"  {label}  {len(dates):>4d}  {m['name']:<18s}  {'—':>6s}  {'0.0%':>8s}  {'—':>7s}  {'—':>5s}")
            continue
        fval = zscore_cross_section(factors[m["factor_key"]]) * m["sign"]
        metrics = eval_on_dates(fval, fwd, dates)
        if metrics:
            print(f"  {label}  {len(dates):>4d}  {m['name']:<18s}"
                  f"  {metrics['sharpe']:>+5.2f}  {metrics['cum']:>+7.1%}  {metrics['dd']:>+6.1%}  {metrics['win_rate']:>4.0%}")
        else:
            print(f"  {label}  {len(dates):>4d}  {m['name']:<18s}  N/A")

    # --- 12. 逐环境对比 ---
    print(f"\n{'='*110}")
    print(f"  因子对比: 先验 vs negVROC (测试期各环境)")
    print(f"{'='*110}")
    print(f"  {'环境':<16s}  {'先验模型':<18s}  {'先验夏普':>8s}  {'negVROC夏普':>10s}  {'差值':>6s}  {'判定'}")
    print("  " + "-" * 80)
    vroc_factor = zscore_cross_section(factors["vroc_12"]) * -1
    for state, label in STATE_LABELS.items():
        m = PRIOR_MAP[state]
        dates = [d for d in test_dates if d in regime.index and regime[d] == state]
        if len(dates) < 10:
            print(f"  {label}  {m['name']:<18s}  (样本不足)")
            continue
        vroc_m = eval_on_dates(vroc_factor, fwd, dates)
        vroc_s = vroc_m["sharpe"] if vroc_m else 0
        if m["factor_key"] is None:
            diff = 0 - vroc_s
            tag = "⚡ 规避风险" if vroc_s < 0 else "💰 放弃收益"
            print(f"  {label}  {m['name']:<18s}  {'0.00':>8s}  {vroc_s:>+9.2f}  {diff:>+5.2f}  {tag}")
            continue
        fval = zscore_cross_section(factors[m["factor_key"]]) * m["sign"]
        prior_m = eval_on_dates(fval, fwd, dates)
        prior_s = prior_m["sharpe"] if prior_m else 0
        diff = prior_s - vroc_s
        tag = "✅ 先验更优" if diff > 0.3 else ("≈ 相近" if diff > -0.3 else "❌ negVROC更优")
        print(f"  {label}  {m['name']:<18s}  {prior_s:>+7.2f}  {vroc_s:>+9.2f}  {diff:>+5.2f}  {tag}")

    # --- 13. 过拟合 ---
    print(f"\n{'='*110}")
    print(f"  过拟合分析")
    print(f"{'='*110}")
    for name, tm, vm in [("先验策略", train_m, test_m), ("negVROC (基准)", vroc_train, vroc_test)]:
        if tm and vm and tm["sharpe"] != 0:
            decay = 1 - vm["sharpe"] / tm["sharpe"] if tm["sharpe"] > 0 else float('inf')
            tag = ("✓ 样本外更强" if decay < -0.5 else "✓ 稳健" if decay < 0.2
                   else "⚡ 轻度衰减" if decay < 0.5 else "⚠ 过拟合")
            print(f"  {name:<28s}  训练={tm['sharpe']:+.2f}  测试={vm['sharpe']:+.2f}  衰减={decay:+.1%}  {tag}")

    print(f"\n{'='*110}")
    print(f"  回测完成")
    print(f"{'='*110}")


if __name__ == "__main__":
    run()
