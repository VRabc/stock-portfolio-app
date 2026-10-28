"""
各市场「券商加仓口径」规则（全项目唯一来源）
------------------------------------------------------------
用于建仓测算：按标的所属市场的 **币种 / 交易单位(每手) / 最小变动价位**
给出建议买入金额与数量，确保与券商 App 内加仓操作口径一致，
不再统一以人民币口径指导港美股加仓。

市场口径：
- A 股：主板 100 股/手；科创板(688/689) 200 股起、之后 1 股递增；
        最小变动价位 0.01 元；币种 CNY
- 港股：每手股数 **因股而异**（实时取自腾讯行情接口），兜底 100；
        最小变动价位按港交所价位段；币种 HKD
- 美股：1 股起；最小变动价位 0.01 美元；币种 USD

注意：本模块只提供「规则」，具体测算的乘除由前端按规则执行，
避免同一套口径在多处各写一遍导致漂移。
"""

# ---------- 市场静态规则 ----------

MARKET_RULES = {
    "A": {
        "market": "A",
        "label": "A股",
        "exchange": "沪深交易所",
        "currency": "CNY",
        "symbol": "¥",
        "lot": 100,        # 递增单位
        "min_lot": 100,    # 最小首笔数量
        "lot_note": "100 股/手",
    },
    "HK": {
        "market": "HK",
        "label": "港股",
        "exchange": "香港交易所",
        "currency": "HKD",
        "symbol": "HK$",
        "lot": 100,
        "min_lot": 100,
        "lot_note": "每手股数因股而异（实时获取）",
    },
    "US": {
        "market": "US",
        "label": "美股",
        "exchange": "NYSE / NASDAQ",
        "currency": "USD",
        "symbol": "$",
        "lot": 1,
        "min_lot": 1,
        "lot_note": "1 股起",
    },
}

# 港交所最低上落价位（按股价区间，2023 年现行）
_HK_TICK_TABLE = (
    (0.01, 0.25, 0.001),
    (0.25, 0.50, 0.005),
    (0.50, 10.00, 0.010),
    (10.00, 20.00, 0.020),
    (20.00, 100.00, 0.050),
    (100.00, 200.00, 0.100),
    (200.00, 500.00, 0.200),
    (500.00, 1000.00, 0.500),
    (1000.00, 2000.00, 1.000),
    (2000.00, 5000.00, 2.000),
    (5000.00, 9995.00, 5.000),
)


def hk_tick_size(price):
    """港交所最小变动价位（按价位段）"""
    if not price or price <= 0:
        return 0.001
    for lo, hi, tick in _HK_TICK_TABLE:
        if lo <= price < hi:
            return tick
    return 5.000


def tick_size(market, price=None):
    """最小变动价位：港股按价位段，A 股/美股固定 0.01"""
    if market == "HK":
        return hk_tick_size(price)
    return 0.01


def format_tick(tick):
    """最小变动价位的紧凑显示（0.010 -> 0.01，1.000 -> 1）"""
    if tick >= 1:
        return "%.0f" % tick
    return ("%.3f" % tick).rstrip("0").rstrip(".")


def get_instrument_rule(market, price=None, lot=None, code=None):
    """组装某标的的完整交易规则

    market: A / HK / US
    price : 现价（原生币种），用于确定港股最小变动价位
    lot   : 港股实时每手股数（取不到则用默认值）
    code  : 股票代码，用于识别科创板
    """
    base = dict(MARKET_RULES.get(market, MARKET_RULES["A"]))

    # 港股：每手股数因股而异，优先采用实时值；取不到时明确标注为兜底值
    if market == "HK":
        lot_int = None
        try:
            lot_int = int(lot) if lot else None
        except (TypeError, ValueError):
            lot_int = None
        if lot_int and lot_int > 0:
            base["lot"] = lot_int
            base["min_lot"] = lot_int
            base["lot_note"] = "%d 股/手（实时）" % lot_int
        else:
            base["lot_note"] = "每手 100 股（未取到实时值）"

    # A 股科创板：200 股起，之后 1 股递增
    if market == "A" and code:
        digits = "".join(ch for ch in str(code) if ch.isdigit())
        if digits.startswith(("688", "689")):
            base["lot"] = 1
            base["min_lot"] = 200
            base["lot_note"] = "200 股起，之后 1 股递增（科创板）"

    tick = tick_size(market, price)
    base["tick"] = tick
    base["tick_note"] = "%s %s" % (format_tick(tick), base["currency"])
    return base
