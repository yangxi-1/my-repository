"""
Alpha因子研究主程序
===================
运行完整的因子研究流程：
  数据获取 → 因子计算 → IC分析 → 分组回测 → 因子衰减 → 相关性分析 → 生成HTML报告

运行方式 (在 quant_learning 目录):
  uv run --with pandas --with numpy --with scipy --with pyarrow python main.py
  uv run --with pandas --with numpy --with scipy --with pyarrow python main.py --factor momentum
  uv run --with pandas --with numpy --with scipy --with pyarrow python main.py --list
"""

import sys
import numpy as np
import pandas as pd

from data_loader import get_data
from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series,
    ic_summary,
    group_backtest,
    group_summary,
    ic_decay,
    factor_correlation,
    compute_forward_returns,
)
from config import (
    N_GROUPS, IC_LAG, START_DATE, END_DATE, UNIVERSE, REBALANCE_FREQ,
    EXCLUDE_GEM, EXCLUDE_STAR, EXCLUDE_ST,
)
from report_generator import save_experiment, generate_html_report
from walk_forward import run_walk_forward_all


def print_header(text, width=70):
    print("\n" + "=" * width)
    print(f"  {text}")
    print("=" * width)


def print_ic_bar(value, width=30):
    """用文本柱状图展示IC值"""
    bar_len = int(abs(value) / 0.15 * width)
    bar_len = min(bar_len, width)
    if value >= 0:
        return " " * width + "│" + "█" * bar_len + f" {value:.4f}"
    else:
        padding = width - bar_len
        return " " * padding + "█" * bar_len + "│" + f" {value:.4f}"


def print_group_bar(values, labels, width=40):
    """分组收益柱状图"""
    max_val = max(abs(v) for v in values) if len(values) > 0 else 1
    if max_val == 0:
        max_val = 1

    for label, val in zip(labels, values):
        bar_len = int(abs(val) / max_val * width)
        if val >= 0:
            bar = "█" * bar_len
            print(f"  {label:>6s} │{bar} {val:.4f}")
        else:
            bar = "█" * bar_len
            padding = width - bar_len
            print(f"  {label:>6s} {' ' * padding}{bar}│ {val:.4f}")


