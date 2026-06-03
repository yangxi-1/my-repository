"""
多因子组合测试: 反转效应 + 下行风险取反 + VROC取反
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

from data_loader import get_data
from multi_factor import evaluate_composite

factor_configs = [
    {"key": "sector_relative", "sign": 1, "weight": 1.0},   # 反转效应
    {"key": "updown_vol", "sign": -1, "weight": 1.0},       # 下行风险取反
    {"key": "vroc_12", "sign": -1, "weight": 1.0},          # VROC取反
]

print("Loading data...")
df = get_data()
print(f"Data: {len(df):,} rows | {df['ts_code'].nunique()} stocks")

result = evaluate_composite(df, factor_configs, model_name="反转 + neg下行风险 + negVROC")
