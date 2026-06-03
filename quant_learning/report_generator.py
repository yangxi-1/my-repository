"""
HTML报告生成模块
================
将因子研究结果生成可视化HTML报告，并保存实验记录
"""

import os
import json
import hashlib
from datetime import datetime

RESULTS_DIR = "results"


def _ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def save_experiment(config_dict, factor_results, rankings, correlation_matrix):
    """
    保存实验结果为JSON，便于留痕和对比
    返回实验ID和保存路径
    """
    _ensure_dir(RESULTS_DIR)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    # 用配置生成唯一指纹
    config_str = json.dumps(config_dict, sort_keys=True, default=str)
    fingerprint = hashlib.md5(config_str.encode()).hexdigest()[:8]
    exp_id = f"{timestamp}_{fingerprint}"
    exp_dir = os.path.join(RESULTS_DIR, exp_id)
    _ensure_dir(exp_dir)

    # 保存配置
    with open(os.path.join(exp_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(config_dict, f, ensure_ascii=False, indent=2, default=str)

    # 保存因子结果
    with open(os.path.join(exp_dir, "factor_results.json"), "w", encoding="utf-8") as f:
        json.dump(factor_results, f, ensure_ascii=False, indent=2, default=str)

    # 保存排名
    with open(os.path.join(exp_dir, "rankings.json"), "w", encoding="utf-8") as f:
        json.dump(rankings, f, ensure_ascii=False, indent=2, default=str)

    # 保存相关性矩阵
    if correlation_matrix is not None:
        corr_dict = {
            "index": list(correlation_matrix.index),
            "columns": list(correlation_matrix.columns),
            "data": correlation_matrix.values.tolist(),
        }
        with open(os.path.join(exp_dir, "correlation.json"), "w", encoding="utf-8") as f:
            json.dump(corr_dict, f, ensure_ascii=False, indent=2)

    print(f"   💾 实验结果已保存: {exp_dir}")
    return exp_id, exp_dir


def generate_html_report(exp_id, config_dict, factor_results, rankings,
                         correlation_matrix, factor_registry, output_path=None):
    """生成完整的HTML可视化报告"""

    if output_path is None:
        _ensure_dir(RESULTS_DIR)
        output_path = os.path.join(RESULTS_DIR, exp_id, "report.html")

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # --- 构建 HTML ---
    html_parts = []
    html_parts.append(_html_head(config_dict, timestamp))
    html_parts.append(_html_summary_cards(config_dict, rankings))
    html_parts.append(_html_rankings_table(rankings, factor_registry))
    html_parts.append(_html_correlation_matrix(correlation_matrix, factor_registry))

    # Walk Forward 总览
    html_parts.append(_html_walk_forward_overview(factor_results, factor_registry))

    for factor_name, result in factor_results.items():
        info = factor_registry.get(factor_name, {})
        html_parts.append(_html_factor_section(factor_name, info, result))

    html_parts.append(_html_footer(exp_id, timestamp))

    html = "\n".join(html_parts)

    _ensure_dir(os.path.dirname(output_path))
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"   📄 HTML报告已生成: {output_path}")
    return output_path


# ============================================================
# HTML 构建函数
# ============================================================

def _html_head(config, timestamp):
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Alpha因子研究报告 - {timestamp}</title>
<style>
:root {{
    --bg: #0d1117; --surface: #161b22; --border: #30363d;
    --text: #e6edf3; --text2: #8b949e; --accent: #58a6ff;
    --green: #3fb950; --red: #f85149; --yellow: #d29922; --purple: #bc8cff;
}}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    font-family: -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.6; padding: 20px;
}}
.container {{ max-width: 1200px; margin: 0 auto; }}
h1 {{ font-size: 28px; margin-bottom: 8px; }}
h2 {{ font-size: 22px; margin: 40px 0 16px; padding-bottom: 8px; border-bottom: 1px solid var(--border); }}
h3 {{ font-size: 18px; margin: 24px 0 12px; color: var(--accent); }}
.subtitle {{ color: var(--text2); font-size: 14px; margin-bottom: 24px; }}

