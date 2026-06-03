"""
数据获取模块
============
支持 tushare 真实数据 + 模拟数据回退
股票池: 中证500成分股 (剔除科创板/创业板/北交所)
"""

import os
import numpy as np
import pandas as pd
from config import (
    TUSHARE_TOKEN, START_DATE, END_DATE, USE_CACHE, CACHE_DIR,
    EXCLUDE_GEM, EXCLUDE_STAR, EXCLUDE_ST,
)


def get_data_from_tushare(start_date=START_DATE, end_date=END_DATE):
    """
    从 tushare 获取 A股日线数据
    返回: DataFrame，columns = [ts_code, trade_date, open, high, low, close,
           vol, amount, turnover_rate, total_mv, circ_mv, buy_lg_vol, sell_lg_vol]
    """
    import tushare as ts

    ts.set_token(TUSHARE_TOKEN)
    pro = ts.pro_api()

    # 1. 获取交易日历
    cal = pro.trade_cal(exchange="SSE", start_date=start_date, end_date=end_date)
    trade_dates = cal[cal["is_open"] == 1]["cal_date"].tolist()

    all_data = []
    print(f"📡 从 tushare 获取数据: {start_date} ~ {end_date}")
    print(f"   共 {len(trade_dates)} 个交易日")

    for i, date in enumerate(trade_dates):
        if i % 20 == 0:
            print(f"   进度: {i}/{len(trade_dates)} ({i/len(trade_dates)*100:.0f}%)")

        # 日线行情
        df_daily = pro.daily(trade_date=date)
        if df_daily.empty:
            continue

        # 每日指标（换手率、市值等）
        df_basic = pro.daily_basic(
            trade_date=date,
            fields="ts_code,trade_date,turnover_rate,total_mv,circ_mv",
        )

        # 资金流向（大单买卖）
        try:
            df_money = pro.moneyflow(
                trade_date=date,
                fields="ts_code,trade_date,buy_lg_vol,sell_lg_vol",
            )
        except Exception:
            df_money = pd.DataFrame()

        # 合并
        df = df_daily[["ts_code", "trade_date", "open", "high", "low", "close", "vol", "amount"]]
        if not df_basic.empty:
            df = df.merge(df_basic, on=["ts_code", "trade_date"], how="left")
        if not df_money.empty:
            df = df.merge(df_money, on=["ts_code", "trade_date"], how="left")

        all_data.append(df)

    result = pd.concat(all_data, ignore_index=True)
    result["trade_date"] = pd.to_datetime(result["trade_date"])
    result.sort_values(["ts_code", "trade_date"], inplace=True)
    result.reset_index(drop=True, inplace=True)

    print(f"   ✅ 获取完成: {len(result)} 条记录, {result['ts_code'].nunique()} 只股票")

    # 缓存到本地
    if USE_CACHE:
        os.makedirs(CACHE_DIR, exist_ok=True)
        cache_path = os.path.join(CACHE_DIR, f"market_data_{start_date}_{end_date}.parquet")
        result.to_parquet(cache_path, index=False)
        print(f"   💾 已缓存至 {cache_path}")

    return result


def load_cached_data(start_date=START_DATE, end_date=END_DATE):
    """尝试从缓存加载数据"""
    cache_path = os.path.join(CACHE_DIR, f"market_data_{start_date}_{end_date}.parquet")
    if os.path.exists(cache_path):
        print(f"💾 从缓存加载: {cache_path}")
        return pd.read_parquet(cache_path)
    return None


