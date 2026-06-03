"""
动态多因子模型
===============
滚动窗口选因子 + ICIR加权合成，严格无未来数据偏差

核心思路:
  1. 在每个调仓日，用过去 lookback 天的 IC 序列评估所有因子
  2. 按 |ICIR| 排名选出 top_n 个有效因子 (|ICIR| > min_icir)
  3. 按 ICIR 绝对值加权合成复合因子（自动处理因子方向）
  4. 用复合因子做截面排序，计算多空收益

相对于旧 regime_factor.py 的改进:
  - 不做市场状态判断（regime 太noisy）
  - 直接用 ICIR 选因子 + 加权，更稳健
  - 支持更丰富的分析指标（年度拆分、回撤、Sharpe）
"""

import numpy as np
import pandas as pd
from scipy import stats
from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import calc_ic_series, compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG, N_GROUPS


def evaluate_factor_rolling(factor_df, returns_df, end_idx, lookback, all_dates):
    """
    在 [end_idx - lookback, end_idx - IC_LAG) 窗口内评估单因子IC
    排除最后 IC_LAG 天，因为这些天的 forward_returns 会用到未来数据
    返回: ic_mean, ic_std, icir, n_obs
    """
    start_idx = max(0, end_idx - lookback)
    # 排除最后 IC_LAG 天以避免前视偏差
    safe_end = max(start_idx, end_idx - IC_LAG)
    window_dates = all_dates[start_idx:safe_end]

    common_stocks = factor_df.columns.intersection(returns_df.columns)
    ic_values = []

    for date in window_dates:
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

    if len(ic_values) < 10:
        return 0.0, 1.0, 0.0, len(ic_values)

    ic_mean = np.mean(ic_values)
    ic_std = np.std(ic_values)
    icir = ic_mean / ic_std if ic_std > 0 else 0.0
    return ic_mean, ic_std, icir, len(ic_values)


def build_dynamic_composite(df, factors_dict, forward_returns,
                            lookback=60, reselect_freq=20, top_n=5,
                            min_icir=0.3):
    """
    构建动态多因子复合因子

    参数:
        df: 原始市场数据
        factors_dict: {key: factor_df} 所有候选因子
        forward_returns: 未来收益面板
        lookback: 回看窗口 (交易日)
        reselect_freq: 每隔多少天重新选因子
        top_n: 最多选几个因子
        min_icir: 最低ICIR阈值

    返回:
        composite_df: 动态复合因子面板
        selection_log: 每次选因子的记录
    """
    all_dates = sorted(forward_returns.index)
    n_dates = len(all_dates)

    # 预计算所有因子的Z-score
    normed_factors = {}
    for key, fdf in factors_dict.items():
        normed_factors[key] = zscore_cross_section(fdf)

    # 获取所有股票列
    all_stocks = set()
    for fdf in normed_factors.values():
        all_stocks.update(fdf.columns)
    all_stocks = sorted(all_stocks)

    composite_values = {}
    selection_log = []
    current_selection = None  # (keys, weights, signs)

    for i in range(lookback, n_dates):
        date = all_dates[i]

        # 每 reselect_freq 天重新选因子
        if current_selection is None or (i - lookback) % reselect_freq == 0:
            # 评估所有因子
            factor_scores = []
            for key, fdf in factors_dict.items():
                ic_mean, ic_std, icir, n_obs = evaluate_factor_rolling(
                    fdf, forward_returns, i, lookback, all_dates
                )
                if n_obs >= 10 and abs(icir) >= min_icir:
                    factor_scores.append({
                        "key": key,
                        "ic_mean": ic_mean,
                        "icir": icir,
                        "abs_icir": abs(icir),
                        "sign": 1 if icir > 0 else -1,
                    })

            # 按 |ICIR| 排序，取 top_n
            factor_scores.sort(key=lambda x: x["abs_icir"], reverse=True)
            selected = factor_scores[:top_n]

            if len(selected) > 0:
                total_weight = sum(s["abs_icir"] for s in selected)
                current_selection = {
                    "keys": [s["key"] for s in selected],
                    "weights": {s["key"]: s["abs_icir"] / total_weight for s in selected},
                    "signs": {s["key"]: s["sign"] for s in selected},
                }
                selection_log.append({
                    "date": date,
                    "n_factors": len(selected),
                    "factors": [(s["key"], s["sign"], s["icir"]) for s in selected],
                })
            else:
                current_selection = None

        if current_selection is None:
            continue

        # 合成当天的复合因子
        composite_row = pd.Series(0.0, index=all_stocks)
        valid_mask = pd.Series(False, index=all_stocks)

        for key in current_selection["keys"]:
            nf = normed_factors[key]
            if date not in nf.index:
                continue
            vals = nf.loc[date].reindex(all_stocks)
            sign = current_selection["signs"][key]
            weight = current_selection["weights"][key]
            not_nan = vals.notna()
            composite_row[not_nan] += vals[not_nan] * sign * weight
            valid_mask = valid_mask | not_nan

        composite_row[~valid_mask] = np.nan
        composite_values[date] = composite_row

    composite_df = pd.DataFrame(composite_values).T
    composite_df.index.name = "trade_date"

    return composite_df, selection_log


