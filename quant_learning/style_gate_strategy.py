"""
风格门控策略 — SMB风格因子控仓
==============================
RS = R(小盘) - R(大盘)，用中证1000等权 vs 大市值股票等权代理
if RS_MA20 > 0: position = 1.0
else: position = 0.3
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


def compute_smb_signal(df, comp):
    """
    计算 RS = R(小盘) - R(大盘) 的MA20信号。
    小盘: 中证1000成分股等权日收益
    大盘: 市值最大的300只股票等权日收益（代理沪深300）
    返回: Series of RS_MA20 indexed by trade_date
    """
    df = df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.sort_values(["ts_code", "trade_date"])
    df["daily_ret"] = df.groupby("ts_code")["close"].pct_change()

    # 中证1000成分股日收益 (小盘)
    if comp:
        snap_dates = sorted(comp.keys())
        # 为每一天分配成分股
        all_dates = sorted(df["trade_date"].unique())
        zz1000_codes_by_date = {}
        si = 0
        for d in all_dates:
            while si + 1 < len(snap_dates) and snap_dates[si + 1] <= d:
                si += 1
            if snap_dates[si] <= d:
                zz1000_codes_by_date[d] = comp[snap_dates[si]]
    else:
        zz1000_codes_by_date = {}

    # 按日计算小盘和大盘收益
    daily_data = []
    for date, grp in df.groupby("trade_date"):
        grp_valid = grp.dropna(subset=["daily_ret", "total_mv"])
        if len(grp_valid) < 100:
            continue

        # 小盘: 中证1000成分 + 市值20-100亿
        zz_codes = zz1000_codes_by_date.get(date, set())
        small = grp_valid[grp_valid["ts_code"].isin(zz_codes) &
                          (grp_valid["total_mv"] >= MCAP_LOW) &
                          (grp_valid["total_mv"] <= MCAP_HIGH)]
        # 大盘: 市值最大的300只
        large = grp_valid.nlargest(300, "total_mv")

        if len(small) < 50 or len(large) < 50:
            continue

        r_small = small["daily_ret"].mean()
        r_large = large["daily_ret"].mean()
        daily_data.append({"date": date, "r_small": r_small, "r_large": r_large})

    rs_df = pd.DataFrame(daily_data).set_index("date").sort_index()
    rs_df["RS"] = rs_df["r_small"] - rs_df["r_large"]
    rs_df["RS_cum"] = rs_df["RS"].cumsum()  # 累计相对强弱
    rs_df["RS_MA20"] = rs_df["RS_cum"].rolling(20).mean().diff()  # MA20趋势
    # 更简洁: 用日RS的20日均值作为信号
    rs_df["RS_MA20_simple"] = rs_df["RS"].rolling(20).mean()

    return rs_df["RS_MA20_simple"]


def build_style_gated_portfolio(normed, fwd, rebal_dates, close_pivot, all_dates_list,
                                 rs_signal, gate_threshold=0.0,
                                 full_pos=1.0, reduced_pos=0.3,
                                 cost_per_side=COST_PER_SIDE):
    """
    风格门控组合:
    - 每日检查 RS_MA20 信号
    - RS_MA20 > threshold → 满仓
    - RS_MA20 <= threshold → 降仓至 reduced_pos
    """
    sc_factor = normed["small_cap"]

    daily_rets = []
    daily_dates = []
    position_log = []

    nav = 1.0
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

        # 持仓期日期
        idx = all_dates_list.index(rdate) if rdate in all_dates_list else -1
        if idx < 0:
            continue
        end_idx = min(idx + IC_LAG, len(all_dates_list) - 1)
        hold_dates = all_dates_list[idx:end_idx + 1]
        if len(hold_dates) < 2:
            continue

        entry_prices = close_pivot.loc[hold_dates[0]].reindex(selected)
        valid_stocks = entry_prices.dropna().index.tolist()
        if not valid_stocks:
            continue

        cost_applied = False
        prev_prices = entry_prices[valid_stocks].copy()

        for di, d in enumerate(hold_dates[1:]):
            cur_prices = close_pivot.loc[d].reindex(valid_stocks)
            valid_today = cur_prices.dropna().index
            if len(valid_today) == 0:
                daily_rets.append(0.0)
                daily_dates.append(d)
                position_log.append({"date": d, "position": full_pos, "rs": None})
                continue

            # 日收益
            day_ret = (cur_prices[valid_today] / prev_prices[valid_today] - 1).mean()
            if not cost_applied:
                day_ret -= round_trip_cost
                cost_applied = True

            # 查询当日RS_MA20信号决定仓位
            rs_val = rs_signal.get(d, None) if hasattr(rs_signal, 'get') else (
                rs_signal.loc[d] if d in rs_signal.index else None)
            if rs_val is not None and not np.isnan(rs_val):
                pos = full_pos if rs_val > gate_threshold else reduced_pos
            else:
                pos = full_pos  # 无信号时满仓

            actual_ret = day_ret * pos
            nav *= (1 + actual_ret)

            daily_rets.append(actual_ret)
            daily_dates.append(d)
            position_log.append({"date": d, "position": pos, "rs": rs_val})

            prev_prices = cur_prices.copy()

    return pd.Series(daily_rets, index=daily_dates), position_log


def aggregate_to_weekly(daily_rets):
    weekly = []
    dates = []
    for i in range(0, len(daily_rets), IC_LAG):
        chunk = daily_rets.iloc[i:i+IC_LAG]
        if len(chunk) > 0:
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
    df_filtered = filter_stocks(df, comp)
    df_filtered = filter_by_mcap(df_filtered, MCAP_LOW, MCAP_HIGH)

    print("\n[2] 计算SMB风格信号...")
    rs_signal = compute_smb_signal(df, comp)
    print(f"  RS_MA20信号: {len(rs_signal)} 天")
    print(f"  RS>0占比: {(rs_signal > 0).mean():.1%}")
    print(f"  RS<=0占比: {(rs_signal <= 0).mean():.1%}")

    print("\n[3] 计算因子...")
    factors = compute_all_factors(df_filtered)
    fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}

    close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    # ===== 实验 =====
    print("\n[4] 回测...")
    experiments = {
        "无门控(基准)": {"gate_threshold": None},
        "RS门控(30%)": {"gate_threshold": 0.0, "reduced_pos": 0.3},
        "RS门控(50%)": {"gate_threshold": 0.0, "reduced_pos": 0.5},
        "RS门控(0%)":  {"gate_threshold": 0.0, "reduced_pos": 0.0},
    }

    results = {}
    for name, params in experiments.items():
        if params.get("gate_threshold") is None:
            # 基准: 不做门控，全满仓
            daily, log = build_style_gated_portfolio(
                normed, fwd, rebal_dates, close_pivot, all_dates_list,
                rs_signal, gate_threshold=-999, full_pos=1.0, reduced_pos=1.0)
        else:
            daily, log = build_style_gated_portfolio(
                normed, fwd, rebal_dates, close_pivot, all_dates_list,
                rs_signal, gate_threshold=params["gate_threshold"],
                full_pos=1.0, reduced_pos=params["reduced_pos"])

        weekly = aggregate_to_weekly(daily)
        m = calc_metrics(weekly)

        # 统计低仓占比
        if log:
            low_days = sum(1 for l in log if l["position"] < 1.0)
            low_pct = low_days / len(log)
        else:
            low_pct = 0

        results[name] = {"daily": daily, "weekly": weekly, "log": log,
                         "metrics": m, "yearly": calc_yearly(weekly), "low_pct": low_pct}
        print(f"  {name:<16s}: Sharpe={m['sharpe']:+.2f}  累计={m['cum']:+.0%}  "
              f"年化={m['ann_ret']:+.1%}  回撤={m['dd']:+.1%}  "
              f"降仓占比={low_pct:.1%}")

    # 年度对比
    print(f"\n  年度收益对比:")
    exp_names = list(experiments.keys())
    all_years = sorted(results[exp_names[0]]["yearly"].keys())
    print(f"    {'年份':>6s}  " + "  ".join(f"{n:>14s}" for n in exp_names))
    print(f"    {'-'*80}")
    for yr in all_years:
        vals = [f"{results[n]['yearly'].get(yr, {'cum':0})['cum']:>+13.1%}" for n in exp_names]
        print(f"    {yr:>6d}  " + "  ".join(vals))

    # ===== HTML =====
    print("\n[5] 生成HTML报告...")
    import io, base64
    plt = _init_mpl()

    # 净值 + RS信号 + 仓位
    fig, axes = plt.subplots(3, 1, figsize=(14, 12), gridspec_kw={"height_ratios": [3, 1.5, 1]})

    colors_map = {"无门控(基准)": "#1a237e", "RS门控(30%)": "#c62828",
                  "RS门控(50%)": "#2e7d32", "RS门控(0%)": "#ff6f00"}
    ax = axes[0]
    for name in exp_names:
        daily = results[name]["daily"]
        nav = (1 + daily).cumprod()
        lw = 2.5 if "基准" in name else 1.5
        ax.plot(nav.index, nav.values, label=name,
                color=colors_map.get(name, "#999"), linewidth=lw)
    ax.set_title("SMB风格门控 — 净值曲线", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值")
    ax.legend(fontsize=11)
    ax.grid(True, alpha=0.3)

    # RS信号
    ax2 = axes[1]
    rs_plot = rs_signal.dropna()
    ax2.plot(rs_plot.index, rs_plot.values, color="#1a237e", linewidth=0.8, alpha=0.7)
    ax2.axhline(0, color="red", linewidth=1.5, linestyle="--")
    ax2.fill_between(rs_plot.index, rs_plot.values, 0,
                     where=rs_plot.values > 0, alpha=0.3, color="#2e7d32", label="小盘强势")
    ax2.fill_between(rs_plot.index, rs_plot.values, 0,
                     where=rs_plot.values <= 0, alpha=0.3, color="#c62828", label="大盘强势")
    ax2.set_title("RS_MA20 = MA20(R_小盘 - R_大盘)", fontsize=12)
    ax2.set_ylabel("RS_MA20")
    ax2.legend(fontsize=10)
    ax2.grid(True, alpha=0.3)

    # 仓位
    ax3 = axes[2]
    log_30 = results["RS门控(30%)"]["log"]
    if log_30:
        log_dates = [l["date"] for l in log_30]
        log_pos = [l["position"] for l in log_30]
        ax3.fill_between(log_dates, log_pos, alpha=0.5, color="#c62828", step="post")
    ax3.set_ylabel("仓位")
    ax3.set_ylim(0, 1.2)
    ax3.set_title("RS门控(30%) — 仓位变化", fontsize=12)
    ax3.grid(True, alpha=0.3)

    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_main = base64.b64encode(buf.read()).decode("utf-8")

    def val_cls(v): return "pos" if v >= 0 else "neg"

    html = [f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>SMB风格门控策略 — G10</title>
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
<h1>📊 SMB风格门控策略 — G10 评分法</h1>
<div class="note">
<strong>核心思路：</strong>策略依赖小盘风格，当小盘风格走弱时降低仓位保护<br>
<strong>信号：</strong>RS = R(中证1000等权) - R(大盘Top300等权)，取20日均值<br>
<strong>门控规则：</strong>RS_MA20 > 0 → 满仓(100%) | RS_MA20 ≤ 0 → 降仓(30%/50%/0%)<br>
<strong>调仓频率：</strong>每{IC_LAG}天选股，每日检查RS信号调整仓位<br>
<strong>交易成本：</strong>双边 {COST_PER_SIDE*2:.2%}（仅选股换仓时扣除）
</div>
"""]

    html.append('<h2>📈 净值曲线 & RS信号 & 仓位</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_main}">')

    html.append('<h2>📋 核心指标对比</h2>')
    html.append('<table><thead><tr><th>策略</th><th>Sharpe</th><th>累计收益</th><th>年化</th>'
                '<th>最大回撤</th><th>Calmar</th><th>胜率</th><th>降仓占比</th></tr></thead><tbody>')
    for name in exp_names:
        m = results[name]["metrics"]
        lp = results[name]["low_pct"]
        cls = "highlight" if "基准" in name else ""
        html.append(f'<tr class="{cls}"><td><strong>{name}</strong></td>')
        html.append(f'<td class="{val_cls(m["sharpe"])}">{m["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{val_cls(m["cum"])}">{m["cum"]:+.0%}</td>')
        html.append(f'<td class="{val_cls(m["ann_ret"])}">{m["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="neg">{m["dd"]:+.1%}</td>')
        html.append(f'<td class="{val_cls(m["calmar"])}">{m["calmar"]:+.2f}</td>')
        html.append(f'<td>{m["win_rate"]:.0%}</td>')
        html.append(f'<td>{lp:.1%}</td></tr>')
    html.append('</tbody></table>')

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
        html.append(f'<td class="{val_cls(results[name]["metrics"]["cum"])}">{results[name]["metrics"]["cum"]:+.0%}</td>')
    html.append('</tr></tbody></table>')

    html.append(f"""
<h2>📌 分析</h2>
<div class="note">
<strong>风格门控逻辑：</strong><br>
• 小盘策略的收益来源与小盘风格强弱高度相关<br>
• 当大盘股跑赢小盘股(RS_MA20≤0)时，说明市场风格不利，降仓保护<br>
• 当小盘股跑赢大盘股(RS_MA20>0)时，说明风格有利，满仓参与<br><br>
<strong>vs 止损机制：</strong><br>
• 个股止损：被动防御，频繁触发，理想价格不可实现<br>
• 风格门控：主动管理，基于市场风格状态，可实际执行
</div>
<footer>📊 SMB风格门控策略 | 中证1000 市值20-100亿 | Generated by Copilot</footer>
</body></html>""")

    out_path = os.path.join(os.path.dirname(__file__), "report_style_gate.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"  已保存: {out_path}")


if __name__ == "__main__":
    main()