def generate_mock_data(n_stocks=100, n_days=500, seed=42):
    """
    生成模拟A股数据用于框架调试
    包含: 价格、成交量、换手率、市值、大单数据
    """
    np.random.seed(seed)
    print(f"🔧 生成模拟数据: {n_stocks}只股票 × {n_days}个交易日")

    dates = pd.bdate_range(start="2024-01-02", periods=n_days)
    stocks = [f"{str(i).zfill(6)}.SZ" for i in range(1, n_stocks + 1)]

    records = []
    for stock in stocks:
        # 每只股票有不同的基础市值（模拟大中小盘）
        base_mv = np.random.lognormal(mean=np.log(100), sigma=1.5)  # 亿
        base_price = np.random.uniform(5, 100)
        volatility = np.random.uniform(0.015, 0.04)

        prices = [base_price]
        for _ in range(n_days - 1):
            ret = np.random.normal(0.0002, volatility)
            prices.append(prices[-1] * (1 + ret))

        prices = np.array(prices)
        highs = prices * (1 + np.abs(np.random.normal(0, 0.01, n_days)))
        lows = prices * (1 - np.abs(np.random.normal(0, 0.01, n_days)))
        opens = prices * (1 + np.random.normal(0, 0.005, n_days))
        volumes = np.random.lognormal(mean=np.log(5000), sigma=0.8, size=n_days)

        # 市值随价格波动
        total_mv = base_mv * (prices / base_price)
        circ_mv = total_mv * np.random.uniform(0.4, 0.9)
        turnover = np.random.lognormal(mean=np.log(2), sigma=0.6, size=n_days)
        turnover = np.clip(turnover, 0.1, 20)

        # 大单买卖量（模拟资金流向）
        buy_lg = volumes * np.random.uniform(0.1, 0.4, n_days)
        sell_lg = volumes * np.random.uniform(0.1, 0.4, n_days)

        for j in range(n_days):
            records.append({
                "ts_code": stock,
                "trade_date": dates[j],
                "open": round(opens[j], 2),
                "high": round(highs[j], 2),
                "low": round(lows[j], 2),
                "close": round(prices[j], 2),
                "vol": round(volumes[j], 2),
                "amount": round(volumes[j] * prices[j] / 10, 2),
                "turnover_rate": round(turnover[j], 2),
                "total_mv": round(total_mv[j], 4),
                "circ_mv": round(circ_mv[j], 4),
                "buy_lg_vol": round(buy_lg[j], 2),
                "sell_lg_vol": round(sell_lg[j], 2),
            })

    df = pd.DataFrame(records)
    print(f"   ✅ 生成完成: {len(df)} 条记录")
    return df


def get_zz500_components():
    """
    获取中证500历史成分股 (每月快照)
    返回: dict {trade_date: set(ts_code)}
    """
    cache_path = os.path.join(CACHE_DIR, "zz500_components.parquet")
    if os.path.exists(cache_path):
        df = pd.read_parquet(cache_path)
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        result = {}
        for d, grp in df.groupby("trade_date"):
            result[d] = set(grp["ts_code"].tolist())
        print(f"💾 中证500成分股缓存加载: {len(result)} 个月快照")
        return result

    if TUSHARE_TOKEN == "YOUR_TOKEN_HERE":
        return {}

    import tushare as ts
    ts.set_token(TUSHARE_TOKEN)
    pro = ts.pro_api()

    # 按月获取中证500成分股权重
    import time
    start_dt = pd.to_datetime(START_DATE)
    end_dt = pd.to_datetime(END_DATE)
    months = pd.date_range(start_dt, end_dt, freq="MS")

    all_records = []
    print(f"📡 获取中证500成分股: {START_DATE} ~ {END_DATE}")
    for i, month in enumerate(months):
        date_str = month.strftime("%Y%m%d")
        try:
            df_w = pro.index_weight(
                index_code="000905.SH",
                start_date=date_str,
                end_date=(month + pd.DateOffset(months=1)).strftime("%Y%m%d"),
            )
            if not df_w.empty:
                # 取该月第一个快照
                first_date = df_w["trade_date"].min()
                snap = df_w[df_w["trade_date"] == first_date][["con_code", "trade_date"]].copy()
                snap.rename(columns={"con_code": "ts_code"}, inplace=True)
                all_records.append(snap)
        except Exception as e:
            print(f"   ⚠️ {date_str}: {e}")
        if i % 5 == 4:
            time.sleep(0.5)

    if not all_records:
        print("   ⚠️ 中证500成分股获取失败")
        return {}

    df_all = pd.concat(all_records, ignore_index=True)
    df_all["trade_date"] = pd.to_datetime(df_all["trade_date"])

    os.makedirs(CACHE_DIR, exist_ok=True)
    df_all.to_parquet(cache_path, index=False)
    print(f"   ✅ 成分股缓存完成: {len(df_all)} 条, {df_all['ts_code'].nunique()} 只股票")

    result = {}
    for d, grp in df_all.groupby("trade_date"):
        result[d] = set(grp["ts_code"].tolist())
    return result