/* 顶部卡片 */
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin: 20px 0; }}
.card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
    padding: 16px; text-align: center;
}}
.card .label {{ color: var(--text2); font-size: 12px; text-transform: uppercase; letter-spacing: 1px; }}
.card .value {{ font-size: 24px; font-weight: 700; margin-top: 4px; }}
.card .value.positive {{ color: var(--green); }}
.card .value.negative {{ color: var(--red); }}

/* 表格 */
table {{
    width: 100%; border-collapse: collapse; margin: 16px 0;
    background: var(--surface); border-radius: 8px; overflow: hidden;
}}
th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid var(--border); font-size: 14px; }}
th {{ background: rgba(88,166,255,0.08); color: var(--accent); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: 0.5px; }}
tr:hover {{ background: rgba(88,166,255,0.04); }}
.num {{ text-align: right; font-family: 'SF Mono', Consolas, monospace; }}
.pos {{ color: var(--green); }}
.neg {{ color: var(--red); }}
.grade-star {{ color: var(--yellow); }}

/* 柱状图 */
.bar-container {{ display: flex; align-items: center; gap: 8px; }}
.bar {{
    height: 20px; border-radius: 3px; min-width: 2px;
    transition: width 0.3s ease;
}}
.bar.positive {{ background: linear-gradient(90deg, #238636, #3fb950); }}
.bar.negative {{ background: linear-gradient(90deg, #f85149, #da3633); }}
.bar-label {{ font-size: 12px; font-family: monospace; white-space: nowrap; min-width: 60px; }}

/* IC时序图 */
.ic-chart {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 16px; overflow-x: auto; }}
.ic-bar-row {{ display: flex; align-items: center; margin: 2px 0; font-size: 12px; }}
.ic-bar-row .date {{ width: 60px; color: var(--text2); flex-shrink: 0; font-family: monospace; }}
.ic-bar-row .bar-area {{ display: flex; align-items: center; flex: 1; }}
.ic-bar-row .left-bar {{ display: flex; justify-content: flex-end; width: 45%; }}
.ic-bar-row .center-line {{ width: 1px; background: var(--border); height: 14px; flex-shrink: 0; }}
.ic-bar-row .right-bar {{ width: 45%; }}
.ic-bar-row .ic-val {{ font-family: monospace; font-size: 11px; width: 55px; text-align: right; flex-shrink: 0; }}
.mini-bar {{ height: 12px; border-radius: 2px; }}
.mini-bar.pos {{ background: var(--green); }}
.mini-bar.neg {{ background: var(--red); }}

/* 相关性矩阵 */
.corr-table td {{ text-align: center; font-family: monospace; font-size: 13px; padding: 8px; }}
.corr-high {{ background: rgba(248,81,73,0.2); }}
.corr-diag {{ background: rgba(88,166,255,0.1); color: var(--accent); }}

/* 因子区块 */
.factor-section {{
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 12px; padding: 24px; margin: 24px 0;
}}
.factor-header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }}
.factor-name {{ font-size: 20px; font-weight: 700; }}
.factor-formula {{ font-family: 'SF Mono', Consolas, monospace; color: var(--purple); font-size: 14px; background: rgba(188,140,255,0.1); padding: 4px 10px; border-radius: 4px; }}
.factor-category {{ font-size: 12px; color: var(--text2); background: var(--bg); padding: 3px 8px; border-radius: 4px; }}
.metric-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 16px 0; }}
.metric {{ background: var(--bg); border-radius: 6px; padding: 10px; }}
.metric .k {{ font-size: 11px; color: var(--text2); }}
.metric .v {{ font-size: 18px; font-weight: 600; margin-top: 2px; }}

/* 衰减图 */
.decay-chart {{ display: flex; align-items: flex-end; gap: 4px; height: 120px; padding: 10px; background: var(--bg); border-radius: 8px; margin-top: 12px; }}
.decay-bar-wrapper {{ display: flex; flex-direction: column; align-items: center; flex: 1; height: 100%; justify-content: flex-end; }}
.decay-bar {{ width: 100%; max-width: 40px; border-radius: 3px 3px 0 0; transition: height 0.3s; }}
.decay-bar.pos {{ background: var(--green); }}
.decay-bar.neg {{ background: var(--red); }}
.decay-label {{ font-size: 10px; color: var(--text2); margin-top: 4px; }}

/* 配置信息 */
.config-box {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 16px; margin: 16px 0; font-size: 13px; }}
.config-box code {{ color: var(--accent); }}
.config-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 8px; }}
.config-item {{ display: flex; justify-content: space-between; padding: 4px 0; border-bottom: 1px solid var(--border); }}
.config-item .ck {{ color: var(--text2); }}

