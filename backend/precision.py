"""
统一数值精度常量与取整工具（全项目唯一精度来源）
------------------------------------------------------------
在业务代码中一律使用本模块的 r_* 函数取整，禁止再出现 round(x, 2)
这类魔法数字，避免各处精度不一致。

口径：
- 股票价格：3 位小数（现价 / 成本价 / 关注价 / 历史价 / 涨跌额）
- 金额    ：3 位小数（市值 / 盈亏 / 总资产 / 现金折合 / 每股分红）
- 百分比  ：2 位小数（收益率 / 涨跌幅 / 仓位占比 / 股息率）
- 汇率    ：4 位小数（HKD_CNY / USD_CNY）
"""

PRICE_DECIMALS = 3
MONEY_DECIMALS = 3
PCT_DECIMALS = 2
FX_DECIMALS = 4


def r_price(value):
    """股票价格取整（3 位）"""
    return round(value, PRICE_DECIMALS) if value is not None else None


def r_money(value):
    """金额取整（3 位）"""
    return round(value, MONEY_DECIMALS) if value is not None else None


def r_pct(value):
    """百分比取整（2 位）"""
    return round(value, PCT_DECIMALS) if value is not None else None


def r_fx(value):
    """汇率取整（4 位）"""
    return round(value, FX_DECIMALS) if value is not None else None
