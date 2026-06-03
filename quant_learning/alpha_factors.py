"""
Alpha因子定义模块
=================
每个因子函数接收全市场面板数据，返回因子值 DataFrame (index=date, columns=stock)
"""

import numpy as np
import pandas as pd


def _pivot(df, value_col):
    """将长表转为宽表 (date × stock)"""
    return df.pivot(index="trade_date", columns="ts_code", values=value_col)


# ============================================================
# 因子 1: 小市值因子 −log(MarketCap)
# ============================================================
def factor_small_cap(df):
    """
    小市值因子: α = −log(总市值)
    逻辑: 市值越小，因子值越大。历史上小盘股有超额收益（小市值溢价）
    """
    pivot = _pivot(df, "total_mv")
    return -np.log(pivot)





# ============================================================
# 因子 3: 动量因子 (5日/60日)
# ============================================================
def factor_momentum(df, short=5, long=60):
    """
    动量因子: α = P_{t-5} / P_{t-60} - 1
    逻辑: 过去一段时间涨得多的股票，短期内可能继续涨（动量效应）
    """
    close = _pivot(df, "close")
    return close.shift(short) / close.shift(long) - 1


# ============================================================
# 因子 4: 换手率因子
# ============================================================
def factor_turnover(df, window=20):
    """
    换手率因子: α = 过去N日平均换手率
    逻辑: 高换手率可能意味着过度关注，后续收益可能较差（反向因子）
    注意: 通常取负值使用 → 低换手率更优
    """
    turnover = _pivot(df, "turnover_rate")
    return -turnover.rolling(window=window).mean()


# ============================================================
# 因子 5: 龙头效应 / 创新高因子
# ============================================================
def factor_new_high(df, n=20):
    """
    龙头效应因子: α = (P_t - max(P_{t-n:t-1})) / max(P_{t-n:t-1})
    逻辑: 接近历史新高的股票，可能突破后继续上涨（强者恒强）
    """
    close = _pivot(df, "close")
    rolling_max = close.shift(1).rolling(window=n).max()
    return (close - rolling_max) / rolling_max


# ============================================================
# 因子 6: 波动率比因子
# ============================================================
def factor_volatility_ratio(df, short=5, long=20):
    """
    波动率比因子: α = σ_short / σ_long
    逻辑: 短期波动率相对长期放大 → 可能发生趋势变化
    """
    close = _pivot(df, "close")
    returns = close.pct_change()
    vol_short = returns.rolling(window=short).std()
    vol_long = returns.rolling(window=long).std()
    return vol_short / vol_long


# ============================================================
# 因子 7: 行业相对强弱 / 反转因子
# ============================================================
def factor_sector_relative(df, window=20):
    """
    反转效应因子: α_i = Return_i - Mean(Return_sector)
    逻辑: 相对行业跌多了的股票，未来可能反弹（均值回归）

    注意: 此处用全市场均值代替行业均值（简化版）
    如接入行业分类数据，可分行业计算
    """
    close = _pivot(df, "close")
    returns = close.pct_change(periods=window)
    sector_mean = returns.mean(axis=1)  # 全市场均值
    # 取反 → 跌得多的因子值更大
    return -(returns.sub(sector_mean, axis=0))


# ============================================================
# 因子 8: 大单资金流因子
# ============================================================
def factor_big_order_flow(df, window=5):
    """
    大单资金流因子: α = (BuyLarge - SellLarge) / Volume
    逻辑: 大单净买入多的股票，主力在建仓，后续可能上涨
    """
    buy = _pivot(df, "buy_lg_vol")
    sell = _pivot(df, "sell_lg_vol")
    vol = _pivot(df, "vol")

    net_flow = (buy - sell) / vol
    return net_flow.rolling(window=window).mean()


# ============================================================
# 因子 9: VROC 情绪因子 (Volume Rate of Change)
# ============================================================
def factor_vroc(df, n=6):
    """
    VROC情绪因子: α = (Vol_t - Vol_{t-n}) / Vol_{t-n} * 100
    逻辑: 成交量相对N日前的变化率，反映市场情绪和资金活跃度
    """
    vol = _pivot(df, "vol")
    return (vol - vol.shift(n)) / vol.shift(n) * 100


def factor_vroc_12(df):
    """VROC情绪因子 (n=12): α = (Vol_t - Vol_{t-12}) / Vol_{t-12} * 100"""
    return factor_vroc(df, n=12)


# ============================================================
# 因子 10: RSI 超买超卖因子
# ============================================================
def factor_rsi(df, n=14):
    """
    RSI因子: 取反 → 超卖(低RSI)得分更高
    RSI = 100 - 100 / (1 + AvgGain/AvgLoss)
    """
    close = _pivot(df, "close")
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.rolling(n).mean()
    avg_loss = loss.rolling(n).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    return -rsi  # 取反: 低RSI(超卖) → 高分


