"""
Walk Forward 因子测试模块
=========================
滚动窗口验证因子的样本外表现、稳定性和生命周期

原理:
  |<--- 训练窗口 --->|<--- 测试窗口 --->|
  |     计算IC统计     |   验证预测力     |
                      |<--- 滚动步长 --->|
  |     下一训练窗口    |   下一测试窗口   |
  ...

每个窗口独立计算因子IC，用训练期判断因子方向，用测试期验证有效性。
如果因子在大多数测试窗口中表现一致，说明因子稳定、有持续alpha。
"""

import numpy as np
import pandas as pd
from scipy import stats
from datetime import datetime
from config import IC_LAG


def _calc_window_ic(factor_df, returns_df, dates):
    """计算指定日期范围内的截面IC序列"""
    common_stocks = factor_df.columns.intersection(returns_df.columns)
    ic_values = []
    for date in dates:
        if date not in factor_df.index or date not in returns_df.index:
            continue
        f = factor_df.loc[date, common_stocks].dropna()
        r = returns_df.loc[date, common_stocks].dropna()
        common = f.index.intersection(r.index)
        if len(common) < 30:
            continue
        corr, _ = stats.spearmanr(f[common], r[common])
        if not np.isnan(corr):
            ic_values.append(corr)
    return ic_values


def _calc_window_group_return(factor_df, returns_df, dates, n_groups=5, rebalance_freq=1):
    """计算指定日期范围内的分组多空收益（按调仓频率采样避免重叠）"""
    common_stocks = factor_df.columns.intersection(returns_df.columns)
    # 按调仓频率采样，避免重叠收益
    if rebalance_freq > 1:
        dates = dates[::rebalance_freq]
    ls_returns = []
    for date in dates:
        if date not in factor_df.index or date not in returns_df.index:
            continue
        f = factor_df.loc[date, common_stocks].dropna()
        r = returns_df.loc[date, common_stocks].dropna()
        common = f.index.intersection(r.index)
        if len(common) < n_groups * 5:
            continue
        ranks = f[common].rank(pct=True)
        top = r[common][ranks > (1 - 1 / n_groups)].mean()
        bottom = r[common][ranks <= (1 / n_groups)].mean()
        ls_returns.append(top - bottom)
    return ls_returns


def generate_walk_forward_windows(all_dates, train_months=6, test_months=3, step_months=3):
    """
    生成滚动窗口列表
    返回: [(train_start, train_end, test_start, test_end), ...]
    """
    all_dates = sorted(all_dates)
    start = all_dates[0]
    end = all_dates[-1]

    windows = []
    current = start

    while True:
        train_start = current
        train_end = train_start + pd.DateOffset(months=train_months)
        test_start = train_end
        test_end = test_start + pd.DateOffset(months=test_months)

        if test_end > end:
            break

        train_dates = [d for d in all_dates if train_start <= d < train_end]
        test_dates = [d for d in all_dates if test_start <= d < test_end]

        if len(train_dates) > 20 and len(test_dates) > 10:
            windows.append({
                "train_start": train_start,
                "train_end": train_end,
                "test_start": test_start,
                "test_end": test_end,
                "train_dates": train_dates,
                "test_dates": test_dates,
            })

        current = current + pd.DateOffset(months=step_months)

    return windows