def calc_long_short_returns(composite_df, forward_returns, n_groups=5, rebalance_freq=1):
    """计算多空组合收益序列（按调仓频率采样避免重叠）"""
    common_dates = sorted(composite_df.index.intersection(forward_returns.index))
    if rebalance_freq > 1:
        common_dates = common_dates[::rebalance_freq]
    common_stocks = composite_df.columns.intersection(forward_returns.columns)

    ls_returns = []
    group_returns = {g: [] for g in range(1, n_groups + 1)}
    valid_dates = []

    for date in common_dates:
        f = composite_df.loc[date, common_stocks].dropna()
        r = forward_returns.loc[date, common_stocks].dropna()
        common = f.index.intersection(r.index)
        if len(common) < n_groups * 5:
            continue

        ranks = f[common].rank(pct=True)
        # G1=最低, GN=最高
        for g in range(1, n_groups + 1):
            lower = (g - 1) / n_groups
            upper = g / n_groups
            if g == 1:
                mask = (ranks >= 0) & (ranks <= upper)
            else:
                mask = (ranks > lower) & (ranks <= upper)
            group_returns[g].append(r[common][mask].mean())

        ls_returns.append(group_returns[n_groups][-1] - group_returns[1][-1])
        valid_dates.append(date)

    ls_series = pd.Series(ls_returns, index=valid_dates, name="long_short")
    group_df = pd.DataFrame({f"G{g}": group_returns[g] for g in range(1, n_groups + 1)},
                            index=valid_dates)
    group_df["long_short"] = ls_series

    return group_df


def calc_annual_metrics(nav_series, freq=5):
    """计算年度拆分指标"""
    nav_series.index = pd.to_datetime(nav_series.index, format="%Y%m%d")
    years = sorted(nav_series.index.year.unique())

    results = []
    for year in years:
        mask = nav_series.index.year == year
        year_nav = nav_series[mask]
        if len(year_nav) < 10:
            continue

        # 年收益
        total_ret = float(year_nav.iloc[-1] / year_nav.iloc[0] - 1)

        # 回撤
        running_max = year_nav.expanding().max()
        drawdowns = (year_nav - running_max) / running_max
        max_dd = float(drawdowns.min())

        # Sharpe (假设5日调仓频率)
        period_returns = year_nav.pct_change().dropna()
        if len(period_returns) > 2 and period_returns.std() > 0:
            periods_per_year = 252 / freq
            sharpe = float(period_returns.mean() / period_returns.std() * np.sqrt(periods_per_year))
        else:
            sharpe = 0.0

        results.append({
            "年份": year,
            "收益率": total_ret,
            "最大回撤": max_dd,
            "Sharpe": sharpe,
            "交易天数": len(year_nav),
        })

    return pd.DataFrame(results)


def calc_overall_metrics(nav_series, freq=5):
    """计算整体指标"""
    nav_series.index = pd.to_datetime(nav_series.index, format="%Y%m%d")
    total_ret = float(nav_series.iloc[-1] / nav_series.iloc[0] - 1)

    n_years = (nav_series.index[-1] - nav_series.index[0]).days / 365.25
    annual_ret = (1 + total_ret) ** (1 / n_years) - 1 if n_years > 0 else 0

    running_max = nav_series.expanding().max()
    drawdowns = (nav_series - running_max) / running_max
    max_dd = float(drawdowns.min())

    period_returns = nav_series.pct_change().dropna()
    if len(period_returns) > 2 and period_returns.std() > 0:
        periods_per_year = 252 / freq
        sharpe = float(period_returns.mean() / period_returns.std() * np.sqrt(periods_per_year))
    else:
        sharpe = 0.0

    # Calmar
    calmar = annual_ret / abs(max_dd) if max_dd != 0 else 0

    return {
        "累计收益": total_ret,
        "年化收益": annual_ret,
        "最大回撤": max_dd,
        "Sharpe": sharpe,
        "Calmar": calmar,
        "总天数": len(nav_series),
    }


