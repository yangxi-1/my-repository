"""
数据驱动的市场环境感知因子模型 v2
==================================
核心改进: 不再手工指定状态→因子映射,
而是在每次状态切换时, 用该状态下的历史IC自动选因子+定权重

流程:
  1. 检测市场环境 (波动率 + 趋势)
  2. 每个调仓日: 识别当前状态
  3. 回看过去N天中同类状态的日期
  4. 在这些日期上计算各因子IC
  5. 按 |ICIR| 排序选 top_n 个因子, 用 ICIR 绝对值加权
  6. 合成复合因子打分

严格无前视偏差: 所有决策仅使用当天之前的数据
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
import pandas as pd
from scipy import stats

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section
from config import N_GROUPS, IC_LAG


# ============================================================
# 1. 市场指数
# ============================================================
def build_market_index(df):
    close = df.pivot(index="trade_date", columns="ts_code", values="close")
    return close.mean(axis=1).sort_index()


# ============================================================
# 2. 波动率状态
# ============================================================
def detect_vol_regime(market, rolling_window=20, ewma_span=20, lookback=120):
    ret = market.pct_change()
    rvol = ret.rolling(rolling_window).std() * np.sqrt(252)
    evol = np.sqrt(ret.ewm(span=ewma_span).var()) * np.sqrt(252)

    rvol_median = rvol.rolling(lookback, min_periods=60).median()
    evol_median = evol.rolling(lookback, min_periods=60).median()

    regime = pd.Series("low_vol", index=market.index)
    regime[evol > evol_median] = "high_vol"  # EWMA为主
    # 两票一致时覆盖
    regime[(rvol > rvol_median) & (evol > evol_median)] = "high_vol"
    regime[(rvol <= rvol_median) & (evol <= evol_median)] = "low_vol"

    return regime, rvol, evol


# ============================================================
# 3. 趋势状态
# ============================================================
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


def detect_trend_regime(market, ma_short=20, ma_long=60, adx_period=14, er_period=10):
    ma_s = market.rolling(ma_short).mean()
    ma_l = market.rolling(ma_long).mean()
    adx, plus_di, minus_di = calc_adx(market, adx_period)
    er = calc_efficiency_ratio(market, er_period)

    direction = pd.Series("neutral", index=market.index)
    direction[(ma_s > ma_l) & (market > ma_s)] = "up"
    direction[(ma_s < ma_l) & (market < ma_s)] = "down"

    strength = pd.Series("weak", index=market.index)
    strength[(adx > 25) & (er > 0.5)] = "strong"
    strength[(adx < 20) & (er < 0.3)] = "none"

    return direction, strength, adx, er


# ============================================================
# 4. 综合市场状态 (6类) + 平滑
# ============================================================
def _raw_market_regime(vol_regime, trend_direction, trend_strength):
    """原始逐日状态(未平滑)"""
    regime = pd.Series("range_quiet", index=vol_regime.index)
    for i in regime.index:
        v = vol_regime.get(i, "low_vol")
        d = trend_direction.get(i, "neutral")
        s = trend_strength.get(i, "none")

        if d == "up" and s in ("strong", "weak"):
            regime[i] = "bull_volatile" if v == "high_vol" else "bull_trend"
        elif d == "down" and s in ("strong", "weak"):
            regime[i] = "bear_volatile" if v == "high_vol" else "bear_trend"
        elif v == "high_vol":
            regime[i] = "choppy"
        else:
            regime[i] = "range_quiet"
    return regime


def classify_market_regime(vol_regime, trend_direction, trend_strength,
                            min_hold_days=10, confirm_days=3):
    """
    改进1: 状态平滑
      - min_hold_days: 进入新状态后至少持续N天, 防止日内翻转
      - confirm_days: 新状态需连续出现N天才确认切换, 过滤噪声
    """
    raw = _raw_market_regime(vol_regime, trend_direction, trend_strength)
    dates = raw.index
    smoothed = pd.Series("range_quiet", index=dates)

    current_state = raw.iloc[0]
    hold_counter = 0
    candidate_state = None
    candidate_counter = 0

    for i, date in enumerate(dates):
        new_raw = raw.iloc[i]
        hold_counter += 1

        if new_raw != current_state:
            # 还在最小持有期内, 忽略信号
            if hold_counter < min_hold_days:
                smoothed.iloc[i] = current_state
                candidate_state = None
                candidate_counter = 0
                continue

            # 过了最小持有期, 开始确认
            if new_raw == candidate_state:
                candidate_counter += 1
            else:
                candidate_state = new_raw
                candidate_counter = 1

            if candidate_counter >= confirm_days:
                current_state = candidate_state
                hold_counter = 0
                candidate_state = None
                candidate_counter = 0
        else:
            candidate_state = None
            candidate_counter = 0

        smoothed.iloc[i] = current_state

    return smoothed


# ============================================================
# 5. 数据驱动: 在同类状态历史日期上选因子
# ============================================================
def select_factors_by_regime_history(factors, forward_returns, regime_series,
                                     all_dates, current_idx, current_regime,
                                     lookback_days=250, min_dates=30,
                                     top_n=3, min_icir=0.3,
                                     min_ic_pos_ratio=0.55):
    """
    改进3: 稳健因子选择
      - min_icir 提高到 0.3 (从0.2)
      - 新增 min_ic_pos_ratio: IC同向率须达阈值, 确保因子方向稳定
    """
    start_idx = max(0, current_idx - lookback_days)
    safe_end = max(start_idx, current_idx - IC_LAG)
    window_dates = all_dates[start_idx:safe_end]

    regime_dates = [d for d in window_dates
                    if d in regime_series.index and regime_series[d] == current_regime]

    use_dates = regime_dates if len(regime_dates) >= min_dates else window_dates
    fallback = len(regime_dates) < min_dates

    factor_scores = []

    for fname, fval in factors.items():
        valid_dates = [d for d in use_dates
                       if d in fval.index and d in forward_returns.index]
        if len(valid_dates) < 15:
            continue

        ic_values = []
        fstocks = fval.columns.intersection(forward_returns.columns)
        for date in valid_dates:
            f = fval.loc[date, fstocks].dropna()
            r = forward_returns.loc[date, fstocks].dropna()
            common = f.index.intersection(r.index)
            if len(common) < 30:
                continue
            corr, _ = stats.spearmanr(f[common], r[common])
            if not np.isnan(corr):
                ic_values.append(corr)

        if len(ic_values) < 10:
            continue

        ic_arr = np.array(ic_values)
        ic_mean = ic_arr.mean()
        ic_std = ic_arr.std()
        icir = ic_mean / ic_std if ic_std > 0 else 0

        # 方向一致率: 正向因子看IC>0占比, 负向看IC<0占比
        if ic_mean >= 0:
            pos_ratio = (ic_arr > 0).mean()
        else:
            pos_ratio = (ic_arr < 0).mean()

        if abs(icir) < min_icir:
            continue
        if pos_ratio < min_ic_pos_ratio:
            continue

        factor_scores.append({
            "key": fname,
            "name": FACTOR_REGISTRY[fname]["name"],
            "sign": 1 if icir > 0 else -1,
            "icir": icir,
            "abs_icir": abs(icir),
            "ic_mean": ic_mean,
            "ic_pos_ratio": pos_ratio,
            "n_dates": len(ic_values),
            "fallback": fallback,
        })

    if not factor_scores:
        return None

    # 按|ICIR|排序选top_n
    factor_scores.sort(key=lambda x: x["abs_icir"], reverse=True)
    selected = factor_scores[:top_n]

    # 用|ICIR|作为权重
    total_icir = sum(s["abs_icir"] for s in selected)
    for s in selected:
        s["weight"] = s["abs_icir"] / total_icir if total_icir > 0 else 1.0 / len(selected)

    return selected


# ============================================================
# 6. 构建数据驱动环境感知复合因子
# ============================================================
def build_data_driven_composite(df, factors, forward_returns, regime_series,
                                 reselect_freq=40, lookback_days=250,
                                 top_n=3, min_icir=0.3):
    """
    改进2: 降低重选频率 40天 (从20天), 配合状态平滑减少换手
    只在 (a)定期检查 或 (b)状态确认切换 时重选因子
    """
    normed = {}
    for fname, fval in factors.items():
        normed[fname] = zscore_cross_section(fval)

    first_factor = list(normed.values())[0]
    all_dates = sorted(first_factor.index)
    all_stocks = first_factor.columns
    composite = pd.DataFrame(np.nan, index=all_dates, columns=all_stocks)

    current_selection = None
    current_regime = None
    switch_log = []
    days_since_check = reselect_freq

    min_warmup = lookback_days + IC_LAG

    for i, date in enumerate(all_dates):
        if i < min_warmup:
            continue

        regime_changed = False
        if date in regime_series.index:
            new_regime = regime_series.loc[date]
            if new_regime != current_regime:
                regime_changed = True
                current_regime = new_regime

        if days_since_check >= reselect_freq or regime_changed:
            if current_regime is None and date in regime_series.index:
                current_regime = regime_series.loc[date]

            if current_regime is not None:
                selected = select_factors_by_regime_history(
                    factors, forward_returns, regime_series,
                    all_dates, i, current_regime,
                    lookback_days=lookback_days, top_n=top_n, min_icir=min_icir,
                )
                if selected:
                    current_selection = selected
                    switch_log.append({
                        "date": date,
                        "regime": current_regime,
                        "factors": selected,
                        "regime_changed": regime_changed,
                    })
            days_since_check = 0
        days_since_check += 1

        if current_selection is None:
            continue

        # 打分
        score = pd.Series(0.0, index=all_stocks)
        valid = pd.Series(False, index=all_stocks)

        for cfg in current_selection:
            key = cfg["key"]
            sign = cfg["sign"]
            w = cfg["weight"]

            if key in normed and date in normed[key].index:
                vals = normed[key].loc[date] * sign
                not_nan = vals.notna()
                score[not_nan] += vals[not_nan] * w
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
    print("  数据驱动市场环境感知因子模型 v2")
    print("=" * 80)

    # --- 1. 数据 ---
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # --- 2. 市场环境检测 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)

    vol_regime, rvol, evol = detect_vol_regime(market)
    trend_dir, trend_str, adx, er = detect_trend_regime(market)
    raw_regime = _raw_market_regime(vol_regime, trend_dir, trend_str)
    regime = classify_market_regime(vol_regime, trend_dir, trend_str,
                                    min_hold_days=10, confirm_days=3)

    # 平滑效果统计
    raw_switches = (raw_regime != raw_regime.shift()).sum()
    smooth_switches = (regime != regime.shift()).sum()
    print(f"\n  [状态平滑] 原始切换:{raw_switches}次 → 平滑后:{smooth_switches}次 "
          f"(减少{raw_switches - smooth_switches}次, {1-smooth_switches/raw_switches:.0%})")

    print(f"\n  [波动率] 低波:{(vol_regime=='low_vol').sum()}天  高波:{(vol_regime=='high_vol').sum()}天")
    print(f"  [趋势方向] 上升:{(trend_dir=='up').sum()}天  下降:{(trend_dir=='down').sum()}天  中性:{(trend_dir=='neutral').sum()}天")
    print(f"  [趋势强度] 强:{(trend_str=='strong').sum()}天  弱:{(trend_str=='weak').sum()}天  无:{(trend_str=='none').sum()}天")
    print(f"  [ADX] 均值={adx.mean():.1f} 中位={adx.median():.1f} 当前={adx.iloc[-1]:.1f}")
    print(f"  [ER]  均值={er.mean():.3f} 中位={er.median():.3f} 当前={er.iloc[-1]:.3f}")

    print(f"\n  [综合状态分布]")
    rc = regime.value_counts()
    for s, label in STATE_LABELS.items():
        cnt = rc.get(s, 0)
        pct = cnt / len(regime.dropna())
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    # 季度状态
    print(f"\n  [季度主导状态]")
    regime_q = regime.resample("QE").apply(lambda x: x.value_counts().idxmax())
    for date, state in regime_q.items():
        print(f"    {date.year}-Q{date.quarter}: {STATE_LABELS.get(state, state)}")

    # --- 3. 因子计算 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    # --- 4. 数据驱动构建复合因子 ---
    print("\n[4] 数据驱动选因子 (lookback=250天, 每40天重选, top3, min_icir=0.3, IC同向率>55%)...")
    composite, switch_log = build_data_driven_composite(
        df, factors, forward_returns, regime,
        reselect_freq=40, lookback_days=250, top_n=3, min_icir=0.3,
    )

    # 打印切换记录
    print(f"\n  因子选择记录 (共{len(switch_log)}次):")
    print(f"  {'日期':<12s}  {'状态':<14s}  {'数据源':>6s}  {'选中因子 (sign, ICIR, weight)'}")
    print("  " + "-" * 85)
    prev_factors_str = None
    for log in switch_log:
        dt = log["date"].strftime("%Y-%m-%d")
        st = STATE_LABELS.get(log["regime"], log["regime"])
        factors_str = " | ".join(
            f"{'neg_' if f['sign']==-1 else ''}{f['name']}(ICIR={f['icir']:+.2f},w={f['weight']:.0%})"
            for f in log["factors"]
        )
        fb = "回退" if log["factors"][0].get("fallback", False) else "同态"
        # 只打印变化时刻
        if factors_str != prev_factors_str:
            marker = " ◄NEW" if log["regime_changed"] else ""
            print(f"  {dt}  {st}  [{fb}]  {factors_str}{marker}")
            prev_factors_str = factors_str

    # 统计各状态下最常选到的因子
    print(f"\n  各状态最常选中的因子:")
    print(f"  {'状态':<14s}  {'因子1':<16s}  {'因子2':<16s}  {'因子3':<16s}  {'次数':>4s}")
    print("  " + "-" * 65)
    from collections import Counter
    regime_factor_freq = {}
    for log in switch_log:
        r = log["regime"]
        if r not in regime_factor_freq:
            regime_factor_freq[r] = Counter()
        for f in log["factors"]:
            label = f"{'neg_' if f['sign']==-1 else ''}{f['name']}"
            regime_factor_freq[r][label] += 1

    for r, label in STATE_LABELS.items():
        if r not in regime_factor_freq:
            continue
        top3 = regime_factor_freq[r].most_common(3)
        parts = [f"{name}({cnt})" for name, cnt in top3]
        while len(parts) < 3:
            parts.append("-")
        total = sum(regime_factor_freq[r].values()) // 3  # 约等于选择次数
        print(f"  {label}  {parts[0]:<16s}  {parts[1]:<16s}  {parts[2]:<16s}  {total:>4d}")

    # --- 5. IC 分析 ---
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

    # --- 7. 年度详情 ---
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
        top_state = yr_regime.value_counts().idxmax()

        row += f"  {yr_cum:>+6.1%}  {yr_sharpe:>+4.1f}  {yr_dd:>+6.1%}  {STATE_LABELS.get(top_state,'?')}"
        print(row)

    # --- 8. 与静态模型对比 ---
    print(f"\n{'=' * 80}")
    print(f"  vs 静态模型 (反转+neg下行风险+negVROC)")
    print(f"{'=' * 80}")

    from multi_factor import build_composite_factor
    static_configs = [
        {"key": "sector_relative", "sign": 1, "weight": 1.0},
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

    print(f"\n  {'指标':<14s}  {'数据驱动':>10s}  {'静态模型':>10s}  {'差异':>8s}")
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
    print(f"\n  年度对比:")
    print(f"  {'年份':<6s}  {'数据驱动':>10s}  {'静态模型':>10s}  {'差异':>8s}")
    print("  " + "-" * 40)
    for year in sorted(group_ret.index.year.unique()):
        dyn = group_ret.loc[group_ret.index.year == year, "long_short"]
        sta = static_group.loc[static_group.index.year == year, "long_short"]
        d_cum = (1 + dyn).prod() - 1
        s_cum_yr = (1 + sta).prod() - 1 if len(sta) > 0 else 0
        print(f"  {year:<6d}  {d_cum:>+9.2%}  {s_cum_yr:>+9.2%}  {d_cum-s_cum_yr:>+7.2%}")

    print(f"\n{'=' * 80}")
    print("  数据驱动市场环境感知因子模型 v2 分析完成")
    print("=" * 80)


if __name__ == "__main__":
    run()