def walk_forward_single_factor(factor_name, factor_df, forward_returns, close_df,
                                windows, n_groups=5):
    """
    对单个因子做 Walk Forward 测试

    返回:
        wf_results: list of dict, 每个窗口的结果
        summary: dict, 汇总统计
    """
    wf_results = []

    for i, w in enumerate(windows):
        train_dates = w["train_dates"]
        test_dates = w["test_dates"]

        # 训练期IC
        train_ic_list = _calc_window_ic(factor_df, forward_returns, train_dates)
        train_ic_mean = np.mean(train_ic_list) if train_ic_list else 0
        train_ic_std = np.std(train_ic_list) if train_ic_list else 1
        train_icir = train_ic_mean / train_ic_std if train_ic_std > 0 else 0

        # 测试期IC（样本外）
        test_ic_list = _calc_window_ic(factor_df, forward_returns, test_dates)
        test_ic_mean = np.mean(test_ic_list) if test_ic_list else 0
        test_ic_std = np.std(test_ic_list) if test_ic_list else 1
        test_icir = test_ic_mean / test_ic_std if test_ic_std > 0 else 0

        # 测试期多空收益（按调仓频率采样避免重叠）
        test_ls = _calc_window_group_return(factor_df, forward_returns, test_dates, n_groups, rebalance_freq=IC_LAG)
        test_ls_mean = np.mean(test_ls) if test_ls else 0
        test_ls_cumret = float(np.prod([1 + r for r in test_ls]) - 1) if test_ls else 0

        # 方向一致性：训练期IC方向 vs 测试期IC方向
        direction_consistent = (train_ic_mean * test_ic_mean) > 0

        wf_results.append({
            "window": i + 1,
            "train_period": f"{w['train_start'].strftime('%Y-%m')} ~ {w['train_end'].strftime('%Y-%m')}",
            "test_period": f"{w['test_start'].strftime('%Y-%m')} ~ {w['test_end'].strftime('%Y-%m')}",
            "train_ic": train_ic_mean,
            "train_icir": train_icir,
            "test_ic": test_ic_mean,
            "test_icir": test_icir,
            "test_ic_pos_ratio": sum(1 for x in test_ic_list if x > 0) / len(test_ic_list) if test_ic_list else 0,
            "test_ls_return": test_ls_mean,
            "test_ls_cumret": test_ls_cumret,
            "direction_consistent": direction_consistent,
            "n_train_days": len(train_dates),
            "n_test_days": len(test_dates),
        })

    # 汇总统计
    if not wf_results:
        return wf_results, {}

    n_windows = len(wf_results)
    test_ics = [r["test_ic"] for r in wf_results]
    consistent_count = sum(1 for r in wf_results if r["direction_consistent"])
    positive_oos = sum(1 for ic in test_ics if ic > 0)
    negative_oos = sum(1 for ic in test_ics if ic < 0)

    # 因子生命周期分析：找到因子开始失效的转折点
    # 计算滚动3窗口平均IC，找趋势
    rolling_ic = pd.Series(test_ics)
    if len(rolling_ic) >= 3:
        rolling_avg = rolling_ic.rolling(3, min_periods=2).mean()
    else:
        rolling_avg = rolling_ic

    # IC衰减趋势（线性回归斜率）
    if len(test_ics) >= 3:
        x = np.arange(len(test_ics))
        slope, intercept, r_value, p_value, std_err = stats.linregress(x, np.abs(test_ics))
        ic_trend_slope = slope
        ic_trend_r2 = r_value ** 2
        ic_trend_pval = p_value
    else:
        ic_trend_slope = 0
        ic_trend_r2 = 0
        ic_trend_pval = 1

    # 判断因子状态
    avg_abs_ic = np.mean(np.abs(test_ics))
    recent_abs_ic = np.mean(np.abs(test_ics[-3:])) if len(test_ics) >= 3 else avg_abs_ic
    early_abs_ic = np.mean(np.abs(test_ics[:3])) if len(test_ics) >= 3 else avg_abs_ic

    if recent_abs_ic < 0.02:
        lifecycle_status = "❌ 已失效"
    elif recent_abs_ic < early_abs_ic * 0.5:
        lifecycle_status = "⚠️ 明显衰减"
    elif ic_trend_slope < -0.005 and ic_trend_pval < 0.1:
        lifecycle_status = "📉 缓慢衰减"
    elif recent_abs_ic >= early_abs_ic * 0.8:
        lifecycle_status = "✅ 持续有效"
    else:
        lifecycle_status = "📊 波动中"

    summary = {
        "n_windows": n_windows,
        "direction_consistency": consistent_count / n_windows,
        "oos_ic_mean": np.mean(test_ics),
        "oos_ic_std": np.std(test_ics),
        "oos_icir": np.mean(test_ics) / np.std(test_ics) if np.std(test_ics) > 0 else 0,
        "oos_ic_positive_ratio": positive_oos / n_windows,
        "avg_abs_oos_ic": avg_abs_ic,
        "early_abs_ic": early_abs_ic,
        "recent_abs_ic": recent_abs_ic,
        "ic_trend_slope": ic_trend_slope,
        "ic_trend_r2": ic_trend_r2,
        "ic_trend_pval": ic_trend_pval,
        "lifecycle_status": lifecycle_status,
        "avg_ls_return": np.mean([r["test_ls_return"] for r in wf_results]),
        "ls_win_rate": sum(1 for r in wf_results if r["test_ls_return"] > 0) / n_windows,
    }

    return wf_results, summary


