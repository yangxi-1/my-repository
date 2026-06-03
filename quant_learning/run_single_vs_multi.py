"""
单因子 vs 多因子模型对比
========================
对比所有10个单因子和已测试的多因子组合
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from scipy import stats

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section, build_composite_factor
from config import N_GROUPS, IC_LAG


def run():
    from data_loader import get_data

    print("=" * 100)
    print("  单因子 vs 多因子模型全面对比 (2022-2026)")
    print("=" * 100)

    # --- 数据 ---
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # --- 因子 ---
    print("\n[2] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    ppy = 252 / IC_LAG  # periods per year

    # ============================================================
    # Part 1: 所有单因子测试
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  Part 1: 单因子效果 (共{len(factors)}个)")
    print(f"{'=' * 100}")

    results = []

    for fname, fval in factors.items():
        info = FACTOR_REGISTRY[fname]
        ic = calc_ic_series(fval, forward_returns, method="rank")
        if len(ic) < 10:
            continue

        s = ic_summary(ic)
        ic_mean = s["IC Mean"]
        icir = s["ICIR"]

        # 分组回测
        gr = group_backtest(fval, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        ls = gr["long_short"]
        nav = (1 + ls).cumprod()
        cum = float(nav.iloc[-1]) - 1
        dd = float((nav / nav.expanding().max() - 1).min())
        ann_ret = ls.mean() * ppy
        ann_vol = ls.std() * np.sqrt(ppy)
        sharpe = ann_ret / ann_vol if ann_vol > 0 else 0

        # 取反版本
        fval_neg = -fval
        ic_neg = calc_ic_series(fval_neg, forward_returns, method="rank")
        s_neg = ic_summary(ic_neg) if len(ic_neg) > 0 else {}
        gr_neg = group_backtest(fval_neg, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        ls_neg = gr_neg["long_short"]
        nav_neg = (1 + ls_neg).cumprod()
        cum_neg = float(nav_neg.iloc[-1]) - 1
        dd_neg = float((nav_neg / nav_neg.expanding().max() - 1).min())
        ann_ret_neg = ls_neg.mean() * ppy
        ann_vol_neg = ls_neg.std() * np.sqrt(ppy)
        sharpe_neg = ann_ret_neg / ann_vol_neg if ann_vol_neg > 0 else 0

        # 年度收益 (原始方向)
        yearly = {}
        for year in sorted(gr.index.year.unique()):
            yr_ls = gr.loc[gr.index.year == year, "long_short"]
            yearly[year] = (1 + yr_ls).prod() - 1

        yearly_neg = {}
        for year in sorted(gr_neg.index.year.unique()):
            yr_ls = gr_neg.loc[gr_neg.index.year == year, "long_short"]
            yearly_neg[year] = (1 + yr_ls).prod() - 1

        # 选择更优方向
        better_neg = sharpe_neg > sharpe
        best_sign = -1 if better_neg else 1
        best_name = f"neg_{info['name']}" if better_neg else info["name"]

        results.append({
            "key": fname,
            "name": info["name"],
            "best_name": best_name,
            "best_sign": best_sign,
            # 原始方向
            "ic_mean": ic_mean,
            "icir": icir,
            "cum": cum,
            "ann_ret": ann_ret,
            "sharpe": sharpe,
            "dd": dd,
            "yearly": yearly,
            # 取反方向
            "ic_mean_neg": s_neg.get("IC Mean", 0),
            "icir_neg": s_neg.get("ICIR", 0),
            "cum_neg": cum_neg,
            "ann_ret_neg": ann_ret_neg,
            "sharpe_neg": sharpe_neg,
            "dd_neg": dd_neg,
            "yearly_neg": yearly_neg,
            # 最优方向的指标
            "best_ic": s_neg.get("IC Mean", 0) if better_neg else ic_mean,
            "best_icir": s_neg.get("ICIR", 0) if better_neg else icir,
            "best_cum": cum_neg if better_neg else cum,
            "best_sharpe": sharpe_neg if better_neg else sharpe,
            "best_dd": dd_neg if better_neg else dd,
            "best_yearly": yearly_neg if better_neg else yearly,
        })

    # 按最优夏普排序
    results.sort(key=lambda x: x["best_sharpe"], reverse=True)

    # 打印排行榜
    years = sorted(results[0]["yearly"].keys())
    print(f"\n  单因子排行榜 (按最优方向夏普排序):")
    header = f"  {'排名':>4s}  {'因子(最优方向)':<18s}  {'IC':>6s}  {'ICIR':>6s}  {'累计':>8s}  {'年化':>7s}  {'夏普':>5s}  {'回撤':>7s}"
    for y in years:
        header += f"  {y:>6d}"
    print(header)
    print("  " + "-" * (85 + 8 * len(years)))

    for rank, r in enumerate(results, 1):
        row = (f"  {rank:>4d}  {r['best_name']:<18s}  {r['best_ic']:>+5.3f}  {r['best_icir']:>+5.2f}"
               f"  {r['best_cum']:>+7.1%}  {r['best_sharpe']*100:>+5.0f}bp  {r['best_sharpe']:>+4.2f}"
               f"  {r['best_dd']:>+6.1%}")
        # 修正: 用ann_ret
        best_neg = r["best_sign"] == -1
        ann = r["ann_ret_neg"] if best_neg else r["ann_ret"]
        row = (f"  {rank:>4d}  {r['best_name']:<18s}  {r['best_ic']:>+5.3f}  {r['best_icir']:>+5.2f}"
               f"  {r['best_cum']:>+7.1%}  {ann:>+6.1%}  {r['best_sharpe']:>+5.2f}"
               f"  {r['best_dd']:>+6.1%}")
        for y in years:
            yr_ret = r["best_yearly"].get(y, 0)
            row += f"  {yr_ret:>+5.1%}"
        print(row)

    # ============================================================
    # Part 2: 多因子模型
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  Part 2: 多因子模型")
    print(f"{'=' * 100}")

    multi_configs = {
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
        "反转+neg动量+negVROC": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
        "反转+neg动量+neg下行": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
        ],
        "反转+neg动量+neg下行+negVROC": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
    }

    multi_results = []

    for mname, configs in multi_configs.items():
        comp, _ = build_composite_factor(df, configs)
        ic = calc_ic_series(comp, forward_returns, method="rank")
        if len(ic) < 10:
            continue
        s = ic_summary(ic)
        gr = group_backtest(comp, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        ls = gr["long_short"]
        nav = (1 + ls).cumprod()
        cum = float(nav.iloc[-1]) - 1
        dd = float((nav / nav.expanding().max() - 1).min())
        ann_ret = ls.mean() * ppy
        ann_vol = ls.std() * np.sqrt(ppy)
        sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
        calmar = ann_ret / abs(dd) if dd != 0 else 0

        yearly = {}
        for year in sorted(gr.index.year.unique()):
            yr_ls = gr.loc[gr.index.year == year, "long_short"]
            yearly[year] = (1 + yr_ls).prod() - 1

        multi_results.append({
            "name": mname,
            "n_factors": len(configs),
            "ic_mean": s["IC Mean"],
            "icir": s["ICIR"],
            "cum": cum,
            "ann_ret": ann_ret,
            "sharpe": sharpe,
            "dd": dd,
            "calmar": calmar,
            "yearly": yearly,
        })

    multi_results.sort(key=lambda x: x["sharpe"], reverse=True)

    header = f"  {'排名':>4s}  {'多因子组合':<28s}  {'N':>1s}  {'IC':>6s}  {'ICIR':>6s}  {'累计':>8s}  {'年化':>7s}  {'夏普':>5s}  {'回撤':>7s}  {'Calmar':>6s}"
    for y in years:
        header += f"  {y:>6d}"
    print(header)
    print("  " + "-" * (90 + 8 * len(years)))

    for rank, r in enumerate(multi_results, 1):
        row = (f"  {rank:>4d}  {r['name']:<28s}  {r['n_factors']:>1d}  {r['ic_mean']:>+5.3f}  {r['icir']:>+5.2f}"
               f"  {r['cum']:>+7.1%}  {r['ann_ret']:>+6.1%}  {r['sharpe']:>+5.2f}"
               f"  {r['dd']:>+6.1%}  {r['calmar']:>+5.2f}")
        for y in years:
            yr_ret = r["yearly"].get(y, 0)
            row += f"  {yr_ret:>+5.1%}"
        print(row)

    # ============================================================
    # Part 3: 综合对比
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  Part 3: 单因子 vs 多因子 总排名 (按夏普)")
    print(f"{'=' * 100}")

    all_ranked = []
    for r in results:
        all_ranked.append({
            "name": f"[单] {r['best_name']}",
            "type": "单因子",
            "ic_mean": r["best_ic"],
            "icir": r["best_icir"],
            "cum": r["best_cum"],
            "ann_ret": r["ann_ret_neg"] if r["best_sign"] == -1 else r["ann_ret"],
            "sharpe": r["best_sharpe"],
            "dd": r["best_dd"],
            "yearly": r["best_yearly"],
        })
    for r in multi_results:
        all_ranked.append({
            "name": f"[多{r['n_factors']}] {r['name']}",
            "type": "多因子",
            "ic_mean": r["ic_mean"],
            "icir": r["icir"],
            "cum": r["cum"],
            "ann_ret": r["ann_ret"],
            "sharpe": r["sharpe"],
            "dd": r["dd"],
            "yearly": r["yearly"],
        })

    all_ranked.sort(key=lambda x: x["sharpe"], reverse=True)

    header = f"  {'#':>3s}  {'模型':<36s}  {'IC':>6s}  {'ICIR':>6s}  {'累计':>8s}  {'年化':>7s}  {'夏普':>5s}  {'回撤':>7s}"
    for y in years:
        header += f"  {y:>6d}"
    print(header)
    print("  " + "-" * (85 + 8 * len(years)))

    for rank, r in enumerate(all_ranked, 1):
        marker = " ★" if r["type"] == "多因子" else ""
        row = (f"  {rank:>3d}  {r['name']:<36s}  {r['ic_mean']:>+5.3f}  {r['icir']:>+5.2f}"
               f"  {r['cum']:>+7.1%}  {r['ann_ret']:>+6.1%}  {r['sharpe']:>+5.2f}"
               f"  {r['dd']:>+6.1%}")
        for y in years:
            yr_ret = r["yearly"].get(y, 0)
            row += f"  {yr_ret:>+5.1%}"
        print(row + marker)

    # ============================================================
    # Part 4: 分析总结
    # ============================================================
    print(f"\n{'=' * 100}")
    print(f"  分析总结")
    print(f"{'=' * 100}")

    best_single = max(results, key=lambda x: x["best_sharpe"])
    best_multi = max(multi_results, key=lambda x: x["sharpe"])

    print(f"\n  最佳单因子: {best_single['best_name']}")
    print(f"    夏普={best_single['best_sharpe']:.2f}  累计={best_single['best_cum']:.1%}  回撤={best_single['best_dd']:.1%}")

    print(f"\n  最佳多因子: {best_multi['name']}")
    print(f"    夏普={best_multi['sharpe']:.2f}  累计={best_multi['cum']:.1%}  回撤={best_multi['dd']:.1%}")

    # 多因子相对单因子的改善
    print(f"\n  多因子 vs 最佳单因子:")
    print(f"    夏普: {best_multi['sharpe']:.2f} vs {best_single['best_sharpe']:.2f} ({best_multi['sharpe']-best_single['best_sharpe']:+.2f})")
    print(f"    累计: {best_multi['cum']:.1%} vs {best_single['best_cum']:.1%} ({best_multi['cum']-best_single['best_cum']:+.1%})")
    print(f"    回撤: {best_multi['dd']:.1%} vs {best_single['best_dd']:.1%} ({best_multi['dd']-best_single['best_dd']:+.1%})")

    # 年度一致性: 多因子是否每年都稳定
    multi_win_years = sum(1 for y in years
                          if best_multi["yearly"].get(y, 0) > best_single["best_yearly"].get(y, 0))
    print(f"    年度胜率: 多因子在{multi_win_years}/{len(years)}年优于最佳单因子")

    print(f"\n{'=' * 100}")


if __name__ == "__main__":
    run()
