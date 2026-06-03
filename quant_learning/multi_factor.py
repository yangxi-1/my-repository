"""
多因子模型模块
=============
将多个alpha因子归一化后合成复合因子，进行评估
"""

import numpy as np
import pandas as pd
from factor_analysis import calc_ic_series, ic_summary, group_backtest, group_summary, ic_decay, compute_forward_returns
from alpha_factors import FACTOR_REGISTRY
from config import N_GROUPS, IC_LAG
from walk_forward import walk_forward_single_factor, generate_walk_forward_windows


def zscore_cross_section(factor_df):
    """截面Z-score标准化：每天对所有股票做Z-score"""
    mean = factor_df.mean(axis=1)
    std = factor_df.std(axis=1)
    std = std.replace(0, np.nan)
    return factor_df.sub(mean, axis=0).div(std, axis=0)


def build_composite_factor(df, factor_configs):
    """
    构建复合因子

    参数:
        df: 原始市场数据
        factor_configs: list of dict, 每个元素包含:
            - key: 因子注册表key
            - sign: +1 或 -1 (取反用-1)
            - weight: 权重 (默认等权)

    返回:
        composite_df: 复合因子值面板 (date × stock)
        sub_factors: dict, 各子因子归一化后的值
    """
    sub_factors = {}
    weighted_sum = None

    total_weight = sum(cfg.get("weight", 1.0) for cfg in factor_configs)

    for cfg in factor_configs:
        key = cfg["key"]
        sign = cfg.get("sign", 1)
        weight = cfg.get("weight", 1.0) / total_weight  # 归一化权重

        info = FACTOR_REGISTRY[key]
        raw = info["func"](df)

        # 取反
        if sign == -1:
            raw = -raw

        # 截面Z-score
        normed = zscore_cross_section(raw)
        sub_factors[key] = normed

        if weighted_sum is None:
            weighted_sum = normed * weight
        else:
            # 对齐索引
            common_dates = weighted_sum.index.intersection(normed.index)
            common_stocks = weighted_sum.columns.intersection(normed.columns)
            weighted_sum = weighted_sum.loc[common_dates, common_stocks]
            weighted_sum = weighted_sum + normed.loc[common_dates, common_stocks] * weight

    return weighted_sum, sub_factors


