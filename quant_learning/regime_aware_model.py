
"""
市场环境感知动态因子模型
========================
Step 1: 波动率状态 — Rolling Vol / EWMA Vol → 低波 / 高波
Step 2: 趋势状态   — MA交叉 / ADX / 效率比ER → 趋势(上/下) / 震荡
Step 3: 综合分类   → 6种市场状态 → 对应因子组合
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
# 1. 市场指数构建 (用股票池等权均价代替)
# ============================================================
def build_market_index(df):
    """用股票池全部股票等权均价构建市场指数"""
    close = df.pivot(index="trade_date", columns="ts_code", values="close")
    market = close.mean(axis=1).sort_index()
    market.name = "market_index"
    return market


# ============================================================
# 2. 波动率状态检测
# ============================================================
def calc_rolling_vol(market, window=20):
    """Rolling Volatility: 过去N日收益率标准差（年化）"""
    ret = market.pct_change()
    vol = ret.rolling(window).std() * np.sqrt(252)
    vol.name = "rolling_vol"
    return vol


def calc_ewma_vol(market, span=20):
    """EWMA Volatility: 指数加权波动率（年化）"""
    ret = market.pct_change()
    ewma_var = ret.ewm(span=span).var()
    vol = np.sqrt(ewma_var) * np.sqrt(252)
    vol.name = "ewma_vol"
    return vol


def detect_vol_regime(market, rolling_window=20, ewma_span=20, lookback=120):
    """
    综合 Rolling Vol + EWMA Vol 判断波动率状态
    用过去 lookback 天的中位数作为阈值
    返回: Series ('low_vol' / 'high_vol')
    """
    rvol = calc_rolling_vol(market, rolling_window)
    evol = calc_ewma_vol(market, ewma_span)

    # 滚动中位数作为动态阈值
    rvol_median = rvol.rolling(lookback, min_periods=60).median()
    evol_median = evol.rolling(lookback, min_periods=60).median()

    # 两个指标投票: 都高→高波, 都低→低波, 一高一低→看EWMA(更敏感)
    r_high = rvol > rvol_median
    e_high = evol > evol_median

    regime = pd.Series("low_vol", index=market.index)
    regime[r_high & e_high] = "high_vol"
    regime[~r_high & ~e_high] = "low_vol"
    # 分歧时以EWMA为准
    regime[r_high & ~e_high] = "low_vol"
    regime[~r_high & e_high] = "high_vol"

    return regime, rvol, evol


# ============================================================
# 3. 趋势状态检测
# ============================================================
def calc_adx(market, period=14):
    """
    ADX (Average Directional Index) 趋势强度指标
    简化版: 用收盘价近似计算 (无高低价时)
    ADX > 25: 趋势市  |  ADX < 20: 震荡市
    """
    high = market.rolling(2).max()
    low = market.rolling(2).min()

    plus_dm = high.diff().clip(lower=0)
    minus_dm = (-low.diff()).clip(lower=0)

    # 当 +DM < -DM 时, +DM=0; 反之亦然
    mask = plus_dm < minus_dm
    plus_dm[mask] = 0
    mask2 = minus_dm < plus_dm
    minus_dm[mask2] = 0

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
    adx.name = "adx"

    return adx, plus_di, minus_di


def calc_efficiency_ratio(market, period=10):
    """
    效率比 ER (Kaufman's Efficiency Ratio)
    ER = |净变动| / 总路径长度
    ER > 0.5: 强趋势  |  ER < 0.3: 震荡
    """
    net_change = (market - market.shift(period)).abs()
    path_length = market.diff().abs().rolling(period).sum()
    er = net_change / path_length.replace(0, np.nan)
    er.name = "efficiency_ratio"
    return er


def detect_trend_regime(market, ma_short=20, ma_long=60, adx_period=14, er_period=10):
    """
    综合 MA交叉 + ADX + ER 判断趋势状态
    返回:
        trend_direction: 'up' / 'down' / 'neutral'
        trend_strength: 'strong' / 'weak' / 'none'
    """
    ma_s = market.rolling(ma_short).mean()
    ma_l = market.rolling(ma_long).mean()
    adx, plus_di, minus_di = calc_adx(market, adx_period)
    er = calc_efficiency_ratio(market, er_period)

    # --- 方向判断 (MA交叉 + DI) ---
    direction = pd.Series("neutral", index=market.index)
    # MA金叉 + 价格在短均线上方
    bull_ma = (ma_s > ma_l) & (market > ma_s)
    bear_ma = (ma_s < ma_l) & (market < ma_s)
    direction[bull_ma] = "up"
    direction[bear_ma] = "down"

    # --- 强度判断 (ADX + ER 投票) ---
    strength = pd.Series("none", index=market.index)

    adx_strong = adx > 25
    adx_weak = adx < 20
    er_strong = er > 0.5
    er_weak = er < 0.3

    # 两票都强→strong, 两票都弱→none, 否则→weak
    strength[adx_strong & er_strong] = "strong"
    strength[adx_strong & ~er_strong] = "weak"
    strength[~adx_strong & er_strong] = "weak"
    strength[adx_weak & er_weak] = "none"
    strength[adx_weak & ~er_weak] = "weak"
    strength[~adx_weak & er_weak] = "weak"

    return direction, strength, adx, er


# ============================================================
# 4. 综合市场状态分类
# ============================================================
def classify_market_regime(vol_regime, trend_direction, trend_strength):
    """
    综合分类为6种状态:
      bull_trend:     低波/高波 + 上升趋势(强)  → 动量为主
      bear_trend:     低波/高波 + 下降趋势(强)  → 防御反转
      bull_volatile:  高波 + 上升(弱)           → 动量+控风险
      bear_volatile:  高波 + 下降/震荡          → 反转超卖
      range_quiet:    低波 + 震荡               → 均值回归
      choppy:         高波 + 震荡               → 情绪反转
    """
    regime = pd.Series("range_quiet", index=vol_regime.index)

    for i in regime.index:
        v = vol_regime.get(i, "low_vol")
        d = trend_direction.get(i, "neutral")
        s = trend_strength.get(i, "none")

        if d == "up" and s in ("strong", "weak"):
            if v == "high_vol":
                regime[i] = "bull_volatile"
            else:
                regime[i] = "bull_trend"
        elif d == "down" and s in ("strong", "weak"):
            if v == "high_vol":
                regime[i] = "bear_volatile"
            else:
                regime[i] = "bear_trend"
        elif v == "high_vol":
            regime[i] = "choppy"
        else:
            regime[i] = "range_quiet"

    return regime


# ============================================================
# 5. 状态 → 因子组合映射
# ============================================================
REGIME_FACTOR_MAP = {
    "bull_trend": [
        # 趋势市做多动量: 强者恒强
        {"key": "momentum", "sign": 1, "weight": 2.0},
        {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        {"key": "sector_relative", "sign": -1, "weight": 1.0},  # 反转取反→顺势
    ],
    "bear_trend": [
        # 下跌趋势: 超卖反弹 + 防御
        {"key": "rsi", "sign": 1, "weight": 2.0},       # RSI超卖
        {"key": "sector_relative", "sign": 1, "weight": 1.5},  # 反转效应
        {"key": "updown_vol", "sign": -1, "weight": 1.0},     # 低下行风险
    ],
    "bull_volatile": [
        # 高波上涨: 动量但控风险
        {"key": "momentum", "sign": 1, "weight": 1.5},
        {"key": "updown_vol", "sign": -1, "weight": 1.5},
        {"key": "vroc_12", "sign": -1, "weight": 1.0},
    ],
    "bear_volatile": [
        # 高波下跌: 纯防御反转
        {"key": "sector_relative", "sign": 1, "weight": 2.0},
        {"key": "rsi", "sign": 1, "weight": 1.5},
        {"key": "vroc_12", "sign": -1, "weight": 1.0},
    ],
    "choppy": [
        # 高波震荡: 反转+情绪
        {"key": "sector_relative", "sign": 1, "weight": 1.5},
        {"key": "vroc_12", "sign": -1, "weight": 1.5},
        {"key": "updown_vol", "sign": -1, "weight": 1.0},
    ],
    "range_quiet": [
        # 低波震荡: 均值回归
        {"key": "sector_relative", "sign": 1, "weight": 1.0},
        {"key": "vroc_12", "sign": -1, "weight": 1.0},
        {"key": "updown_vol", "sign": -1, "weight": 1.0},
    ],
}


# ============================================================
# 6. 构建环境感知复合因子
# ============================================================
def build_regime_aware_composite(df, factors, regime_series, reselect_freq=20):
    """
    根据市场状态选择对应的因子组合, 构建复合因子
    每 reselect_freq 天检查一次状态并切换
    """
    # 预计算Z-score
    normed = {}
    for fname, fval in factors.items():
        normed[fname] = zscore_cross_section(fval)

    first_factor = list(normed.values())[0]
    all_dates = sorted(first_factor.index)
    all_stocks = first_factor.columns
    composite = pd.DataFrame(np.nan, index=all_dates, columns=all_stocks)

    current_regime = None
    current_configs = None
    switch_log = []
    days_since_check = reselect_freq  # 强制首日检查

    for i, date in enumerate(all_dates):
        # 定期检查状态
        if days_since_check >= reselect_freq:
            if date in regime_series.index:
                new_regime = regime_series.loc[date]
                if new_regime != current_regime:
                    current_regime = new_regime
                    current_configs = REGIME_FACTOR_MAP.get(current_regime, REGIME_FACTOR_MAP["range_quiet"])
                    switch_log.append({
                        "date": date,
                        "regime": current_regime,
                        "factors": [(c["key"], c["sign"], c["weight"]) for c in current_configs],
                    })
            days_since_check = 0
        days_since_check += 1

        if current_configs is None:
            continue

        # 用当前因子组合打分
        total_w = sum(c["weight"] for c in current_configs)
        score = pd.Series(0.0, index=all_stocks)
        valid = pd.Series(False, index=all_stocks)

        for cfg in current_configs:
            key = cfg["key"]
            sign = cfg["sign"]
            w = cfg["weight"] / total_w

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
def run():
    print("=" * 80)
    print("  市场环境感知动态因子模型")
    print("=" * 80)

    # --- 加载数据 ---
    from data_loader import get_data
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # --- 构建市场指数 ---
    print("\n[2] 构建市场指数 & 检测环境...")
    market = build_market_index(df)

    # 波动率状态
    vol_regime, rvol, evol = detect_vol_regime(market)
    print(f"\n  [波动率状态]")
    vc = vol_regime.value_counts()
    for s in ["low_vol", "high_vol"]:
        cnt = vc.get(s, 0)
        pct = cnt / len(vol_regime.dropna())
        label = {"low_vol": "📉 低波", "high_vol": "📈 高波"}[s]
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    # 趋势状态
    trend_dir, trend_str, adx, er = detect_trend_regime(market)
    print(f"\n  [趋势方向]")
    dc = trend_dir.value_counts()
    for s in ["up", "down", "neutral"]:
        cnt = dc.get(s, 0)
        pct = cnt / len(trend_dir.dropna())
        label = {"up": "🔼 上升", "down": "🔽 下降", "neutral": "➡️ 中性"}[s]
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    print(f"\n  [趋势强度]")
    sc = trend_str.value_counts()
    for s in ["strong", "weak", "none"]:
        cnt = sc.get(s, 0)
        pct = cnt / len(trend_str.dropna())
        label = {"strong": "💪 强趋势", "weak": "〰️ 弱趋势", "none": "❌ 无趋势"}[s]
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    print(f"\n  [技术指标统计]")
    print(f"    ADX  均值={adx.mean():.1f}  中位={adx.median():.1f}  "
          f"当前={adx.iloc[-1]:.1f}")
    print(f"    ER   均值={er.mean():.3f}  中位={er.median():.3f}  "
          f"当前={er.iloc[-1]:.3f}")
    print(f"    RVol 均值={rvol.mean():.1%}  当前={rvol.iloc[-1]:.1%}")
    print(f"    EVol 均值={evol.mean():.1%}  当前={evol.iloc[-1]:.1%}")

    # --- 综合分类 ---
    regime = classify_market_regime(vol_regime, trend_dir, trend_str)
    print(f"\n  [综合市场状态]")
    rc = regime.value_counts()
    state_labels = {
        "bull_trend": "🐂📈 牛市趋势",
        "bear_trend": "🐻📉 熊市趋势",
        "bull_volatile": "🐂💥 牛市高波",
        "bear_volatile": "🐻💥 熊市高波",
        "choppy": "💥🔀 高波震荡",
        "range_quiet": "😴🔀 低波盘整",
    }
    for s, label in state_labels.items():
        cnt = rc.get(s, 0)
        pct = cnt / len(regime.dropna())
        print(f"    {label}: {cnt}天 ({pct:.1%})")

    # 季度状态分布
    print(f"\n  [季度状态]")
    regime_q = regime.resample("QE").apply(lambda x: x.value_counts().idxmax())
    for date, state in regime_q.items():
        q_label = f"{date.year}-Q{date.quarter}"
        print(f"    {q_label}: {state_labels.get(state, state)}")

    # --- 计算因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)
    close_df = df.pivot(index="trade_date", columns="ts_code", values="close")

    # --- 构建环境感知复合因子 ---
    print("\n[4] 构建环境感知复合因子 (每20天检查状态)...")
    composite, switch_log = build_regime_aware_composite(df, factors, regime, reselect_freq=20)

    # 打印切换记录
    print(f"\n  因子切换记录 (共{len(switch_log)}次):")
    print(f"  {'日期':<12s}  {'状态':<14s}  {'因子组合'}")
    print("  " + "-" * 70)
    for log in switch_log:
        dt = log["date"].strftime("%Y-%m-%d")
        st = state_labels.get(log["regime"], log["regime"])
        factors_str = ", ".join(
            f"{'neg_' if s == -1 else ''}{FACTOR_REGISTRY[k]['name']}(w={w:.1f})"
            for k, s, w in log["factors"]
        )
        print(f"  {dt}  {st}  {factors_str}")

    # --- IC 分析 ---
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

    ic_mean = abs(s["IC Mean"])
    icir = abs(s["ICIR"])
    if ic_mean > 0.05 and icir > 0.5:
        grade = "★★★ 优秀"
    elif ic_mean > 0.03 and icir > 0.3:
        grade = "★★ 良好"
    elif ic_mean > 0.02:
        grade = "★ 一般"
    else:
        grade = "× 较弱"
    print(f"\n    综合评级: {grade}")

    # --- 分组回测 ---
    print(f"\n{'=' * 80}")
    print(f"  分{N_GROUPS}组回测 (每{IC_LAG}日调仓)")
    print(f"{'=' * 80}")

    group_ret = group_backtest(composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
    g_summary = group_summary(group_ret, n_groups=N_GROUPS, freq=IC_LAG)
    print(g_summary.to_string())

    # 各组年化
    print("\n  各组年化收益:")
    labels = [f"G{i}" for i in range(1, N_GROUPS + 1)] + ["L-S"]
    ann = g_summary["年化收益"].values
    for label, val in zip(labels, ann):
        bar_len = int(abs(val) / max(abs(v) for v in ann) * 35) if max(abs(v) for v in ann) > 0 else 0
        if val >= 0:
            print(f"    {label:>4s} |{'#' * bar_len} {val:+.2%}")
        else:
            pad = 35 - bar_len
            print(f"    {label:>4s} {' ' * pad}{'#' * bar_len}| {val:+.2%}")

    # 多空净值
    ls = group_ret["long_short"]
    nav = (1 + ls).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd = float((nav / nav.expanding().max() - 1).min())
    periods_per_year = 252 / IC_LAG
    ann_ret = ls.mean() * periods_per_year
    ann_vol = ls.std() * np.sqrt(periods_per_year)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0

    print(f"\n    多空累计收益: {cum:+.2%}")
    print(f"    多空年化收益: {ann_ret:+.2%}")
    print(f"    多空最大回撤: {dd:.2%}")
    print(f"    夏普: {sharpe:.2f}  |  Calmar: {calmar:.2f}")

    # --- 年度详情 ---
    print(f"\n{'=' * 80}")
    print(f"  年度详细表现")
    print(f"{'=' * 80}")

    # 各组年度收益
    print(f"\n  {'年份':<6s}", end="")
    for g in range(1, N_GROUPS + 1):
        print(f"  {'G'+str(g):>7s}", end="")
    print(f"  {'多空':>7s}  {'夏普':>5s}  {'回撤':>7s}  {'状态分布'}")
    print("  " + "-" * 90)

    for year in sorted(group_ret.index.year.unique()):
        mask = group_ret.index.year == year
        print(f"  {year:<6d}", end="")
        for g in range(1, N_GROUPS + 1):
            yr = group_ret.loc[mask, g]
            print(f"  {(1+yr).prod()-1:>+6.1%}", end="")

        yr_ls = group_ret.loc[mask, "long_short"]
        yr_cum = (1 + yr_ls).prod() - 1
        yr_sharpe = yr_ls.mean() / yr_ls.std() * np.sqrt(periods_per_year) if yr_ls.std() > 0 else 0
        yr_nav = (1 + yr_ls).cumprod()
        yr_dd = (yr_nav / yr_nav.expanding().max() - 1).min()

        # 该年度状态分布
        yr_regime = regime[regime.index.year == year]
        top_states = yr_regime.value_counts().head(2)
        state_str = " ".join(f"{s[:4]}:{c}d" for s, c in top_states.items())

        print(f"  {yr_cum:>+6.1%}  {yr_sharpe:>+4.1f}  {yr_dd:>+6.1%}  {state_str}")

    # --- 与静态模型对比 ---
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
    s_ann = static_ls.mean() * periods_per_year
    s_vol = static_ls.std() * np.sqrt(periods_per_year)
    s_sharpe = s_ann / s_vol if s_vol > 0 else 0

    print(f"\n  {'指标':<14s}  {'环境感知':>10s}  {'静态模型':>10s}  {'差异':>8s}")
    print("  " + "-" * 50)
    print(f"  {'IC Mean':<14s}  {s['IC Mean']:>+9.4f}  {static_s.get('IC Mean',0):>+9.4f}  "
          f"{s['IC Mean']-static_s.get('IC Mean',0):>+7.4f}")
    print(f"  {'ICIR':<14s}  {s['ICIR']:>+9.4f}  {static_s.get('ICIR',0):>+9.4f}  "
          f"{s['ICIR']-static_s.get('ICIR',0):>+7.4f}")
    print(f"  {'多空累计':<14s}  {cum:>+9.2%}  {s_cum:>+9.2%}  "
          f"{cum-s_cum:>+7.2%}")
    print(f"  {'多空年化':<14s}  {ann_ret:>+9.2%}  {s_ann:>+9.2%}  "
          f"{ann_ret-s_ann:>+7.2%}")
    print(f"  {'最大回撤':<14s}  {dd:>+9.2%}  {s_dd:>+9.2%}  "
          f"{dd-s_dd:>+7.2%}")
    print(f"  {'夏普':<14s}  {sharpe:>9.2f}  {s_sharpe:>9.2f}  "
          f"{sharpe-s_sharpe:>+7.2f}")

    # 年度对比
    print(f"\n  年度多空收益对比:")
    print(f"  {'年份':<6s}  {'环境感知':>10s}  {'静态模型':>10s}  {'差异':>8s}")
    print("  " + "-" * 40)
    for year in sorted(group_ret.index.year.unique()):
        dyn = group_ret.loc[group_ret.index.year == year, "long_short"]
        sta = static_group.loc[static_group.index.year == year, "long_short"]
        d_cum = (1 + dyn).prod() - 1
        s_cum_yr = (1 + sta).prod() - 1 if len(sta) > 0 else 0
        print(f"  {year:<6d}  {d_cum:>+9.2%}  {s_cum_yr:>+9.2%}  {d_cum-s_cum_yr:>+7.2%}")

    # 多空月度收益对比
    print(f"\n  月度多空收益对比:")
    dyn_monthly = ls.resample("ME").apply(lambda x: (1 + x).prod() - 1)
    sta_monthly = static_ls.resample("ME").apply(lambda x: (1 + x).prod() - 1)

    current_year = None
    for date in dyn_monthly.index:
        year = date.year
        if year != current_year:
            current_year = year
            print(f"\n  {year}:")
        month = date.strftime("%m")
        d_val = dyn_monthly.get(date, 0)
        s_val = sta_monthly.get(date, 0) if date in sta_monthly.index else 0
        diff = d_val - s_val
        winner = "<<" if d_val > s_val else ">>" if s_val > d_val else "=="
        print(f"    {month}月  环境:{d_val:>+6.2%}  静态:{s_val:>+6.2%}  差异:{diff:>+6.2%} {winner}")

    print(f"\n{'=' * 80}")
    print("  市场环境感知动态因子模型分析完成")
    print("=" * 80)


if __name__ == "__main__":
    run()
