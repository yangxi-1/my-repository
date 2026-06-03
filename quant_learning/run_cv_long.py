"""
长周期交叉验证: 训练 2019-2022 → 测试 2022-2026
================================================
利用更长的训练期来寻找环境→模型映射，
在已有的2022-2026数据上做真正的样本外验证。

数据策略:
  - 2019-2022: 需要新下载 (训练期)
  - 2022-2026: 已有缓存 (测试期)
  - 合并后统一计算因子和环境
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))
sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
import pandas as pd
from scipy import stats
from collections import Counter
import time

# 先修改config中的日期范围以加载正确数据
import config
ORIG_START = config.START_DATE
ORIG_END = config.END_DATE

from alpha_factors import FACTOR_REGISTRY, compute_all_factors
from factor_analysis import (
    calc_ic_series, ic_summary, group_backtest, group_summary,
    compute_forward_returns,
)
from multi_factor import zscore_cross_section, build_composite_factor
from config import N_GROUPS, IC_LAG, TUSHARE_TOKEN, CACHE_DIR, USE_CACHE


# ============================================================
# 数据加载: 合并2019-2022 + 2022-2026
# ============================================================
def load_or_download_data(start_date, end_date):
    """尝试从缓存加载，否则下载"""
    cache_path = os.path.join(CACHE_DIR, f"market_data_{start_date}_{end_date}.parquet")
    if os.path.exists(cache_path):
        print(f"  💾 缓存命中: {cache_path}")
        return pd.read_parquet(cache_path)

    print(f"  📡 下载数据: {start_date} ~ {end_date}")
    import tushare as ts
    ts.set_token(TUSHARE_TOKEN)
    pro = ts.pro_api()

    cal = pro.trade_cal(exchange="SSE", start_date=start_date, end_date=end_date)
    trade_dates = cal[cal["is_open"] == 1]["cal_date"].tolist()
    print(f"     共 {len(trade_dates)} 个交易日")

    all_data = []
    for i, date in enumerate(trade_dates):
        if i % 50 == 0:
            print(f"     进度: {i}/{len(trade_dates)} ({i/len(trade_dates)*100:.0f}%)")

        df_daily = pro.daily(trade_date=date)
        if df_daily.empty:
            continue

        df_basic = pro.daily_basic(
            trade_date=date,
            fields="ts_code,trade_date,turnover_rate,total_mv,circ_mv",
        )

        try:
            df_money = pro.moneyflow(
                trade_date=date,
                fields="ts_code,trade_date,buy_lg_vol,sell_lg_vol",
            )
        except Exception:
            df_money = pd.DataFrame()

        df = df_daily[["ts_code", "trade_date", "open", "high", "low", "close", "vol", "amount"]]
        if not df_basic.empty:
            df = df.merge(df_basic, on=["ts_code", "trade_date"], how="left")
        if not df_money.empty:
            df = df.merge(df_money, on=["ts_code", "trade_date"], how="left")

        all_data.append(df)

        # Rate limiting
        if i % 3 == 2:
            time.sleep(0.15)

    result = pd.concat(all_data, ignore_index=True)
    result["trade_date"] = pd.to_datetime(result["trade_date"])
    result.sort_values(["ts_code", "trade_date"], inplace=True)
    result.reset_index(drop=True, inplace=True)

    os.makedirs(CACHE_DIR, exist_ok=True)
    result.to_parquet(cache_path, index=False)
    print(f"     ✅ 下载完成: {len(result):,} 条, 已缓存")
    return result


def get_zz500_extended(start_date, end_date):
    """获取扩展日期范围的ZZ500成分股"""
    cache_path = os.path.join(CACHE_DIR, f"zz500_components_{start_date}_{end_date}.parquet")
    if os.path.exists(cache_path):
        df = pd.read_parquet(cache_path)
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        result = {}
        for d, grp in df.groupby("trade_date"):
            result[d] = set(grp["ts_code"].tolist())
        print(f"  💾 成分股缓存: {len(result)} 个月快照")
        return result

    print(f"  📡 获取ZZ500成分股: {start_date} ~ {end_date}")
    import tushare as ts
    ts.set_token(TUSHARE_TOKEN)
    pro = ts.pro_api()

    start_dt = pd.to_datetime(start_date)
    end_dt = pd.to_datetime(end_date)
    months = pd.date_range(start_dt, end_dt, freq="MS")

    all_records = []
    for i, month in enumerate(months):
        date_str = month.strftime("%Y%m%d")
        try:
            df_w = pro.index_weight(
                index_code="000905.SH",
                start_date=date_str,
                end_date=(month + pd.DateOffset(months=1)).strftime("%Y%m%d"),
            )
            if not df_w.empty:
                first_date = df_w["trade_date"].min()
                snap = df_w[df_w["trade_date"] == first_date][["con_code", "trade_date"]].copy()
                snap.rename(columns={"con_code": "ts_code"}, inplace=True)
                all_records.append(snap)
        except Exception as e:
            print(f"     ⚠️ {date_str}: {e}")
        if i % 5 == 4:
            time.sleep(0.5)

    if not all_records:
        return {}

    df_all = pd.concat(all_records, ignore_index=True)
    df_all["trade_date"] = pd.to_datetime(df_all["trade_date"])
    df_all.to_parquet(cache_path, index=False)

    result = {}
    for d, grp in df_all.groupby("trade_date"):
        result[d] = set(grp["ts_code"].tolist())
    print(f"     ✅ 成分股: {len(result)} 个月快照")
    return result


def filter_stocks_custom(df, zz500):
    """股票过滤（自定义成分股数据）"""
    before = df["ts_code"].nunique()
    print(f"\n  🔍 过滤 ({before} 只)")

    if zz500:
        snap_dates = sorted(zz500.keys())
        keep_mask = pd.Series(False, index=df.index)
        for idx, snap_d in enumerate(snap_dates):
            codes = zz500[snap_d]
            next_snap = snap_dates[idx + 1] if idx + 1 < len(snap_dates) else pd.Timestamp("2099-12-31")
            date_mask = (df["trade_date"] >= snap_d) & (df["trade_date"] < next_snap)
            code_mask = df["ts_code"].isin(codes)
            keep_mask |= (date_mask & code_mask)
        df = df[keep_mask]
        print(f"     ZZ500筛选: {df['ts_code'].nunique()} 只")

    df = df[~df["ts_code"].str.startswith("688")]
    df = df[~df["ts_code"].str.startswith("300")]
    mask_bj = df["ts_code"].str.endswith(".BJ")
    mask_4 = df["ts_code"].str.startswith("4")
    mask_8 = df["ts_code"].str.startswith("8")
    df = df[~(mask_bj | mask_4 | mask_8)]

    if TUSHARE_TOKEN != "YOUR_TOKEN_HERE":
        try:
            import tushare as ts
            ts.set_token(TUSHARE_TOKEN)
            pro = ts.pro_api()
            stock_list = pro.stock_basic(fields="ts_code,name")
            st_codes = stock_list[
                stock_list["name"].str.contains(r"ST|退", case=False, na=False)
            ]["ts_code"].tolist()
            df = df[~df["ts_code"].isin(st_codes)]
        except Exception:
            pass

    df = df.reset_index(drop=True)
    print(f"     ✅ 过滤后: {df['ts_code'].nunique()} 只, {len(df):,} 条")
    return df


def merge_financial_basic(df):
    """合并PE/PB估值数据 (利用已有缓存)"""
    basic_path = os.path.join(CACHE_DIR, "financial_basic.parquet")
    if not os.path.exists(basic_path):
        print("   ⚠ 无PE/PB缓存, 跳过")
        return df

    df_basic = pd.read_parquet(basic_path)
    df_basic["trade_date"] = pd.to_datetime(df_basic["trade_date"])
    df = df.sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    df_basic = df_basic.sort_values(["ts_code", "trade_date"])

    added = []
    for col in ["pe_ttm", "pb"]:
        if col in df_basic.columns:
            sub = df_basic[["ts_code", "trade_date", col]].dropna(subset=[col])
            left = df[["ts_code", "trade_date"]].copy()
            left["_orig_idx"] = left.index
            left = left.sort_values("trade_date")
            merged = pd.merge_asof(left, sub.sort_values("trade_date"),
                                    on="trade_date", by="ts_code", direction="backward")
            merged = merged.set_index("_orig_idx").sort_index()
            df[col] = merged[col].values
            added.append(col)

    if added:
        print(f"   📊 已合并估值: {', '.join(added)}")
    return df


# ============================================================
# 环境检测 (复用)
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
    return dx.ewm(span=period).mean(), plus_di, minus_di


def calc_er(market, period=10):
    net = (market - market.shift(period)).abs()
    path = market.diff().abs().rolling(period).sum()
    return net / path.replace(0, np.nan)


def detect_trend(market):
    ma_s = market.rolling(20).mean()
    ma_l = market.rolling(60).mean()
    adx, _, _ = calc_adx(market, 14)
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
    return out, raw


STATE_LABELS = {
    "bull_trend":     "🐂📈 牛市趋势",
    "bear_trend":     "🐻📉 熊市趋势",
    "bull_volatile":  "🐂💥 牛市高波",
    "bear_volatile":  "🐻💥 熊市高波",
    "choppy":         "💥🔀 高波震荡",
    "range_quiet":    "😴🔀 低波盘整",
}
ALL_STATES = list(STATE_LABELS.keys())


# ============================================================
# 评估和候选模型
# ============================================================
def eval_on_dates(factor_vals, forward_returns, dates):
    common_dates = [d for d in dates
                    if d in factor_vals.index and d in forward_returns.index]
    if len(common_dates) < 10:
        return None
    stocks = factor_vals.columns.intersection(forward_returns.columns)

    ic_values = []
    for date in common_dates:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30: continue
        corr, _ = stats.spearmanr(f[c], r[c])
        if not np.isnan(corr): ic_values.append(corr)
    if len(ic_values) < 5: return None
    ic_arr = np.array(ic_values)

    ls_returns = []
    for date in common_dates:
        f = factor_vals.loc[date, stocks].dropna()
        r = forward_returns.loc[date, stocks].dropna()
        c = f.index.intersection(r.index)
        if len(c) < 30: continue
        n = len(c) // 5
        if n < 3: continue
        s = f[c].sort_values(ascending=False)
        ls = r[s.index[:n]].mean() - r[s.index[-n:]].mean()
        ls_returns.append(ls)
    if len(ls_returns) < 5: return None

    ls_arr = np.array(ls_returns)
    ppy = 252 / IC_LAG
    ann_ret = ls_arr.mean() * ppy
    ann_vol = ls_arr.std() * np.sqrt(ppy) if ls_arr.std() > 0 else 0
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    nav = np.cumprod(1 + ls_arr)
    dd = float((nav / np.maximum.accumulate(nav) - 1).min())
    cum = float(nav[-1]) - 1

    return {
        "ic_mean": ic_arr.mean(),
        "icir": ic_arr.mean() / ic_arr.std() if ic_arr.std() > 0 else 0,
        "cum": cum, "ann_ret": ann_ret, "sharpe": sharpe,
        "dd": dd, "win_rate": (ls_arr > 0).mean(), "n_periods": len(ls_returns),
    }


def build_candidates(df, factors):
    candidates = []
    for fname, fval in factors.items():
        info = FACTOR_REGISTRY[fname]
        candidates.append({"name": info["name"], "type": "单因子", "factor": fval,
                           "factor_key": fname, "factor_sign": 1, "configs": None})
        candidates.append({"name": f"neg_{info['name']}", "type": "单因子", "factor": -fval,
                           "factor_key": fname, "factor_sign": -1, "configs": None})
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
        "negVROC+反转": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
        ],
        "negVROC+RSI": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "rsi", "sign": 1, "weight": 1.0},
        ],
        "negVROC+neg下行": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
        ],
        "negVROC+量价背离": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        ],
        "negVROC+neg动量": [
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
        ],
        "反转+neg动量+negVROC": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ],
        "反转+量价背离": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "pv_divergence", "sign": 1, "weight": 1.0},
        ],
        "neg动量+RSI": [
            {"key": "momentum", "sign": -1, "weight": 1.0},
            {"key": "rsi", "sign": 1, "weight": 1.0},
        ],
        "反转+neg下行+negVROC+neg动量": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
            {"key": "momentum", "sign": -1, "weight": 1.0},
        ],
    }
    for mname, configs in multi_defs.items():
        comp, _ = build_composite_factor(df, configs)
        candidates.append({"name": mname, "type": f"多{len(configs)}因子", "factor": comp,
                           "factor_key": None, "factor_sign": None, "configs": configs})
    return candidates


# ============================================================
# 自适应因子构建
# ============================================================
def build_adaptive_composite(factors, regime_series, regime_model_map, fallback_key, fallback_sign):
    normed = {fname: zscore_cross_section(fval) for fname, fval in factors.items()}

    multi_composites = {}
    for state, model in regime_model_map.items():
        if model.get("configs") is not None:
            configs = model["configs"]
            first_key = configs[0]["key"]
            comp = pd.DataFrame(0.0, index=normed[first_key].index, columns=normed[first_key].columns)
            total_w = sum(c["weight"] for c in configs)
            for c in configs:
                comp = comp.add(normed[c["key"]] * c["sign"] * (c["weight"] / total_w), fill_value=0)
            multi_composites[state] = comp

    first = list(normed.values())[0]
    all_dates = sorted(first.index)
    composite = pd.DataFrame(np.nan, index=all_dates, columns=first.columns)

    switch_log = []
    prev_regime = None
    for i, date in enumerate(all_dates):
        if i < 60 or date not in regime_series.index:
            continue
        cur = regime_series.loc[date]
        if cur != prev_regime:
            m = regime_model_map.get(cur, {"name": f"fallback"})
            switch_log.append({"date": date, "regime": cur, "model": m["name"]})
            prev_regime = cur

        model = regime_model_map.get(cur, None)
        if model and model.get("configs"):
            if cur in multi_composites and date in multi_composites[cur].index:
                composite.loc[date] = multi_composites[cur].loc[date]
            elif fallback_key in normed and date in normed[fallback_key].index:
                composite.loc[date] = normed[fallback_key].loc[date] * fallback_sign
        elif model:
            fk, fs = model["factor_key"], model["factor_sign"]
            if fk in normed and date in normed[fk].index:
                composite.loc[date] = normed[fk].loc[date] * fs
            elif fallback_key in normed and date in normed[fallback_key].index:
                composite.loc[date] = normed[fallback_key].loc[date] * fallback_sign
        else:
            if fallback_key in normed and date in normed[fallback_key].index:
                composite.loc[date] = normed[fallback_key].loc[date] * fallback_sign

    return composite, switch_log


def calc_ls_metrics(group_ret):
    ls = group_ret["long_short"]
    if len(ls) == 0:
        return None
    nav = (1 + ls).cumprod()
    cum = float(nav.iloc[-1]) - 1
    dd = float((nav / nav.expanding().max() - 1).min())
    ppy = 252 / IC_LAG
    ann_ret = ls.mean() * ppy
    ann_vol = ls.std() * np.sqrt(ppy)
    sharpe = ann_ret / ann_vol if ann_vol > 0 else 0
    calmar = ann_ret / abs(dd) if dd != 0 else 0
    return {"cum": cum, "ann_ret": ann_ret, "dd": dd, "sharpe": sharpe,
            "calmar": calmar, "win_rate": (ls > 0).mean(), "n_periods": len(ls)}


# ============================================================
# 主流程
# ============================================================
def run():
    TRAIN_START = "20190101"
    TRAIN_END_DATE = "20211231"
    TEST_START_DATE = "20220101"
    TEST_END_DATE = "20260501"

    TRAIN_END = pd.Timestamp("2021-12-31")
    TEST_START = pd.Timestamp("2022-01-01")

    print("=" * 110)
    print("  长周期交叉验证: 训练 2019-2022 → 测试 2022-2026")
    print("=" * 110)

    # --- 1. 加载数据 ---
    print("\n[1] 加载数据...")

    # 训练期数据
    print("  训练期 (2019-2022):")
    df_train_raw = load_or_download_data(TRAIN_START, TRAIN_END_DATE)
    print(f"     {len(df_train_raw):,} 条, {df_train_raw['ts_code'].nunique()} 只")

    # 测试期数据 (已有缓存)
    print("  测试期 (2022-2026):")
    df_test_raw = load_or_download_data(TEST_START_DATE, TEST_END_DATE)
    print(f"     {len(df_test_raw):,} 条, {df_test_raw['ts_code'].nunique()} 只")

    # 合并去重
    print("  合并数据...")
    df_all_raw = pd.concat([df_train_raw, df_test_raw], ignore_index=True)
    df_all_raw["trade_date"] = pd.to_datetime(df_all_raw["trade_date"])
    df_all_raw = df_all_raw.drop_duplicates(subset=["ts_code", "trade_date"])
    df_all_raw.sort_values(["ts_code", "trade_date"], inplace=True)
    df_all_raw.reset_index(drop=True, inplace=True)
    print(f"     合并后: {len(df_all_raw):,} 条, {df_all_raw['ts_code'].nunique()} 只, "
          f"{df_all_raw['trade_date'].min().date()} ~ {df_all_raw['trade_date'].max().date()}")

    # --- 2. 成分股过滤 ---
    print("\n[2] 股票过滤...")

    # 先尝试加载已有成分股，合并扩展
    zz500_extended = get_zz500_extended(TRAIN_START, TEST_END_DATE)

    # 如果扩展缓存没有，用已有的+下载
    if not zz500_extended:
        # 先试已有的
        from data_loader import get_zz500_components
        zz500_existing = get_zz500_components()
        # 需要补充2019-2022的
        zz500_new = get_zz500_extended(TRAIN_START, TRAIN_END_DATE)
        zz500_extended = {**zz500_new, **zz500_existing}

    df = filter_stocks_custom(df_all_raw, zz500_extended)

    # 合并PE/PB
    df = merge_financial_basic(df)

    print(f"\n  最终数据: {len(df):,} 条 | {df['ts_code'].nunique()} 只 | "
          f"{df['trade_date'].min().date()} ~ {df['trade_date'].max().date()}")

    # --- 3. 环境检测 ---
    print("\n[3] 检测市场环境...")
    market = build_market_index(df)
    vol_regime, _, _ = detect_vol_regime(market)
    trend_dir, trend_str = detect_trend(market)
    regime, raw_regime = smooth_regime(vol_regime, trend_dir, trend_str, min_hold=10, confirm=3)

    # 训练/测试期分布
    for period_name, start, end in [("训练期(2019-2021)", pd.Timestamp("2019-01-01"), TRAIN_END),
                                     ("测试期(2022-2026)", TEST_START, pd.Timestamp("2026-05-01"))]:
        mask = (regime.index >= start) & (regime.index <= end)
        sub = regime[mask]
        print(f"\n  [{period_name}] 环境分布:")
        rc = sub.value_counts()
        for s, label in STATE_LABELS.items():
            cnt = rc.get(s, 0)
            pct = cnt / len(sub) if len(sub) > 0 else 0
            print(f"    {label}: {cnt}天 ({pct:.1%})")

    # --- 4. 因子 ---
    print("\n[4] 计算因子...")
    factors = compute_all_factors(df)
    forward_returns = compute_forward_returns(df, periods=IC_LAG)

    # --- 5. 候选模型 ---
    print("\n[5] 构建候选模型...")
    candidates = build_candidates(df, factors)
    print(f"    候选: {len(candidates)} 个")

    # ============================================================
    # PHASE 1: 训练期分析
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  PHASE 1: 训练期 (2019-2021) — 各环境最优模型")
    print(f"{'=' * 110}")

    all_fwd_dates = sorted(forward_returns.index)
    train_dates = [d for d in all_fwd_dates if d <= TRAIN_END]
    test_dates = [d for d in all_fwd_dates if d >= TEST_START]

    print(f"    训练日期: {len(train_dates)} 天 | 测试日期: {len(test_dates)} 天")

    train_regime_dates = {}
    for s in ALL_STATES:
        train_regime_dates[s] = [d for d in train_dates if d in regime.index and regime[d] == s]

    train_best = {}
    for state in ALL_STATES:
        dates = train_regime_dates[state]
        if len(dates) < 15:
            print(f"    {STATE_LABELS[state]}: {len(dates)} 天 (样本不足, 跳过)")
            continue

        state_results = []
        for cand in candidates:
            metrics = eval_on_dates(cand["factor"], forward_returns, dates)
            if metrics is None: continue
            state_results.append({"name": cand["name"], "type": cand["type"],
                                  "factor_key": cand["factor_key"], "factor_sign": cand["factor_sign"],
                                  "configs": cand["configs"], **metrics})
        state_results.sort(key=lambda x: x["sharpe"], reverse=True)
        if state_results:
            train_best[state] = state_results[0]

        label = STATE_LABELS[state]
        print(f"\n  ┌─── {label} ({len(dates)}天) Top5 ───┐")
        print(f"  {'排名':>4s}  {'模型':<28s}  {'类型':<8s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}  {'胜率':>5s}")
        print("  " + "-" * 80)
        for rank, r in enumerate(state_results[:5], 1):
            marker = " ◄" if rank == 1 else ""
            print(f"  {rank:>4d}  {r['name']:<28s}  {r['type']:<8s}"
                  f"  {r['sharpe']:>+5.2f}  {r['cum']:>+7.1%}  {r['dd']:>+6.1%}  {r['win_rate']:>4.0%}{marker}")

    # 训练期映射
    print(f"\n{'=' * 110}")
    print(f"  训练期最优映射")
    print(f"{'=' * 110}")
    print(f"  {'环境':<16s}  {'最优模型':<28s}  {'类型':<8s}  {'训练夏普':>8s}")
    print("  " + "-" * 70)

    regime_model_map = {}
    for s, label in STATE_LABELS.items():
        if s in train_best:
            best = train_best[s]
            print(f"  {label}  {best['name']:<28s}  {best['type']:<8s}  {best['sharpe']:>+7.2f}")
            regime_model_map[s] = {
                "name": best["name"], "factor_key": best["factor_key"],
                "factor_sign": best["factor_sign"], "configs": best["configs"],
            }
        else:
            print(f"  {label}  (无数据)")

    # 全局备选
    global_results = []
    for cand in candidates:
        metrics = eval_on_dates(cand["factor"], forward_returns, train_dates)
        if metrics is None: continue
        global_results.append({"name": cand["name"], **metrics,
                               "factor_key": cand["factor_key"],
                               "factor_sign": cand["factor_sign"]})
    global_results.sort(key=lambda x: x["sharpe"], reverse=True)
    global_best = global_results[0] if global_results else None
    fallback_key = global_best["factor_key"] or "vroc_12" if global_best else "vroc_12"
    fallback_sign = global_best["factor_sign"] or -1 if global_best else -1
    if global_best:
        print(f"\n  全局备选 (训练期最优): {global_best['name']} (夏普={global_best['sharpe']:+.2f})")

    # ============================================================
    # PHASE 2: 测试期回测
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  PHASE 2: 测试期 (2022-2026) — 样本外回测")
    print(f"{'=' * 110}")

    # 测试期环境分布
    test_regime_dates = {}
    for s in ALL_STATES:
        test_regime_dates[s] = [d for d in test_dates if d in regime.index and regime[d] == s]
    print(f"\n  测试期环境→模型:")
    for s, label in STATE_LABELS.items():
        n = len(test_regime_dates[s])
        mname = regime_model_map.get(s, {}).get("name", "无")
        print(f"    {label}: {n}天 → {mname}")

    # 构建自适应因子
    composite, switch_log = build_adaptive_composite(
        factors, regime, regime_model_map, fallback_key, fallback_sign)

    # 回测
    group_ret_full = group_backtest(composite, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)

    train_mask = group_ret_full.index <= TRAIN_END
    test_mask = group_ret_full.index >= TEST_START
    train_gr = group_ret_full.loc[train_mask]
    test_gr = group_ret_full.loc[test_mask]
    train_metrics = calc_ls_metrics(train_gr)
    test_metrics = calc_ls_metrics(test_gr)

    # 测试期切换
    test_switches = [log for log in switch_log if log["date"] >= TEST_START]
    print(f"\n  测试期切换 (共{len(test_switches)}次):")
    print(f"  {'日期':<12s}  {'环境':<16s}  {'模型'}")
    print("  " + "-" * 55)
    for log in test_switches:
        dt = log["date"].strftime("%Y-%m-%d")
        st = STATE_LABELS.get(log["regime"], log["regime"])
        print(f"  {dt}  {st}  {log['model']}")

    # ============================================================
    # PHASE 3: 基准对比
    # ============================================================
    benchmarks = {
        "negVROC (单因子)": {"factor_key": "vroc_12", "factor_sign": -1},
        "反转+neg下行+negVROC": {"configs": [
            {"key": "sector_relative", "sign": 1, "weight": 1.0},
            {"key": "updown_vol", "sign": -1, "weight": 1.0},
            {"key": "vroc_12", "sign": -1, "weight": 1.0},
        ]},
    }

    bench_train = {}
    bench_test = {}
    for bname, bc in benchmarks.items():
        if "configs" in bc:
            bcomp, _ = build_composite_factor(df, bc["configs"])
        else:
            bcomp = zscore_cross_section(factors[bc["factor_key"]]) * bc["factor_sign"]
        bgr = group_backtest(bcomp, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
        bench_train[bname] = calc_ls_metrics(bgr.loc[bgr.index <= TRAIN_END])
        bench_test[bname] = calc_ls_metrics(bgr.loc[bgr.index >= TEST_START])

    # ============================================================
    # 结果汇总
    # ============================================================
    print(f"\n{'=' * 110}")
    print(f"  核心结果: 训练 vs 测试")
    print(f"{'=' * 110}")

    def prow(name, period, m):
        if m is None:
            print(f"  {name:<30s}  {period:>4s}  {'N/A':>6s}")
            return
        print(f"  {name:<30s}  {period:>4s}  {m['sharpe']:>+6.2f}  {m['cum']:>+8.1%}"
              f"  {m['dd']:>+7.1%}  {m['calmar']:>+7.2f}  {m['win_rate']:>5.0%}")

    print(f"  {'模型':<30s}  {'期间':>4s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}  {'Calmar':>7s}  {'胜率':>5s}")
    print("  " + "-" * 80)

    prow("v4 自适应 (2019训练)", "训练", train_metrics)
    prow("v4 自适应 (2019训练)", "测试", test_metrics)
    print()
    for bname in benchmarks:
        prow(bname, "训练", bench_train[bname])
        prow(bname, "测试", bench_test[bname])
        print()

    # 过拟合分析
    print(f"\n{'=' * 110}")
    print(f"  过拟合分析")
    print(f"{'=' * 110}")

    all_models = [("v4 自适应 (2019训练)", train_metrics, test_metrics)]
    for bname in benchmarks:
        all_models.append((bname, bench_train[bname], bench_test[bname]))

    for mname, tm, vm in all_models:
        if tm and vm and tm["sharpe"] != 0:
            decay = 1 - vm["sharpe"] / tm["sharpe"] if tm["sharpe"] > 0 else float('inf')
            tag = ("⚠ 明显过拟合" if decay > 0.5 else
                   "⚡ 轻度衰减" if decay > 0.2 else
                   "✓ 稳健" if decay > -0.5 else "✓ 样本外更强")
            print(f"  {mname:<30s}  训练={tm['sharpe']:+.2f}  测试={vm['sharpe']:+.2f}  衰减={decay:+.1%}  {tag}")

    # 测试期年度
    print(f"\n{'=' * 110}")
    print(f"  测试期年度明细")
    print(f"{'=' * 110}")

    header = f"  {'年份':<6s}  {'v4自适应':>8s}"
    for bname in benchmarks:
        short = bname.split(" (")[0][:14]
        header += f"  {short:>16s}"
    header += f"  {'主导环境':<16s}  {'v4模型'}"
    print(header)
    print("  " + "-" * 110)

    for year in sorted(test_gr.index.year.unique()):
        ymask = test_gr.index.year == year
        yr_v4 = (1 + test_gr.loc[ymask, "long_short"]).prod() - 1

        line = f"  {year:<6d}  {yr_v4:>+7.1%}"
        for bname, bc in benchmarks.items():
            if "configs" in bc:
                bcomp, _ = build_composite_factor(df, bc["configs"])
            else:
                bcomp = zscore_cross_section(factors[bc["factor_key"]]) * bc["factor_sign"]
            bgr = group_backtest(bcomp, forward_returns, n_groups=N_GROUPS, rebalance_freq=IC_LAG)
            bmask = bgr.index.year == year
            yr_b = (1 + bgr.loc[bmask, "long_short"]).prod() - 1
            line += f"  {yr_b:>+15.1%}"

        yr_reg = regime[(regime.index.year == year) & (regime.index >= TEST_START)]
        top_s = yr_reg.value_counts().idxmax() if len(yr_reg) > 0 else "?"
        model_n = regime_model_map.get(top_s, {}).get("name", "?")
        line += f"  {STATE_LABELS.get(top_s, '?'):<16s}  {model_n}"
        print(line)

    # 测试期各环境表现
    print(f"\n{'=' * 110}")
    print(f"  测试期各环境表现")
    print(f"{'=' * 110}")
    print(f"\n  {'环境':<16s}  {'天数':>4s}  {'使用模型':<24s}  {'夏普':>6s}  {'累计':>8s}  {'回撤':>7s}")
    print("  " + "-" * 75)

    for s, label in STATE_LABELS.items():
        dates = test_regime_dates[s]
        if len(dates) < 10:
            print(f"  {label}  {len(dates):>4d}  (样本不足)")
            continue
        model = regime_model_map.get(s, None)
        mname = model["name"] if model else "fallback"
        metrics = eval_on_dates(composite, forward_returns, dates)
        if metrics:
            print(f"  {label}  {len(dates):>4d}  {mname:<24s}"
                  f"  {metrics['sharpe']:>+5.2f}  {metrics['cum']:>+7.1%}  {metrics['dd']:>+6.1%}")
        else:
            print(f"  {label}  {len(dates):>4d}  {mname:<24s}  N/A")

    # Sharpe 热力图 (训练→测试对比)
    print(f"\n{'=' * 110}")
    print(f"  Sharpe 热力图: 训练期 vs 测试期 (主要因子)")
    print(f"{'=' * 110}")

    key_candidates = [c for c in candidates if c["name"] in [
        "neg_VROC情绪(12日)", "反转效应", "neg_动量", "量价背离", "RSI超卖",
        "小市值", "neg_负偏度", "neg_下行风险", "换手率(反向)", "非流动性",
        "negVROC+RSI", "反转+neg下行+negVROC"
    ]]

    header_hm = f"  {'模型':<24s}"
    for s, label in STATE_LABELS.items():
        short = label[:6]
        header_hm += f"  {'[训]'+short:>10s} {'[测]'+short:>10s}"
    print(header_hm)
    print("  " + "-" * (24 + 22 * len(ALL_STATES)))

    for cand in key_candidates:
        line = f"  {cand['name']:<24s}"
        for s in ALL_STATES:
            tr_dates = train_regime_dates[s]
            te_dates = test_regime_dates[s]
            tr_m = eval_on_dates(cand["factor"], forward_returns, tr_dates) if len(tr_dates) >= 10 else None
            te_m = eval_on_dates(cand["factor"], forward_returns, te_dates) if len(te_dates) >= 10 else None
            tr_s = f"{tr_m['sharpe']:>+5.2f}" if tr_m else "  N/A"
            te_s = f"{te_m['sharpe']:>+5.2f}" if te_m else "  N/A"
            line += f"  {tr_s:>10s} {te_s:>10s}"
        print(line)

    # 结论
    print(f"\n{'=' * 110}")
    print(f"  结论")
    print(f"{'=' * 110}")

    if test_metrics and train_metrics:
        ts_ = train_metrics["sharpe"]
        vs_ = test_metrics["sharpe"]
        decay = 1 - vs_ / ts_ if ts_ > 0 else float('inf')

        best_bench = max(bench_test.items(), key=lambda x: x[1]["sharpe"] if x[1] else -999)
        bbs = best_bench[1]["sharpe"] if best_bench[1] else 0

        print(f"""
  训练期 (2019-2021): v4 夏普={ts_:+.2f}  累计={train_metrics['cum']:+.1%}
  测试期 (2022-2026): v4 夏普={vs_:+.2f}  累计={test_metrics['cum']:+.1%}
  夏普衰减: {decay:.1%}
  最佳基准 (测试期): {best_bench[0]} 夏普={bbs:+.2f}
""")
        if vs_ > bbs and decay < 0.3:
            print("  ✅ 环境自适应策略样本外有效且优于基准!")
        elif vs_ > bbs:
            print("  ⚡ 环境自适应策略样本外胜出，但有衰减。建议与基准混合使用。")
        elif vs_ > 0:
            print("  ⚠ 环境自适应策略样本外为正，但弱于基准。存在过拟合。")
        else:
            print("  ❌ 环境自适应策略样本外失效。建议使用固定模型。")

    print(f"\n{'=' * 110}")
    print("  长周期交叉验证完成")
    print("=" * 110)


if __name__ == "__main__":
    run()