def filter_stocks(df):
    """
    股票过滤：
    1. 保留中证500成分股
    2. 排除科创板、创业板、北交所
    3. 排除ST/退市股
    """
    before = df["ts_code"].nunique()
    print(f"\n🔍 股票过滤 (过滤前: {before} 只)")

    # 1. 中证500成分股筛选
    zz500 = get_zz500_components()
    if zz500:
        # 将每日数据与最近的成分股快照匹配
        snap_dates = sorted(zz500.keys())
        all_dates = sorted(df["trade_date"].unique())

        def find_snap(trade_date):
            """找到 <= trade_date 的最近快照日期"""
            for sd in reversed(snap_dates):
                if sd <= trade_date:
                    return sd
            return snap_dates[0] if snap_dates else None

        # 按月批量匹配 (优化性能)
        keep_mask = pd.Series(False, index=df.index)
        for snap_d in snap_dates:
            codes = zz500[snap_d]
            # 找该快照覆盖的日期范围
            idx = snap_dates.index(snap_d)
            next_snap = snap_dates[idx + 1] if idx + 1 < len(snap_dates) else pd.Timestamp("2099-12-31")
            date_mask = (df["trade_date"] >= snap_d) & (df["trade_date"] < next_snap)
            code_mask = df["ts_code"].isin(codes)
            keep_mask |= (date_mask & code_mask)

        df = df[keep_mask]
        print(f"   中证500成分股筛选: 剩余 {df['ts_code'].nunique()} 只")
    else:
        print("   ⚠️  未获取到中证500成分股，跳过筛选")

    # 2. 排除科创板 (688xxx)
    if EXCLUDE_STAR:
        df = df[~df["ts_code"].str.startswith("688")]
        print(f"   排除科创板 (688xxx): 剩余 {df['ts_code'].nunique()} 只")

    # 3. 排除创业板 (300xxx)
    if EXCLUDE_GEM:
        df = df[~df["ts_code"].str.startswith("300")]
        print(f"   排除创业板 (300xxx): 剩余 {df['ts_code'].nunique()} 只")

    # 4. 排除北交所
    mask_bj = df["ts_code"].str.endswith(".BJ")
    mask_4 = df["ts_code"].str.startswith("4")
    mask_8 = df["ts_code"].str.startswith("8")
    df = df[~(mask_bj | mask_4 | mask_8)]
    print(f"   排除北交所: 剩余 {df['ts_code'].nunique()} 只")

    # 5. 排除ST股
    if EXCLUDE_ST and TUSHARE_TOKEN != "YOUR_TOKEN_HERE":
        try:
            import tushare as ts
            ts.set_token(TUSHARE_TOKEN)
            pro = ts.pro_api()
            stock_list = pro.stock_basic(fields="ts_code,name")
            st_codes = stock_list[
                stock_list["name"].str.contains(r"ST|退", case=False, na=False)
            ]["ts_code"].tolist()
            df = df[~df["ts_code"].isin(st_codes)]
            print(f"   排除ST/退市股: 剩余 {df['ts_code'].nunique()} 只")
        except Exception as e:
            print(f"   ⚠️  ST过滤失败: {e}")

    df = df.reset_index(drop=True)
    print(f"   ✅ 过滤完成: {df['ts_code'].nunique()} 只股票, {len(df):,} 条记录")
    return df


