"""
因子评估与分析模块
===================
IC分析、分组回测、因子衰减、相关性分析
"""

import numpy as np
import pandas as pd
from scipy import stats


# ============================================================
# 1. IC 分析 (Information Coefficient)
# ============================================================
def calc_ic_series(factor_df, returns_df, method="rank"):
    """
    计算每期因子值与未来收益的截面相关系数

    参数:
        factor_df: 因子值面板 (date × stock)
        returns_df: 未来N日收益面板 (date × stock)
        method: "rank" → Rank IC (Spearman), "normal" → Pearson IC

    返回:
        Series, index=date, 每日IC值

    📚 IC的含义:
        IC > 0: 因子值大 → 未来收益高（正向因子）
        IC < 0: 因子值大 → 未来收益低（反向因子）
        |IC| > 0.03: 有一定预测力
        |IC| > 0.05: 较好的因子
        |IC| > 0.10: 非常优秀的因子
    """
    common_dates = factor_df.index.intersection(returns_df.index)
    common_stocks = factor_df.columns.intersection(returns_df.columns)

    ic_values = []
    ic_dates = []

    for date in common_dates:
        f = factor_df.loc[date, common_stocks].dropna()
        r = returns_df.loc[date, common_stocks].dropna()
        common = f.index.intersection(r.index)

        if len(common) < 30:  # 至少30只股票才有统计意义
            continue

        if method == "rank":
            corr, _ = stats.spearmanr(f[common], r[common])
        else:
            corr, _ = stats.pearsonr(f[common], r[common])

        if not np.isnan(corr):
            ic_values.append(corr)
            ic_dates.append(date)

    return pd.Series(ic_values, index=ic_dates, name="IC")


def ic_summary(ic_series):
    """
    IC 统计摘要

    📚 关键指标:
        IC Mean: IC均值，反映因子方向和强度
        IC Std: IC标准差，反映稳定性
        ICIR: IC均值/IC标准差，信息比率，>0.5为较好因子
        IC>0 占比: 因子方向正确的频率
    """
    return {
        "IC Mean": ic_series.mean(),
        "IC Std": ic_series.std(),
        "ICIR": ic_series.mean() / ic_series.std() if ic_series.std() > 0 else 0,
        "IC>0 占比": (ic_series > 0).mean(),
        "IC 绝对值均值": ic_series.abs().mean(),
        "IC 最大值": ic_series.max(),
        "IC 最小值": ic_series.min(),
        "有效期数": len(ic_series),
    }


# ============================================================
# 2. 分组回测 (Quantile Portfolio Analysis)
# ============================================================
def group_backtest(factor_df, returns_df, n_groups=5, rebalance_freq=1):
    """
    按因子值分组，计算每组的平均收益

    📚 分组回测的意义:
        - 将股票按因子值从小到大分为N组
        - 如果因子有效，各组收益应呈单调递增/递减
        - 多空组合: 第N组 - 第1组 的收益
        - 单调性越好，因子越有效

    参数:
        rebalance_freq: 调仓间隔（交易日）。当 forward_returns 是N日收益时，
            应设为N以避免重叠收益导致的累计收益失真和波动率低估。

    返回:
        group_returns: DataFrame (date × group)
    """
    common_dates = sorted(factor_df.index.intersection(returns_df.index))
    # 按调仓频率采样，避免重叠收益
    if rebalance_freq > 1:
        common_dates = common_dates[::rebalance_freq]
    common_stocks = factor_df.columns.intersection(returns_df.columns)

    group_returns = {g: [] for g in range(1, n_groups + 1)}
    valid_dates = []

    for date in common_dates:
        f = factor_df.loc[date, common_stocks].dropna()
        r = returns_df.loc[date, common_stocks].dropna()
        common = f.index.intersection(r.index)

        if len(common) < n_groups * 5:  # 每组至少5只股票
            continue

        f_sorted = f[common].rank(pct=True)

        for g in range(1, n_groups + 1):
            lower = (g - 1) / n_groups
            upper = g / n_groups
            mask = (f_sorted > lower) & (f_sorted <= upper)
            if g == 1:
                mask = (f_sorted >= 0) & (f_sorted <= upper)

            stocks_in_group = mask[mask].index
            if len(stocks_in_group) > 0:
                group_returns[g].append(r[stocks_in_group].mean())
            else:
                group_returns[g].append(0)

        valid_dates.append(date)

    group_df = pd.DataFrame(group_returns, index=valid_dates)

    # 多空组合
    group_df["long_short"] = group_df[n_groups] - group_df[1]

    return group_df