# ============================================================
# 因子 11: Amihud非流动性因子
# ============================================================
def factor_amihud(df, window=20):
    """
    Amihud非流动性: α = Mean(|Return| / Amount, 20d)
    逻辑: 单位成交金额引起的价格变动越大, 流动性越差
    流动性溢价: 低流动性股票可能有超额收益
    """
    close = _pivot(df, "close")
    amount = _pivot(df, "amount")
    ret_abs = close.pct_change().abs()
    # amount单位是千元, 避免除零
    illiq = ret_abs / amount.replace(0, np.nan)
    return illiq.rolling(window).mean()


# ============================================================
# 因子 12: 已实现偏度 (Realized Skewness)
# ============================================================
def factor_realized_skew(df, window=20):
    """
    已实现偏度: 过去N日收益率的偏度
    逻辑: 正偏度(右尾厚) → 彩票型股票, 通常被高估, 未来收益差
    取反: 负偏度得分更高
    """
    close = _pivot(df, "close")
    returns = close.pct_change()
    skew = returns.rolling(window).skew()
    return -skew


# ============================================================
# 因子 13: 量价背离因子
# ============================================================
def factor_price_volume_divergence(df, window=20):
    """
    量价背离: Corr(Price, Volume) 过去N日
    逻辑: 价涨量缩(负相关) → 上涨乏力, 可能反转
           价跌量增(正相关) → 恐慌抛售, 可能超卖
    取反: 量价背离(负相关)得分更高 → 捕捉反转机会
    """
    close = _pivot(df, "close")
    vol = _pivot(df, "vol")
    corr = close.rolling(window).corr(vol)
    return -corr


# ============================================================
# 因子 14: 上下行波动率比 (Downside Risk)
# ============================================================
def factor_updown_vol_ratio(df, window=20):
    """
    上下行波动率比: σ_down / σ_up
    逻辑: 下行波动大于上行 → 风险更高
    取反: 低下行风险得分更高
    """
    close = _pivot(df, "close")
    returns = close.pct_change()
    up_ret = returns.clip(lower=0)
    down_ret = returns.clip(upper=0)
    vol_up = up_ret.rolling(window).std()
    vol_down = down_ret.rolling(window).std()
    ratio = vol_down / vol_up.replace(0, np.nan)
    return -ratio




# ============================================================
# 因子 15: ROE (净资产收益率)
# ============================================================
def factor_roe(df):
    """
    ROE: 净资产收益率, 反映盈利能力
    高ROE → 公司盈利能力强
    """
    if "roe_ttm" not in df.columns:
        return None
    roe = _pivot(df, "roe_ttm")
    return roe


# ============================================================
# 因子 16: 营收增速
# ============================================================
def factor_revenue_growth(df):
    """
    营收同比增长率
    """
    if "revenue_yoy" not in df.columns:
        return None
    return _pivot(df, "revenue_yoy")


# ============================================================
# 因子注册表
# ============================================================
FACTOR_REGISTRY = {
    "small_cap": {
        "func": factor_small_cap,
        "name": "小市值",
        "formula": "−log(MarketCap)",
        "category": "规模",
    },
    "momentum": {
        "func": factor_momentum,
        "name": "动量",
        "formula": "P_{t-5}/P_{t-60} - 1",
        "category": "动量",
    },
    "turnover": {
        "func": factor_turnover,
        "name": "换手率(反向)",
        "formula": "−Mean(TurnoverRate, 20d)",
        "category": "流动性",
    },
    "sector_relative": {
        "func": factor_sector_relative,
        "name": "反转效应",
        "formula": "−(Ret_i − Mean(Ret))",
        "category": "反转",
    },
    "vroc_12": {
        "func": factor_vroc_12,
        "name": "VROC情绪(12日)",
        "formula": "(Vol_t − Vol_{t-12}) / Vol_{t-12} × 100",
        "category": "情绪",
    },
    "rsi": {
        "func": factor_rsi,
        "name": "RSI超卖",
        "formula": "−RSI(14)",
        "category": "技术",
    },
    "amihud": {
        "func": factor_amihud,
        "name": "非流动性",
        "formula": "Mean(|Ret|/Amount, 20d)",
        "category": "流动性",
    },
    "realized_skew": {
        "func": factor_realized_skew,
        "name": "负偏度",
        "formula": "−Skew(Ret, 20d)",
        "category": "风险",
    },
    "pv_divergence": {
        "func": factor_price_volume_divergence,
        "name": "量价背离",
        "formula": "−Corr(Price, Vol, 20d)",
        "category": "技术",
    },
    "updown_vol": {
        "func": factor_updown_vol_ratio,
        "name": "下行风险",
        "formula": "−σ_down/σ_up",
        "category": "风险",
    },
}


def compute_all_factors(df):
    """计算所有已注册因子，返回 dict {factor_name: DataFrame}"""
    results = {}
    for key, info in FACTOR_REGISTRY.items():
        print(f"   计算因子: {info['name']} ({info['formula']})")
        try:
            val = info["func"](df)
            if val is None:
                print(f"   ⏭️  {key} 跳过 (缺少所需数据列)")
                continue
            results[key] = val
        except Exception as e:
            print(f"   ⚠️  {key} 计算失败: {e}")
    return results