footer {{ text-align: center; color: var(--text2); font-size: 12px; margin-top: 60px; padding: 20px; border-top: 1px solid var(--border); }}
</style>
</head>
<body>
<div class="container">
<h1>🔬 Alpha因子研究报告</h1>
<p class="subtitle">生成时间: {timestamp} &nbsp;|&nbsp; 数据范围: {config.get('start_date','')} ~ {config.get('end_date','')}</p>
"""


def _html_summary_cards(config, rankings):
    n_factors = len(rankings)
    strong = sum(1 for r in rankings if abs(r.get('ic_mean', 0)) > 0.05)
    best = rankings[0] if rankings else {}
    best_name = best.get('name', '-')
    best_ic = best.get('ic_mean', 0)

    return f"""
<div class="cards">
    <div class="card"><div class="label">股票池</div><div class="value">{config.get('universe','')}</div></div>
    <div class="card"><div class="label">过滤条件</div><div class="value" style="font-size:14px">排除科创/创业/ST/北交所</div></div>
    <div class="card"><div class="label">测试因子数</div><div class="value">{n_factors}</div></div>
    <div class="card"><div class="label">有效因子 (|IC|>0.05)</div><div class="value {'positive' if strong > 0 else ''}">{strong}</div></div>
    <div class="card"><div class="label">最强因子</div><div class="value" style="font-size:18px">{best_name}</div></div>
    <div class="card"><div class="label">最强IC</div><div class="value {'positive' if best_ic > 0 else 'negative'}">{best_ic:+.4f}</div></div>
</div>

<h2>⚙️ 实验配置</h2>
<div class="config-box"><div class="config-grid">
    <div class="config-item"><span class="ck">数据起始</span><code>{config.get('start_date','')}</code></div>
    <div class="config-item"><span class="ck">数据结束</span><code>{config.get('end_date','')}</code></div>
    <div class="config-item"><span class="ck">股票池</span><code>{config.get('universe','')}</code></div>
    <div class="config-item"><span class="ck">小盘股百分位</span><code>{config.get('small_cap_pct','')}%</code></div>
    <div class="config-item"><span class="ck">分组数</span><code>{config.get('n_groups','')}</code></div>
    <div class="config-item"><span class="ck">IC前瞻期</span><code>{config.get('ic_lag','')}日</code></div>
    <div class="config-item"><span class="ck">调仓频率</span><code>{config.get('rebalance_freq','')}日</code></div>
    <div class="config-item"><span class="ck">排除科创板</span><code>{config.get('exclude_star','')}</code></div>
    <div class="config-item"><span class="ck">排除创业板</span><code>{config.get('exclude_gem','')}</code></div>
    <div class="config-item"><span class="ck">排除ST</span><code>{config.get('exclude_st','')}</code></div>
    <div class="config-item"><span class="ck">排除北交所</span><code>True</code></div>
</div></div>
"""


def _html_rankings_table(rankings, factor_registry):
    rows = ""
    for i, r in enumerate(rankings, 1):
        ic = r.get("ic_mean", 0)
        icir = r.get("icir", 0)
        ic_pos = r.get("ic_pos_ratio", 0)
        ic_abs = r.get("ic_abs_mean", 0)

        # 评级
        if abs(ic) > 0.05 and abs(icir) > 0.5:
            grade = "⭐⭐⭐ 优秀"
        elif abs(ic) > 0.03 and abs(icir) > 0.3:
            grade = "⭐⭐ 良好"
        elif abs(ic) > 0.02:
            grade = "⭐ 一般"
        else:
            grade = "❌ 较弱"

        ic_cls = "pos" if ic > 0 else "neg"
        icir_cls = "pos" if icir > 0 else "neg"

        # IC柱状图
        bar_w = min(abs(ic) / 0.12 * 100, 100)
        bar_cls = "positive" if ic > 0 else "negative"

        info = factor_registry.get(r.get("key", ""), {})
        formula = info.get("formula", "")
        category = info.get("category", "")

        rows += f"""<tr>
            <td>{i}</td>
            <td><strong>{r.get('name','')}</strong><br><span style="font-size:11px;color:var(--text2)">{formula}</span></td>
            <td>{category}</td>
            <td class="num {ic_cls}">{ic:+.4f}</td>
            <td class="num">{ic_abs:.4f}</td>
            <td class="num {icir_cls}">{icir:+.3f}</td>
            <td class="num">{ic_pos:.1%}</td>
            <td><div class="bar-container"><div class="bar {bar_cls}" style="width:{bar_w}%"></div></div></td>
            <td class="grade-star">{grade}</td>
        </tr>"""

    return f"""
