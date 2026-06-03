"""
因子组合穷举筛选：在G5池中测试所有1/2/3因子组合
评估标准：年度稳定性（最差年份收益、正收益年数、Sharpe）
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from itertools import combinations

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _calc_stoploss_ret, CASCADE_FILTERS)

MCAP_LOW  = 20_0000
MCAP_HIGH = 100_0000
SELECT_N  = 10
TOP_PCT   = 0.2  # G5
STOP_LOSS_PCT = -0.03
TAKE_PROFIT_PCT = 0.40
COST_PER_SIDE = 0.0006

# 候选因子及其方向 (正=越大越好)
CANDIDATES = [
    ("small_cap",       +1, "小市值"),
    ("momentum",        -1, "neg动量"),
    ("turnover_neg",    +1, "换手率反向"),
    ("sector_relative", +1, "反转效应"),
    ("vroc",            -1, "negVROC"),
    ("rsi_neg",         +1, "RSI超卖"),
    ("amihud",          +1, "非流动性"),
    ("neg_skew",        +1, "负偏度"),
    ("pv_corr",         +1, "量价背离"),
    ("updown_vol",      -1, "neg下行风险"),
]

def run_combo(combo, normed, fwd, rebal_dates, sc_factor,
              close_pivot, all_dates_list):
    """对一个因子组合运行评分选股，返回每期收益序列"""
    factor_keys = [c[0] for c in combo]
    factor_signs = [c[1] for c in combo]

    rets_sl = []
    dates_used = []

    for date in rebal_dates:
        if date not in sc_factor.index or date not in fwd.index:
            continue
        sc = sc_factor.loc[date].dropna()
        ret = fwd.loc[date].dropna()
        common = sc.index.intersection(ret.index)
        if len(common) < 50:
            continue

        sc_vals = sc[common].sort_values(ascending=False)
        n_top = max(int(len(sc_vals) * TOP_PCT), SELECT_N + 5)
        g5_stocks = sc_vals.index[:n_top]

        # 等权评分
        score = pd.Series(0.0, index=g5_stocks)
        n_valid = 0
        for fkey, fsign in zip(factor_keys, factor_signs):
            if fkey not in normed or date not in normed[fkey].index:
                continue
            fvals = normed[fkey].loc[date].reindex(g5_stocks).dropna() * fsign
            if len(fvals) < SELECT_N:
                continue
            z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
            score[z.index] += z
            n_valid += 1

        if n_valid == 0:
            continue

        selected = list(score.sort_values(ascending=False).index[:SELECT_N])

        sl_ret = _calc_stoploss_ret(selected, date, close_pivot, all_dates_list,
                                     IC_LAG, STOP_LOSS_PCT,
                                     tp_pct=TAKE_PROFIT_PCT, cost_per_side=COST_PER_SIDE)
        if sl_ret is not None:
            rets_sl.append(sl_ret)
            dates_used.append(date)

    return pd.Series(rets_sl, index=dates_used)


def calc_yearly_cum(series):
    """返回 {year: cumulative_return}"""
    if len(series) == 0:
        return {}
    yearly = {}
    for year in sorted(set(d.year for d in series.index)):
        mask = [d.year == year for d in series.index]
        yr_s = series[mask]
        yearly[year] = (1 + yr_s).prod() - 1
    return yearly


def main():
    print("=" * 100)
    print("  因子组合穷举筛选 — G5 止损版 (中证1000 市值20-100亿)")
    print("=" * 100)

    # 加载数据
    print("\n[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    comp = load_index_components("20190101", "20260501")
    df = filter_stocks(df, comp)
    df = filter_by_mcap(df, MCAP_LOW, MCAP_HIGH)
    print(f"  股票池: {df['ts_code'].nunique()} 只")

    # 因子
    print("\n[2] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)
    normed = {key: zscore_cross_section(factors[key]) for key in factors}
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]
    sc_factor = normed["small_cap"]

    # 日频收盘价
    close_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())

    # 穷举
    all_combos = []
    for n_factors in [1, 2, 3]:
        for combo in combinations(CANDIDATES, n_factors):
            all_combos.append(combo)
    print(f"\n[3] 测试 {len(all_combos)} 种因子组合 (1因子:{len(list(combinations(CANDIDATES,1)))}, "
          f"2因子:{len(list(combinations(CANDIDATES,2)))}, 3因子:{len(list(combinations(CANDIDATES,3)))})")

    results = []
    for i, combo in enumerate(all_combos):
        names = "+".join(c[2] for c in combo)
        series = run_combo(combo, normed, fwd, rebal_dates, sc_factor,
                           close_pivot, all_dates_list)
        if len(series) < 20:
            continue

        yearly = calc_yearly_cum(series)
        years = sorted(yearly.keys())
        # 排除数据不足的年份(首尾年可能不完整)
        full_years = [y for y in years if y >= 2019 and y <= 2025]
        yearly_vals = [yearly[y] for y in full_years]

        if len(yearly_vals) < 5:
            continue

        ppy = 252 / IC_LAG
        mean_r = series.mean()
        std_r = series.std()
        sharpe = mean_r / (std_r + 1e-9) * np.sqrt(ppy)
        cum = (1 + series).prod() - 1
        nav = (1 + series).cumprod()
        dd = (nav / nav.expanding().max() - 1).min()
        ann_ret = (1 + cum) ** (ppy / len(series)) - 1
        calmar = ann_ret / abs(dd) if dd < 0 else 0

        worst_year = min(yearly_vals)
        best_year = max(yearly_vals)
        n_pos = sum(1 for v in yearly_vals if v > 0)
        median_year = np.median(yearly_vals)
        # 稳定性分数: 最差年份 + 中位数年份 (偏重稳定)
        stability = worst_year * 0.5 + median_year * 0.5

        results.append({
            "name": names,
            "n_factors": len(combo),
            "sharpe": sharpe,
            "cum": cum,
            "ann_ret": ann_ret,
            "dd": dd,
            "calmar": calmar,
            "worst_year": worst_year,
            "best_year": best_year,
            "median_year": median_year,
            "n_pos_years": n_pos,
            "total_years": len(full_years),
            "stability": stability,
            "yearly": {y: yearly[y] for y in full_years},
        })

        if (i + 1) % 25 == 0:
            print(f"  进度: {i+1}/{len(all_combos)}")

    print(f"\n  共 {len(results)} 个有效组合")

    # 排序: 按稳定性分数
    results.sort(key=lambda x: x["stability"], reverse=True)

    # 输出Top结果
    print(f"\n{'='*100}")
    print(f"  TOP 15 最稳定因子组合 (按 worst_year×0.5 + median_year×0.5 排序)")
    print(f"{'='*100}")
    print(f"  {'排名':>4s}  {'组合':<40s}  {'Sharpe':>7s}  {'累计':>8s}  {'最差年':>8s}  {'中位年':>8s}  {'正/总':>5s}  {'Calmar':>7s}")
    print(f"  {'-'*96}")

    for rank, r in enumerate(results[:15], 1):
        print(f"  {rank:>4d}  {r['name']:<40s}  {r['sharpe']:>+6.2f}  {r['cum']:>+7.0%}  "
              f"{r['worst_year']:>+7.1%}  {r['median_year']:>+7.1%}  {r['n_pos_years']}/{r['total_years']}  {r['calmar']:>+6.2f}")

    # 分类输出最佳
    for nf in [1, 2, 3]:
        subset = [r for r in results if r["n_factors"] == nf]
        if not subset:
            continue
        print(f"\n  === 最佳{nf}因子组合 TOP 5 ===")
        print(f"  {'排名':>4s}  {'组合':<40s}  {'Sharpe':>7s}  {'累计':>8s}  {'最差年':>8s}  {'中位年':>8s}  {'正/总':>5s}")
        print(f"  {'-'*90}")
        for rank, r in enumerate(subset[:5], 1):
            print(f"  {rank:>4d}  {r['name']:<40s}  {r['sharpe']:>+6.2f}  {r['cum']:>+7.0%}  "
                  f"{r['worst_year']:>+7.1%}  {r['median_year']:>+7.1%}  {r['n_pos_years']}/{r['total_years']}")

    # 打印最佳组合的年度明细
    print(f"\n{'='*100}")
    print(f"  最佳组合年度明细")
    print(f"{'='*100}")
    top3 = results[:3]
    hdr = f"  {'年份':>6s}"
    for r in top3:
        hdr += f"  {r['name']:>20s}"
    print(hdr)
    print(f"  {'-'*70}")
    all_years = sorted(set(y for r in top3 for y in r["yearly"].keys()))
    for year in all_years:
        line = f"  {year:>6d}"
        for r in top3:
            v = r["yearly"].get(year, 0)
            line += f"  {v:>+19.1%}"
        print(line)

    print(f"\n  完成!")


if __name__ == "__main__":
    main()