def group_summary(group_df, n_groups=5, freq=5):
    """分组回测结果统计"""
    trading_days = 252
    periods_per_year = trading_days / freq

    summary = {}
    cols = list(range(1, n_groups + 1)) + ["long_short"]

    for col in cols:
        if col not in group_df.columns:
            continue
        series = group_df[col]
        cum_ret = (1 + series).cumprod().iloc[-1] - 1
        n_periods = len(series)
        annual_ret = series.mean() * periods_per_year if n_periods > 0 else 0
        annual_vol = series.std() * np.sqrt(periods_per_year)
        sharpe = annual_ret / annual_vol if annual_vol > 0 else 0

        label = f"第{col}组" if isinstance(col, int) else "多空"
        summary[label] = {
            "累计收益": cum_ret,
            "年化收益": annual_ret,
            "年化波动": annual_vol,
            "夏普比率": sharpe,
            "胜率": (series > 0).mean(),
        }

    return pd.DataFrame(summary).T


# ============================================================
# 3. 因子衰减分析 (IC Decay)
# ============================================================
def ic_decay(factor_df, close_df, max_lag=20):
    """
    因子衰减分析：因子值对未来第1日、第2日...第N日收益的IC

    📚 因子衰减的意义:
        - 衰减慢: 因子有持续预测力，调仓频率可以低一些
        - 衰减快: 因子信息很快被市场消化，需要高频调仓
        - 如果IC先升后降: 最佳调仓周期在IC峰值处
    """
    results = {}
    for lag in range(1, max_lag + 1):
        future_ret = close_df.pct_change(periods=lag).shift(-lag)
        ic = calc_ic_series(factor_df, future_ret)
        results[lag] = ic.mean() if len(ic) > 0 else 0

    return pd.Series(results, name="IC_decay")


# ============================================================
# 4. 因子相关性分析
# ============================================================
def factor_correlation(factors_dict, sample_dates=None):
    """
    计算因子间的截面相关性

    📚 意义:
        - 高度相关的因子提供重复信息
        - 多因子组合时应选择低相关因子
        - |corr| > 0.7: 高度相关，可能冗余
    """
    if sample_dates is None:
        first_key = list(factors_dict.keys())[0]
        all_dates = factors_dict[first_key].index
        # 采样加速
        sample_dates = all_dates[::5][:50]

    factor_names = list(factors_dict.keys())
    n = len(factor_names)
    corr_matrix = np.zeros((n, n))

    for i in range(n):
        for j in range(i, n):
            correlations = []
            for date in sample_dates:
                try:
                    fi = factors_dict[factor_names[i]].loc[date].dropna()
                    fj = factors_dict[factor_names[j]].loc[date].dropna()
                    common = fi.index.intersection(fj.index)
                    if len(common) > 30:
                        c, _ = stats.spearmanr(fi[common], fj[common])
                        if not np.isnan(c):
                            correlations.append(c)
                except (KeyError, IndexError):
                    continue

            avg_corr = np.mean(correlations) if correlations else 0
            corr_matrix[i][j] = avg_corr
            corr_matrix[j][i] = avg_corr

    return pd.DataFrame(corr_matrix, index=factor_names, columns=factor_names)


# ============================================================
# 5. 计算未来收益面板
# ============================================================
def compute_forward_returns(df, periods=5):
    """计算未来N日收益率面板 (用于IC分析)"""
    close = df.pivot(index="trade_date", columns="ts_code", values="close")
    return close.pct_change(periods=periods).shift(-periods)
