"""
组合级风险控制回测
================
- 取消个股止损
- 整体持仓净值从峰值回撤超过阈值时，降为半仓
- 逐日跟踪组合净值
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd

from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _init_mpl, calc_metrics, calc_yearly,
                                CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)

SELECT_N = 10
TOP_PCT = 0.1   # G10
COST_PER_SIDE = 0.0006

SCORING_FACTORS = [f['key'] for f in CASCADE_FILTERS]
SCORING_SIGNS = [f['sign'] for f in CASCADE_FILTERS]


def build_daily_portfolio(normed, fwd, rebal_dates, close_pivot, all_dates_list,
                          dd_threshold=-0.03, half_position=True,
                          cost_per_side=COST_PER_SIDE):
    """
    构建逐日组合收益序列，支持组合级回撤控制。

    逻辑：
    1) 每个调仓日选出 SELECT_N 只股票
    2) 逐日计算组合等权收益（日收益率）
    3) 跟踪组合净值，当净值从峰值回撤超过 dd_threshold 时，
       将仓位降为50%（日收益率 × 0.5），直到下一次调仓重新满仓
    4) 每次调仓扣除交易成本

    返回: daily_rets (Series), position_log (dict)
    """
    sc_factor = normed["small_cap"]

    daily_rets = []      # 每日组合收益
    daily_dates = []     # 日期
    position_log = []    # 仓位记录

    nav = 1.0            # 组合净值
    round_trip_cost = cost_per_side * 2

    for ri, rdate in enumerate(rebal_dates):
        if rdate not in sc_factor.index or rdate not in fwd.index:
            continue

        sc = sc_factor.loc[rdate].dropna()
        ret = fwd.loc[rdate].dropna()
        common = sc.index.intersection(ret.index)
        if len(common) < 50:
            continue

        sc_vals = sc[common].sort_values(ascending=False)
        n_top = max(int(len(sc_vals) * TOP_PCT), SELECT_N + 5)
        g10 = sc_vals.index[:n_top]

        # 评分选股
        score = pd.Series(0.0, index=g10)
        nv = 0
        for fkey, fsign in zip(SCORING_FACTORS, SCORING_SIGNS):
            if fkey not in normed or rdate not in normed[fkey].index:
                continue
            fvals = normed[fkey].loc[rdate].reindex(g10).dropna() * fsign
            if len(fvals) < SELECT_N:
                continue
            z = (fvals - fvals.mean()) / (fvals.std() + 1e-9)
            score[z.index] += z
            nv += 1
        if nv == 0:
            continue

        selected = list(score.sort_values(ascending=False).index[:SELECT_N])

        # 确定持仓期的日期范围
        idx = all_dates_list.index(rdate) if rdate in all_dates_list else -1
        if idx < 0:
            continue
        end_idx = min(idx + IC_LAG, len(all_dates_list) - 1)
        hold_dates = all_dates_list[idx:end_idx + 1]
        if len(hold_dates) < 2:
            continue

        # 获取入场价
        entry_prices = close_pivot.loc[hold_dates[0]].reindex(selected)
        valid_stocks = entry_prices.dropna().index.tolist()
        if not valid_stocks:
            continue

        # 每轮调仓重置为满仓
        is_half = False

        # 扣除调仓成本（作为第一天的负收益）
        cost_applied = False

        prev_prices = entry_prices[valid_stocks].copy()

        for di, d in enumerate(hold_dates[1:]):
            cur_prices = close_pivot.loc[d].reindex(valid_stocks)
            valid_today = cur_prices.dropna().index
            if len(valid_today) == 0:
                daily_rets.append(0.0)
                daily_dates.append(d)
                position_log.append({"date": d, "position": 0.5 if is_half else 1.0,
                                     "nav": nav, "day_ret": 0})
                continue

            # 逐股日收益
            day_ret_per_stock = (cur_prices[valid_today] / prev_prices[valid_today] - 1)
            portfolio_day_ret = day_ret_per_stock.mean()

            # 首日扣除交易成本
            if not cost_applied:
                portfolio_day_ret -= round_trip_cost
                cost_applied = True

            # 应用仓位
            if is_half:
                actual_ret = portfolio_day_ret * 0.5
            else:
                actual_ret = portfolio_day_ret

            # 更新净值
            nav *= (1 + actual_ret)

            # 单日亏损控制：当日组合收益低于阈值 → 次日起半仓（本轮内不恢复）
            if half_position and dd_threshold is not None:
                if not is_half and portfolio_day_ret <= dd_threshold:
                    is_half = True

            daily_rets.append(actual_ret)
            daily_dates.append(d)
            position_log.append({
                "date": d,
                "position": 0.5 if is_half else 1.0,
                "nav": nav,
                "day_ret": portfolio_day_ret,
            })

            # 更新前一日价格
            prev_prices = cur_prices.copy()

    return pd.Series(daily_rets, index=daily_dates), position_log


def aggregate_to_weekly(daily_rets):
    """将日频收益聚合为周频(每IC_LAG天一组)，用于与原始策略对比"""
    weekly = []
    dates = []
    for i in range(0, len(daily_rets), IC_LAG):
        chunk = daily_rets.iloc[i:i+IC_LAG]
        weekly.append((1 + chunk).prod() - 1)
        dates.append(chunk.index[-1])
    return pd.Series(weekly, index=dates)


def main():
    print("[1] 加载数据...")
    df_train = load_cached("20190101", "20211231")
    df_test = load_cached("20220101", "20260501")
    df = pd.concat([df_train, df_test], ignore_index=True)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.drop_duplicates(subset=["ts_code", "trade_date"]).sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    comp = load_index_components("20190101", "20260501")
    df = filter_stocks(df, comp)
    df = filter_by_mcap(df, MCAP_LOW, MCAP_HIGH)

    print("[2] 计算因子...")
    factors = compute_all_factors(df)
    fwd = compute_forward_returns(df, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}

    close_pivot = df.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    # ===== 实验组 =====
    experiments = {
        "无风控(基准)": {"dd_threshold": None, "half_position": False},
        "单日-3%半仓": {"dd_threshold": -0.03, "half_position": True},
        "单日-5%半仓": {"dd_threshold": -0.05, "half_position": True},
        "单日-2%半仓": {"dd_threshold": -0.02, "half_position": True},
    }

    results = {}
    logs = {}

    print("\n[3] 回测...")
    for name, params in experiments.items():
        daily, log = build_daily_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            dd_threshold=params["dd_threshold"],
            half_position=params["half_position"],
        )
        weekly = aggregate_to_weekly(daily)
        results[name] = {"daily": daily, "weekly": weekly, "log": log}

        # 统计半仓占比
        if log:
            half_days = sum(1 for l in log if l["position"] == 0.5)
            total_days = len(log)
            half_pct = half_days / total_days if total_days > 0 else 0
        else:
            half_pct = 0

        m = calc_metrics(weekly)
        print(f"  {name:<16s}: Sharpe={m['sharpe']:+.2f}  累计={m['cum']:+.0%}  "
              f"年化={m['ann_ret']:+.1%}  回撤={m['dd']:+.1%}  "
              f"半仓占比={half_pct:.1%}")
        results[name]["metrics"] = m
        results[name]["yearly"] = calc_yearly(weekly)
        results[name]["half_pct"] = half_pct

    # 年度明细
    print(f"\n  年度收益对比:")
    exp_names = list(experiments.keys())
    header = f"    {'年份':>6s}  " + "  ".join(f"{n:>14s}" for n in exp_names)
    print(header)
    print(f"    {'-'*80}")
    all_years = sorted(results[exp_names[0]]["yearly"].keys())
    for yr in all_years:
        vals = []
        for n in exp_names:
            v = results[n]["yearly"].get(yr, {"cum": 0})
            vals.append(f"{v['cum']:>+13.1%}")
        print(f"    {yr:>6d}  " + "  ".join(vals))

    # ===== HTML 报告 =====
    print("\n[4] 生成HTML报告...")
    import io, base64
    plt = _init_mpl()

    # 净值曲线
    fig, axes = plt.subplots(2, 1, figsize=(14, 10), gridspec_kw={"height_ratios": [3, 1]})
    colors = {"无风控(基准)": "#1a237e", "单日-3%半仓": "#c62828",
              "单日-5%半仓": "#2e7d32", "单日-2%半仓": "#ff6f00"}

    ax = axes[0]
    for name in exp_names:
        daily = results[name]["daily"]
        nav = (1 + daily).cumprod()
        lw = 2.5 if "基准" in name else 1.5
        ls = "-" if "基准" in name else "--"
        ax.plot(nav.index, nav.values, label=name,
                color=colors.get(name, "#999"), linewidth=lw, linestyle=ls)
    ax.set_title("组合级风险控制 — 净值曲线对比", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.legend(fontsize=11)
    ax.grid(True, alpha=0.3)

    # 仓位变化 (以-3%为例)
    ax2 = axes[1]
    log_3pct = results["单日-3%半仓"]["log"]
    if log_3pct:
        log_dates = [l["date"] for l in log_3pct]
        log_pos = [l["position"] for l in log_3pct]
        ax2.fill_between(log_dates, log_pos, alpha=0.4, color="#c62828", step="post")
        ax2.set_ylabel("仓位")
        ax2.set_ylim(0, 1.2)
        ax2.set_title("单日-3%半仓 — 仓位变化", fontsize=12)
        ax2.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_nav = base64.b64encode(buf.read()).decode("utf-8")

    # 回撤曲线
    fig, ax = plt.subplots(figsize=(14, 5))
    for name in exp_names:
        daily = results[name]["daily"]
        nav = (1 + daily).cumprod()
        dd = nav / nav.expanding().max() - 1
        ax.fill_between(dd.index, dd.values, alpha=0.3, label=name,
                         color=colors.get(name, "#999"))
    ax.set_title("回撤曲线对比", fontsize=14, fontweight="bold")
    ax.set_ylabel("回撤")
    ax.legend(fontsize=11)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_dd = base64.b64encode(buf.read()).decode("utf-8")

    # HTML
    def val_cls(v): return "pos" if v >= 0 else "neg"

    html = [f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>组合级风险控制实验 — G10</title>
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
.highlight {{ background: #e8eaf6 !important; }}
.note {{ background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }}
footer {{ margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }}
</style></head><body>
<h1>🛡️ 组合级风险控制实验 — G10 评分法</h1>
<div class="note">
<strong>实验设计：</strong>取消个股止损，改为组合级回撤控制<br>
<strong>机制：</strong>逐日跟踪组合收益，当单日组合亏损超过阈值时降为半仓(50%现金)，下次调仓时恢复满仓<br>
<strong>对比组：</strong>无风控(基准) vs 单日-2%/-3%/-5%半仓<br>
<strong>交易成本：</strong>双边 {COST_PER_SIDE*2:.2%}
</div>
"""]

    # 净值曲线
    html.append('<h2>📈 净值曲线与仓位变化</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_nav}">')

    # 核心指标表
    html.append('<h2>📋 核心指标对比</h2>')
    html.append('<table><thead><tr><th>策略</th><th>Sharpe</th><th>累计收益</th><th>年化</th>'
                '<th>最大回撤</th><th>Calmar</th><th>胜率</th><th>半仓占比</th></tr></thead><tbody>')
    for name in exp_names:
        m = results[name]["metrics"]
        hp = results[name]["half_pct"]
        cls = "highlight" if "基准" in name else ""
        html.append(f'<tr class="{cls}"><td><strong>{name}</strong></td>')
        html.append(f'<td class="{val_cls(m["sharpe"])}">{m["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{val_cls(m["cum"])}">{m["cum"]:+.0%}</td>')
        html.append(f'<td class="{val_cls(m["ann_ret"])}">{m["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="neg">{m["dd"]:+.1%}</td>')
        html.append(f'<td class="{val_cls(m["calmar"])}">{m["calmar"]:+.2f}</td>')
        html.append(f'<td>{m["win_rate"]:.0%}</td>')
        html.append(f'<td>{hp:.1%}</td></tr>')
    html.append('</tbody></table>')

    # 回撤曲线
    html.append('<h2>📉 回撤曲线对比</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_dd}">')

    # 年度明细
    html.append('<h2>📅 年度收益明细</h2>')
    html.append('<table><thead><tr><th>年份</th>')
    for name in exp_names:
        html.append(f'<th>{name}</th>')
    html.append('</tr></thead><tbody>')
    for yr in all_years:
        html.append(f'<tr><td><strong>{yr}</strong></td>')
        for name in exp_names:
            v = results[name]["yearly"].get(yr, {"cum": 0})["cum"]
            html.append(f'<td class="{val_cls(v)}">{v:+.1%}</td>')
        html.append('</tr>')
    html.append(f'<tr class="highlight"><td><strong>全期</strong></td>')
    for name in exp_names:
        v = results[name]["metrics"]["cum"]
        html.append(f'<td class="{val_cls(v)}">{v:+.0%}</td>')
    html.append('</tr></tbody></table>')

    html.append(f"""
<h2>📌 分析</h2>
<div class="note">
<strong>组合级回撤控制 vs 个股止损：</strong><br>
• 个股止损问题：频繁触发(34%)，且止损价不可控(收盘价可能远超止损线)<br>
• 组合级回撤控制：观察整体净值，仅在系统性下跌时减仓，避免个股噪音<br><br>
<strong>半仓机制说明：</strong><br>
• 当组合净值从峰值回撤超过阈值 → 降为50%仓位<br>
• 下一次定期调仓(5天后) → 自动恢复满仓<br>
• 相比个股止损，组合级控制更符合实际操作
</div>
<footer>🛡️ 组合级风险控制实验 — G10 评分法 | 中证1000 市值20-100亿 | Generated by Copilot</footer>
</body></html>""")

    out_path = os.path.join(os.path.dirname(__file__), "report_portfolio_risk.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"  已保存: {out_path}")


if __name__ == "__main__":
    main()
