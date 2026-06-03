"""
环境自适应策略 v4 — 交叉验证
============================
训练期: 2022-2024 → 找出各环境最优模型
验证期: 2025-2026 → 用训练期映射做样本外回测
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from scipy import stats
from collections import Counter

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section, build_composite_factor
from config import N_GROUPS, IC_LAG


# ============================================================
# 环境检测 (复用v4)
# ============================================================
def build_market_index(df):
    close = df.pivot(index="trade_date", columns="ts_code", values="close")
    return close.mean(axis=1).sort_index()


def detect_vol_regime(market, rolling_window=20, ewma_span=20, lookback=120):
    ret = market.pct_change()
    rvol = ret.rolling(rolling_window).std() * np.sqrt(252)
    evol = np.sqrt(ret.ewm(span=ewma_span).var()) * np.sqrt(252)
    rvol_median = rvol.rolling(lookback, min_periods=60).median()
    evol_median = evol.rolling(lookback, min_periods=60).median()
    regime = pd.Series("low_vol", index=market.index)
    regime[evol > evol_median] = "high_vol"
    regime[(rvol > rvol_median) & (evol > evol_median)] = "high_vol"
    regime[(rvol <= rvol_median) & (evol <= evol_median)] = "low_vol"
    return regime, rvol, evol


def calc_adx(market, period=14):
    high = market.rolling(2).max()
    low = market.rolling(2).min()
    plus_dm = high.diff().clip(lower=0)
    minus_dm = (-low.diff()).clip(lower=0)
    mask = plus_dm < minus_dm
    plus_dm[mask] = 0
    minus_dm[~mask] = 0
    tr = pd.concat([high - low, (high - market.shift(1)).abs(),
                     (low - market.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=period).mean()
    plus_di = 100 * plus_dm.ewm(span=period).mean() / atr
    minus_di = 100 * minus_dm.ewm(span=period).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(span=period).mean(), plus_di, minus_di


def calc_er(market, period=10):
    net = (market - market.shift(period)).abs()
    path = market.diff().abs().rolling(period).sum()
    return net / path.replace(0, np.nan)


def detect_trend(market):
    ma_s = market.rolling(20).mean()
    ma_l = market.rolling(60).mean()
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
    "bull_trend":     "🐂📈 牛市趋势",
    "bear_trend":     "🐻📉 熊市趋势",
    "bull_volatile":  "🐂💥 牛市高波",
    "bear_volatile":  "🐻💥 熊市高波",
    "choppy":         "💥🔀 高波震荡",
    "range_quiet":    "😴🔀 低波盘整",
}
ALL_STATES = list(STATE_LABELS.keys())


# ============================================================
# 在指定日期子集上评估因子
# ============================================================
def eval_on_dates(factor_vals, forward_returns, dates):
    common_dates = [d for d in dates
                    if d in factor_vals.index and d in forward_returns.index]
    if len(common_dates) < 10:
        return None

    stocks = factor_vals.columns.intersection(forward_returns.columns)

    ic_values = []
    for date in common_dates:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30:
            continue
        corr, _ = stats.spearmanr(f[c], r[c])
        if not np.isnan(corr):
            ic_values.append(corr)

    if len(ic_values) < 5:
        return None

    ic_arr = np.array(ic_values)

    ls_returns = []
    for date in common_dates:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30:
            continue
        n = len(c) // 5
        if n < 3:
            continue
        sorted_stocks = f[c].sort_values(ascending=False)
        top = sorted_stocks.index[:n]
        bot = sorted_stocks.index[-n:]
        ls = r[top].mean() - r[bot].mean()
        ls_returns.append(ls)

    if len(ls_returns) < 5:
        return None

    ls_arr = np.array(ls_returns)
    ppy = 252 / IC_LAG
    ann_ret = ls_arr.mean() * ppy
    ann_vol = ls_arr.std() * np.sqrt(ppy) if ls_arr.std() > 0 else 0
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    nav = np.cumprod(1 + ls_arr)
    dd = float((nav / np.maximum.accumulate(nav) - 1).min())
    cum = float(nav[-1]) - 1

    return {
        "ic_mean": ic_arr.mean(),
        "icir": ic_arr.mean() / ic_arr.std() if ic_arr.std() > 0 else 0,
        "cum": cum,
        "ann_ret": ann_ret,
        "sharpe": sharpe,
        "dd": dd,
        "win_rate": (ls_arr > 0).mean(),
        "n_periods": len(ls_returns),
    }


# ============================================================
# 构建候选模型池
# ============================================================
def build_candidates(df, factors):
    candidates = []

    # 单因子 (正向和反向)
    for fname, fval in factors.items():
        info = FACTOR_REGISTRY[fname]
        candidates.append({"name": info["name"], "type": "单因子", "factor": fval,
                           "factor_key": fname, "factor_sign": 1, "configs": None})
        neg_fval = -fval
        candidates.append({"name": f"neg_{info['name']}", "type": "单因子", "factor": neg_fval,
                           "factor_key": fname, "factor_sign": -1, "configs": None})

    # 多因子组合
    multi_defs = {
        "反转+neg下行+negVROC": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
        "neg动量+neg下行+negVROC": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
        "negVROC+反转": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
        ],
        "negVROC+neg动量": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
        ],
        "negVROC+RSI": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "rsi", "sign": 1, "weight": 1.0},
        ],
        "negVROC+neg下行": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
        ],
        "negVROC+量价背离": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        ],
        "反转+neg动量+negVROC": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
        "反转+neg下行+negVROC+neg动量": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
        ],
        "反转+量价背离": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        ],
        "neg动量+RSI": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "rsi", "sign": 1, "weight": 1.0},
        ],
        "neg动量+neg下行+negVROC": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
    }

    for mname, configs in multi_defs.items():
        comp, _ = build_composite_factor(df, configs)
        candidates.append({"name": mname, "type": f"多{len(configs)}因子", "factor": comp,
                           "factor_key": None, "factor_sign": None, "configs": configs})

    return candidates


# ============================================================
# 自适应因子构建 (用给定的regime→model映射)
# ============================================================
def build_adaptive_composite(factors, regime_series, regime_model_map, fallback_key, fallback_sign):
    normed = {}
    for fname, fval in factors.items():
        normed[fname] = zscore_cross_section(fval)

    # 预构建多因子zscore
    multi_composites = {}
    for state, model in regime_model_map.items():
        if model.get("configs") is not None:
            configs = model["configs"]
            first_key = configs[0]["key"]
            all_stocks = normed[first_key].columns
            all_dates_idx = normed[first_key].index
            comp = pd.DataFrame(0.0, index=all_dates_idx, columns=all_stocks)
            total_w = sum(c["weight"] for c in configs)
            for c in configs:
                vals = normed[c["key"]] * c["sign"] * (c["weight"] / total_w)
                comp = comp.add(vals, fill_value=0)
            multi_composites[state] = comp

    first_factor = list(normed.values())[0]
    all_dates = sorted(first_factor.index)
    all_stocks = first_factor.columns
    composite = pd.DataFrame(np.nan, index=all_dates, columns=all_stocks)

    warmup = 60
    switch_log = []
    prev_regime = None

    for i, date in enumerate(all_dates):
        if i < warmup:
            continue
        if date not in regime_series.index:
            continue

        current_regime = regime_series.loc[date]
        if current_regime != prev_regime:
            model = regime_model_map.get(current_regime, {"name": f"fallback({fallback_key})"})
            switch_log.append({"date": date, "regime": current_regime, "model": model["name"]})
            prev_regime = current_regime

        model = regime_model_map.get(current_regime, None)
        if model is not None:
            if model.get("configs") is not None:
                if current_regime in multi_composites and date in multi_composites[current_regime].index:
                    composite.loc[date] = multi_composites[current_regime].loc[date]
                else:
                    if fallback_key in normed and date in normed[fallback_key].index:
                        composite.loc[date] = normed[fallback_key].loc[date] * fallback_sign
            else:
                fkey = model["factor_key"]
                fsign = model["factor_sign"]
                if fkey in normed and date in normed[fkey].index:
                    composite.loc[date] = normed[fkey].loc[date] * fsign
                else:
                    if fallback_key in normed and date in normed[fallback_key].index:
                        composite.loc[date] = normed[fallback_key].loc[date] * fallback_sign
        else:
            if fallback_key in normed and date in normed[fallback_key].index:
                composite.loc[date] = normed[fallback_key].loc[date] * fallback_sign

    return composite, switch_log


def calc_ls_metrics(group_ret):
    ls = group_ret["long_short"]
    nav = (1 + ls).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd = float((nav / nav.expanding().max() - 1).min())
    ppy = 252 / IC_LAG
    ann_ret = ls.mean() * ppy
    ann_vol = ls.std() * np.sqrt(ppy)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0
    win = (ls > 0).mean()
    return {"cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
            "calmar": calmar, "win_rate": win, "n_periods": len(ls)}


# ============================================================
# 主流程
# ============================================================
def run():
    from data_loader import get_data

    TRAIN_END = pd.Timestamp("2024-12-31")
    TEST_START = pd.Timestamp("2025-01-01")

    print("=" * 100)
    print("  环境自适应策略 v4 — 交叉验证")
    print("  训练期: 2022-01 ~ 2024-12  |  验证期: 2025-01 ~ 2026-04")
    print("=" * 100)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只")

    # --- 2. 环境检测 (全量, 因为指标需要历史预热) ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_regime, _, _ = detect_vol_regime(market)
    trend_dir, trend_str = detect_trend(market)
    regime, _ = smooth_regime(vol_regime, trend_dir, trend_str, min_hold=10, confirm=3)

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 候选模型 ---
    print("\n[4] 构建候选模型...")
    candidates = build_candidates(df, factors)
    print(f"    候选: {len(candidates)} 个")

    # ============================================================
    # PHASE 1: 训练期 — 找各环境最优模型
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  PHASE 1: 训练期 (2022-2024) — 寻找各环境最优模型")
    print(f"{'=' * 100}")

    all_fwd_dates = sorted(forward_returns.index)
    train_dates = [d for d in all_fwd_dates if d <= TRAIN_END]
    test_dates = [d for d in all_fwd_dates if d >= TEST_START]

    # 训练期各环境日期
    train_regime_dates = {}
    for s in ALL_STATES:
        train_regime_dates[s] = [d for d in train_dates
                                  if d in regime.index and regime[d] == s]

    print(f"\n  训练期环境分布:")
    for s, label in STATE_LABELS.items():
        n = len(train_regime_dates[s])
        print(f"    {label}: {n} 天")

    # 在训练期各环境下测试所有候选
    train_best = {}  # {state: {name, factor_key, factor_sign, configs, sharpe, ...}}

    for state in ALL_STATES:
        dates = train_regime_dates[state]
        if len(dates) < 15:
            print(f"    {STATE_LABELS[state]}: 样本不足, 跳过")
            continue

        state_results = []
        for cand in candidates:
            metrics = eval_on_dates(cand["factor"], forward_returns, dates)
            if metrics is None:
                continue
            state_results.append({
                "name": cand["name"],
                "type": cand["type"],
                "factor_key": cand["factor_key"],
                "factor_sign": cand["factor_sign"],
                "configs": cand["configs"],
                **metrics,
            })

        state_results.sort(key=lambda x: x["sharpe"], reverse=True)

        if state_results:
            train_best[state] = state_results[0]

        # 打印Top5
        label = STATE_LABELS[state]
        print(f"\n  ┌─── {label} ({len(dates)}天) Top5 ───┐")
        print(f"  {'排名':>4s}  {'模型':<28s}  {'类型':<8s}  {'夏普':>5s}  {'累计':>8s}  {'回撤':>7s}  {'胜率':>5s}")
        print("  " + "-" * 80)
        for rank, r in enumerate(state_results[:5], 1):
            marker = " ◄" if rank == 1 else ""
            print(f"  {rank:>4d}  {r['name']:<28s}  {r['type']:<8s}"
                  f"  {r['sharpe']:>+5.2f}  {r['cum']:>+7.1%}  {r['dd']:>+6.1%}  {r['win_rate']:>4.0%}{marker}")

    # 汇总训练期最优映射
    print(f"\n{'=' * 100}")
    print(f"  训练期最优映射 (用于验证期)")
    print(f"{'=' * 100}")
    print(f"  {'环境':<16s}  {'最优模型':<28s}  {'类型':<8s}  {'训练夏普':>8s}  {'训练累计':>8s}")
    print("  " + "-" * 80)

    regime_model_map = {}
    for s, label in STATE_LABELS.items():
        if s in train_best:
            best = train_best[s]
            print(f"  {label}  {best['name']:<28s}  {best['type']:<8s}"
                  f"  {best['sharpe']:>+7.2f}  {best['cum']:>+7.1%}")
            regime_model_map[s] = {
                "name": best["name"],
                "factor_key": best["factor_key"],
                "factor_sign": best["factor_sign"],
                "configs": best["configs"],
            }
        else:
            print(f"  {label}  (无数据)")

    # 全局备选: 训练期全局最优
    global_results = []
    for cand in candidates:
        metrics = eval_on_dates(cand["factor"], forward_returns, train_dates)
        if metrics is None:
            continue
        global_results.append({"name": cand["name"], **metrics,
                               "factor_key": cand["factor_key"],
                               "factor_sign": cand["factor_sign"],
                               "configs": cand["configs"]})
    global_results.sort(key=lambda x: x["sharpe"], reverse=True)
    global_best = global_results[0] if global_results else None

    if global_best:
        fallback_key = global_best["factor_key"] or "vroc_12"
        fallback_sign = global_best["factor_sign"] or -1
        print(f"\n  全局备选 (训练期最优): {global_best['name']} "
              f"(夏普={global_best['sharpe']:+.2f})")
    else:
        fallback_key = "vroc_12"
        fallback_sign = -1

    # ============================================================
    # PHASE 2: 验证期回测
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  PHASE 2: 验证期 (2025-2026) — 样本外回测")
    print(f"{'=' * 100}")

    # 验证期环境分布
    test_regime_dates = {}
    for s in ALL_STATES:
        test_regime_dates[s] = [d for d in test_dates
                                 if d in regime.index and regime[d] == s]
    print(f"\n  验证期环境分布:")
    for s, label in STATE_LABELS.items():
        n = len(test_regime_dates[s])
        model_name = regime_model_map.get(s, {}).get("name", "无")
        print(f"    {label}: {n} 天 → 模型: {model_name}")

    # 构建自适应因子 (全量数据, 但只看验证期表现)
    composite_full, switch_log = build_adaptive_composite(
        factors, regime, regime_model_map, fallback_key, fallback_sign)

    # 全量回测
    group_ret_full = group_backtest(composite_full, forward_returns,
                                     n_groups=N_GROUPS, rebalance_freq=IC_LAG)

    # 分拆训练/验证期
    train_mask = group_ret_full.index <= TRAIN_END
    test_mask = group_ret_full.index >= TEST_START

    train_gr = group_ret_full.loc[train_mask]
    test_gr = group_ret_full.loc[test_mask]

    train_metrics = calc_ls_metrics(train_gr) if len(train_gr) > 0 else None
    test_metrics = calc_ls_metrics(test_gr) if len(test_gr) > 0 else None

    # 验证期切换记录
    test_switches = [log for log in switch_log if log["date"] >= TEST_START]
    print(f"\n  验证期模型切换 (共{len(test_switches)}次):")
    print(f"  {'日期':<12s}  {'环境':<16s}  {'模型'}")
    print("  " + "-" * 55)
    for log in test_switches:
        dt = log["date"].strftime("%Y-%m-%d")
        st = STATE_LABELS.get(log["regime"], log["regime"])
        print(f"  {dt}  {st}  {log['model']}")

    # ============================================================
    # PHASE 3: 基准对比
    # ============================================================

    # 固定基准模型
    benchmarks = {
        "negVROC (单因子)": {"factor_key": "vroc_12", "factor_sign": -1},
        "反转+neg下行+negVROC": {"configs": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ]},
        "neg动量+neg下行+negVROC": {"configs": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ]},
    }

    bench_test_metrics = {}
    bench_train_metrics = {}
    for bname, bconfig in benchmarks.items():
        if "configs" in bconfig:
            bcomp, _ = build_composite_factor(df, bconfig["configs"])
        else:
            bcomp = zscore_cross_section(factors[bconfig["factor_key"]]) * bconfig["factor_sign"]

        bgr = group_backtest(bcomp, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        b_train = bgr.loc[bgr.index <= TRAIN_END]
        b_test = bgr.loc[bgr.index >= TEST_START]
        bench_train_metrics[bname] = calc_ls_metrics(b_train) if len(b_train) > 0 else None
        bench_test_metrics[bname] = calc_ls_metrics(b_test) if len(b_test) > 0 else None

    # v4全量 (样本内映射, 作为上界参照)
    # 这就是之前 regime_aware_v4.py 的结果

    # ============================================================
    # 结果汇总
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  训练期 vs 验证期 对比")
    print(f"{'=' * 100}")

    header = f"  {'模型':<26s}  {'':>6s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}  {'Calmar':>7s}  {'胜率':>5s}"
    print(header)
    print("  " + "-" * 75)

    def print_row(name, period, m):
        if m is None:
            print(f"  {name:<26s}  {period:>6s}  {'N/A':>6s}")
            return
        print(f"  {name:<26s}  {period:>6s}  {m['sharpe']:>+5.2f}"
              f"  {m['cum']:>+7.1%}  {m['dd']:>+6.1%}  {m['calmar']:>+6.2f}  {m['win_rate']:>4.0%}")

    print_row("v4 自适应 (训练期映射)", "训练", train_metrics)
    print_row("v4 自适应 (训练期映射)", "验证", test_metrics)
    print()
    for bname in benchmarks:
        print_row(bname, "训练", bench_train_metrics[bname])
        print_row(bname, "验证", bench_test_metrics[bname])
        print()

    # 过拟合比率
    print(f"\n{'=' * 100}")
    print(f"  过拟合分析")
    print(f"{'=' * 100}")

    if train_metrics and test_metrics:
        train_sharpe = train_metrics["sharpe"]
        test_sharpe = test_metrics["sharpe"]
        if train_sharpe > 0:
            overfit_ratio = 1 - test_sharpe / train_sharpe
            print(f"\n  v4 自适应:")
            print(f"    训练期夏普: {train_sharpe:+.2f}")
            print(f"    验证期夏普: {test_sharpe:+.2f}")
            print(f"    衰减比例:   {overfit_ratio:.1%} "
                  f"({'⚠ 明显过拟合' if overfit_ratio > 0.5 else '✓ 可接受' if overfit_ratio < 0.3 else '⚡ 轻度衰减'})")
        else:
            print(f"\n  v4 自适应: 训练期夏普≤0, 模型无效")

    # 各基准的衰减
    for bname in benchmarks:
        bt = bench_train_metrics[bname]
        bv = bench_test_metrics[bname]
        if bt and bv and bt["sharpe"] > 0:
            ratio = 1 - bv["sharpe"] / bt["sharpe"]
            print(f"\n  {bname}:")
            print(f"    训练期夏普: {bt['sharpe']:+.2f}")
            print(f"    验证期夏普: {bv['sharpe']:+.2f}")
            print(f"    衰减比例:   {ratio:.1%}")

    # 验证期年度明细
    print(f"\n{'=' * 100}")
    print(f"  验证期年度明细")
    print(f"{'=' * 100}")

    ppy = 252 / IC_LAG
    header2 = f"  {'年份':<6s}  {'v4自适应':>8s}"
    for bname in benchmarks:
        short = bname.split(" (")[0][:12]
        header2 += f"  {short:>14s}"
    header2 += f"  {'主导环境':<16s}  {'v4模型'}"
    print(header2)
    print("  " + "-" * 100)

    for year in sorted(test_gr.index.year.unique()):
        mask = test_gr.index.year == year
        yr_v4 = (1 + test_gr.loc[mask, "long_short"]).prod() - 1

        line = f"  {year:<6d}  {yr_v4:>+7.1%}"
        for bname, bconfig in benchmarks.items():
            if "configs" in bconfig:
                bcomp, _ = build_composite_factor(df, bconfig["configs"])
            else:
                bcomp = zscore_cross_section(factors[bconfig["factor_key"]]) * bconfig["factor_sign"]
            bgr = group_backtest(bcomp, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
            bmask = bgr.index.year == year
            yr_b = (1 + bgr.loc[bmask, "long_short"]).prod() - 1
            line += f"  {yr_b:>+13.1%}"

        yr_regime = regime[(regime.index.year == year) & (regime.index >= TEST_START)]
        top_state = yr_regime.value_counts().idxmax() if len(yr_regime) > 0 else "?"
        model_name = regime_model_map.get(top_state, {}).get("name", "?")
        line += f"  {STATE_LABELS.get(top_state, '?'):<16s}  {model_name}"
        print(line)

    # 验证期逐环境表现
    print(f"\n{'=' * 100}")
    print(f"  验证期各环境下 v4 自适应表现")
    print(f"{'=' * 100}")

    print(f"\n  {'环境':<16s}  {'天数':>4s}  {'使用模型':<24s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}")
    print("  " + "-" * 75)

    for s, label in STATE_LABELS.items():
        dates = test_regime_dates[s]
        if len(dates) < 10:
            print(f"  {label}  {len(dates):>4d}  (样本不足)")
            continue

        model = regime_model_map.get(s, None)
        model_name = model["name"] if model else "fallback"
        metrics = eval_on_dates(composite_full, forward_returns, dates)
        if metrics:
            print(f"  {label}  {len(dates):>4d}  {model_name:<24s}"
                  f"  {metrics['sharpe']:>+5.2f}  {metrics['cum']:>+7.1%}  {metrics['dd']:>+6.1%}")
        else:
            print(f"  {label}  {len(dates):>4d}  {model_name:<24s}  N/A")

    # ============================================================
    # 结论
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  结论")
    print(f"{'=' * 100}")

    if test_metrics and train_metrics:
        train_s = train_metrics["sharpe"]
        test_s = test_metrics["sharpe"]
        decay = 1 - test_s / train_s if train_s > 0 else float('inf')

        # 找验证期最好的基准
        best_bench_name = None
        best_bench_sharpe = -999
        for bname, bm in bench_test_metrics.items():
            if bm and bm["sharpe"] > best_bench_sharpe:
                best_bench_sharpe = bm["sharpe"]
                best_bench_name = bname

        print(f"""
  训练期 (2022-2024):
    v4 自适应夏普: {train_s:+.2f}  累计: {train_metrics['cum']:+.1%}  回撤: {train_metrics['dd']:.1%}

  验证期 (2025-2026):
    v4 自适应夏普: {test_s:+.2f}  累计: {test_metrics['cum']:+.1%}  回撤: {test_metrics['dd']:.1%}
    最佳基准夏普:   {best_bench_sharpe:+.2f} ({best_bench_name})

  夏普衰减: {decay:.1%}
  v4 vs 最佳基准: {'v4胜出 ✓' if test_s > best_bench_sharpe else '基准更优 ✗'}
""")

        if test_s > best_bench_sharpe and decay < 0.5:
            print("  ✅ 结论: 环境自适应策略在样本外仍有效, 衰减可接受.")
            print("     建议可用于实盘, 但需持续监控环境识别准确性.")
        elif test_s > best_bench_sharpe:
            print("  ⚡ 结论: 环境自适应策略样本外胜出, 但衰减较大.")
            print("     建议与固定模型混合使用, 降低单一策略风险.")
        elif test_s > 0:
            print("  ⚠ 结论: 环境自适应策略样本外为正, 但不如固定基准.")
            print("     过拟合较明显, 建议简化环境划分或增加训练数据.")
        else:
            print("  ❌ 结论: 环境自适应策略样本外失效.")
            print("     严重过拟合, 不建议使用. 考虑回归固定模型.")

    print(f"\n{'=' * 100}")
    print("  交叉验证分析完成")
    print("=" * 100)


if __name__ == "__main__":
    run()