<h2>📋 因子排名总览</h2>
<table>
<thead><tr>
    <th>#</th><th>因子</th><th>类别</th><th>IC Mean</th><th>|IC|</th>
    <th>ICIR</th><th>IC>0%</th><th>IC强度</th><th>评级</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>
"""


def _html_correlation_matrix(corr_df, factor_registry):
    if corr_df is None:
        return ""

    names = [factor_registry.get(c, {}).get("name", c) for c in corr_df.columns]

    header = "<th></th>" + "".join(f"<th>{n}</th>" for n in names)
    rows = ""
    for i, idx in enumerate(corr_df.index):
        name = factor_registry.get(idx, {}).get("name", idx)
        cells = f"<td><strong>{name}</strong></td>"
        for j in range(len(corr_df.columns)):
            val = corr_df.iloc[i, j]
            if i == j:
                cells += f'<td class="corr-diag">1.00</td>'
            elif abs(val) > 0.5:
                cells += f'<td class="corr-high">{val:+.2f} ⚠️</td>'
            else:
                cells += f"<td>{val:+.2f}</td>"
        rows += f"<tr>{cells}</tr>"

    return f"""
<h2>🔗 因子相关性矩阵</h2>
<p style="color:var(--text2);font-size:13px">|corr| > 0.5 标记为 ⚠️，高相关因子组合时需去冗余</p>
<table class="corr-table">
<thead><tr>{header}</tr></thead>
<tbody>{rows}</tbody>
</table>
"""


def _html_factor_section(factor_name, info, result):
    name = info.get("name", factor_name)
    formula = info.get("formula", "")
    category = info.get("category", "")

    ic_data = result.get("ic_summary", {})
    ic_mean = ic_data.get("IC Mean", 0)
    ic_std = ic_data.get("IC Std", 0)
    icir = ic_data.get("ICIR", 0)
    ic_pos = ic_data.get("IC>0 占比", 0)
    ic_abs = ic_data.get("IC 绝对值均值", 0)
    n_periods = ic_data.get("有效期数", 0)

    # 评级
    if abs(ic_mean) > 0.05 and abs(icir) > 0.5:
        grade = "⭐⭐⭐ 优秀"
        grade_color = "var(--green)"
    elif abs(ic_mean) > 0.03 and abs(icir) > 0.3:
        grade = "⭐⭐ 良好"
        grade_color = "var(--yellow)"
    elif abs(ic_mean) > 0.02:
        grade = "⭐ 一般"
        grade_color = "var(--text2)"
    else:
        grade = "❌ 较弱"
        grade_color = "var(--red)"

    # IC指标卡片
    metrics_html = f"""
    <div class="metric-grid">
        <div class="metric"><div class="k">IC Mean</div><div class="v {'pos' if ic_mean > 0 else 'neg'}">{ic_mean:+.4f}</div></div>
        <div class="metric"><div class="k">IC Std</div><div class="v">{ic_std:.4f}</div></div>
        <div class="metric"><div class="k">ICIR</div><div class="v {'pos' if icir > 0 else 'neg'}">{icir:+.3f}</div></div>
        <div class="metric"><div class="k">|IC| Mean</div><div class="v">{ic_abs:.4f}</div></div>
        <div class="metric"><div class="k">IC>0 占比</div><div class="v">{ic_pos:.1%}</div></div>
        <div class="metric"><div class="k">有效期数</div><div class="v">{n_periods}</div></div>
        <div class="metric"><div class="k">评级</div><div class="v" style="color:{grade_color}">{grade}</div></div>
    </div>"""

    # 月度IC柱状图
    monthly_ic = result.get("monthly_ic", {})
    ic_chart = _html_monthly_ic_chart(monthly_ic)

    # 分组回测
    group_html = _html_group_table(result.get("group_summary", {}))

    # 分组柱状图
    group_bar = _html_group_bar_chart(result.get("group_summary", {}))

    # 因子衰减
    decay_html = _html_decay_chart(result.get("ic_decay", {}))

    # 多空统计
    ls_stats = result.get("long_short_stats", {})
    ls_html = ""
    if ls_stats:
        ls_html = f"""
        <div class="metric-grid" style="margin-top:12px">
            <div class="metric"><div class="k">多空累计净值</div><div class="v">{ls_stats.get('cum_nav', 0):.4f}</div></div>
            <div class="metric"><div class="k">多空最大回撤</div><div class="v neg">{ls_stats.get('max_dd', 0):.2%}</div></div>
        </div>"""

    # Walk Forward 详情
    wf_html = _html_factor_walk_forward(result)

    return f"""
