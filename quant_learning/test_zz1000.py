import tushare as ts
ts.set_token('dfa9d3d3e4b3beaf762b7a1780b80602312c2c48896b4c197d504fdb')
pro = ts.pro_api()
df = pro.index_weight(index_code='000852.SH', start_date='20240101', end_date='20240131')
print(type(df))
print(len(df) if df is not None else 'None')
if df is not None and len(df) > 0:
    print(df.head())
    print(df['trade_date'].unique())
