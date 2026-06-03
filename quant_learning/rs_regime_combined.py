"""
RS风格门控(MA3) + 牛市环境排除 — 综合报告
==========================================
实验组:
  1) 无风控(基准)
  2) RS_MA3门控(0%)
  3) 牛市环境排除(bull_trend + bull_volatile空仓)
  4) RS_MA3 + 牛市环境排除(叠加)
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
import io, base64

from alpha_factors import compute_all_factors
from factor_analysis import compute_forward_returns
from multi_factor import zscore_cross_section
from config import IC_LAG
from regime_aware_model import detect_vol_regime, detect_trend_regime, classify_market_regime
from run_mcap_longonly import (load_cached, load_index_components, filter_stocks,
                                filter_by_mcap, _init_mpl, calc_metrics, calc_yearly,
                                CASCADE_FILTERS, MCAP_LOW, MCAP_HIGH)

SELECT_N = 10
TOP_PCT = 0.1
COST_PER_SIDE = 0.0006
RS_MA_PERIOD = 3

SCORING_FACTORS = [f['key'] for f in CASCADE_FILTERS]
SCORING_SIGNS = [f['sign'] for f in CASCADE_FILTERS]
SKIP_REGIMES = {"bull_trend", "bull_volatile"}


def compute_smb_signal(df, comp, ma_period=RS_MA_PERIOD):
    df = df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.sort_values(["ts_code", "trade_date"])
    df["daily_ret"] = df.groupby("ts_code")["close"].pct_change()

    if comp:
        snap_dates = sorted(comp.keys())
        all_dates = sorted(df["trade_date"].unique())
        zz1000_by_date = {}
        si = 0
        for d in all_dates:
            while si + 1 < len(snap_dates) and snap_dates[si + 1] <= d:
                si += 1
            if snap_dates[si] <= d:
                zz1000_by_date[d] = comp[snap_dates[si]]
    else:
        zz1000_by_date = {}

    daily_data = []
    for date, grp in df.groupby("trade_date"):
        grp_valid = grp.dropna(subset=["daily_ret", "total_mv"])
        if len(grp_valid) < 100:
            continue
        zz_codes = zz1000_by_date.get(date, set())
        small = grp_valid[grp_valid["ts_code"].isin(zz_codes) &
                          (grp_valid["total_mv"] >= MCAP_LOW) &
                          (grp_valid["total_mv"] <= MCAP_HIGH)]
        large = grp_valid.nlargest(300, "total_mv")
        if len(small) < 50 or len(large) < 50:
            continue
        daily_data.append({"date": date,
                           "RS": small["daily_ret"].mean() - large["daily_ret"].mean()})

    rs_df = pd.DataFrame(daily_data).set_index("date").sort_index()
    rs_df["RS_MA"] = rs_df["RS"].rolling(ma_period).mean()
    # 滞后1天：用昨天的信号决定今天的仓位，避免未来函数
    rs_df["RS_MA_lag"] = rs_df["RS_MA"].shift(1)
    return rs_df


def build_combined_portfolio(normed, fwd, rebal_dates, close_pivot, all_dates_list,
                              rs_signal, regime_dict,
                              use_rs_gate=False, use_regime_skip=False):
    """
    综合策略:
    - use_rs_gate: 每日RS_MA3>0满仓，否则空仓
    - use_regime_skip: 调仓日若处于SKIP_REGIMES则整期空仓
    """
    sc_factor = normed["small_cap"]
    daily_rets, daily_dates, position_log = [], [], []
    nav = 1.0
    round_trip_cost = COST_PER_SIDE * 2

    for rdate in rebal_dates:
        if rdate not in sc_factor.index or rdate not in fwd.index:
            continue

        # 环境排除检查
        if use_regime_skip:
            regime = regime_dict.get(rdate, "range_quiet")
            if regime in SKIP_REGIMES:
                # 整个调仓期空仓
                idx = all_dates_list.index(rdate) if rdate in all_dates_list else -1
                if idx < 0:
                    continue
                end_idx = min(idx + IC_LAG, len(all_dates_list) - 1)
                for d in all_dates_list[idx+1:end_idx+1]:
                    daily_rets.append(0.0)
                    daily_dates.append(d)
                    position_log.append({"date": d, "position": 0.0, "reason": "regime_skip"})
                continue

        sc = sc_factor.loc[rdate].dropna()
        ret = fwd.loc[rdate].dropna()
        common = sc.index.intersection(ret.index)
        if len(common) < 50:
            continue

        sc_vals = sc[common].sort_values(ascending=False)
        n_top = max(int(len(sc_vals) * TOP_PCT), SELECT_N + 5)
        g10 = sc_vals.index[:n_top]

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

        for d in hold_dates[1:]:
            cur_prices = close_pivot.loc[d].reindex(valid_stocks)
            valid_today = cur_prices.dropna().index
            if len(valid_today) == 0:
                daily_rets.append(0.0)
                daily_dates.append(d)
                position_log.append({"date": d, "position": 1.0, "reason": "no_data"})
                continue

            day_ret = (cur_prices[valid_today] / prev_prices[valid_today] - 1).mean()
            if not cost_applied:
                day_ret -= round_trip_cost
                cost_applied = True

            # RS门控
            if use_rs_gate:
                rs_val = rs_signal.get(d, None) if isinstance(rs_signal, dict) else (
                    rs_signal.loc[d] if d in rs_signal.index else None)
                if rs_val is not None and not np.isnan(rs_val) and rs_val <= 0:
                    pos = 0.0
                    reason = "rs_gate"
                else:
                    pos = 1.0
                    reason = "rs_ok"
            else:
                pos = 1.0
                reason = "no_gate"

            actual_ret = day_ret * pos
            nav *= (1 + actual_ret)

            daily_rets.append(actual_ret)
            daily_dates.append(d)
            position_log.append({"date": d, "position": pos, "reason": reason})
            prev_prices = cur_prices.copy()

    return pd.Series(daily_rets, index=daily_dates), position_log


def aggregate_to_weekly(daily_rets):
    weekly, dates = [], []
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

    print("\n[2] 计算RS信号(MA3)...")
    rs_df = compute_smb_signal(df, comp, ma_period=RS_MA_PERIOD)
    rs_signal = rs_df["RS_MA_lag"]  # 使用滞后1天的信号
    print(f"  RS>0占比: {(rs_signal.dropna() > 0).mean():.1%}")

    print("\n[3] 计算市场环境...")
    market = df.groupby("trade_date")["close"].mean().sort_index()
    vol_regime, _, _ = detect_vol_regime(market)
    trend_dir, trend_str, _, _ = detect_trend_regime(market)
    regime_series = classify_market_regime(vol_regime, trend_dir, trend_str)
    regime_dict = regime_series.to_dict()

    print("\n[4] 计算因子...")
    factors = compute_all_factors(df_filtered)
    fwd = compute_forward_returns(df_filtered, periods=IC_LAG)
    normed = {k: zscore_cross_section(factors[k]) for k in factors}

    close_pivot = df_filtered.pivot_table(index="trade_date", columns="ts_code", values="close").sort_index()
    all_dates_list = sorted(close_pivot.index.tolist())
    all_dates = sorted(fwd.index)
    rebal_dates = all_dates[::IC_LAG]

    # ===== 4组实验 =====
    print("\n[5] 回测4组实验...")
    configs = [
        ("无风控(基准)",            False, False),
        ("RS_MA3门控",              True,  False),
        ("牛市环境排除",            False, True),
        ("RS_MA3 + 牛市排除",      True,  True),
    ]

    results = {}
    for name, use_rs, use_regime in configs:
        daily, log = build_combined_portfolio(
            normed, fwd, rebal_dates, close_pivot, all_dates_list,
            rs_signal, regime_dict,
            use_rs_gate=use_rs, use_regime_skip=use_regime)
        weekly = aggregate_to_weekly(daily)
        m = calc_metrics(weekly)
        yl = calc_yearly(weekly)

        # 统计仓位
        if log:
            full_days = sum(1 for l in log if l["position"] == 1.0)
            zero_days = sum(1 for l in log if l["position"] == 0.0)
            total = len(log)
        else:
            full_days = zero_days = total = 0

        # 胜率(仅交易期)
        non_zero = weekly[weekly != 0]
        win_rate = (non_zero > 0).mean() if len(non_zero) > 0 else 0
        pl_ratio = abs(non_zero[non_zero>0].mean() / non_zero[non_zero<0].mean()) if (non_zero<0).any() and (non_zero>0).any() else 0

        results[name] = {
            "daily": daily, "weekly": weekly, "metrics": m, "yearly": yl,
            "log": log, "full_pct": full_days/total if total else 0,
            "zero_pct": zero_days/total if total else 0,
            "win_rate": win_rate, "pl_ratio": pl_ratio,
            "trade_periods": len(non_zero), "total_periods": len(weekly),
        }

        print(f"  {name:<20s}: Sharpe={m['sharpe']:+.2f}  累计={m['cum']:+.0%}  "
              f"年化={m['ann_ret']:+.1%}  回撤={m['dd']:+.1%}  "
              f"满仓={full_days/total if total else 0:.1%}  "
              f"胜率={win_rate:.1%}  盈亏比={pl_ratio:.2f}")

    # 年度明细
    exp_names = [c[0] for c in configs]
    all_years = sorted(results[exp_names[0]]["yearly"].keys())
    print(f"\n  年度收益对比:")
    print(f"    {'年份':>6s}  " + "  ".join(f"{n:>18s}" for n in exp_names))
    print(f"    {'-'*90}")
    for yr in all_years:
        vals = [f"{results[n]['yearly'].get(yr, {'cum':0})['cum']:>+17.1%}" for n in exp_names]
        print(f"    {yr:>6d}  " + "  ".join(vals))

    # =============== HTML ===============
    print("\n[6] 生成HTML报告...")
    plt = _init_mpl()
    colors = {"无风控(基准)": "#9e9e9e", "RS_MA3门控": "#1a237e",
              "牛市环境排除": "#2e7d32", "RS_MA3 + 牛市排除": "#c62828"}

    # --- 图1: 净值曲线 ---
    fig, ax = plt.subplots(figsize=(14, 6))
    for name in exp_names:
        nav = (1 + results[name]["daily"]).cumprod()
        lw = 1.2 if "基准" in name else 2.0
        ls = ":" if "基准" in name else "-"
        ax.plot(nav.index, nav.values, label=name,
                color=colors[name], linewidth=lw, linestyle=ls)
    ax.set_title("净值曲线对比 — RS风格门控 & 牛市环境排除", fontsize=14, fontweight="bold")
    ax.set_ylabel("净值"); ax.legend(fontsize=11); ax.grid(True, alpha=0.3)
    ax.set_yscale("log")
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_nav = base64.b64encode(buf.read()).decode("utf-8")

    # --- 图2: RS信号 + 环境标注 ---
    fig, axes = plt.subplots(2, 1, figsize=(14, 7), gridspec_kw={"height_ratios": [2, 1.5]})
    ax = axes[0]
    rs_plot = rs_df["RS_MA_lag"].dropna()
    ax.plot(rs_plot.index, rs_plot.values, color="#1a237e", linewidth=0.8, alpha=0.7)
    ax.axhline(0, color="red", linewidth=1.5, linestyle="--")
    ax.fill_between(rs_plot.index, rs_plot.values, 0,
                    where=rs_plot.values > 0, alpha=0.3, color="#2e7d32", label="小盘强势(满仓)")
    ax.fill_between(rs_plot.index, rs_plot.values, 0,
                    where=rs_plot.values <= 0, alpha=0.3, color="#c62828", label="大盘强势(空仓)")
    ax.set_title(f"RS_MA{RS_MA_PERIOD} = MA{RS_MA_PERIOD}(R_小盘 - R_大盘)", fontsize=12)
    ax.set_ylabel("RS_MA"); ax.legend(fontsize=10); ax.grid(True, alpha=0.3)

    # 仓位图 (叠加版)
    ax2 = axes[1]
    log_combined = results["RS_MA3 + 牛市排除"]["log"]
    if log_combined:
        log_dates = [l["date"] for l in log_combined]
        log_pos = [l["position"] for l in log_combined]
        log_reasons = [l["reason"] for l in log_combined]
        ax2.fill_between(log_dates, log_pos, alpha=0.5, color="#c62828", step="post")
        # 标注环境排除的区间
        regime_skip_dates = [log_dates[i] for i in range(len(log_reasons)) if log_reasons[i] == "regime_skip"]
        if regime_skip_dates:
            for d in regime_skip_dates:
                ax2.axvline(d, color="#ff6f00", alpha=0.03, linewidth=0.5)
    ax2.set_ylabel("仓位"); ax2.set_ylim(-0.1, 1.2)
    ax2.set_title("RS_MA3 + 牛市排除 — 仓位变化", fontsize=12)
    ax2.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_signal = base64.b64encode(buf.read()).decode("utf-8")

    # --- 图3: 回撤对比 ---
    fig, ax = plt.subplots(figsize=(14, 5))
    for name in exp_names:
        nav = (1 + results[name]["daily"]).cumprod()
        dd = nav / nav.expanding().max() - 1
        ax.fill_between(dd.index, dd.values, alpha=0.25, label=name, color=colors[name])
    ax.set_title("回撤曲线对比", fontsize=14, fontweight="bold")
    ax.set_ylabel("回撤"); ax.legend(fontsize=11); ax.grid(True, alpha=0.3)
    plt.tight_layout()
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=150, bbox_inches="tight"); plt.close(fig)
    buf.seek(0); b64_dd = base64.b64encode(buf.read()).decode("utf-8")

    # HTML
    def vc(v): return "pos" if v >= 0 else "neg"

    html = [f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>RS风格门控 + 牛市环境排除 — G10</title>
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
.best {{ background: #fff3e0 !important; }}
.note {{ background: #e8eaf6; border-left: 4px solid #1a237e; padding: 12px 16px; margin: 16px 0; border-radius: 4px; font-size: 13px; }}
img {{ max-width: 100%; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.15); margin: 10px 0; }}
footer {{ margin-top: 40px; padding: 16px 0; border-top: 1px solid #ddd; color: #999; font-size: 12px; text-align: center; }}
</style></head><body>
<h1>📊 RS风格门控 + 牛市环境排除 — G10 评分法</h1>
<div class="note">
<strong>两种风控机制：</strong><br>
① <strong>RS风格门控(MA{RS_MA_PERIOD})：</strong>RS = R(中证1000等权) - R(大盘Top300等权)，RS_MA{RS_MA_PERIOD} > 0 满仓，≤ 0 空仓<br>
② <strong>牛市环境排除：</strong>调仓日处于"牛市趋势"或"牛市高波"环境时整期空仓<br>
<strong>实验设计：</strong>基准 / 仅RS / 仅环境排除 / 两者叠加<br>
<strong>选股：</strong>G10评分法(小市值+反转效应+negVROC) | 每{IC_LAG}天调仓 | 双边{COST_PER_SIDE*2:.2%}
</div>
"""]

    # 净值曲线
    html.append('<h2>📈 净值曲线 (对数尺度)</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_nav}">')

    # 核心指标
    html.append('<h2>📋 核心指标对比</h2>')
    html.append('<table><thead><tr><th>策略</th><th>Sharpe</th><th>累计</th><th>年化</th>'
                '<th>回撤</th><th>Calmar</th><th>胜率</th><th>盈亏比</th>'
                '<th>交易期</th><th>满仓占比</th></tr></thead><tbody>')
    best_sharpe = max(results[n]["metrics"]["sharpe"] for n in exp_names)
    for name in exp_names:
        m = results[name]["metrics"]
        r = results[name]
        cls = "highlight" if "基准" in name else ("best" if m["sharpe"] == best_sharpe else "")
        html.append(f'<tr class="{cls}"><td><strong>{name}</strong></td>')
        html.append(f'<td class="{vc(m["sharpe"])}">{m["sharpe"]:+.2f}</td>')
        html.append(f'<td class="{vc(m["cum"])}">{m["cum"]:+.0%}</td>')
        html.append(f'<td class="{vc(m["ann_ret"])}">{m["ann_ret"]:+.1%}</td>')
        html.append(f'<td class="neg">{m["dd"]:+.1%}</td>')
        html.append(f'<td class="{vc(m["calmar"])}">{m["calmar"]:+.2f}</td>')
        html.append(f'<td>{r["win_rate"]:.1%}</td>')
        html.append(f'<td>{r["pl_ratio"]:.2f}</td>')
        html.append(f'<td>{r["trade_periods"]}/{r["total_periods"]}</td>')
        html.append(f'<td>{r["full_pct"]:.1%}</td></tr>')
    html.append('</tbody></table>')

    # RS信号图
    html.append(f'<h2>🔍 RS_MA{RS_MA_PERIOD}信号 & 仓位</h2>')
    html.append(f'<img src="data:image/png;base64,{b64_signal}">')

    # 回撤
    html.append('<h2>📉 回撤曲线</h2>')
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
            html.append(f'<td class="{vc(v)}">{v:+.1%}</td>')
        html.append('</tr>')
    html.append(f'<tr class="highlight"><td><strong>全期</strong></td>')
    for name in exp_names:
        html.append(f'<td class="{vc(results[name]["metrics"]["cum"])}">{results[name]["metrics"]["cum"]:+.0%}</td>')
    html.append('</tr></tbody></table>')

    # 结论
    best_name = max(exp_names, key=lambda n: results[n]["metrics"]["sharpe"])
    bm = results[best_name]["metrics"]
    base_m = results["无风控(基准)"]["metrics"]
    html.append(f"""
<h2>📌 结论</h2>
<div class="note">
<strong>最优策略：{best_name}</strong><br>
Sharpe: {base_m["sharpe"]:+.2f} → {bm["sharpe"]:+.2f} (提升{bm["sharpe"]-base_m["sharpe"]:+.2f})<br>
累计收益: {base_m["cum"]:+.0%} → {bm["cum"]:+.0%}<br>
最大回撤: {base_m["dd"]:+.1%} → {bm["dd"]:+.1%}<br><br>
<strong>机制分析：</strong><br>
• RS风格门控：在小盘风格走弱时空仓，避开系统性风格切换导致的亏损<br>
• 牛市环境排除：在牛市中反转+小市值因子失效，空仓保护<br>
• 两者叠加可能产生过度过滤(交易期减少)或互补增强效果
</div>
<footer>📊 RS风格门控(MA{RS_MA_PERIOD}) + 牛市环境排除 | G10 评分法 | 中证1000 市值20-100亿</footer>
</body></html>""")

    out_path = os.path.join(os.path.dirname(__file__), "report_rs_regime_combined.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(html))
    print(f"  已保存: {out_path}")


if __name__ == "__main__":
    main()