def fetch_financial_data():
    """
    从tushare获取财务指标数据 (PE/PB/ROE/增速/毛利率)
    使用daily_basic获取PE和PB, fina_indicator获取ROE/增速等
    缓存到本地避免重复拉取
    """
    cache_path = os.path.join(CACHE_DIR, "financial_data.parquet")
    if os.path.exists(cache_path):
        print(f"💾 财务数据缓存加载: {cache_path}")
        return pd.read_parquet(cache_path)

    if TUSHARE_TOKEN == "YOUR_TOKEN_HERE":
        return pd.DataFrame()

    import tushare as ts
    import time
    ts.set_token(TUSHARE_TOKEN)
    pro = ts.pro_api()

    print("📡 获取财务数据 (PE/PB)...")

    # 按月获取daily_basic中的pe_ttm和pb (减少API调用)
    start_dt = pd.to_datetime(START_DATE)
    end_dt = pd.to_datetime(END_DATE)
    months = pd.date_range(start_dt, end_dt, freq="MS")

    all_basic = []
    for i, month in enumerate(months):
        # 取每月第一个交易日的PE/PB快照
        date_str = month.strftime("%Y%m%d")
        end_str = (month + pd.DateOffset(days=10)).strftime("%Y%m%d")
        try:
            df_b = pro.daily_basic(
                trade_date="",
                start_date=date_str,
                end_date=end_str,
                fields="ts_code,trade_date,pe_ttm,pb",
            )
            if not df_b.empty:
                # 只取每月第一天有数据的
                first_date = df_b["trade_date"].min()
                snap = df_b[df_b["trade_date"] == first_date]
                all_basic.append(snap)
        except Exception as e:
            print(f"   ⚠️ {date_str}: {e}")
        if i % 10 == 9:
            time.sleep(0.5)
        if i % 12 == 0:
            print(f"   PE/PB进度: {i}/{len(months)}")

    # 获取财务指标 (ROE/营收增速/净利增速/毛利率)
    print("📡 获取财务指标 (ROE/增速/毛利率)...")
    all_fina = []
    # 按季度获取
    quarters = pd.date_range(start_dt, end_dt, freq="QS")
    for i, q in enumerate(quarters):
        date_str = q.strftime("%Y%m%d")
        try:
            df_f = pro.fina_indicator(
                period=date_str,
                fields="ts_code,end_date,roe_dt,grossprofit_margin,revenue_ps,dt_eps",
            )
            if not df_f.empty:
                all_fina.append(df_f)
        except Exception as e:
            print(f"   ⚠️ 财务指标 {date_str}: {e}")
        time.sleep(0.3)
        if i % 4 == 0:
            print(f"   财务指标进度: {i}/{len(quarters)}")

    # 合并PE/PB数据
    if all_basic:
        df_basic = pd.concat(all_basic, ignore_index=True)
        df_basic["trade_date"] = pd.to_datetime(df_basic["trade_date"])
        df_basic = df_basic.drop_duplicates(subset=["ts_code", "trade_date"])
    else:
        df_basic = pd.DataFrame()

    # 合并财务指标
    if all_fina:
        df_fina = pd.concat(all_fina, ignore_index=True)
        df_fina["end_date"] = pd.to_datetime(df_fina["end_date"])
        df_fina = df_fina.drop_duplicates(subset=["ts_code", "end_date"])
        df_fina.rename(columns={
            "roe_dt": "roe_ttm",
            "grossprofit_margin": "gross_margin",
        }, inplace=True)
    else:
        df_fina = pd.DataFrame()

    # 保存
    os.makedirs(CACHE_DIR, exist_ok=True)
    result = {"basic": df_basic, "fina": df_fina}

    # 序列化: basic和fina分别保存
    if not df_basic.empty:
        df_basic.to_parquet(os.path.join(CACHE_DIR, "financial_basic.parquet"), index=False)
    if not df_fina.empty:
        df_fina.to_parquet(os.path.join(CACHE_DIR, "financial_fina.parquet"), index=False)

    # 标记缓存完成
    pd.DataFrame({"done": [1]}).to_parquet(cache_path, index=False)
    print(f"   ✅ 财务数据缓存完成")

    return None  # 返回None触发merge_financial_data重新加载


