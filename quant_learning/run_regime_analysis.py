"""
市场环境 × 模型 全景分析
========================
在每种市场状态下, 测试所有单因子和多因子组合的表现,
找出每种环境的最优模型
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from scipy import stats
from itertools import combinations

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section, build_composite_factor
from config import N_GROUPS, IC_LAG


# ============================================================
# 环境检测 (复用v3的平滑版)
# ============================================================
def build_market_index(df):
    close = df.pivot(index="trade_date", columns="ts_code", values="close")
    return close.mean(axis=1).sort_index()


def detect_vol_regime(market, rolling_window=20, ewma_span=20, lookback=120):
    ret = market.pct_change()
    rvol = ret.rolling(rolling_window).std() * np.sqrt(252)
    evol = np.sqrt(ret.ewm(span=ewma_span).var()) * np.sqrt(252)
    rvol_median = rvol.rolling(lookback, min_periods=60).median()
    evol_median = evol.rolling(lookback, min_periods=60).median()
    regime = pd.Series("low_vol", index=market.index)
    regime[evol > evol_median] = "high_vol"
    regime[(rvol > rvol_median) & (evol > evol_median)] = "high_vol"
    regime[(rvol <= rvol_median) & (evol <= evol_median)] = "low_vol"
    return regime, rvol, evol


def calc_adx(market, period=14):
    high = market.rolling(2).max()
    low = market.rolling(2).min()
    plus_dm = high.diff().clip(lower=0)
    minus_dm = (-low.diff()).clip(lower=0)
    mask = plus_dm < minus_dm
    plus_dm[mask] = 0
    minus_dm[~mask] = 0
    tr = pd.concat([high - low, (high - market.shift(1)).abs(),
                     (low - market.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=period).mean()
    plus_di = 100 * plus_dm.ewm(span=period).mean() / atr
    minus_di = 100 * minus_dm.ewm(span=period).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(span=period).mean()


def calc_er(market, period=10):
    net = (market - market.shift(period)).abs()
    path = market.diff().abs().rolling(period).sum()
    return net / path.replace(0, np.nan)


def detect_trend(market):
    ma_s = market.rolling(20).mean()
    ma_l = market.rolling(60).mean()
    adx = calc_adx(market, 14)
    er = calc_er(market, 10)
    d = pd.Series("neutral", index=market.index)
    d[(ma_s > ma_l) & (market > ma_s)] = "up"
    d[(ma_s < ma_l) & (market < ma_s)] = "down"
    s = pd.Series("weak", index=market.index)
    s[(adx > 25) & (er > 0.5)] = "strong"
    s[(adx < 20) & (er < 0.3)] = "none"
    return d, s


def _raw_regime(vol, td, ts):
    r = pd.Series("range_quiet", index=vol.index)
    for i in r.index:
        v, d, s = vol.get(i, "low_vol"), td.get(i, "neutral"), ts.get(i, "none")
        if d == "up" and s in ("strong", "weak"):
            r[i] = "bull_volatile" if v == "high_vol" else "bull_trend"
        elif d == "down" and s in ("strong", "weak"):
            r[i] = "bear_volatile" if v == "high_vol" else "bear_trend"
        elif v == "high_vol":
            r[i] = "choppy"
    return r


def smooth_regime(vol, td, ts, min_hold=10, confirm=3):
    raw = _raw_regime(vol, td, ts)
    dates = raw.index
    out = pd.Series("range_quiet", index=dates)
    cur = raw.iloc[0]; hold = 0; cand = None; cc = 0
    for i, date in enumerate(dates):
        r = raw.iloc[i]; hold += 1
        if r != cur:
            if hold < min_hold:
                out.iloc[i] = cur; cand, cc = None, 0; continue
            if r == cand: cc += 1
            else: cand, cc = r, 1
            if cc >= confirm:
                cur = cand; hold, cand, cc = 0, None, 0
        else:
            cand, cc = None, 0
        out.iloc[i] = cur
    return out


STATE_LABELS = {
    "bull_trend": "🐂📈 牛市趋势",
    "bear_trend": "🐻📉 熊市趋势",
    "bull_volatile": "🐂💥 牛市高波",
    "bear_volatile": "🐻💥 熊市高波",
    "choppy": "💥🔀 高波震荡",
    "range_quiet": "😴🔀 低波盘整",
}

ALL_STATES = list(STATE_LABELS.keys())


# ============================================================
# 在指定日期子集上计算因子IC和多空收益
# ============================================================
def eval_on_dates(factor_vals, forward_returns, dates):
    """在给定日期子集上计算IC和多空收益"""
    common_dates = [d for d in dates
                    if d in factor_vals.index and d in forward_returns.index]
    if len(common_dates) < 10:
        return None

    stocks = factor_vals.columns.intersection(forward_returns.columns)

    # IC
    ic_values = []
    for date in common_dates:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30:
            continue
        corr, _ = stats.spearmanr(f[c], r[c])
        if not np.isnan(corr):
            ic_values.append(corr)

    if len(ic_values) < 5:
        return None

    ic_arr = np.array(ic_values)
    ic_mean = ic_arr.mean()
    ic_std = ic_arr.std()
    icir = ic_mean / ic_std if ic_std > 0 else 0

    # 简化多空: 每期 top20% vs bottom20%
    ls_returns = []
    for date in common_dates:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30:
            continue
        n = len(c) // 5
        if n < 3:
            continue
        sorted_stocks = f[c].sort_values(ascending=False)
        top = sorted_stocks.index[:n]
        bot = sorted_stocks.index[-n:]
        ls = r[top].mean() - r[bot].mean()
        ls_returns.append(ls)

    if len(ls_returns) < 5:
        return None

    ls_arr = np.array(ls_returns)
    ppy = 252 / IC_LAG
    ls_mean = ls_arr.mean()
    ls_std = ls_arr.std()
    ann_ret = ls_mean * ppy
    ann_vol = ls_std * np.sqrt(ppy) if ls_std > 0 else 0
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    nav = np.cumprod(1 + ls_arr)
    dd = float((nav / np.maximum.accumulate(nav) - 1).min())
    cum = float(nav[-1]) - 1
    win_rate = (ls_arr > 0).mean()

    return {
        "ic_mean": ic_mean,
        "icir": icir,
        "ic_pos_ratio": (ic_arr > 0).mean(),
        "cum": cum,
        "ann_ret": ann_ret,
        "sharpe": sharpe,
        "dd": dd,
        "win_rate": win_rate,
        "n_periods": len(ls_returns),
        "n_days": len(common_dates),
    }


def run():
    from data_loader import get_data

    print("=" * 110)
    print("  市场环境 × 模型 全景分析")
    print("=" * 110)

    # --- 数据 ---
    print("\n[1] 加载数据...")
    df = get_data()
    print(f"    {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min()} ~ {df['trade_date'].max()}")

    # --- 环境 ---
    print("\n[2] 检测市场环境...")
    market = build_market_index(df)
    vol_r, _, _ = detect_vol_regime(market)
    td, ts = detect_trend(market)
    regime = smooth_regime(vol_r, td, ts)

    for s, label in STATE_LABELS.items():
        cnt = (regime == s).sum()
        print(f"    {label}: {cnt}天 ({cnt/len(regime):.1%})")

    # --- 因子 ---
    print("\n[3] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    # ============================================================
    # 构建所有候选模型
    # ============================================================
    print("\n[4] 构建候选模型...")

    # 10个单因子 × 2方向 = 20个
    # 加上精选多因子组合
    candidates = []

    # 单因子 (正向和反向)
    for fname, fval in factors.items():
        info = FACTOR_REGISTRY[fname]
        candidates.append({
            "name": info["name"],
            "type": "单因子",
            "factor": fval,
        })
        candidates.append({
            "name": f"neg_{info['name']}",
            "type": "单因子",
            "factor": -fval,
        })

    # 多因子组合 (预构建)
    multi_defs = {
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
        "negVROC+反转": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
        ],
        "negVROC+neg动量": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
        ],
        "negVROC+量价背离": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        ],
        "negVROC+RSI": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "rsi", "sign": 1, "weight": 1.0},
        ],
        "negVROC+neg下行": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
        ],
        "反转+量价背离": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        ],
        "neg动量+RSI": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "rsi", "sign": 1, "weight": 1.0},
        ],
    }

    for mname, configs in multi_defs.items():
        comp, _ = build_composite_factor(df, configs)
        n = len(configs)
        candidates.append({
            "name": mname,
            "type": f"多{n}因子",
            "factor": comp,
        })

    print(f"    候选模型: {len(candidates)}个 (20单因子 + {len(multi_defs)}多因子)")

    # ============================================================
    # 在每种环境下测试所有候选
    # ============================================================
    print(f"\n[5] 逐环境测试...")

    # 全局日期
    all_dates = sorted(forward_returns.index)

    # 按环境分组日期
    regime_dates = {}
    for s in ALL_STATES:
        regime_dates[s] = [d for d in all_dates if d in regime.index and regime[d] == s]
        print(f"    {STATE_LABELS[s]}: {len(regime_dates[s])} 个交易日")

    # 每个环境×每个模型
    regime_model_results = {}  # {state: [{name, type, metrics...}, ...]}

    for state in ALL_STATES:
        dates = regime_dates[state]
        if len(dates) < 15:
            print(f"    {STATE_LABELS[state]}: 样本不足, 跳过")
            continue

        state_results = []
        for cand in candidates:
            metrics = eval_on_dates(cand["factor"], forward_returns, dates)
            if metrics is None:
                continue
            state_results.append({
                "name": cand["name"],
                "type": cand["type"],
                **metrics,
            })

        state_results.sort(key=lambda x: x["sharpe"], reverse=True)
        regime_model_results[state] = state_results

    # ============================================================
    # 打印每种环境的排行榜
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  各环境下模型排行榜 (Top10)")
    print(f"{'=' * 110}")

    best_per_regime = {}  # 记录每个环境的冠军

    for state in ALL_STATES:
        if state not in regime_model_results:
            continue

        results = regime_model_results[state]
        label = STATE_LABELS[state]
        n_days = len(regime_dates[state])

        print(f"\n  ┌─── {label} ({n_days}天) ───┐")
        print(f"  {'排名':>4s}  {'模型':<28s}  {'类型':<8s}  {'IC':>6s}  {'ICIR':>6s}  {'累计':>8s}  {'年化':>7s}  {'夏普':>5s}  {'回撤':>7s}  {'胜率':>5s}  {'期数':>4s}")
        print("  " + "-" * 105)

        for rank, r in enumerate(results[:10], 1):
            marker = " ◄ BEST" if rank == 1 else ""
            print(f"  {rank:>4d}  {r['name']:<28s}  {r['type']:<8s}  {r['ic_mean']:>+5.3f}  {r['icir']:>+5.2f}"
                  f"  {r['cum']:>+7.1%}  {r['ann_ret']:>+6.1%}  {r['sharpe']:>+5.2f}"
                  f"  {r['dd']:>+6.1%}  {r['win_rate']:>4.0%}  {r['n_periods']:>4d}{marker}")

        if results:
            best_per_regime[state] = results[0]

        # 也打印最差的3个
        if len(results) > 13:
            print(f"  {'...':>4s}")
            for rank, r in enumerate(results[-3:], len(results) - 2):
                print(f"  {rank:>4d}  {r['name']:<28s}  {r['type']:<8s}  {r['ic_mean']:>+5.3f}  {r['icir']:>+5.2f}"
                      f"  {r['cum']:>+7.1%}  {r['ann_ret']:>+6.1%}  {r['sharpe']:>+5.2f}"
                      f"  {r['dd']:>+6.1%}  {r['win_rate']:>4.0%}  {r['n_periods']:>4d}")

    # ============================================================
    # 汇总: 每种环境的最优模型
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  汇总: 各环境最优模型")
    print(f"{'=' * 110}")

    print(f"\n  {'环境':<16s}  {'天数':>4s}  {'最优模型':<28s}  {'类型':<8s}  {'IC':>6s}  {'ICIR':>6s}  {'夏普':>5s}  {'累计':>8s}  {'回撤':>7s}  {'胜率':>5s}")
    print("  " + "-" * 110)

    for state in ALL_STATES:
        if state not in best_per_regime:
            continue
        b = best_per_regime[state]
        label = STATE_LABELS[state]
        n = len(regime_dates[state])
        print(f"  {label}  {n:>4d}  {b['name']:<28s}  {b['type']:<8s}  {b['ic_mean']:>+5.3f}  {b['icir']:>+5.2f}"
              f"  {b['sharpe']:>+5.2f}  {b['cum']:>+7.1%}  {b['dd']:>+6.1%}  {b['win_rate']:>4.0%}")

    # ============================================================
    # 环境间因子表现差异分析
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  因子在不同环境下的夏普比率矩阵")
    print(f"{'=' * 110}")

    # 选出关键因子/模型
    key_models = [
        "neg_VROC情绪(12日)", "反转效应", "neg_动量", "neg_下行风险",
        "量价背离", "RSI超卖", "小市值", "neg_小市值",
        "neg_VROC情绪(12日)", "换手率(反向)",
        "反转+neg下行+negVROC", "neg动量+neg下行+negVROC",
        "反转+neg动量+negVROC", "negVROC+反转", "negVROC+量价背离",
    ]

    # 去重
    seen = set()
    key_models_unique = []
    for m in key_models:
        if m not in seen:
            seen.add(m)
            key_models_unique.append(m)
    key_models = key_models_unique

    header = f"  {'模型':<28s}"
    for s in ALL_STATES:
        short = STATE_LABELS[s].split(" ")[1][:4]
        header += f"  {short:>6s}"
    header += f"  {'全局':>6s}  {'波动':>5s}"
    print(header)
    print("  " + "-" * (30 + 9 * len(ALL_STATES) + 14))

    for mname in key_models:
        row = f"  {mname:<28s}"
        sharpes = []
        for state in ALL_STATES:
            if state not in regime_model_results:
                row += f"  {'N/A':>6s}"
                continue
            match = [r for r in regime_model_results[state] if r["name"] == mname]
            if match:
                sh = match[0]["sharpe"]
                sharpes.append(sh)
                # 颜色标记
                if sh > 0.5:
                    row += f"  {sh:>+5.2f}★"
                elif sh > 0:
                    row += f"  {sh:>+5.2f} "
                else:
                    row += f"  {sh:>+5.2f}✗"
            else:
                row += f"  {'---':>6s}"

        # 全局均值和波动
        if sharpes:
            avg = np.mean(sharpes)
            vol = np.std(sharpes)
            row += f"  {avg:>+5.2f}  {vol:>4.2f}"
        print(row)

    # ============================================================
    # 最终推荐: 环境切换策略
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  推荐: 环境自适应策略")
    print(f"{'=' * 110}")

    print(f"\n  根据分析结果, 推荐在不同环境下使用以下模型:")
    print(f"\n  {'环境':<16s}  {'推荐模型':<28s}  {'理由'}")
    print("  " + "-" * 90)

    for state in ALL_STATES:
        if state not in regime_model_results:
            continue
        results = regime_model_results[state]
        label = STATE_LABELS[state]
        best = results[0]

        # 找到夏普>0且累计>0的最优
        robust = [r for r in results if r["sharpe"] > 0 and r["cum"] > 0 and r["win_rate"] > 0.45]
        if robust:
            pick = robust[0]
        else:
            pick = best

        # 判断是否单因子更好
        best_single = [r for r in results if r["type"] == "单因子" and r["sharpe"] > 0]
        best_multi = [r for r in results if "多" in r["type"] and r["sharpe"] > 0]

        reason = ""
        if best_single and best_multi:
            if best_single[0]["sharpe"] > best_multi[0]["sharpe"] * 1.2:
                reason = f"单因子显著优于多因子 (夏普{best_single[0]['sharpe']:.2f} vs {best_multi[0]['sharpe']:.2f})"
            elif best_multi[0]["sharpe"] > best_single[0]["sharpe"] * 1.1:
                reason = f"多因子更优 (夏普{best_multi[0]['sharpe']:.2f} vs {best_single[0]['sharpe']:.2f})"
            else:
                reason = f"单/多因子接近, 选更简单的"
        elif best_single:
            reason = "仅单因子有效"
        elif best_multi:
            reason = "仅多因子有效"
        else:
            reason = "所有模型表现弱"
            pick = best

        print(f"  {label}  {pick['name']:<28s}  {reason}")

    # 模拟环境切换策略的整体效果
    print(f"\n{'=' * 110}")
    print(f"  环境切换策略 vs 固定模型 (模拟回测)")
    print(f"{'=' * 110}")

    # 获取每个环境的最佳模型
    best_model_map = {}
    for state in ALL_STATES:
        if state not in regime_model_results:
            continue
        results = regime_model_results[state]
        robust = [r for r in results if r["sharpe"] > 0 and r["cum"] > 0]
        best_model_map[state] = robust[0]["name"] if robust else results[0]["name"]

    print(f"\n  环境→模型映射:")
    for state in ALL_STATES:
        if state in best_model_map:
            print(f"    {STATE_LABELS[state]} → {best_model_map[state]}")

    # 用最佳模型在各环境日期上的表现加权汇总
    print(f"\n  各环境贡献:")
    total_ls = []
    total_days = 0
    for state in ALL_STATES:
        if state not in regime_model_results or state not in best_model_map:
            continue
        model_name = best_model_map[state]
        match = [r for r in regime_model_results[state] if r["name"] == model_name]
        if not match:
            continue
        m = match[0]
        n = len(regime_dates[state])
        total_days += n
        contribution = m["ann_ret"] * n
        print(f"    {STATE_LABELS[state]}: {model_name:<28s}  "
              f"夏普={m['sharpe']:+.2f}  年化={m['ann_ret']:+.1%}  "
              f"占比={n}/{sum(len(regime_dates[s]) for s in ALL_STATES if s in regime_dates):.0f}")

    # 对比固定negVROC和反转+neg下行+negVROC
    print(f"\n  固定模型的全局表现:")
    for ref_name in ["neg_VROC情绪(12日)", "反转+neg下行+negVROC", "neg动量+neg下行+negVROC",
                      "反转+neg动量+negVROC"]:
        # 用全部日期评估
        match_cand = [c for c in candidates if c["name"] == ref_name]
        if not match_cand:
            continue
        metrics = eval_on_dates(match_cand[0]["factor"], forward_returns, all_dates)
        if metrics:
            print(f"    {ref_name:<28s}  夏普={metrics['sharpe']:+.2f}  "
                  f"累计={metrics['cum']:+.1%}  回撤={metrics['dd']:.1%}  胜率={metrics['win_rate']:.0%}")

    print(f"\n{'=' * 110}")
    print("  分析完成")
    print("=" * 110)


if __name__ == "__main__":
    run()
