"""
因子有效性测试 (不含相关性分析)
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
import pandas as pd

from data_loader import get_data
from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    ic_decay, compute_forward_returns,
)
from config import N_GROUPS, IC_LAG


def print_header(text, width=70):
    print("\n" + "=" * width)
    print(f"  {text}")
    print("=" * width)


def run():
    print_header("因子有效性测试")

    # 1. 数据
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    数据量: {len(df):,} 条 | 股票数: {df['ts_code'].nunique()} | "
          f"日期: {df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # 2. 计算因子
    print("\n[2] 计算因子...")
    factors = compute_all_factors(df)

    # 3. 未来收益
    print(f"\n[3] 计算未来 {IC_LAG} 日收益...")
    forward_returns = compute_forward_returns(df, periods=IC_LAG)
    close_df = df.pivot(index="trade_date", columns="ts_code", values="close")

    # 4. 逐因子分析
    print_header("因子评估")
    rankings = []

    for fname, fval in factors.items():
        info = FACTOR_REGISTRY[fname]
        print(f"\n  --- {info['name']} ({info['formula']}) [{info['category']}] ---")

        # IC
        ic = calc_ic_series(fval, forward_returns, method="rank")
        if len(ic) == 0:
            print("    IC 无法计算")
            continue

        s = ic_summary(ic)
        print(f"    IC Mean: {s['IC Mean']:+.4f}  |  ICIR: {s['ICIR']:+.4f}  |  "
              f"IC>0: {s['IC>0 占比']:.1%}  |  |IC|均值: {s['IC 绝对值均值']:.4f}")

        # 评级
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
        print(f"    评级: {grade}")

        # 分组回测
        group_ret = group_backtest(fval, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        g_summary = group_summary(group_ret, n_groups=N_GROUPS, freq=IC_LAG)

        # 各组年化收益
        ann_rets = g_summary["年化收益"]
        parts = [f"G{i}:{ann_rets.iloc[i-1]:+.2%}" for i in range(1, N_GROUPS+1)]
        parts.append(f"L-S:{ann_rets.iloc[-1]:+.2%}")
        print(f"    年化收益: {' | '.join(parts)}")

        # 多空净值 & 回撤
        if "long_short" in group_ret.columns:
            ls_nav = (1 + group_ret["long_short"]).cumprod()
            cum = float(ls_nav.iloc[-1])
            dd = float((ls_nav / ls_nav.expanding().max() - 1).min())
            sharpe = float(g_summary.loc["多空", "夏普比率"])
            print(f"    多空净值: {cum:.4f}  |  最大回撤: {dd:.2%}  |  夏普: {sharpe:.2f}")

        # IC衰减 (简略)
        decay = ic_decay(fval, close_df, max_lag=10)
        decay_str = "  ".join(f"{lag}d:{v:+.3f}" for lag, v in list(decay.items())[:5])
        print(f"    IC衰减: {decay_str} ...")

        rankings.append({
            "key": fname,
            "name": info["name"],
            "category": info["category"],
            "ic_mean": s["IC Mean"],
            "icir": s["ICIR"],
            "ic_pos": s["IC>0 占比"],
            "ls_annual": float(ann_rets.iloc[-1]),
            "ls_sharpe": float(g_summary.loc["多空", "夏普比率"]),
            "grade": grade,
        })

    # 5. 总排名
    print_header("因子排名 (按 |IC Mean| 降序)")
    rankings.sort(key=lambda x: abs(x["ic_mean"]), reverse=True)
    print(f"\n  {'#':>2s}  {'因子':<12s}  {'类别':<6s}  {'IC Mean':>8s}  {'ICIR':>7s}  "
          f"{'IC>0':>5s}  {'多空年化':>8s}  {'夏普':>5s}  {'评级':<8s}")
    print("  " + "-" * 80)
    for i, r in enumerate(rankings, 1):
        print(f"  {i:>2d}  {r['name']:<12s}  {r['category']:<6s}  {r['ic_mean']:+.4f}  "
              f"{r['icir']:+.3f}  {r['ic_pos']:.0%}  {r['ls_annual']:+.2%}  "
              f"{r['ls_sharpe']:>5.2f}  {r['grade']}")

    print("\n" + "=" * 70)
    print("  因子有效性测试完成")
    print("=" * 70)


if __name__ == "__main__":
    run()