def merge_financial_data(df):
    """
    将财务数据 (PE/PB/ROE等) 合并到主数据表
    PE/PB: 按月快照, forward-fill到每日
    ROE/增速: 按季度, forward-fill到每日
    """
    basic_path = os.path.join(CACHE_DIR, "financial_basic.parquet")
    fina_path = os.path.join(CACHE_DIR, "financial_fina.parquet")

    # 检查是否有缓存
    has_basic = os.path.exists(basic_path)
    has_fina = os.path.exists(fina_path)

    if not has_basic and not has_fina:
        # 尝试获取
        fetch_financial_data()
        has_basic = os.path.exists(basic_path)
        has_fina = os.path.exists(fina_path)

    added_cols = []

    # 1. 合并PE/PB (月度快照 → 每日)
    if has_basic:
        df_basic = pd.read_parquet(basic_path)
        df_basic["trade_date"] = pd.to_datetime(df_basic["trade_date"])

        # 用merge_asof将月度PE/PB映射到每日
        df = df.sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
        df_basic = df_basic.sort_values(["ts_code", "trade_date"])

        for col in ["pe_ttm", "pb"]:
            if col in df_basic.columns:
                basic_sub = df_basic[["ts_code", "trade_date", col]].dropna(subset=[col])
                # 保留原始索引以便正确对齐
                left = df[["ts_code", "trade_date"]].copy()
                left["_orig_idx"] = left.index
                left = left.sort_values("trade_date")
                merged = pd.merge_asof(
                    left,
                    basic_sub.sort_values("trade_date"),
                    on="trade_date",
                    by="ts_code",
                    direction="backward",
                )
                # 按原始索引回填，确保对齐
                merged = merged.set_index("_orig_idx").sort_index()
                df[col] = merged[col].values
                added_cols.append(col)

        if added_cols:
            print(f"   📊 已合并估值数据: {', '.join(added_cols)}")

    # 2. 合并财务指标 (季度 → 每日)
    if has_fina:
        df_fina = pd.read_parquet(fina_path)
        df_fina["end_date"] = pd.to_datetime(df_fina["end_date"])
        fina_cols = []

        for col in ["roe_ttm", "gross_margin"]:
            if col in df_fina.columns:
                fina_sub = df_fina[["ts_code", "end_date", col]].dropna(subset=[col])
                fina_sub = fina_sub.rename(columns={"end_date": "trade_date"})
                fina_sub = fina_sub.sort_values(["ts_code", "trade_date"])

                # 保留原始索引以便正确对齐
                left = df[["ts_code", "trade_date"]].copy()
                left["_orig_idx"] = left.index
                left = left.sort_values("trade_date")
                merged = pd.merge_asof(
                    left,
                    fina_sub.sort_values("trade_date"),
                    on="trade_date",
                    by="ts_code",
                    direction="backward",
                )
                merged = merged.set_index("_orig_idx").sort_index()
                df[col] = merged[col].values
                fina_cols.append(col)

        if fina_cols:
            print(f"   📊 已合并财务数据: {', '.join(fina_cols)}")

    return df


def get_data():
    """统一数据入口：优先缓存 → tushare → 模拟数据，然后过滤，最后合并财务数据"""
    raw_df = None

    # 1. 尝试缓存
    if USE_CACHE:
        raw_df = load_cached_data()

    # 2. 尝试 tushare
    if raw_df is None and TUSHARE_TOKEN != "YOUR_TOKEN_HERE":
        try:
            raw_df = get_data_from_tushare()
        except Exception as e:
            print(f"⚠️  tushare 获取失败: {e}")
            print("   回退到模拟数据...")

    # 3. 模拟数据
    if raw_df is None:
        print("⚠️  未配置 tushare Token，使用模拟数据")
        raw_df = generate_mock_data()

    # 4. 过滤
    df = filter_stocks(raw_df)

    # 5. 合并财务数据 (PE/PB/ROE等)
    df = merge_financial_data(df)

    return df


def get_industry_map():
    """
    获取股票行业分类 (申万一级行业)
    返回: dict {ts_code: industry_name}
    """
    cache_path = os.path.join(CACHE_DIR, "industry_map.json")
    if os.path.exists(cache_path):
        import json
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f)

    if TUSHARE_TOKEN == "YOUR_TOKEN_HERE":
        return {}

    try:
        import tushare as ts
        import json
        ts.set_token(TUSHARE_TOKEN)
        pro = ts.pro_api()
        stock_list = pro.stock_basic(fields="ts_code,industry")
        industry_map = dict(zip(stock_list["ts_code"], stock_list["industry"]))
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(industry_map, f, ensure_ascii=False)
        print(f"   📦 行业数据已缓存 ({len(industry_map)} 只)")
        return industry_map
    except Exception as e:
        print(f"   ⚠️ 行业数据获取失败: {e}")
        return {}