<div class="factor-section" id="factor-{factor_name}">
    <div class="factor-header">
        <div>
            <span class="factor-name">{name}</span>
            <span class="factor-category">{category}</span>
        </div>
        <span class="factor-formula">{formula}</span>
    </div>

    <h3>📈 IC 分析</h3>
    {metrics_html}

    <h3>📉 月度 IC 走势</h3>
    {ic_chart}

    <h3>📊 分组回测</h3>
    {group_html}
    {group_bar}
    {ls_html}

    <h3>⏱️ 因子衰减</h3>
    {decay_html}

    {wf_html}
</div>
"""


def _html_monthly_ic_chart(monthly_ic):
    if not monthly_ic:
        return "<p style='color:var(--text2)'>无数据</p>"

    max_abs = max(abs(v) for v in monthly_ic.values()) if monthly_ic else 0.1
    if max_abs == 0:
        max_abs = 0.1

    rows = ""
    for month, val in monthly_ic.items():
        bar_pct = abs(val) / max_abs * 45
        if val >= 0:
            rows += f"""<div class="ic-bar-row">
                <span class="date">{month}</span>
                <div class="bar-area">
                    <div class="left-bar"></div>
                    <div class="center-line"></div>
                    <div class="right-bar"><div class="mini-bar pos" style="width:{bar_pct}%"></div></div>
                </div>
                <span class="ic-val pos">{val:+.4f}</span>
            </div>"""
        else:
            rows += f"""<div class="ic-bar-row">
                <span class="date">{month}</span>
                <div class="bar-area">
                    <div class="left-bar"><div class="mini-bar neg" style="width:{bar_pct}%;margin-left:auto"></div></div>
                    <div class="center-line"></div>
                    <div class="right-bar"></div>
                </div>
                <span class="ic-val neg">{val:+.4f}</span>
            </div>"""

    return f'<div class="ic-chart">{rows}</div>'


def _html_group_table(group_summary):
    if not group_summary:
        return ""

    rows = ""
    for group_name, metrics in group_summary.items():
        annual = metrics.get("年化收益", 0)
        cls = "pos" if annual > 0 else "neg"
        rows += f"""<tr>
            <td><strong>{group_name}</strong></td>
            <td class="num">{metrics.get('累计收益', 0):.4f}</td>
            <td class="num {cls}">{annual:.2%}</td>
            <td class="num">{metrics.get('年化波动', 0):.2%}</td>
            <td class="num">{metrics.get('夏普比率', 0):.2f}</td>
            <td class="num">{metrics.get('胜率', 0):.1%}</td>
        </tr>"""

    return f"""<table>
    <thead><tr><th>分组</th><th>累计收益</th><th>年化收益</th><th>年化波动</th><th>夏普比率</th><th>胜率</th></tr></thead>
    <tbody>{rows}</tbody>
    </table>"""


def _html_group_bar_chart(group_summary):
    if not group_summary:
        return ""

    vals = [(k, v.get("年化收益", 0)) for k, v in group_summary.items()]
    max_abs = max(abs(v) for _, v in vals) if vals else 0.1
    if max_abs == 0:
        max_abs = 0.1

    bars = ""
    for name, val in vals:
        pct = abs(val) / max_abs * 100
        cls = "positive" if val >= 0 else "negative"
        bars += f"""<div style="display:flex;align-items:center;gap:8px;margin:4px 0">
            <span class="bar-label">{name}</span>
            <div class="bar {cls}" style="width:{pct}%;height:22px"></div>
            <span class="{'pos' if val>=0 else 'neg'}" style="font-family:monospace;font-size:13px">{val:.2%}</span>
        </div>"""

    return f'<div style="margin:12px 0">{bars}</div>'


def _html_decay_chart(decay_data):
    if not decay_data:
        return "<p style='color:var(--text2)'>无数据</p>"

    max_abs = max(abs(v) for v in decay_data.values()) if decay_data else 0.1
    if max_abs == 0:
        max_abs = 0.1

    bars = ""
    for lag, val in decay_data.items():
        h = abs(val) / max_abs * 90
        cls = "pos" if val >= 0 else "neg"
        bars += f"""<div class="decay-bar-wrapper">
            <div class="decay-bar {cls}" style="height:{max(h, 3)}%"></div>
            <div class="decay-label">{lag}日</div>
            <div style="font-size:10px;color:var(--text2);font-family:monospace">{val:+.4f}</div>
        </div>"""

    return f'<div class="decay-chart">{bars}</div>'


def _html_walk_forward_overview(factor_results, factor_registry):
    """Walk Forward 总览表"""
    has_wf = any("walk_forward_summary" in r for r in factor_results.values())
    if not has_wf:
        return ""

    rows = ""
    items = []
    for fname, result in factor_results.items():
        s = result.get("walk_forward_summary", {})
        if not s:
            continue
        items.append((fname, s))

    items.sort(key=lambda x: abs(x[1].get("oos_ic_mean", 0)), reverse=True)

    for i, (fname, s) in enumerate(items, 1):
        info = factor_registry.get(fname, {})
        name = info.get("name", fname)
        oos_ic = s.get("oos_ic_mean", 0)
        oos_icir = s.get("oos_icir", 0)
        dir_con = s.get("direction_consistency", 0)
        ls_wr = s.get("ls_win_rate", 0)
        early = s.get("early_abs_ic", 0)
        recent = s.get("recent_abs_ic", 0)
        lifecycle = s.get("lifecycle_status", "")

        ic_cls = "pos" if oos_ic > 0 else "neg"

        if "有效" in lifecycle:
            lc_color = "var(--green)"
        elif "衰减" in lifecycle:
            lc_color = "var(--yellow)"
        elif "失效" in lifecycle:
            lc_color = "var(--red)"
        else:
            lc_color = "var(--text2)"

        if recent > 0 and early > 0:
            change_pct = (recent - early) / early * 100
            change_icon = "📈" if change_pct > 10 else ("📉" if change_pct < -30 else "➡️")
        else:
            change_icon = "—"

        rows += f"""<tr>
            <td>{i}</td>
            <td><strong>{name}</strong></td>
            <td class="num {ic_cls}">{oos_ic:+.4f}</td>
            <td class="num {ic_cls}">{oos_icir:+.3f}</td>
            <td class="num">{dir_con:.0%}</td>
            <td class="num">{ls_wr:.0%}</td>
            <td class="num">{early:.4f}</td>
            <td class="num">{recent:.4f}</td>
            <td style="text-align:center">{change_icon}</td>
            <td style="color:{lc_color}">{lifecycle}</td>
        </tr>"""

    return f"""