def run_dynamic_model(df, lookback=60, reselect_freq=20, top_n=5, min_icir=0.3,
                      candidate_keys=None, precomputed=None):
    """
    运行动态多因子模型完整流程

    参数:
        df: 原始市场数据
        lookback: 回看窗口 (交易日)
        reselect_freq: 选因子频率 (交易日)
        top_n: 最多选几个因子
        min_icir: 最低ICIR阈值
        candidate_keys: 候选因子key列表, None=全部
    """
    print(f"\n{'='*70}")
    print(f"  🧬 动态多因子模型")
    print(f"{'='*70}")
    print(f"  参数: lookback={lookback}天, reselect={reselect_freq}天, "
          f"top_n={top_n}, min_icir={min_icir}")

    # 1. 计算所有候选因子
    print("\n  📊 第1步: 计算候选因子...")
    if precomputed:
        all_factors = precomputed["factors"]
        forward_returns = precomputed["forward_returns"]
        print(f"    使用预计算数据 (跳过重复计算)")
    else:
        all_factors = compute_all_factors(df)
        forward_returns = compute_forward_returns(df, periods=IC_LAG)

    if candidate_keys:
        factors_dict = {k: v for k, v in all_factors.items() if k in candidate_keys}
        print(f"    已选择 {len(factors_dict)}/{len(all_factors)} 个候选因子")
    else:
        factors_dict = all_factors
    print(f"    候选因子: {list(factors_dict.keys())}")

    # 2. 计算未来收益 (已在上面处理)
    print(f"\n  📊 第2步: 未来{IC_LAG}日收益: {len(forward_returns)}天 × {len(forward_returns.columns)}股票")

    # 3. 构建动态复合因子
    print(f"\n  📊 第3步: 构建动态复合因子 (lookback={lookback}天)...")
    composite, selection_log = build_dynamic_composite(
        df, factors_dict, forward_returns,
        lookback=lookback, reselect_freq=reselect_freq,
        top_n=top_n, min_icir=min_icir,
    )
    print(f"    复合因子: {len(composite)}天 × {composite.notna().any().sum()}股票")
    print(f"    因子调整次数: {len(selection_log)}")

    # 4. 因子选择记录
    print(f"\n  📋 因子选择记录 (共{len(selection_log)}次):")
    print(f"  {'─'*75}")
    print(f"    {'日期':>10s}  {'N':>2s}  因子组合")
    print(f"  {'─'*75}")
    for log in selection_log:
        factors_str = ", ".join(
            f"{FACTOR_REGISTRY[k]['name']}({'+'if s>0 else '−'}{abs(icir):.2f})"
            for k, s, icir in log["factors"]
        )
        print(f"    {log['date']:>10s}  {log['n_factors']:>2d}  {factors_str}")

    # 5. 因子使用频率统计
    print(f"\n  📊 因子入选频率:")
    print(f"  {'─'*50}")
    factor_counts = {}
    for log in selection_log:
        for k, s, icir in log["factors"]:
            if k not in factor_counts:
                factor_counts[k] = {"count": 0, "as_positive": 0, "as_negative": 0}
            factor_counts[k]["count"] += 1
            if s > 0:
                factor_counts[k]["as_positive"] += 1
            else:
                factor_counts[k]["as_negative"] += 1

    total_periods = len(selection_log)
    sorted_counts = sorted(factor_counts.items(), key=lambda x: x[1]["count"], reverse=True)
    for key, info in sorted_counts:
        name = FACTOR_REGISTRY[key]["name"]
        pct = info["count"] / total_periods * 100
        bar = "█" * int(pct / 2)
        print(f"    {name:<14s} {info['count']:>3d}次 ({pct:5.1f}%) "
              f"[+{info['as_positive']} / −{info['as_negative']}] {bar}")

    # 6. IC分析
    print(f"\n  📈 复合因子IC分析:")
    print(f"  {'─'*50}")
    ic = calc_ic_series(composite, forward_returns, method="rank")
    if len(ic) > 0:
        ic_mean = ic.mean()
        ic_std = ic.std()
        icir = ic_mean / ic_std if ic_std > 0 else 0
        ic_pos = (ic > 0).mean()
        print(f"    IC Mean:     {ic_mean:+.4f}")
        print(f"    IC Std:      {ic_std:.4f}")
        print(f"    ICIR:        {icir:+.4f}")
        print(f"    IC>0 占比:   {ic_pos:.1%}")
        print(f"    |IC| 均值:   {ic.abs().mean():.4f}")
    else:
        print("    ⚠️  IC 无法计算")
        return None

    # 7. 分组回测 & 多空收益
    print(f"\n  📊 分{N_GROUPS}组回测 (每{IC_LAG}日调仓):")
    print(f"  {'─'*50}")
    group_df = calc_long_short_returns(composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)

    # 各组年化
    for g in range(1, N_GROUPS + 1):
        col = f"G{g}"
        cum = (1 + group_df[col]).cumprod()
        total_ret = float(cum.iloc[-1] - 1)
        n_years = len(cum) * IC_LAG / 252
        ann_ret = (1 + total_ret) ** (1 / n_years) - 1 if n_years > 0 else 0
        print(f"    G{g}: 累计{total_ret:+.2%}  年化{ann_ret:+.2%}")

    ls_cum = (1 + group_df["long_short"]).cumprod()
    ls_total = float(ls_cum.iloc[-1] - 1)
    ls_years = len(ls_cum) * IC_LAG / 252
    ls_ann = (1 + ls_total) ** (1 / ls_years) - 1 if ls_years > 0 else 0
    print(f"    L-S: 累计{ls_total:+.2%}  年化{ls_ann:+.2%}")

    # 8. 多空净值曲线 & 整体指标
    nav = ls_cum.copy()
    nav.index = pd.to_datetime(nav.index, format="%Y%m%d")

    overall = calc_overall_metrics(ls_cum, freq=IC_LAG)
    print(f"\n  📊 多空组合整体表现:")
    print(f"  {'─'*50}")
    print(f"    累计收益:    {overall['累计收益']:+.2%}")
    print(f"    年化收益:    {overall['年化收益']:+.2%}")
    print(f"    最大回撤:    {overall['最大回撤']:.2%}")
    print(f"    Sharpe:      {overall['Sharpe']:.3f}")
    print(f"    Calmar:      {overall['Calmar']:.3f}")

    # 9. 年度拆分
    annual = calc_annual_metrics(ls_cum, freq=IC_LAG)
    print(f"\n  📊 年度拆分:")
    print(f"  {'─'*65}")
    print(f"    {'年份':>6s}  {'收益率':>10s}  {'最大回撤':>10s}  {'Sharpe':>8s}  {'交易天数':>8s}")
    print(f"  {'─'*65}")
    for _, row in annual.iterrows():
        ret_str = f"{row['收益率']:+.2%}"
        dd_str = f"{row['最大回撤']:.2%}"
        print(f"    {int(row['年份']):>6d}  {ret_str:>10s}  {dd_str:>10s}  {row['Sharpe']:>8.3f}  {int(row['交易天数']):>8d}")

    # 10. 多空净值ASCII图
    print(f"\n  📈 多空累计净值:")
    print(f"  {'─'*60}")
    # 按季度采样
    nav_quarterly = nav.resample("QE").last().dropna()
    if len(nav_quarterly) > 0:
        min_v = float(nav_quarterly.min())
        max_v = float(nav_quarterly.max())
        rng = max_v - min_v if max_v > min_v else 1
        for dt, val in nav_quarterly.items():
            bar_len = int((val - min_v) / rng * 40)
            bar = "█" * max(bar_len, 1)
            q_label = f"{dt.year}-Q{dt.quarter}" if hasattr(dt, 'quarter') else dt.strftime('%Y-%m')
        print(f"    {q_label} │{bar} {val:.3f}")

    # 11. 与静态模型对比 (如果可能)
    print(f"\n{'='*70}")
    print(f"  📊 与静态三因子模型对比")
    print(f"{'='*70}")
    static_configs = [
        {"key": "vroc_12", "sign": -1, "weight": 1.0},
        {"key": "sector_relative", "sign": 1, "weight": 1.0},
        {"key": "momentum", "sign": -1, "weight": 1.0},
    ]
    # 检查所有key都在因子库中
    if all(cfg["key"] in factors_dict for cfg in static_configs):
        from multi_factor import build_composite_factor
        static_composite, _ = build_composite_factor(df, static_configs)

        static_group = calc_long_short_returns(static_composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        static_nav = (1 + static_group["long_short"]).cumprod()
        static_overall = calc_overall_metrics(static_nav, freq=IC_LAG)

        static_ic = calc_ic_series(static_composite, forward_returns, method="rank")
        static_icir = static_ic.mean() / static_ic.std() if len(static_ic) > 0 and static_ic.std() > 0 else 0

        print(f"\n    {'指标':<14s}  {'动态模型':>12s}  {'静态三因子':>12s}  {'差异':>10s}")
        print(f"  {'─'*55}")
        metrics = [
            ("IC Mean", ic_mean, static_ic.mean() if len(static_ic) > 0 else 0),
            ("ICIR", icir, static_icir),
            ("年化收益", overall['年化收益'], static_overall['年化收益']),
            ("最大回撤", overall['最大回撤'], static_overall['最大回撤']),
            ("Sharpe", overall['Sharpe'], static_overall['Sharpe']),
            ("Calmar", overall['Calmar'], static_overall['Calmar']),
        ]
        for name, dyn, sta in metrics:
            diff = dyn - sta
            if "收益" in name or "IC" in name or "Sharpe" in name or "Calmar" in name:
                better = "✅" if diff > 0 else "❌"
            else:  # 回撤 — 越小(负值越大)越好
                better = "✅" if diff > 0 else "❌"
            print(f"    {name:<14s}  {dyn:>+12.4f}  {sta:>+12.4f}  {diff:>+8.4f} {better}")
    else:
        print("    (静态模型因子不在候选范围内，跳过对比)")

    return {
        "composite": composite,
        "selection_log": selection_log,
        "group_returns": group_df,
        "nav": nav,
        "overall": overall,
        "annual": annual,
        "ic_mean": ic_mean,
        "icir": icir,
    }


if __name__ == "__main__":
    from data_loader import get_data
    from factor_analysis import compute_forward_returns

    print("📦 加载数据...")
    df = get_data()
    print(f"   数据量: {len(df):,} 条 | 股票数: {df['ts_code'].nunique()}")

    # 精简后的10因子候选池
    candidates = [
        "turnover",         # 换手率(反向) ICIR=1.178
        "sector_relative",  # 反转效应 ICIR=0.667
        "momentum",         # 动量 ICIR=-0.545
        "vroc_12",          # VROC12 ICIR=-1.223
        "rsi",              # RSI超卖 ICIR=0.591
        "pv_divergence",    # 量价背离 ICIR=0.672
        "amihud",           # 非流动性 ICIR=0.528
        "realized_skew",    # 负偏度 ICIR=1.393
        "updown_vol",       # 下行风险 ICIR=-0.973
        "small_cap",        # 小市值 ICIR=0.326
    ]

    # 预计算因子和收益（避免重复计算）
    print("\n📊 预计算所有因子...")
    all_factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)
    precomputed = {"factors": all_factors, "forward_returns": forward_returns}

    # 参数组合对比
    configs = [
        {"name": "标准(top5,icir≥0.3,120d)", "lookback": 120, "top_n": 5, "min_icir": 0.3},
        {"name": "集中(top3,icir≥0.4,120d)", "lookback": 120, "top_n": 3, "min_icir": 0.4},
    ]

    results_all = {}
    for cfg in configs:
        print(f"\n\n{'#'*70}")
        print(f"  配置: {cfg['name']}")
        print(f"{'#'*70}")
        r = run_dynamic_model(
            df,
            lookback=cfg["lookback"],
            reselect_freq=20,
            top_n=cfg["top_n"],
            min_icir=cfg["min_icir"],
            candidate_keys=candidates,
            precomputed=precomputed,
        )
        if r:
            results_all[cfg["name"]] = r

    # 汇总对比
    print(f"\n\n{'='*70}")
    print(f"  📊 参数组合对比汇总")
    print(f"{'='*70}")
    print(f"  {'配置':<24s}  {'IC':>7s}  {'ICIR':>7s}  {'年化':>8s}  {'回撤':>8s}  {'Sharpe':>7s}")
    print(f"  {'─'*70}")
    for name, r in results_all.items():
        o = r["overall"]
        print(f"  {name:<24s}  {r['ic_mean']:+.4f}  {r['icir']:+.4f}  "
              f"{o['年化收益']:+.2%}  {o['最大回撤']:.2%}  {o['Sharpe']:+.3f}")