def analyze_single_factor(factor_name, factor_values, forward_returns, close_df):
    """分析单个因子，打印结果并返回结构化数据"""
    info = FACTOR_REGISTRY[factor_name]
    print_header(f"📊 因子: {info['name']}  |  {info['formula']}  |  类别: {info['category']}")

    result = {}

    # --- IC 分析 ---
    print("\n  📈 IC 分析 (Rank IC)")
    print("  " + "-" * 50)

    ic = calc_ic_series(factor_values, forward_returns, method="rank")
    if len(ic) == 0:
        print("  ⚠️  IC 无法计算（数据不足）")
        return result

    summary = ic_summary(ic)
    result["ic_summary"] = summary

    for key, val in summary.items():
        if isinstance(val, float):
            print(f"    {key:<16s}: {val:.4f}")
        else:
            print(f"    {key:<16s}: {val}")

    # IC 质量评估
    ic_mean = abs(summary["IC Mean"])
    icir = abs(summary["ICIR"])
    if ic_mean > 0.05 and icir > 0.5:
        grade = "⭐⭐⭐ 优秀因子"
    elif ic_mean > 0.03 and icir > 0.3:
        grade = "⭐⭐ 良好因子"
    elif ic_mean > 0.02:
        grade = "⭐ 一般因子"
    else:
        grade = "❌ 因子较弱"
    print(f"\n    综合评级: {grade}")

    # IC 时序变化（按月聚合）
    print("\n  📉 月度IC走势:")
    ic_monthly = ic.resample("ME").mean()
    monthly_ic_dict = {}
    for date, val in ic_monthly.items():
        month_str = date.strftime("%Y-%m")
        bar = print_ic_bar(val, width=20)
        print(f"    {month_str} {bar}")
        monthly_ic_dict[month_str] = float(val)
    result["monthly_ic"] = monthly_ic_dict

    # --- 分组回测 ---
    print(f"\n  📊 分{N_GROUPS}组回测 (每{IC_LAG}日调仓)")
    print("  " + "-" * 50)

    group_ret = group_backtest(factor_values, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
    g_summary = group_summary(group_ret, n_groups=N_GROUPS, freq=IC_LAG)
    print(g_summary.to_string())

    # 保存分组结果
    group_dict = {}
    for idx_name in g_summary.index:
        group_dict[idx_name] = {col: float(g_summary.loc[idx_name, col]) for col in g_summary.columns}
    result["group_summary"] = group_dict

    # 各组年化收益柱状图
    print("\n  📊 各组年化收益:")
    labels = [f"G{i}" for i in range(1, N_GROUPS + 1)] + ["L-S"]
    annual_rets = g_summary["年化收益"].values
    print_group_bar(annual_rets, labels)

    # 多空净值曲线
    if "long_short" in group_ret.columns:
        ls_cumret = (1 + group_ret["long_short"]).cumprod()
        cum_nav = float(ls_cumret.iloc[-1])
        max_dd = float(((ls_cumret / ls_cumret.expanding().max()) - 1).min())
        print(f"\n    多空累计净值: {cum_nav:.4f}")
        print(f"    多空最大回撤: {max_dd:.2%}")
        result["long_short_stats"] = {"cum_nav": cum_nav, "max_dd": max_dd}

    # --- 因子衰减 ---
    print("\n  📉 因子衰减 (IC vs 持有天数)")
    print("  " + "-" * 50)

    decay = ic_decay(factor_values, close_df, max_lag=10)
    decay_dict = {}
    for lag, ic_val in decay.items():
        bar_len = int(abs(ic_val) / 0.1 * 20)
        bar_len = min(bar_len, 30)
        direction = "+" if ic_val >= 0 else "-"
        bar = "█" * bar_len
        print(f"    {lag:>2d}日  {direction}{bar} {ic_val:.4f}")
        decay_dict[int(lag)] = float(ic_val)
    result["ic_decay"] = decay_dict

    print()
    return result


def run_full_analysis():
    """运行完整的因子研究"""
    print_header("🔬 Alpha因子研究框架", width=70)

    # 1. 数据获取
    print("\n📦 第一步: 获取数据")
    df = get_data()
    print(f"   数据量: {len(df):,} 条 | 股票数: {df['ts_code'].nunique()} | "
          f"日期范围: {df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # 2. 计算因子
    print("\n🧮 第二步: 计算因子")
    factors = compute_all_factors(df)

    # 3. 计算未来收益
    print(f"\n📐 第三步: 计算未来{IC_LAG}日收益")
    forward_returns = compute_forward_returns(df, periods=IC_LAG)
    close_df = df.pivot(index="trade_date", columns="ts_code", values="close")

    # 4. 逐个因子分析（收集结构化结果）
    print(f"\n🔍 第四步: 因子评估")
    all_factor_results = {}
    for factor_name in factors:
        result = analyze_single_factor(factor_name, factors[factor_name], forward_returns, close_df)
        all_factor_results[factor_name] = result

    # 5. 因子相关性
    print_header("🔗 因子相关性矩阵")
    corr = factor_correlation(factors)

    print("\n  (|corr| > 0.5 标记 ⚠️)")
    for i, row_name in enumerate(corr.index):
        row_str = f"  {FACTOR_REGISTRY[row_name]['name']:>8s} │"
        for j, col_name in enumerate(corr.columns):
            val = corr.iloc[i, j]
            if i == j:
                row_str += "  1.00 "
            elif abs(val) > 0.5:
                row_str += f" {val:+.2f}⚠"
            else:
                row_str += f" {val:+.2f} "
        print(row_str)

    print(f"\n  列标签: {', '.join(FACTOR_REGISTRY[c]['name'] for c in corr.columns)}")

    # 6. 总结排名
    print_header("📋 因子研究总结")
    print("\n  因子排名 (按 |IC Mean| 降序):")
    print("  " + "-" * 55)

    rankings = []
    for name, fval in factors.items():
        ic = calc_ic_series(fval, forward_returns)
        if len(ic) > 0:
            s = ic_summary(ic)
            rankings.append({
                "key": name,
                "name": FACTOR_REGISTRY[name]["name"],
                "ic_mean": s["IC Mean"],
                "ic_abs_mean": s["IC 绝对值均值"],
                "icir": s["ICIR"],
                "ic_pos_ratio": s["IC>0 占比"],
            })

    rankings.sort(key=lambda x: abs(x["ic_mean"]), reverse=True)
    for i, r in enumerate(rankings, 1):
        print(f"    {i}. {r['name']:<10s}  IC={r['ic_mean']:+.4f}  "
              f"|IC|={r['ic_abs_mean']:.4f}  ICIR={r['icir']:+.3f}  "
              f"方向正确率={r['ic_pos_ratio']:.1%}")

    # 7. Walk Forward 测试
    all_dates = sorted(df["trade_date"].unique())
    all_wf, wf_windows = run_walk_forward_all(
        factors, forward_returns, close_df, all_dates,
        train_months=6, test_months=3, step_months=3, n_groups=N_GROUPS,
    )

    # 将WF结果合入因子结果
    wf_serializable = {}
    for fname, (wf_res, wf_sum) in all_wf.items():
        all_factor_results[fname]["walk_forward"] = wf_res
        all_factor_results[fname]["walk_forward_summary"] = wf_sum
        wf_serializable[fname] = {"windows": wf_res, "summary": wf_sum}

    # 8. 保存实验结果 & 生成HTML报告
    print_header("💾 保存实验结果")

    config_dict = {
        "start_date": START_DATE,
        "end_date": END_DATE,
        "universe": UNIVERSE,
        "n_groups": N_GROUPS,
        "ic_lag": IC_LAG,
        "rebalance_freq": REBALANCE_FREQ,
        "exclude_star": EXCLUDE_STAR,
        "exclude_gem": EXCLUDE_GEM,
        "exclude_st": EXCLUDE_ST,
        "exclude_bse": True,
        "n_stocks": df["ts_code"].nunique(),
        "n_records": len(df),
        "date_range": f"{df['trade_date'].min()} ~ {df['trade_date'].max()}",
    }

    exp_id, exp_dir = save_experiment(config_dict, all_factor_results, rankings, corr)
    report_path = generate_html_report(
        exp_id, config_dict, all_factor_results, rankings, corr, FACTOR_REGISTRY
    )

    print("\n" + "=" * 70)
    print(f"  📄 HTML报告: {report_path}")
    print(f"  📁 实验目录: {exp_dir}")
    print("=" * 70)


def run_single_factor(factor_name):
    """只分析单个因子"""
    if factor_name not in FACTOR_REGISTRY:
        print(f"❌ 未知因子: {factor_name}")
        print(f"   可用因子: {', '.join(FACTOR_REGISTRY.keys())}")
        return

    df = get_data()
    info = FACTOR_REGISTRY[factor_name]
    print(f"\n🧮 计算因子: {info['name']}")
    factor_values = info["func"](df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)
    close_df = df.pivot(index="trade_date", columns="ts_code", values="close")
    analyze_single_factor(factor_name, factor_values, forward_returns, close_df)


def list_factors():
    """列出所有可用因子"""
    print("\n📋 可用因子列表:")
    print("-" * 60)
    for key, info in FACTOR_REGISTRY.items():
        print(f"  {key:<20s}  {info['name']:<8s}  {info['formula']:<28s}  [{info['category']}]")
    print("-" * 60)
    print(f"\n使用方式: python main.py --factor <因子名>")


if __name__ == "__main__":
    args = sys.argv[1:]

    if "--list" in args:
        list_factors()
    elif "--factor" in args:
        idx = args.index("--factor")
        if idx + 1 < len(args):
            run_single_factor(args[idx + 1])
        else:
            print("❌ 请指定因子名: python main.py --factor momentum")
    else:
        run_full_analysis()