<h2>🔄 Walk Forward 因子稳定性测试</h2>
<p style="color:var(--text2);font-size:13px;margin-bottom:12px">
    训练窗口6个月 → 测试窗口3个月，滚动步长3个月。
    验证因子的样本外表现和生命周期。方向一致 = 训练期IC方向与测试期一致。
</p>
<table>
<thead><tr>
    <th>#</th><th>因子</th><th>OOS IC</th><th>OOS ICIR</th><th>方向一致</th>
    <th>多空胜率</th><th>早期|IC|</th><th>近期|IC|</th><th>趋势</th><th>生命周期</th>
</tr></thead>
<tbody>{rows}</tbody>
</table>
"""


def _html_factor_walk_forward(result):
    """单因子 Walk Forward 详情"""
    wf_results = result.get("walk_forward", [])
    wf_summary = result.get("walk_forward_summary", {})
    if not wf_results:
        return ""

    detail_rows = ""
    for r in wf_results:
        dir_mark = "✅" if r.get("direction_consistent") else "❌"
        test_ic = r.get("test_ic", 0)
        ic_cls = "pos" if test_ic > 0 else "neg"
        ls_ret = r.get("test_ls_return", 0)
        ls_cls = "pos" if ls_ret > 0 else "neg"
        detail_rows += f"""<tr>
            <td>{r.get('window','')}</td>
            <td style="font-size:12px">{r.get('train_period','')}</td>
            <td style="font-size:12px">{r.get('test_period','')}</td>
            <td class="num">{r.get('train_ic',0):+.4f}</td>
            <td class="num {ic_cls}">{test_ic:+.4f}</td>
            <td class="num {ls_cls}">{ls_ret:+.4f}</td>
            <td style="text-align:center">{dir_mark}</td>
        </tr>"""

    test_ics = [r.get("test_ic", 0) for r in wf_results]
    max_abs = max(abs(v) for v in test_ics) if test_ics else 0.1
    if max_abs == 0:
        max_abs = 0.1

    ic_bars = ""
    for r in wf_results:
        val = r.get("test_ic", 0)
        h = abs(val) / max_abs * 80
        cls = "pos" if val >= 0 else "neg"
        period = r.get("test_period", "").split(" ~ ")[-1] if r.get("test_period") else ""
        ic_bars += f"""<div class="decay-bar-wrapper">
            <div class="decay-bar {cls}" style="height:{max(h, 3)}%"></div>
            <div class="decay-label">{period}</div>
            <div style="font-size:9px;color:var(--text2);font-family:monospace">{val:+.4f}</div>
        </div>"""

    s = wf_summary
    lifecycle = s.get("lifecycle_status", "")
    if "有效" in lifecycle:
        lc_color = "var(--green)"
    elif "衰减" in lifecycle:
        lc_color = "var(--yellow)"
    elif "失效" in lifecycle:
        lc_color = "var(--red)"
    else:
        lc_color = "var(--text2)"

    return f"""
    <h3>🔄 Walk Forward 稳定性</h3>
    <div class="metric-grid">
        <div class="metric"><div class="k">样本外IC</div><div class="v {'pos' if s.get('oos_ic_mean',0)>0 else 'neg'}">{s.get('oos_ic_mean',0):+.4f}</div></div>
        <div class="metric"><div class="k">OOS ICIR</div><div class="v {'pos' if s.get('oos_icir',0)>0 else 'neg'}">{s.get('oos_icir',0):+.3f}</div></div>
        <div class="metric"><div class="k">方向一致率</div><div class="v">{s.get('direction_consistency',0):.0%}</div></div>
        <div class="metric"><div class="k">多空胜率</div><div class="v">{s.get('ls_win_rate',0):.0%}</div></div>
        <div class="metric"><div class="k">早期|IC|</div><div class="v">{s.get('early_abs_ic',0):.4f}</div></div>
        <div class="metric"><div class="k">近期|IC|</div><div class="v">{s.get('recent_abs_ic',0):.4f}</div></div>
        <div class="metric"><div class="k">IC趋势斜率</div><div class="v">{s.get('ic_trend_slope',0):+.4f}</div></div>
        <div class="metric"><div class="k">生命周期</div><div class="v" style="color:{lc_color};font-size:14px">{lifecycle}</div></div>
    </div>
    <p style="color:var(--text2);font-size:12px;margin:8px 0">各窗口样本外IC:</p>
    <div class="decay-chart" style="height:140px">{ic_bars}</div>
    <details style="margin-top:12px">
        <summary style="cursor:pointer;color:var(--accent);font-size:13px">📋 展开窗口明细</summary>
        <table style="margin-top:8px">
        <thead><tr><th>窗口</th><th>训练期</th><th>测试期</th><th>训练IC</th><th>测试IC</th><th>多空收益</th><th>方向</th></tr></thead>
        <tbody>{detail_rows}</tbody>
        </table>
    </details>
"""


def _html_footer(exp_id, timestamp):
    return f"""
<footer>
    <p>Alpha因子研究框架 &nbsp;|&nbsp; 实验ID: <code>{exp_id}</code> &nbsp;|&nbsp; {timestamp}</p>
    <p style="margin-top:4px">⚠️ 本报告仅供研究学习，不构成投资建议</p>
</footer>
</div></body></html>"""
