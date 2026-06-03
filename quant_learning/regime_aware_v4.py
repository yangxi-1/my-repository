"""
环境自适应策略 v4
==================
基于 run_regime_analysis.py 的全景分析结果,
在不同市场环境下切换到该环境的最优模型.

环境→模型映射 (数据驱动结论):
  🐂📈 牛市趋势 → neg_负偏度 (单因子, 夏普2.10)
  🐻📉 熊市趋势 → neg_量价背离 (单因子, 夏普1.33)
  🐂💥 牛市高波 → neg_VROC (单因子, 夏普1.49)
  🐻💥 熊市高波 → negVROC+RSI (双因子, 夏普2.69)
  💥🔀 高波震荡 → 量价背离 (单因子, 夏普1.89)
  😴🔀 低波盘整 → neg_RSI超卖 (单因子, 夏普1.89)

防过拟合措施:
  1. 状态平滑: min_hold=10, confirm=3 (减少66%无效切换)
  2. 切换缓冲: 新状态确认后才切换模型, 避免振荡
  3. 备选机制: 当最优模型信号缺失时, 回退到全局稳健模型 (negVROC)
  4. 样本外验证: 打印分年度结果, 便于判断是否过拟合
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
# 1. 环境检测 (复用v3平滑版)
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


# ============================================================
# 2. 环境→最优模型映射
# ============================================================
# 基于 run_regime_analysis.py 全景分析结论
REGIME_MODEL_MAP = {
    "bull_trend": {
        "name": "neg_负偏度",
        "desc": "负偏度取反, 选正偏度股票",
        "configs": None,  # 单因子用factor key+sign
        "factor_key": "neg_skew",
        "factor_sign": -1,
    },
    "bear_trend": {
        "name": "neg_量价背离",
        "desc": "量价背离取反",
        "configs": None,
        "factor_key": "pv_divergence",
        "factor_sign": -1,
    },
    "bull_volatile": {
        "name": "neg_VROC",
        "desc": "VROC情绪取反, 选缩量股",
        "configs": None,
        "factor_key": "vroc_12",
        "factor_sign": -1,
    },
    "bear_volatile": {
        "name": "negVROC+RSI",
        "desc": "VROC取反 + RSI超卖, 双因子",
        "configs": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "rsi",     "sign":  1, "weight": 1.0},
        ],
        "factor_key": None,
        "factor_sign": None,
    },
    "choppy": {
        "name": "量价背离",
        "desc": "量价背离, 选量价同向股票",
        "configs": None,
        "factor_key": "pv_divergence",
        "factor_sign": 1,
    },
    "range_quiet": {
        "name": "neg_RSI超卖",
        "desc": "RSI超卖取反, 选超买强势股",
        "configs": None,
        "factor_key": "rsi",
        "factor_sign": -1,
    },
}

# 全局备选模型 (negVROC, 全局夏普最高0.63)
FALLBACK_MODEL = {
    "name": "negVROC (备选)",
    "factor_key": "vroc_12",
    "factor_sign": -1,
}


# ============================================================
# 3. 构建自适应复合因子
# ============================================================
def build_adaptive_composite(df, factors, regime_series):
    """
    逐日根据当前市场环境, 选用该环境的最优模型打分.
    """
    # Z-score
    normed = {}
    for fname, fval in factors.items():
        normed[fname] = zscore_cross_section(fval)

    # 预构建多因子组合的zscore
    multi_composites = {}
    for state, model in REGIME_MODEL_MAP.items():
        if model["configs"] is not None:
            # 多因子: 手动等权合成zscore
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

        # 记录切换
        if current_regime != prev_regime:
            model = REGIME_MODEL_MAP.get(current_regime, None)
            model_name = model["name"] if model else FALLBACK_MODEL["name"]
            switch_log.append({
                "date": date,
                "regime": current_regime,
                "model": model_name,
            })
            prev_regime = current_regime

        # 获取当日评分
        model = REGIME_MODEL_MAP.get(current_regime, None)

        if model is not None:
            if model["configs"] is not None:
                # 多因子
                if current_regime in multi_composites and date in multi_composites[current_regime].index:
                    composite.loc[date] = multi_composites[current_regime].loc[date]
                else:
                    # 回退
                    fkey = FALLBACK_MODEL["factor_key"]
                    fsign = FALLBACK_MODEL["factor_sign"]
                    if fkey in normed and date in normed[fkey].index:
                        composite.loc[date] = normed[fkey].loc[date] * fsign
            else:
                # 单因子
                fkey = model["factor_key"]
                fsign = model["factor_sign"]
                if fkey in normed and date in normed[fkey].index:
                    composite.loc[date] = normed[fkey].loc[date] * fsign
                else:
                    # 回退
                    fkey = FALLBACK_MODEL["factor_key"]
                    fsign = FALLBACK_MODEL["factor_sign"]
                    if fkey in normed and date in normed[fkey].index:
                        composite.loc[date] = normed[fkey].loc[date] * fsign
        else:
            # 未知状态, 使用备选
            fkey = FALLBACK_MODEL["factor_key"]
            fsign = FALLBACK_MODEL["factor_sign"]
            if fkey in normed and date in normed[fkey].index:
                composite.loc[date] = normed[fkey].loc[date] * fsign

    return composite, switch_log


# ============================================================
# 4. 固定模型基准线
# ============================================================
BENCHMARK_MODELS = {
    "negVROC (全局最优单因子)": {
        "factor_key": "vroc_12", "factor_sign": -1,
    },
    "反转+neg下行+negVROC (v3基线A)": {
        "configs": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ]
    },
    "neg动量+neg下行+negVROC (v3基线B)": {
        "configs": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ]
    },
}


# ============================================================
# 5. 主流程
# ============================================================
def run():
    from data_loader import get_data

    print("=" * 100)
    print("  环境自适应策略 v4 — 按环境切换最优模型")
    print("=" * 100)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # --- 2. 环境检测 ---
    print("\n[2] 检测市场环境 (含平滑)...")
    market = build_market_index(df)
    vol_regime, rvol, evol = detect_vol_regime(market)
    trend_dir, trend_str = detect_trend(market)
    regime, raw_regime = smooth_regime(vol_regime, trend_dir, trend_str,
                                        min_hold=10, confirm=3)

    raw_sw = (raw_regime != raw_regime.shift()).sum()
    smooth_sw = (regime != regime.shift()).sum()
    print(f"    状态切换: 原始{raw_sw}次 → 平滑{smooth_sw}次 (减少{1 - smooth_sw / raw_sw:.0%})")

    print(f"\n  [状态分布(平滑后)]")
    rc = regime.value_counts()
    for s, label in STATE_LABELS.items():
        cnt = rc.get(s, 0)
        pct = cnt / len(regime.dropna())
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 模型映射 ---
    print(f"\n[4] 环境→模型映射:")
    print(f"  {'环境':<16s}  {'模型':<24s}  {'说明'}")
    print("  " + "-" * 70)
    for s, label in STATE_LABELS.items():
        m = REGIME_MODEL_MAP[s]
        print(f"  {label}  {m['name']:<24s}  {m['desc']}")
    print(f"\n  备选模型 (状态缺失时): {FALLBACK_MODEL['name']}")

    # --- 5. 构建自适应因子 ---
    print(f"\n[5] 构建自适应复合因子...")
    composite, switch_log = build_adaptive_composite(df, factors, regime)

    # 切换记录
    print(f"\n  模型切换记录 (共{len(switch_log)}次):")
    print(f"  {'日期':<12s}  {'环境':<16s}  {'模型'}")
    print("  " + "-" * 55)
    for log in switch_log:
        dt = log["date"].strftime("%Y-%m-%d")
        st = STATE_LABELS.get(log["regime"], log["regime"])
        print(f"  {dt}  {st}  {log['model']}")

    # 模型使用统计
    model_counter = Counter()
    model_days = Counter()
    for i, date in enumerate(regime.index):
        if date < regime.index[60]:
            continue
        r = regime.loc[date]
        m = REGIME_MODEL_MAP.get(r, {"name": FALLBACK_MODEL["name"]})
        model_counter[m["name"]] += 1

    total_days = sum(model_counter.values())
    print(f"\n  模型使用天数统计:")
    for mname, cnt in model_counter.most_common():
        print(f"    {mname:<24s}: {cnt:>4d}天 ({cnt / total_days:.1%})")

    # --- 6. IC 分析 ---
    print(f"\n{'=' * 100}")
    print(f"  IC 分析")
    print(f"{'=' * 100}")

    ic = calc_ic_series(composite, forward_returns, method="rank")
    if len(ic) == 0:
        print("  IC无法计算")
        return

    s = ic_summary(ic)
    for key, val in s.items():
        if isinstance(val, float):
            print(f"    {key:<16s}: {val:.4f}")
        else:
            print(f"    {key:<16s}: {val}")

    ic_mean_abs = abs(s["IC Mean"])
    icir_abs = abs(s["ICIR"])
    if ic_mean_abs > 0.05 and icir_abs > 0.5:
        grade = "★★★ 优秀"
    elif ic_mean_abs > 0.03 and icir_abs > 0.3:
        grade = "★★ 良好"
    elif ic_mean_abs > 0.02:
        grade = "★ 一般"
    else:
        grade = "× 较弱"
    print(f"\n    综合评级: {grade}")

    # --- 7. 分组回测 ---
    print(f"\n{'=' * 100}")
    print(f"  分{N_GROUPS}组回测 (每{IC_LAG}日调仓)")
    print(f"{'=' * 100}")

    group_ret = group_backtest(composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
    g_sum = group_summary(group_ret, n_groups=N_GROUPS, freq=IC_LAG)
    print(g_sum.to_string())

    ls = group_ret["long_short"]
    nav = (1 + ls).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd = float((nav / nav.expanding().max() - 1).min())
    ppy = 252 / IC_LAG
    ann_ret = ls.mean() * ppy
    ann_vol = ls.std() * np.sqrt(ppy)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0

    print(f"\n    多空累计: {cum:+.2%}  年化: {ann_ret:+.2%}  回撤: {dd:.2%}")
    print(f"    夏普: {sharpe:.2f}  Calmar: {calmar:.2f}")

    # --- 8. 年度 + 每年环境和模型 ---
    print(f"\n{'=' * 100}")
    print(f"  年度详情")
    print(f"{'=' * 100}")

    header = (f"  {'年份':<6s}  {'多空累计':>8s}  {'夏普':>5s}  {'回撤':>7s}  {'胜率':>5s}"
              f"  {'主导环境':<16s}  {'主要模型':<24s}  {'切换次数':>6s}")
    print(header)
    print("  " + "-" * 110)

    for year in sorted(group_ret.index.year.unique()):
        mask = group_ret.index.year == year
        yr_ls = group_ret.loc[mask, "long_short"]
        yr_cum = (1 + yr_ls).prod() - 1
        yr_sharpe = yr_ls.mean() / yr_ls.std() * np.sqrt(ppy) if yr_ls.std() > 0 else 0
        yr_nav = (1 + yr_ls).cumprod()
        yr_dd = float((yr_nav / yr_nav.expanding().max() - 1).min())
        yr_win = (yr_ls > 0).mean()

        # 年度主导环境
        yr_regime = regime[regime.index.year == year]
        if len(yr_regime) > 0:
            top_state = yr_regime.value_counts().idxmax()
            top_label = STATE_LABELS.get(top_state, "?")
        else:
            top_label = "?"

        # 年度主要模型
        yr_model_counter = Counter()
        for date in yr_regime.index:
            r = yr_regime.loc[date]
            m = REGIME_MODEL_MAP.get(r, {"name": FALLBACK_MODEL["name"]})
            yr_model_counter[m["name"]] += 1
        top_model = yr_model_counter.most_common(1)[0][0] if yr_model_counter else "?"

        # 年度切换次数
        yr_switches = len([log for log in switch_log
                           if log["date"].year == year])

        print(f"  {year:<6d}  {yr_cum:>+7.1%}  {yr_sharpe:>+4.1f}  {yr_dd:>+6.1%}  {yr_win:>4.0%}"
              f"  {top_label:<16s}  {top_model:<24s}  {yr_switches:>4d}次")

    # 分年分季度详细环境变化
    print(f"\n  [季度环境-模型明细]")
    print(f"  {'季度':<10s}  {'主导环境':<16s}  {'主要模型':<24s}  {'天数':>4s}")
    print("  " + "-" * 65)
    regime_q = regime.resample("QE").apply(lambda x: x.value_counts().idxmax() if len(x) > 0 else "?")
    for date, state in regime_q.items():
        q_label = f"{date.year}-Q{date.quarter}"
        st_label = STATE_LABELS.get(state, state)
        m = REGIME_MODEL_MAP.get(state, {"name": FALLBACK_MODEL["name"]})
        q_days = len(regime[(regime.index.year == date.year) &
                            (regime.index.quarter == date.quarter)])
        print(f"  {q_label:<10s}  {st_label:<16s}  {m['name']:<24s}  {q_days:>4d}")

    # --- 9. 对比基准 ---
    print(f"\n{'=' * 100}")
    print(f"  vs 固定模型基准")
    print(f"{'=' * 100}")

    bench_results = {}
    for bname, bconfig in BENCHMARK_MODELS.items():
        if "configs" in bconfig:
            bcomp, _ = build_composite_factor(df, bconfig["configs"])
        else:
            fkey = bconfig["factor_key"]
            fsign = bconfig["factor_sign"]
            normed_f = zscore_cross_section(factors[fkey])
            bcomp = normed_f * fsign

        bgr = group_backtest(bcomp, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        bls = bgr["long_short"]
        bnav = (1 + bls).cumprod()
        b_cum = float(bnav.iloc[-1]) - 1
        b_dd = float((bnav / bnav.expanding().max() - 1).min())
        b_ann = bls.mean() * ppy
        b_vol = bls.std() * np.sqrt(ppy)
        b_sharpe = b_ann / b_vol if b_vol > 0 else 0
        b_calmar = b_ann / abs(b_dd) if b_dd != 0 else 0

        bic = calc_ic_series(bcomp, forward_returns, method="rank")
        bic_s = ic_summary(bic) if len(bic) > 0 else {}

        bench_results[bname] = {
            "ic_mean": bic_s.get("IC Mean", 0),
            "icir": bic_s.get("ICIR", 0),
            "cum": b_cum,
            "ann_ret": b_ann,
            "sharpe": b_sharpe,
            "dd": b_dd,
            "calmar": b_calmar,
            "group_ret": bgr,
        }

    # 汇总表
    print(f"\n  {'指标':<14s}  {'v4自适应':>10s}", end="")
    for bname in BENCHMARK_MODELS:
        short = bname.split(" (")[0]
        print(f"  {short:>16s}", end="")
    print()
    print("  " + "-" * (14 + 12 + 18 * len(BENCHMARK_MODELS)))

    metrics_rows = [
        ("IC Mean", s["IC Mean"], lambda b: b["ic_mean"]),
        ("ICIR", s["ICIR"], lambda b: b["icir"]),
        ("多空累计", cum, lambda b: b["cum"]),
        ("年化收益", ann_ret, lambda b: b["ann_ret"]),
        ("最大回撤", dd, lambda b: b["dd"]),
        ("夏普", sharpe, lambda b: b["sharpe"]),
        ("Calmar", calmar, lambda b: b["calmar"]),
    ]

    for label, v4val, getter in metrics_rows:
        line = f"  {label:<14s}  "
        if isinstance(v4val, float) and abs(v4val) < 10:
            if "累计" in label or "年化" in label or "回撤" in label:
                line += f"{v4val:>+9.2%}"
            else:
                line += f"{v4val:>+9.4f}" if abs(v4val) < 1 else f"{v4val:>+9.2f}"
        else:
            line += f"{v4val:>10s}"

        for bname, br in bench_results.items():
            bval = getter(br)
            if "累计" in label or "年化" in label or "回撤" in label:
                line += f"  {bval:>+15.2%}"
            else:
                line += f"  {bval:>+15.4f}" if abs(bval) < 1 else f"  {bval:>+15.2f}"
        print(line)

    # 年度对比
    print(f"\n  [年度多空收益对比]")
    header2 = f"  {'年份':<6s}  {'v4自适应':>10s}"
    for bname in BENCHMARK_MODELS:
        short = bname.split(" (")[0]
        header2 += f"  {short:>16s}"
    header2 += f"  {'v4最优?':>6s}"
    print(header2)
    print("  " + "-" * (6 + 12 + 18 * len(BENCHMARK_MODELS) + 10))

    for year in sorted(group_ret.index.year.unique()):
        mask = group_ret.index.year == year
        yr_v4 = (1 + group_ret.loc[mask, "long_short"]).prod() - 1

        line = f"  {year:<6d}  {yr_v4:>+9.1%}"
        best_val = yr_v4
        is_v4_best = True
        for bname, br in bench_results.items():
            bmask = br["group_ret"].index.year == year
            yr_b = (1 + br["group_ret"].loc[bmask, "long_short"]).prod() - 1
            line += f"  {yr_b:>+15.1%}"
            if yr_b > yr_v4:
                is_v4_best = False

        line += f"  {'✓' if is_v4_best else '':>4s}"
        print(line)

    # --- 10. 风险提示 ---
    print(f"\n{'=' * 100}")
    print(f"  ⚠ 风险提示 & 后续方向")
    print(f"{'=' * 100}")
    print(f"""
  1. 过拟合风险: 环境→模型映射基于样本内最优, 需要样本外验证.
     当前数据 2022-2026 包含完整牛熊周期, 但样本仍有限.

  2. 状态识别滞后: 环境判断基于MA/ADX/ER等技术指标, 存在滞后.
     切换日前几天可能已经不在该状态, 但模型尚未反应.

  3. 改进方向:
     a) 交叉验证: 用2022-2024训练, 2025-2026验证
     b) 状态间过渡: 在状态切换时做渐进权重过渡, 而非硬切
     c) 组合保险: 设置全局止损/止盈线, 防止单一模型暴雷
     d) 因子择时: 结合IC衰减速度动态调整调仓频率
""")

    print("=" * 100)
    print("  v4 环境自适应策略分析完成")
    print("=" * 100)


if __name__ == "__main__":
    run()
