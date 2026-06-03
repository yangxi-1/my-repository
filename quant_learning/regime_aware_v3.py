"""
混合模式: 静态基线 + 环境权重调整 v3
=====================================
核心思路:
  - 基线: 固定使用已验证的3因子组合 (反转+neg下行风险+negVROC)
  - 调整: 根据市场环境, 动态调整这3个因子的权重比例
  - 增强: 环境信号强时, 允许加入1个辅助因子 (从历史IC选)

优势: 基线保证下限, 环境信号只做微调, 大幅降低过拟合风险
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
import pandas as pd
from scipy import stats
from collections import Counter

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section
from config import N_GROUPS, IC_LAG


# ============================================================
# 1~4: 环境检测 (复用v2的平滑版)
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

    tr = pd.concat([
        high - low,
        (high - market.shift(1)).abs(),
        (low - market.shift(1)).abs()
    ], axis=1).max(axis=1)

    atr = tr.ewm(span=period).mean()
    plus_di = 100 * plus_dm.ewm(span=period).mean() / atr
    minus_di = 100 * minus_dm.ewm(span=period).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(span=period).mean()
    return adx, plus_di, minus_di


def calc_efficiency_ratio(market, period=10):
    net_change = (market - market.shift(period)).abs()
    path_length = market.diff().abs().rolling(period).sum()
    return net_change / path_length.replace(0, np.nan)


def detect_trend_regime(market):
    ma_s = market.rolling(20).mean()
    ma_l = market.rolling(60).mean()
    adx, _, _ = calc_adx(market, 14)
    er = calc_efficiency_ratio(market, 10)

    direction = pd.Series("neutral", index=market.index)
    direction[(ma_s > ma_l) & (market > ma_s)] = "up"
    direction[(ma_s < ma_l) & (market < ma_s)] = "down"

    strength = pd.Series("weak", index=market.index)
    strength[(adx > 25) & (er > 0.5)] = "strong"
    strength[(adx < 20) & (er < 0.3)] = "none"

    return direction, strength, adx, er


def _raw_regime(vol_regime, trend_dir, trend_str):
    regime = pd.Series("range_quiet", index=vol_regime.index)
    for i in regime.index:
        v = vol_regime.get(i, "low_vol")
        d = trend_dir.get(i, "neutral")
        s = trend_str.get(i, "none")
        if d == "up" and s in ("strong", "weak"):
            regime[i] = "bull_volatile" if v == "high_vol" else "bull_trend"
        elif d == "down" and s in ("strong", "weak"):
            regime[i] = "bear_volatile" if v == "high_vol" else "bear_trend"
        elif v == "high_vol":
            regime[i] = "choppy"
        else:
            regime[i] = "range_quiet"
    return regime


def classify_regime_smoothed(vol_regime, trend_dir, trend_str,
                              min_hold=10, confirm=3):
    raw = _raw_regime(vol_regime, trend_dir, trend_str)
    dates = raw.index
    smoothed = pd.Series("range_quiet", index=dates)

    current = raw.iloc[0]
    hold = 0
    cand = None
    cand_cnt = 0

    for i, date in enumerate(dates):
        r = raw.iloc[i]
        hold += 1
        if r != current:
            if hold < min_hold:
                smoothed.iloc[i] = current
                cand, cand_cnt = None, 0
                continue
            if r == cand:
                cand_cnt += 1
            else:
                cand, cand_cnt = r, 1
            if cand_cnt >= confirm:
                current = cand
                hold, cand, cand_cnt = 0, None, 0
        else:
            cand, cand_cnt = None, 0
        smoothed.iloc[i] = current

    return smoothed, raw


# ============================================================
# 5. 混合模式核心: 基线权重 + 环境调整
# ============================================================

# 基线因子 (已验证的固定组合)
BASELINE_FACTORS = [
    {"key": "momentum",   "sign": -1, "name": "neg动量"},
    {"key": "updown_vol", "sign": -1, "name": "neg下行风险"},
    {"key": "vroc_12",    "sign": -1, "name": "negVROC"},
]

# 环境→基线权重调整系数
# 每个状态给3个基线因子各一个乘数, 用于调整它们的相对权重
# 关键原则: 乘数均值≈1, 只做相对倾斜, 不做极端偏移
REGIME_WEIGHT_ADJUST = {
    #                     neg动量  neg下行   negVROC
    "bull_trend":     [0.6,   0.8,    1.4],  # 趋势市: 反动量弱化, VROC量能重要
    "bear_trend":     [1.4,   1.0,    0.6],  # 熊市: 反动量增强(超跌反弹)
    "bull_volatile":  [0.8,   1.4,    0.8],  # 高波上涨: 控下行风险
    "bear_volatile":  [1.4,   1.2,    0.4],  # 高波下跌: 反动量+防御
    "choppy":         [1.2,   0.8,    1.0],  # 高波震荡: 反动量均值回归
    "range_quiet":    [1.0,   1.0,    1.0],  # 低波盘整: 保持基线
}

# 辅助因子候选池 (排除基线因子)
AUX_CANDIDATES = ["sector_relative", "rsi", "neg_skew", "pv_divergence",
                   "turnover", "illiquidity", "small_cap"]


def calc_regime_ic_for_factor(fval, forward_returns, regime_series,
                               all_dates, current_idx, target_regime,
                               lookback=250):
    """计算某因子在目标状态历史日期上的IC和ICIR"""
    start_idx = max(0, current_idx - lookback)
    safe_end = max(start_idx, current_idx - IC_LAG)
    window_dates = all_dates[start_idx:safe_end]

    regime_dates = [d for d in window_dates
                    if d in regime_series.index and regime_series[d] == target_regime]

    if len(regime_dates) < 20:
        regime_dates = window_dates  # 回退

    ic_values = []
    fstocks = fval.columns.intersection(forward_returns.columns)
    for date in regime_dates:
        if date not in fval.index or date not in forward_returns.index:
            continue
        f = fval.loc[date, fstocks].dropna()
        r = forward_returns.loc[date, fstocks].dropna()
        common = f.index.intersection(r.index)
        if len(common) < 30:
            continue
        corr, _ = stats.spearmanr(f[common], r[common])
        if not np.isnan(corr):
            ic_values.append(corr)

    if len(ic_values) < 10:
        return 0, 0, 0

    arr = np.array(ic_values)
    ic_mean = arr.mean()
    ic_std = arr.std()
    icir = ic_mean / ic_std if ic_std > 0 else 0
    pos_ratio = (arr > 0).mean() if ic_mean >= 0 else (arr < 0).mean()
    return icir, ic_mean, pos_ratio


def select_aux_factor(factors, forward_returns, regime_series,
                       all_dates, current_idx, current_regime,
                       lookback=250, min_icir=0.35, min_pos_ratio=0.58,
                       aux_max_weight=0.25):
    """
    从候选池中选1个辅助因子, 门槛较高
    返回 dict 或 None
    """
    best = None
    for fname in AUX_CANDIDATES:
        if fname not in factors:
            continue
        fval = factors[fname]
        icir, ic_mean, pos_ratio = calc_regime_ic_for_factor(
            fval, forward_returns, regime_series,
            all_dates, current_idx, current_regime, lookback
        )
        if abs(icir) < min_icir or pos_ratio < min_pos_ratio:
            continue
        if best is None or abs(icir) > best["abs_icir"]:
            best = {
                "key": fname,
                "name": FACTOR_REGISTRY[fname]["name"],
                "sign": 1 if icir > 0 else -1,
                "icir": icir,
                "abs_icir": abs(icir),
                "pos_ratio": pos_ratio,
                "weight": aux_max_weight,
            }
    return best


# ============================================================
# 6. 构建混合复合因子
# ============================================================
def build_hybrid_composite(df, factors, forward_returns, regime_series,
                            reselect_freq=40, lookback=250):
    """
    混合模式:
      1. 基线因子始终参与, 权重根据状态微调
      2. 每次重选时, 尝试加入1个辅助因子(高门槛)
      3. 辅助因子权重上限25%, 基线瓜分剩余75%
    """
    # Z-score 标准化
    normed = {}
    for fname, fval in factors.items():
        normed[fname] = zscore_cross_section(fval)

    first_factor = list(normed.values())[0]
    all_dates = sorted(first_factor.index)
    all_stocks = first_factor.columns
    composite = pd.DataFrame(np.nan, index=all_dates, columns=all_stocks)

    current_regime = None
    current_weights = [1.0, 1.0, 1.0]  # 基线等权
    current_aux = None
    switch_log = []
    days_since_check = reselect_freq

    warmup = 60 + IC_LAG  # 基线因子不需要太长预热

    for i, date in enumerate(all_dates):
        if i < warmup:
            continue

        # 检测状态变化
        regime_changed = False
        if date in regime_series.index:
            new_regime = regime_series.loc[date]
            if new_regime != current_regime:
                regime_changed = True
                current_regime = new_regime

        # 定期 或 状态切换 时调整
        if days_since_check >= reselect_freq or regime_changed:
            if current_regime is None and date in regime_series.index:
                current_regime = regime_series.loc[date]

            if current_regime is not None:
                # 调整基线权重
                adj = REGIME_WEIGHT_ADJUST.get(current_regime, [1.0, 1.0, 1.0])
                current_weights = adj

                # 尝试选辅助因子 (仅当lookback足够时)
                aux = None
                if i >= lookback + IC_LAG:
                    aux = select_aux_factor(
                        factors, forward_returns, regime_series,
                        all_dates, i, current_regime, lookback
                    )
                current_aux = aux

                switch_log.append({
                    "date": date,
                    "regime": current_regime,
                    "weights": list(adj),
                    "aux": aux,
                    "regime_changed": regime_changed,
                })

            days_since_check = 0
        days_since_check += 1

        # 打分
        has_aux = current_aux is not None
        aux_w = current_aux["weight"] if has_aux else 0
        baseline_share = 1.0 - aux_w

        # 基线因子加权
        total_adj = sum(current_weights)
        score = pd.Series(0.0, index=all_stocks)
        valid = pd.Series(False, index=all_stocks)

        for j, cfg in enumerate(BASELINE_FACTORS):
            key = cfg["key"]
            sign = cfg["sign"]
            w = baseline_share * current_weights[j] / total_adj

            if key in normed and date in normed[key].index:
                vals = normed[key].loc[date] * sign
                not_nan = vals.notna()
                score[not_nan] += vals[not_nan] * w
                valid = valid | not_nan

        # 辅助因子
        if has_aux:
            akey = current_aux["key"]
            asign = current_aux["sign"]
            if akey in normed and date in normed[akey].index:
                vals = normed[akey].loc[date] * asign
                not_nan = vals.notna()
                score[not_nan] += vals[not_nan] * aux_w
                valid = valid | not_nan

        score[~valid] = np.nan
        composite.loc[date] = score

    return composite, switch_log


# ============================================================
# 7. 主流程
# ============================================================
STATE_LABELS = {
    "bull_trend": "🐂📈 牛市趋势",
    "bear_trend": "🐻📉 熊市趋势",
    "bull_volatile": "🐂💥 牛市高波",
    "bear_volatile": "🐻💥 熊市高波",
    "choppy": "💥🔀 高波震荡",
    "range_quiet": "😴🔀 低波盘整",
}


def run():
    from data_loader import get_data

    print("=" * 80)
    print("  混合模式: 静态基线 + 环境权重调整 v3")
    print("=" * 80)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # --- 2. 环境检测 ---
    print("\n[2] 检测市场环境 (含平滑)...")
    market = build_market_index(df)

    vol_regime, rvol, evol = detect_vol_regime(market)
    trend_dir, trend_str, adx, er = detect_trend_regime(market)
    regime, raw_regime = classify_regime_smoothed(vol_regime, trend_dir, trend_str,
                                                   min_hold=10, confirm=3)

    raw_sw = (raw_regime != raw_regime.shift()).sum()
    smooth_sw = (regime != regime.shift()).sum()
    print(f"    状态切换: 原始{raw_sw}次 → 平滑{smooth_sw}次 (减少{1-smooth_sw/raw_sw:.0%})")

    print(f"\n  [综合状态分布(平滑后)]")
    rc = regime.value_counts()
    for s, label in STATE_LABELS.items():
        cnt = rc.get(s, 0)
        pct = cnt / len(regime.dropna())
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    print(f"\n  [季度主导状态]")
    regime_q = regime.resample("QE").apply(lambda x: x.value_counts().idxmax())
    for date, state in regime_q.items():
        print(f"    {date.year}-Q{date.quarter}: {STATE_LABELS.get(state, state)}")

    # --- 3. 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 混合复合因子 ---
    print("\n[4] 构建混合复合因子 (基线3因子 + 环境权重调整 + 可选辅助因子)...")
    print(f"    基线: neg动量(-1) | neg下行风险(-1) | negVROC(-1)")
    print(f"    权重调整表:")
    for s, label in STATE_LABELS.items():
        adj = REGIME_WEIGHT_ADJUST[s]
        print(f"      {label}: neg动量×{adj[0]:.1f}  neg下行×{adj[1]:.1f}  negVROC×{adj[2]:.1f}")

    composite, switch_log = build_hybrid_composite(
        df, factors, forward_returns, regime,
        reselect_freq=40, lookback=250,
    )

    # 打印切换记录
    print(f"\n  调整记录 (共{len(switch_log)}次):")
    print(f"  {'日期':<12s}  {'状态':<14s}  {'neg动量':>6s} {'下行':>4s} {'VROC':>4s}  {'辅助因子'}")
    print("  " + "-" * 75)
    prev_key = None
    for log in switch_log:
        dt = log["date"].strftime("%Y-%m-%d")
        st = STATE_LABELS.get(log["regime"], log["regime"])
        w = log["weights"]
        aux = log["aux"]
        aux_str = (f"{'neg_' if aux['sign']==-1 else ''}{aux['name']}"
                   f"(ICIR={aux['icir']:+.2f},w={aux['weight']:.0%})")  if aux else "-"
        key = (log["regime"], aux_str)
        if key != prev_key:
            marker = " ◄" if log["regime_changed"] else ""
            print(f"  {dt}  {st}  ×{w[0]:.1f}  ×{w[1]:.1f}  ×{w[2]:.1f}  {aux_str}{marker}")
            prev_key = key

    # 辅助因子统计
    aux_counter = Counter()
    for log in switch_log:
        if log["aux"]:
            name = f"{'neg_' if log['aux']['sign']==-1 else ''}{log['aux']['name']}"
            aux_counter[name] += 1
    print(f"\n  辅助因子使用频次: {dict(aux_counter) if aux_counter else '无 (全程仅用基线)'}")

    # --- 5. IC ---
    print(f"\n{'=' * 80}")
    print(f"  IC 分析")
    print(f"{'=' * 80}")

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

    # --- 6. 分组回测 ---
    print(f"\n{'=' * 80}")
    print(f"  分{N_GROUPS}组回测 (每{IC_LAG}日调仓)")
    print(f"{'=' * 80}")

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

    # --- 7. 年度 ---
    print(f"\n{'=' * 80}")
    print(f"  年度表现")
    print(f"{'=' * 80}")

    header = f"  {'年份':<6s}"
    for g in range(1, N_GROUPS + 1):
        header += f"  {'G'+str(g):>7s}"
    header += f"  {'多空':>7s}  {'夏普':>5s}  {'回撤':>7s}  {'主导状态'}"
    print(header)
    print("  " + "-" * 95)

    for year in sorted(group_ret.index.year.unique()):
        mask = group_ret.index.year == year
        row = f"  {year:<6d}"
        for g in range(1, N_GROUPS + 1):
            yr = group_ret.loc[mask, g]
            row += f"  {(1+yr).prod()-1:>+6.1%}"

        yr_ls = group_ret.loc[mask, "long_short"]
        yr_cum = (1 + yr_ls).prod() - 1
        yr_sharpe = yr_ls.mean() / yr_ls.std() * np.sqrt(ppy) if yr_ls.std() > 0 else 0
        yr_nav = (1 + yr_ls).cumprod()
        yr_dd = (yr_nav / yr_nav.expanding().max() - 1).min()

        yr_regime = regime[regime.index.year == year]
        top_state = yr_regime.value_counts().idxmax() if len(yr_regime) > 0 else "?"

        row += f"  {yr_cum:>+6.1%}  {yr_sharpe:>+4.1f}  {yr_dd:>+6.1%}  {STATE_LABELS.get(top_state,'?')}"
        print(row)

    # --- 8. 对比 ---
    print(f"\n{'=' * 80}")
    print(f"  vs 静态模型 (neg动量+neg下行风险+negVROC 等权)")
    print(f"{'=' * 80}")

    from multi_factor import build_composite_factor
    static_configs = [
        {"key": "momentum", "sign": -1, "weight": 1.0},
        {"key": "updown_vol", "sign": -1, "weight": 1.0},
        {"key": "vroc_12", "sign": -1, "weight": 1.0},
    ]
    static_composite, _ = build_composite_factor(df, static_configs)
    static_ic = calc_ic_series(static_composite, forward_returns, method="rank")
    static_s = ic_summary(static_ic) if len(static_ic) > 0 else {}
    static_group = group_backtest(static_composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
    static_ls = static_group["long_short"]
    static_nav = (1 + static_ls).cumprod()
    s_cum = float(static_nav.iloc[-1]) - 1
    s_dd = float((static_nav / static_nav.expanding().max() - 1).min())
    s_ann = static_ls.mean() * ppy
    s_vol = static_ls.std() * np.sqrt(ppy)
    s_sharpe = s_ann / s_vol if s_vol > 0 else 0

    print(f"\n  {'指标':<14s}  {'混合v3':>10s}  {'静态基线':>10s}  {'差异':>8s}")
    print("  " + "-" * 50)
    print(f"  {'IC Mean':<14s}  {s['IC Mean']:>+9.4f}  {static_s.get('IC Mean',0):>+9.4f}  "
          f"{s['IC Mean']-static_s.get('IC Mean',0):>+7.4f}")
    print(f"  {'ICIR':<14s}  {s['ICIR']:>+9.4f}  {static_s.get('ICIR',0):>+9.4f}  "
          f"{s['ICIR']-static_s.get('ICIR',0):>+7.4f}")
    print(f"  {'多空累计':<14s}  {cum:>+9.2%}  {s_cum:>+9.2%}  {cum-s_cum:>+7.2%}")
    print(f"  {'多空年化':<14s}  {ann_ret:>+9.2%}  {s_ann:>+9.2%}  {ann_ret-s_ann:>+7.2%}")
    print(f"  {'最大回撤':<14s}  {dd:>+9.2%}  {s_dd:>+9.2%}  {dd-s_dd:>+7.2%}")
    print(f"  {'夏普':<14s}  {sharpe:>9.2f}  {s_sharpe:>9.2f}  {sharpe-s_sharpe:>+7.2f}")

    # 年度对比
    print(f"\n  年度多空对比:")
    print(f"  {'年份':<6s}  {'混合v3':>10s}  {'静态基线':>10s}  {'差异':>8s}")
    print("  " + "-" * 40)
    for year in sorted(group_ret.index.year.unique()):
        dyn = group_ret.loc[group_ret.index.year == year, "long_short"]
        sta = static_group.loc[static_group.index.year == year, "long_short"]
        d_cum = (1 + dyn).prod() - 1
        s_cum_yr = (1 + sta).prod() - 1 if len(sta) > 0 else 0
        print(f"  {year:<6d}  {d_cum:>+9.2%}  {s_cum_yr:>+9.2%}  {d_cum-s_cum_yr:>+7.2%}")

    print(f"\n{'=' * 80}")
    print("  混合模式 v3 分析完成")
    print("=" * 80)


if __name__ == "__main__":
    run()