def print_walk_forward_results(factor_name, info, wf_results, summary):
    """打印 Walk Forward 结果"""
    print(f"\n{'='*70}")
    print(f"  📊 {info['name']} ({info['formula']}) - Walk Forward 测试")
    print(f"{'='*70}")

    # 窗口明细
    print(f"\n  {'窗口':>4s}  {'训练期':<17s}  {'测试期':<17s}  {'训练IC':>7s}  {'测试IC':>7s}  {'多空收益':>8s}  {'方向一致':>6s}")
    print("  " + "-" * 80)

    for r in wf_results:
        dir_mark = "✅" if r["direction_consistent"] else "❌"
        test_ic_color = "+" if r["test_ic"] > 0 else ""
        ls_color = "+" if r["test_ls_return"] > 0 else ""
        print(f"  {r['window']:>4d}  {r['train_period']:<17s}  {r['test_period']:<17s}  "
              f"{r['train_ic']:+.4f}  {r['test_ic']:+.4f}  {r['test_ls_return']:+.4f}    {dir_mark}")

    # 汇总
    print(f"\n  📋 Walk Forward 汇总")
    print("  " + "-" * 50)
    print(f"    滚动窗口数:          {summary['n_windows']}")
    print(f"    方向一致率:          {summary['direction_consistency']:.1%}")
    print(f"    样本外IC均值:        {summary['oos_ic_mean']:+.4f}")
    print(f"    样本外ICIR:          {summary['oos_icir']:+.3f}")
    print(f"    样本外IC>0占比:      {summary['oos_ic_positive_ratio']:.1%}")
    print(f"    平均|IC| (早期):     {summary['early_abs_ic']:.4f}")
    print(f"    平均|IC| (近期):     {summary['recent_abs_ic']:.4f}")
    print(f"    IC趋势斜率:          {summary['ic_trend_slope']:+.4f} (p={summary['ic_trend_pval']:.3f})")
    print(f"    多空收益胜率:        {summary['ls_win_rate']:.1%}")
    print(f"    因子生命周期:        {summary['lifecycle_status']}")

    # IC时序柱状图
    print(f"\n  📉 样本外IC时序:")
    max_abs = max(abs(r["test_ic"]) for r in wf_results) if wf_results else 0.1
    if max_abs == 0:
        max_abs = 0.1
    for r in wf_results:
        bar_len = int(abs(r["test_ic"]) / max_abs * 25)
        if r["test_ic"] >= 0:
            bar = " " * 25 + "│" + "█" * bar_len
        else:
            bar = " " * (25 - bar_len) + "█" * bar_len + "│"
        dir_mark = "✅" if r["direction_consistent"] else "❌"
        print(f"    {r['test_period']:<17s} {bar} {r['test_ic']:+.4f} {dir_mark}")


def run_walk_forward_all(factors, forward_returns, close_df, all_dates,
                          train_months=6, test_months=3, step_months=3, n_groups=5):
    """
    对所有因子运行Walk Forward测试

    返回:
        all_wf: dict {factor_name: (wf_results, summary)}
    """
    from alpha_factors import FACTOR_REGISTRY

    print(f"\n{'='*70}")
    print(f"  🔄 Walk Forward 因子稳定性测试")
    print(f"  训练窗口: {train_months}个月 | 测试窗口: {test_months}个月 | 滚动步长: {step_months}个月")
    print(f"{'='*70}")

    windows = generate_walk_forward_windows(
        all_dates, train_months, test_months, step_months
    )
    print(f"  共生成 {len(windows)} 个滚动窗口\n")

    for i, w in enumerate(windows):
        print(f"    窗口{i+1}: 训练 {w['train_start'].strftime('%Y-%m')}~{w['train_end'].strftime('%Y-%m')} "
              f"→ 测试 {w['test_start'].strftime('%Y-%m')}~{w['test_end'].strftime('%Y-%m')} "
              f"({len(w['train_dates'])}+{len(w['test_dates'])}日)")

    all_wf = {}
    for factor_name, factor_df in factors.items():
        info = FACTOR_REGISTRY[factor_name]
        print(f"\n  🔍 测试因子: {info['name']}...")
        wf_results, summary = walk_forward_single_factor(
            factor_name, factor_df, forward_returns, close_df, windows, n_groups
        )
        print_walk_forward_results(factor_name, info, wf_results, summary)
        all_wf[factor_name] = (wf_results, summary)

    # 总排名
    print(f"\n{'='*70}")
    print(f"  🏆 Walk Forward 因子稳定性排名")
    print(f"{'='*70}")
    print(f"\n  {'排名':>4s}  {'因子':<10s}  {'样本外IC':>8s}  {'OOS ICIR':>8s}  {'方向一致':>6s}  {'多空胜率':>6s}  {'生命周期':<12s}")
    print("  " + "-" * 75)

    ranked = sorted(all_wf.items(), key=lambda x: abs(x[1][1].get("oos_ic_mean", 0)), reverse=True)
    for i, (name, (_, s)) in enumerate(ranked, 1):
        info = FACTOR_REGISTRY[name]
        print(f"  {i:>4d}  {info['name']:<10s}  {s['oos_ic_mean']:+.4f}  {s['oos_icir']:+.3f}  "
              f"  {s['direction_consistency']:.0%}    {s['ls_win_rate']:.0%}    {s['lifecycle_status']}")

    return all_wf, windows