def evaluate_composite(df, factor_configs, model_name="复合因子"):
    """
    构建并评估复合因子

    参数:
        df: 原始市场数据
        factor_configs: 因子配置列表
        model_name: 模型名称
    """
    print(f"\n{'='*70}")
    print(f"  🧬 多因子模型: {model_name}")
    print(f"{'='*70}")

    # 1. 展示因子配置
    print("\n  📋 因子配置:")
    print("  " + "-" * 55)
    total_weight = sum(cfg.get("weight", 1.0) for cfg in factor_configs)
    for cfg in factor_configs:
        key = cfg["key"]
        sign = cfg.get("sign", 1)
        weight = cfg.get("weight", 1.0) / total_weight
        info = FACTOR_REGISTRY[key]
        sign_str = "正向" if sign == 1 else "取反"
        print(f"    {info['name']:<12s}  {sign_str}  权重={weight:.2%}  ({info['formula']})")

    # 2. 构建复合因子
    print("\n  🔧 构建复合因子...")
    composite, sub_factors = build_composite_factor(df, factor_configs)
    valid_cells = composite.notna().sum().sum()
    print(f"    有效数据: {valid_cells:,} 个 (日期={len(composite)}, 股票={len(composite.columns)})")

    # 3. 计算未来收益
    forward_returns = compute_forward_returns(df, periods=IC_LAG)
    close_df = df.pivot(index="trade_date", columns="ts_code", values="close")

    # 4. IC分析
    print("\n  📈 IC 分析 (Rank IC)")
    print("  " + "-" * 50)
    ic = calc_ic_series(composite, forward_returns, method="rank")
    if len(ic) == 0:
        print("  ⚠️  IC 无法计算")
        return None

    s = ic_summary(ic)
    for key, val in s.items():
        if isinstance(val, float):
            print(f"    {key:<16s}: {val:.4f}")
        else:
            print(f"    {key:<16s}: {val}")

    # IC评级
    ic_mean = abs(s["IC Mean"])
    icir = abs(s["ICIR"])
    if ic_mean > 0.05 and icir > 0.5:
        grade = "⭐⭐⭐ 优秀因子"
    elif ic_mean > 0.03 and icir > 0.3:
        grade = "⭐⭐ 良好因子"
    elif ic_mean > 0.02:
        grade = "⭐ 一般因子"
    else:
        grade = "❌ 因子较弱"
    print(f"\n    综合评级: {grade}")

    # 5. 与子因子IC对比
    print("\n  🔄 复合因子 vs 子因子 IC对比:")
    print("  " + "-" * 55)
    print(f"    {'因子':<14s}  {'IC Mean':>8s}  {'ICIR':>8s}  {'IC>0%':>6s}")
    print(f"    {'─'*14}  {'─'*8}  {'─'*8}  {'─'*6}")

    # 复合因子
    print(f"    {'★ 复合因子':<14s}  {s['IC Mean']:+.4f}  {s['ICIR']:+.4f}  {s['IC>0 占比']:.1%}")

    # 各子因子
    for cfg in factor_configs:
        key = cfg["key"]
        sign = cfg.get("sign", 1)
        info = FACTOR_REGISTRY[key]
        raw_factor = info["func"](df)
        if sign == -1:
            raw_factor = -raw_factor
        sub_ic = calc_ic_series(raw_factor, forward_returns)
        if len(sub_ic) > 0:
            sub_s = ic_summary(sub_ic)
            name = info["name"]
            if sign == -1:
                name = f"−{name}"
            print(f"    {name:<14s}  {sub_s['IC Mean']:+.4f}  {sub_s['ICIR']:+.4f}  {sub_s['IC>0 占比']:.1%}")

    # 6. 分组回测
    print(f"\n  📊 分{N_GROUPS}组回测 (每{IC_LAG}日调仓)")
    print("  " + "-" * 50)
    group_ret = group_backtest(composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
    g_summary = group_summary(group_ret, n_groups=N_GROUPS, freq=IC_LAG)
    print(g_summary.to_string())

    # 各组年化收益柱状图
    print("\n  📊 各组年化收益:")
    labels = [f"G{i}" for i in range(1, N_GROUPS + 1)] + ["L-S"]
    annual_rets = g_summary["年化收益"].values
    max_val = max(abs(v) for v in annual_rets) if len(annual_rets) > 0 else 1
    if max_val == 0:
        max_val = 1
    for label, val in zip(labels, annual_rets):
        bar_len = int(abs(val) / max_val * 40)
        if val >= 0:
            bar = "█" * bar_len
            print(f"    {label:>4s} │{bar} {val:.4f}")
        else:
            bar = "█" * bar_len
            padding = 40 - bar_len
            print(f"    {label:>4s} {' ' * padding}{bar}│ {val:.4f}")

    # 多空净值
    if "long_short" in group_ret.columns:
        ls_cumret = (1 + group_ret["long_short"]).cumprod()
        cum_nav = float(ls_cumret.iloc[-1])
        max_dd = float(((ls_cumret / ls_cumret.expanding().max()) - 1).min())
        print(f"\n    多空累计净值: {cum_nav:.4f}")
        print(f"    多空最大回撤: {max_dd:.2%}")

    # 7. 因子衰减
    print("\n  📉 因子衰减 (IC vs 持有天数)")
    print("  " + "-" * 50)
    decay = ic_decay(composite, close_df, max_lag=10)
    for lag, ic_val in decay.items():
        bar_len = int(abs(ic_val) / 0.1 * 20)
        bar_len = min(bar_len, 30)
        direction = "+" if ic_val >= 0 else "-"
        bar = "█" * bar_len
        print(f"    {lag:>2d}日  {direction}{bar} {ic_val:.4f}")

    # 8. Walk Forward
    print(f"\n{'='*70}")
    print(f"  📊 {model_name} - Walk Forward 测试")
    print(f"{'='*70}")

    all_dates = sorted(df["trade_date"].unique())
    windows = generate_walk_forward_windows(all_dates, train_months=6, test_months=3, step_months=3)
    wf_results, wf_summary = walk_forward_single_factor(
        model_name, composite, forward_returns, close_df, windows, n_groups=N_GROUPS,
    )

    # WF详细结果
    print(f"\n    窗口  训练期                测试期                   训练IC     测试IC      多空收益    方向一致")
    print(f"  {'─'*80}")
    for r in wf_results:
        dir_mark = "✅" if r["direction_consistent"] else "❌"
        print(f"    {r['window']:>2d}  {r['train_period']}  "
              f"{r['test_period']}  "
              f"{r['train_ic']:+.4f}  {r['test_ic']:+.4f}  "
              f"{r['test_ls_return']:+.4f}    {dir_mark}")

    # WF汇总
    print(f"\n  📋 Walk Forward 汇总")
    print("  " + "-" * 50)
    print(f"    滚动窗口数:          {wf_summary['n_windows']}")
    print(f"    方向一致率:          {wf_summary['direction_consistency']:.1%}")
    print(f"    样本外IC均值:        {wf_summary['oos_ic_mean']:+.4f}")
    print(f"    样本外ICIR:          {wf_summary['oos_icir']:+.3f}")
    print(f"    样本外IC>0占比:      {wf_summary['oos_ic_positive_ratio']:.1%}")
    print(f"    平均|IC| (早期):     {wf_summary['early_abs_ic']:.4f}")
    print(f"    平均|IC| (近期):     {wf_summary['recent_abs_ic']:.4f}")
    print(f"    IC趋势斜率:          {wf_summary['ic_trend_slope']:+.4f} (p={wf_summary['ic_trend_pval']:.3f})")
    print(f"    多空收益胜率:        {wf_summary['ls_win_rate']:.1%}")
    print(f"    因子生命周期:        {wf_summary['lifecycle_status']}")

    # OOS IC时序图
    print(f"\n  📉 样本外IC时序:")
    max_abs = max(abs(r["test_ic"]) for r in wf_results) if wf_results else 0.1
    if max_abs == 0:
        max_abs = 0.1
    for r in wf_results:
        bar_len = int(abs(r["test_ic"]) / max_abs * 25)
        dir_mark = "✅" if r["direction_consistent"] else "❌"
        if r["test_ic"] >= 0:
            bar = " " * 25 + "│" + "█" * bar_len
        else:
            pad = 25 - bar_len
            bar = " " * pad + "█" * bar_len + "│"
        print(f"    {r['test_period']} {bar} {r['test_ic']:+.4f} {dir_mark}")

    return {
        "ic_summary": s,
        "group_summary": g_summary,
        "walk_forward": wf_results,
        "walk_forward_summary": wf_summary,
        "composite_factor": composite,
    }


if __name__ == "__main__":
    from data_loader import get_data

    print("📦 加载数据...")
    df = get_data()
    print(f"   数据量: {len(df):,} 条 | 股票数: {df['ts_code'].nunique()}")

    # 多因子配置: VROC12取反 + 反转效应 + 动量取反
    factor_configs = [
        {"key": "vroc_12", "sign": -1, "weight": 1.0},       # VROC12取反
        {"key": "sector_relative", "sign": 1, "weight": 1.0}, # 反转效应
        {"key": "momentum", "sign": -1, "weight": 1.0},       # 动量取反
    ]

    result = evaluate_composite(df, factor_configs, model_name="−VROC12 + 反转效应 + −动量")
