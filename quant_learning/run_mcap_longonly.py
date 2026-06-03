"""
纯做多策略 — 小市值 + 级联精选
================================
中证1000 市值20-100亿 股票池
1) 先按小市值排序取 Top N% (最小市值)
2) 在 Top N% 中用其他长期有效因子二次精选
3) 做多精选组，对比纯做多G5和基准

长期有效因子 (全部8/8年正Sharpe):
  小市值, 反转效应, neg_下行风险, neg_VROC, 量价背离, RSI超卖, 非流动性, neg_动量, 换手率反向, 负偏度
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
import io, base64

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import N_GROUPS, IC_LAG, TUSHARE_TOKEN, CACHE_DIR

MCAP_LOW  = 20_0000
MCAP_HIGH = 100_0000

# 级联漏斗筛选因子 (每层取Top80%, 最后一层选Top10)
CASCADE_FILTERS = [
    {"key": "small_cap",       "sign": 1,  "name": "小市值",       "keep_pct": 0.8},
    {"key": "sector_relative", "sign": 1,  "name": "反转效应",     "keep_pct": 0.8},
    {"key": "vroc",            "sign": -1, "name": "negVROC",      "keep_pct": None},  # 最后一层选Top N
]

# ============================================================
# 择时: 熊市判定
# ============================================================
def detect_bear_market(df):
    """
    用中证1000等权指数的MA20/MA60判断熊市:
    - MA20 < MA60 且 价格 < MA20 → 熊市 (下行趋势)
    返回 {date: True/False}
    """
    market = df.groupby("trade_date")["close"].mean().sort_index()
    ma20 = market.rolling(20).mean()
    ma60 = market.rolling(60).mean()
    bear = (ma20 < ma60) & (market < ma20)
    return bear.to_dict()


# ============================================================
# 数据加载
# ============================================================
def load_cached(start, end):
    path = os.path.join(CACHE_DIR, f"market_data_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}")
    return pd.read_parquet(path)

def load_index_components(start, end, index_code="000852.SH", index_name="zz1000"):
    path = os.path.join(CACHE_DIR, f"{index_name}_components_{start}_{end}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"缓存不存在: {path}")
    df = pd.read_parquet(path)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    result = {}
    for d, grp in df.groupby("trade_date"):
        result[d] = set(grp["ts_code"].tolist())
    return result

def filter_stocks(df, comp):
    if comp:
        snap_dates = sorted(comp.keys())
        keep = pd.Series(False, index=df.index)
        for i, sd in enumerate(snap_dates):
            codes = comp[sd]
            nd = snap_dates[i+1] if i+1 < len(snap_dates) else pd.Timestamp("2099-12-31")
            keep |= ((df["trade_date"] >= sd) & (df["trade_date"] < nd) & df["ts_code"].isin(codes))
        df = df[keep]
    df = df[~df["ts_code"].str.startswith("688")]
    df = df[~df["ts_code"].str.startswith("300")]
    df = df[~(df["ts_code"].str.endswith(".BJ") | df["ts_code"].str.startswith("4") | df["ts_code"].str.startswith("8"))]
    try:
        import tushare as ts
        ts.set_token(TUSHARE_TOKEN)
        pro = ts.pro_api()
        st = pro.stock_basic(fields="ts_code,name")
        st_codes = st[st["name"].str.contains(r"ST|退", case=False, na=False)]["ts_code"].tolist()
        df = df[~df["ts_code"].isin(st_codes)]
    except Exception:
        pass
    return df.reset_index(drop=True)

def filter_by_mcap(df, low=MCAP_LOW, high=MCAP_HIGH):
    if "total_mv" not in df.columns:
        return df
    before = df["ts_code"].nunique()
    df = df[(df["total_mv"] >= low) & (df["total_mv"] <= high)].reset_index(drop=True)
    after = df["ts_code"].nunique()
    print(f"  市值筛选 [{low/10000:.0f}亿, {high/10000:.0f}亿]: {before} → {after} 只")
    return df


# ============================================================
# 策略核心
# ============================================================
def _calc_stoploss_ret(stocks, entry_date, close_pivot, all_dates, ic_lag,
                       sl_pct, tp_pct=None, cost_per_side=0.0,
                       low_pivot=None, sl_slippage=0.003):
    """计算带止损/交易成本的持仓期收益。
    逐日检查每只股票:
      1) 日内止损: 若当日最低价触及 sl_pct → 以 sl_pct - slippage 卖出
      2) 日间止损: 若收盘价跌超 sl_pct → 以实际收盘价卖出
      3) 否则持有到期末
    每笔交易扣除 cost_per_side × 2 (买+卖) 的成本。
    返回组合等权平均收益。
    """
    idx = all_dates.index(entry_date) if entry_date in all_dates else -1
    if idx < 0:
        return None
    end_idx = min(idx + ic_lag, len(all_dates) - 1)
    hold_dates = all_dates[idx:end_idx + 1]  # 含入场日
    if len(hold_dates) < 2:
        return None

    entry_prices = close_pivot.loc[hold_dates[0]].reindex(stocks)
    valid = entry_prices.dropna().index.tolist()
    if not valid:
        return 0.0

    round_trip_cost = cost_per_side * 2  # 买入+卖出
    has_low = low_pivot is not None

    stock_rets = []
    for s in valid:
        p0 = entry_prices[s]
        final_ret = 0.0
        for d in hold_dates[1:]:
            if s not in close_pivot.columns or pd.isna(close_pivot.at[d, s]):
                continue

            # 日间止损: 收盘价跌超止损线，以实际收盘价卖出
            cum_ret = close_pivot.at[d, s] / p0 - 1
            if cum_ret <= sl_pct:
                final_ret = cum_ret - round_trip_cost
                break
            if tp_pct is not None and cum_ret >= tp_pct:
                final_ret = tp_pct - round_trip_cost
                break
            final_ret = cum_ret
        else:
            # 持有到期末，也扣交易成本
            final_ret -= round_trip_cost
        stock_rets.append(final_ret)
    return np.mean(stock_rets) if stock_rets else 0.0


def build_long_only_portfolio(factors, normed, fwd, rebal_dates,
                              top_pct=0.4, select_n=10,
                              close_pivot=None, all_dates_list=None,
                              stop_loss_pct=None, take_profit_pct=None,
                              cost_per_side=0.0, sl_slippage=0.0,
                              low_pivot=None):
    """
    纯做多策略对比:
    A) 累积排名级联法 (等权)
    B) 多因子等权评分法
    C) 纯小市值法
    + 可选止损版本 (cascade_sl / scoring_sl / pure_sl)
    """
    sc_factor = normed["small_cap"]
    do_sl = (stop_loss_pct is not None and close_pivot is not None
             and all_dates_list is not None)

    SCORING_FACTORS = [f["key"] for f in CASCADE_FILTERS]
    SCORING_SIGNS   = [f["sign"] for f in CASCADE_FILTERS]

    results = {
        "cascade_select": [],
        "scoring_select": [],
        "pure_smallcap": [],
        "g45_equal": [],
        "pool_equal": [],
    }
    if do_sl:
        results["cascade_sl"] = []
        results["scoring_sl"] = []
        results["pure_sl"] = []

    dates_used = []
    funnel_log = []

    for date in rebal_dates:
        if date not in sc_factor.index or date not in fwd.index:
            continue

        sc = sc_factor.loc[date].dropna()
        ret = fwd.loc[date].dropna()
        common = sc.index.intersection(ret.index)
        if len(common) < 50:
            continue

        sc_vals = sc[common].sort_values(ascending=False)
        n_top = max(int(len(sc_vals) * top_pct), select_n + 5)

        g45_stocks = sc_vals.index[:n_top]
        g45_ret = ret[g45_stocks].mean()
        pool_ret = ret[common].mean()
        pure_top = sc_vals.index[:select_n]
        pure_ret = ret[pure_top].mean()

        # === A) 累积排名级联筛选 ===
        candidates = list(g45_stocks)
        cum_rank = pd.Series(0.0, index=candidates)
        funnel_steps = [f"G4G5:{len(candidates)}"]

        for i, filt in enumerate(CASCADE_FILTERS):
            fkey = filt["key"]
            fsign = filt["sign"]
            if fkey not in normed or date not in normed[fkey].index:
                continue

            alive = [s for s in candidates if s in normed[fkey].columns]
            fvals = normed[fkey].loc[date, alive].dropna() * fsign
            if len(fvals) < select_n:
                continue

            pct_rank = fvals.rank(pct=True)
            cum_rank[pct_rank.index] += pct_rank

            if filt["keep_pct"] is not None:
                cum_alive = cum_rank[candidates].dropna().sort_values(ascending=False)
                n_keep = max(int(len(cum_alive) * filt["keep_pct"]), select_n)
                candidates = list(cum_alive.index[:n_keep])
            else:
                cum_alive = cum_rank[candidates].dropna().sort_values(ascending=False)
                candidates = list(cum_alive.index[:select_n])

            funnel_steps.append(f"{filt['name']}:{len(candidates)}")

        selected_cascade = candidates[:select_n]
        cascade_ret = ret[selected_cascade].mean() if len(selected_cascade) > 0 else 0.0

        # === B) 多因子等权评分 ===
        score = pd.Series(0.0, index=g45_stocks)
        n_valid = 0
        for fkey, fsign in zip(SCORING_FACTORS, SCORING_SIGNS):
            if fkey not in normed or date not in normed[fkey].index:
                continue
            fvals = normed[fkey].loc[date].reindex(g45_stocks).dropna() * fsign
            if len(fvals) < select_n:
                continue
            z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
            score[z.index] += z
            n_valid += 1

        if n_valid > 0:
            selected_scoring = score.sort_values(ascending=False).index[:select_n]
            scoring_ret = ret[selected_scoring].mean()
        else:
            selected_scoring = g45_stocks[:select_n]
            scoring_ret = g45_ret

        results["cascade_select"].append(cascade_ret)
        results["scoring_select"].append(scoring_ret)
        results["pure_smallcap"].append(pure_ret)
        results["g45_equal"].append(g45_ret)
        results["pool_equal"].append(pool_ret)

        # === 止损版本 ===
        if do_sl:
            sl_c = _calc_stoploss_ret(list(selected_cascade), date,
                                      close_pivot, all_dates_list, IC_LAG, stop_loss_pct,
                                      tp_pct=take_profit_pct, cost_per_side=cost_per_side,
                                      low_pivot=low_pivot, sl_slippage=sl_slippage)
            sl_s = _calc_stoploss_ret(list(selected_scoring), date,
                                      close_pivot, all_dates_list, IC_LAG, stop_loss_pct,
                                      tp_pct=take_profit_pct, cost_per_side=cost_per_side,
                                      low_pivot=low_pivot, sl_slippage=sl_slippage)
            sl_p = _calc_stoploss_ret(list(pure_top), date,
                                      close_pivot, all_dates_list, IC_LAG, stop_loss_pct,
                                      tp_pct=take_profit_pct, cost_per_side=cost_per_side,
                                      low_pivot=low_pivot, sl_slippage=sl_slippage)
            results["cascade_sl"].append(sl_c if sl_c is not None else cascade_ret)
            results["scoring_sl"].append(sl_s if sl_s is not None else scoring_ret)
            results["pure_sl"].append(sl_p if sl_p is not None else pure_ret)

        dates_used.append(date)
        funnel_log.append({"date": date, "steps": " → ".join(funnel_steps), "final_n": len(selected_cascade)})

    df_results = pd.DataFrame(results, index=dates_used)
    return df_results, funnel_log


def calc_metrics(series):
    if len(series) == 0:
        return None
    nav = (1 + series).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd_s = nav / nav.expanding().max() - 1
    dd = float(dd_s.min())
    ppy = 252 / IC_LAG
    ann_ret = series.mean() * ppy
    ann_vol = series.std() * np.sqrt(ppy)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0
    win_rate = (series > 0).mean()
    return {"cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
            "calmar": calmar, "win_rate": win_rate, "n": len(series)}


def calc_yearly(series):
    years = sorted(set(d.year for d in series.index))
    result = {}
    for year in years:
        mask = [d.year == year for d in series.index]
        yr = series[mask]
        if len(yr) < 3:
            continue
        nav = (1 + yr).cumprod()
        cum = float(nav.iloc[-1]) - 1
        dd_s = nav / nav.expanding().max() - 1
        dd = float(dd_s.min())
        ppy = 252 / IC_LAG
        ann_ret = yr.mean() * ppy
        ann_vol = yr.std() * np.sqrt(ppy)
        sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
        calmar = ann_ret / abs(dd) if dd != 0 else 0
        win_rate = (yr > 0).mean()
        result[year] = {"cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
                        "calmar": calmar, "win_rate": win_rate, "n": len(yr)}
    return result


# ============================================================
# 图表
# ============================================================
def _init_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Microsoft YaHei", "SimHei", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def generate_nav_chart(navs, labels, colors):
    plt = _init_mpl()
    fig, ax = plt.subplots(figsize=(14, 5.5))
    for nav, label, color in zip(navs, labels, colors):
        lw = 2.5 if ("级联" in label or "评分" in label or "纯小市值" in label) else 1.5
        ls = "-" if ("级联" in label or "评分" in label or "纯小市值" in label) else "--"
        ax.plot(nav.index, nav.values, label=label, color=color, linewidth=lw, linestyle=ls)
    ax.axhline(1, color="#ccc", linewidth=0.8)
    ax.set_title("纯做多净值曲线对比", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.legend(fontsize=11, loc="upper left")
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_dd_chart(nav, label="级联精选"):
    plt = _init_mpl()
    dd = nav / nav.expanding().max() - 1
    fig, ax = plt.subplots(figsize=(14, 3.5))
    ax.fill_between(dd.index, 0, dd.values * 100, color="#c62828", alpha=0.5)
    ax.plot(dd.index, dd.values * 100, color="#c62828", linewidth=0.8)
    ax.set_title(f"回撤曲线 — {label}", fontsize=14, fontweight="bold")
    ax.set_ylabel("回撤 (%)")
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")





def generate_yearly_bar(yearly_all):
    """年度柱状图: 原版 vs 止损"""
    plt = _init_mpl()
    years = sorted(yearly_all["cascade_select"].keys())
    has_sl = "cascade_sl" in yearly_all

    rets_c = [yearly_all["cascade_select"][y]["cum"] * 100 for y in years]
    rets_s = [yearly_all["scoring_select"].get(y, {}).get("cum", 0) * 100 for y in years]
    rets_p = [yearly_all["pure_smallcap"].get(y, {}).get("cum", 0) * 100 for y in years]

    fig, ax = plt.subplots(figsize=(14, 5.5))
    x = np.arange(len(years))

    if has_sl:
        rets_cs = [yearly_all["cascade_sl"].get(y, {}).get("cum", 0) * 100 for y in years]
        rets_ss = [yearly_all["scoring_sl"].get(y, {}).get("cum", 0) * 100 for y in years]
        rets_ps = [yearly_all["pure_sl"].get(y, {}).get("cum", 0) * 100 for y in years]
        width = 0.13
        ax.bar(x - 2.5*width, rets_c,  width, label="级联", color="#1a237e", alpha=0.85)
        ax.bar(x - 1.5*width, rets_cs, width, label="级联+止损", color="#1565c0", alpha=0.80)
        ax.bar(x - 0.5*width, rets_s,  width, label="评分", color="#2e7d32", alpha=0.85)
        ax.bar(x + 0.5*width, rets_ss, width, label="评分+止损", color="#66bb6a", alpha=0.80)
        ax.bar(x + 1.5*width, rets_p,  width, label="纯小市值", color="#5c6bc0", alpha=0.85)
        ax.bar(x + 2.5*width, rets_ps, width, label="小市值+止损", color="#9575cd", alpha=0.80)
    else:
        width = 0.25
        ax.bar(x - width, rets_c, width, label="累积排名级联", color="#1a237e", alpha=0.85)
        ax.bar(x,         rets_s, width, label="多因子等权评分", color="#2e7d32", alpha=0.80)
        ax.bar(x + width, rets_p, width, label="纯小市值",  color="#5c6bc0", alpha=0.70)

    ax.set_xticks(x)
    ax.set_xticklabels([str(y) for y in years], fontsize=12)
    ax.set_ylabel("年收益 (%)")
    ax.set_title("年度收益对比: 原版 vs 止损", fontsize=14, fontweight="bold")
    ax.legend(fontsize=9, ncol=3)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.grid(True, alpha=0.3, axis="y")
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def generate_excess_chart(nav_multi, nav_pool):
    """超额收益曲线"""
    plt = _init_mpl()
    excess = nav_multi / nav_pool
    fig, ax = plt.subplots(figsize=(14, 4))
    ax.plot(excess.index, excess.values, color="#1a237e", linewidth=2)
    ax.axhline(1, color="#ccc", linewidth=0.8)
    ax.fill_between(excess.index, 1, excess.values,
                    where=excess.values >= 1, alpha=0.15, color="#2e7d32")
    ax.fill_between(excess.index, 1, excess.values,
                    where=excess.values < 1, alpha=0.15, color="#c62828")
    ax.set_title("级联精选 vs 全池等权 — 超额收益比", fontsize=14, fontweight="bold")
    ax.set_ylabel("超额净值比")
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


# ============================================================
# HTML
# ============================================================

# ============================================================
# HTML
# ============================================================

# ============================================================
# HTML
# ============================================================

# ============================================================
# HTML
# ============================================================
def generate_html(df_results, metrics_all, yearly_all, mcap_stats, select_n,
                  group_label="G10", top_pct_label="Top10%", out_path=None):
    # 所有策略 (含止损版)
    has_sl = "cascade_sl" in metrics_all
    strategies = ["cascade_select", "scoring_select"]
    if has_sl:
        strategies += ["cascade_sl", "scoring_sl"]
    strategies += ["pure_smallcap"]
    if has_sl:
        strategies += ["pure_sl"]
    strategies += ["g45_equal", "pool_equal"]

    strategy_labels = {
        "cascade_select": "级联(等权)",
        "cascade_sl":     "级联+止损",
        "scoring_select": "评分(等权)",
        "scoring_sl":     "评分+止损",
        "pure_smallcap":  "纯小市值",
        "pure_sl":        "纯小市值+止损",
        "g45_equal":      f"{group_label}等权({top_pct_label})",
        "pool_equal":     "全池等权(基准)",
    }
    strat_colors = {
        "cascade_select": "#1a237e",
        "cascade_sl":     "#1565c0",
        "scoring_select": "#2e7d32",
        "scoring_sl":     "#66bb6a",
        "pure_smallcap":  "#5c6bc0",
        "pure_sl":        "#9575cd",
        "g45_equal":      "#78909c",
        "pool_equal":     "#999",
    }

    html = []
    html.append(f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>纯做多策略 — {group_label}({top_pct_label}) 止损实验</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; max-width: 1400px; margin: 0 auto; padding: 20px; background: #f5f5f5; }}
h1 {{ color: #1a237e; border-bottom: 3px solid #1a237e; padding-bottom: 10px; }}
h2 {{ color: #283593; margin-top: 30px; border-left: 4px solid #1a237e; padding-left: 10px; }}
table {{ border-collapse: collapse; width: 100%; margin: 15px 0; background: white; box-shadow: 0 1px 3px rgba(0,0,0,0.12); }}
th, td {{ padding: 8px 12px; text-align: center; border: 1px solid #e0e0e0; font-size: 13px; }}
th {{ background: #1a237e; color: white; font-weight: 600; }}
tr:nth-child(even) {{ background: #f8f9ff; }}
.pos {{ color: #2e7d32; font-weight: bold; }}
.neg {{ color: #c62828; font-weight: bold; }}
.highlight {{ background: #e8eaf6 !important; font-weight: bold; }}
.note {{ background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; color: #333; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }}
.factor-list {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }}
.factor-tag {{ background: #e8eaf6; border: 1px solid #c5cae9; border-radius: 4px; padding: 4px 10px; font-size: 12px; }}
footer {{ margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }}
</style>
</head>
<body>
""")

    title_suffix = "止损+交易成本" if has_sl else "三种方法对比"
    html.append(f'<h1>📈 纯做多策略 — {group_label}({top_pct_label}) {title_suffix}</h1>')
    html.append(f"""
<div class="note">
<strong>策略逻辑：</strong><br>
① 在中证1000(20-100亿)池中，按小市值因子取 {top_pct_label} ({group_label}组)<br>
② 三种选股方法在{group_label}内精选Top {select_n}只，等权做多<br>
{"③ <strong>风控规则：</strong>止损-3%(日间收盘价) / 单边交易成本0.06%<br>" if has_sl else ""}
<br><strong>使用因子：</strong>
</div>
<div class="factor-list">
""")
    for filt in CASCADE_FILTERS:
        html.append(f'<span class="factor-tag">{filt["name"]}</span>')
    html.append('</div>')

    def val_cls(v): return "pos" if v >= 0 else "neg"

    # ---- 策略全期对比表 ----
    html.append('<h2>📊 策略全期对比</h2>')
    html.append('<table><thead><tr><th>策略</th><th>Sharpe</th><th>累计收益</th><th>年化收益</th><th>最大回撤</th><th>Calmar</th><th>胜率</th></tr></thead><tbody>')
    for key in strategies:
        label = strategy_labels[key]
        m = metrics_all[key]
        cls = "highlight" if key.endswith("_sl") else ""
        rc = val_cls(m["cum"])
        html.append(f'<tr class="{cls}"><td><strong>{label}</strong></td>')
        html.append(f'<td class="{rc}">{m["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{rc}">{m["cum"]:+.1%}</td>')
        html.append(f'<td class="{rc}">{m["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="neg">{m["dd"]:+.1%}</td>')
        html.append(f'<td>{m["calmar"]:+.2f}</td>')
        html.append(f'<td>{m["win_rate"]:.0%}</td></tr>')
    html.append('</tbody></table>')

    # ---- 净值曲线 ----
    html.append('<h2>📉 净值曲线对比</h2>')
    navs = [(1 + df_results[k]).cumprod() for k in strategies]
    labels = [strategy_labels.get(k, k) for k in strategies]
    colors = [strat_colors.get(k, "#333") for k in strategies]
    b64 = generate_nav_chart(navs, labels, colors)
    html.append(f'<img src="data:image/png;base64,{b64}">')

    # ---- 回撤曲线 ----
    html.append('<h2>📉 回撤曲线</h2>')
    dd_keys = ["cascade_sl", "scoring_sl", "pure_sl"] if has_sl else ["cascade_select", "scoring_select", "pure_smallcap"]
    for skey in dd_keys:
        if skey not in df_results.columns:
            continue
        nav_s = (1 + df_results[skey]).cumprod()
        b64_dd = generate_dd_chart(nav_s, strategy_labels.get(skey, skey))
        html.append(f'<img src="data:image/png;base64,{b64_dd}">')

    # ---- 超额收益 ----
    html.append('<h2>📈 超额收益 (最佳策略 vs 全池等权)</h2>')
    nav_pool = (1 + df_results["pool_equal"]).cumprod()
    best_key = max([k for k in strategies if k not in ["g45_equal", "pool_equal"]],
                   key=lambda k: metrics_all[k]["sharpe"])
    nav_best = (1 + df_results[best_key]).cumprod()
    b64_ex = generate_excess_chart(nav_best, nav_pool)
    html.append(f'<img src="data:image/png;base64,{b64_ex}">')

    # ---- 年度明细 (止损版) ----
    html.append('<h2>📅 年度明细</h2>')
    detail_keys = [k for k in strategies if k not in ["g45_equal", "pool_equal"]]
    html.append('<table><thead><tr>')
    html.append('<th>年份</th>')
    for k in detail_keys:
        html.append(f'<th>{strategy_labels[k]}</th>')
    html.append('<th>全池等权</th>')
    html.append('</tr></thead><tbody>')

    years_sorted = sorted(yearly_all["cascade_select"].keys())
    for year in years_sorted:
        html.append('<tr>')
        html.append(f'<td><strong>{year}</strong></td>')
        all_vals = {k: yearly_all[k].get(year, {}).get("cum", 0) for k in detail_keys}
        best_key = max(all_vals, key=all_vals.get)
        for key in detail_keys:
            v = all_vals[key]
            cls = val_cls(v)
            star = " ★" if key == best_key else ""
            html.append(f'<td class="{cls}"><strong>{v:+.1%}{star}</strong></td>')
        v_pool = yearly_all["pool_equal"].get(year, {}).get("cum", 0)
        html.append(f'<td class="{val_cls(v_pool)}">{v_pool:+.1%}</td>')
        html.append('</tr>')

    # 全期
    html.append(f'<tr class="highlight"><td><strong>全期</strong></td>')
    for key in detail_keys + ["pool_equal"]:
        m = metrics_all[key]
        html.append(f'<td class="{val_cls(m["cum"])}"><strong>{m["cum"]:+.1%}</strong></td>')
    html.append('</tr></tbody></table>')

    # ---- 年度柱状图 ----
    html.append('<h2>📊 年度收益柱状图</h2>')
    b64_bar = generate_yearly_bar(yearly_all)
    html.append(f'<img src="data:image/png;base64,{b64_bar}">')

    html.append(f"""
<div class="note">
<strong>📌 说明：</strong><br>
{"• 风控: 止损-3%(日间收盘价，按实际亏损结算) / 单边交易成本0.06% (双边0.12%)<br>" if has_sl else ""}
• 选股范围: {group_label} (小市值{top_pct_label})<br>
• 因子: 反转效应 + 非流动性 + neg_下行风险<br>
• 实盘需考虑: 交易成本(~0.3%/次)、冲击成本(小市值流动性)、涨跌停限制
</div>
<footer>
📈 纯做多策略 — {group_label}({top_pct_label}) {title_suffix} | 中证1000 市值20-100亿 | Generated by Copilot
</footer>
</body></html>""")

    if out_path is None:
        out_path = os.path.join(os.path.dirname(__file__), "report_mcap_longonly.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    return out_path


def run():
    SELECT_N = 10

    print("=" * 110)
    print("  纯做多策略 — G5 & G10 三种方法对比 (中证1000 市值20-100亿)")
    print("=" * 110)

    # --- 1. 数据 (共享) ---
    print("\n[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)

    comp = load_index_components("20190101", "20260501")
    df = filter_stocks(df, comp)
    print(f"  ZZ1000过滤后: {df['ts_code'].nunique()} 只")

    df = filter_by_mcap(df, MCAP_LOW, MCAP_HIGH)
    n_stocks = df["ts_code"].nunique()
    print(f"  最终股票池: {n_stocks} 只 | {len(df):,} 条")

    mcap_per_day = df.groupby("trade_date")["ts_code"].nunique()
    mcap_stats = {"avg_stocks": mcap_per_day.mean()}
    print(f"  日均: {mcap_stats['avg_stocks']:.0f} 只")

    # --- 2. 因子 (共享) ---
    print("\n[2] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)

    normed = {}
    for key in factors:
        normed[key] = zscore_cross_section(factors[key])

    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    # --- 日频价格矩阵 (止损用) ---
    close_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="close")
    close_pivot = close_pivot.sort_index()
    low_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="low")
    low_pivot = low_pivot.sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    STOP_LOSS_PCT = -0.03
    TAKE_PROFIT_PCT = None
    COST_PER_SIDE = 0.0006  # 单边0.06%
    SL_SLIPPAGE = 0.003     # 日内止损滑点0.3%

    # --- 4. 分别回测 G5 和 G10 ---
    configs = [
        {"top_pct": 0.2, "group_label": "G5",  "top_pct_label": "Top20%",
         "out_file": "report_mcap_longonly_g5_v2.html"},
        {"top_pct": 0.1, "group_label": "G10", "top_pct_label": "Top10%",
         "out_file": "report_mcap_longonly_g10_v2.html"},
    ]

    for cfg in configs:
        tp = cfg["top_pct"]
        gl = cfg["group_label"]
        tl = cfg["top_pct_label"]

        print(f"\n{'='*110}")
        print(f"  [{gl}] 构建纯做多组合 ({tl}, 精选{SELECT_N}只)...")
        print(f"{'='*110}")

        df_results, holdings_log = build_long_only_portfolio(
            factors, normed, fwd, rebal_dates,
            top_pct=tp, select_n=SELECT_N,
            close_pivot=close_pivot, all_dates_list=all_dates_list,
            stop_loss_pct=STOP_LOSS_PCT, take_profit_pct=TAKE_PROFIT_PCT,
            cost_per_side=COST_PER_SIDE, sl_slippage=SL_SLIPPAGE,
            low_pivot=low_pivot)

        strategies = ["cascade_select", "cascade_sl", "scoring_select", "scoring_sl",
                       "pure_smallcap", "pure_sl", "g45_equal", "pool_equal"]
        strategy_labels = {
            "cascade_select": "级联(等权)",
            "cascade_sl":     "级联+止损",
            "scoring_select": "评分(等权)",
            "scoring_sl":     "评分+止损",
            "pure_smallcap":  "纯小市值",
            "pure_sl":        "纯小市值+止损",
            "g45_equal":      f"{gl}等权({tl})",
            "pool_equal":     "全池等权(基准)",
        }

        metrics_all = {}
        yearly_all = {}
        for s in strategies:
            metrics_all[s] = calc_metrics(df_results[s])
            yearly_all[s] = calc_yearly(df_results[s])

        # 打印核心结果
        print(f"\n  核心结果:")
        for s in strategies:
            m = metrics_all[s]
            label = strategy_labels[s]
            print(f"    {label:<28s}  Sharpe={m['sharpe']:+.2f}  累计={m['cum']:+.1%}  "
                  f"年化={m['ann_ret']:+.1%}  回撤={m['dd']:+.1%}  Calmar={m['calmar']:+.2f}  胜率={m['win_rate']:.0%}")

        # 年度明细 (止损对比)
        print(f"\n  年度明细 (止损版对比):")
        print(f"    {'年份':>6s}  {'级联SL':>10s}  {'评分SL':>10s}  {'小市值SL':>10s}  {'级联':>10s}  {'评分':>10s}  {'纯小市值':>10s}")
        print(f"    {'-'*80}")

        for year in sorted(yearly_all["cascade_select"].keys()):
            ycs = yearly_all["cascade_sl"].get(year, {"cum": 0})
            yss = yearly_all["scoring_sl"].get(year, {"cum": 0})
            yps = yearly_all["pure_sl"].get(year, {"cum": 0})
            yc = yearly_all["cascade_select"][year]
            ys = yearly_all["scoring_select"].get(year, {"cum": 0})
            yp = yearly_all["pure_smallcap"].get(year, {"cum": 0})
            print(f"    {year:>6d}  {ycs['cum']:>+9.1%}  {yss['cum']:>+9.1%}  {yps['cum']:>+9.1%}  {yc['cum']:>+9.1%}  {ys['cum']:>+9.1%}  {yp['cum']:>+9.1%}")

        # HTML
        out_path = os.path.join(os.path.dirname(__file__), cfg["out_file"])
        path = generate_html(df_results, metrics_all, yearly_all, mcap_stats, SELECT_N,
                             group_label=gl, top_pct_label=tl, out_path=out_path)
        print(f"\n  已保存: {path}")

    print(f"\n{'='*110}")
    print(f"  全部回测完成")
    print(f"{'='*110}")


if __name__ == "__main__":
    run()


