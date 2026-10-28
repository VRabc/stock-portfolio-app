"""
标的跟踪模块 —— 分析引擎（纯函数）

铁律（见设计方案 6.2）：
- 本模块 **不碰网络、不碰数据库**，只接受已采集好的数据，返回计算结果。
- 唯一外部依赖是 precision.py（精度口径）。

输出约定：
- 每个维度返回 {"score": float|None, "basis": str, "detail": {...}}
  score 为 None 表示该维度数据不可用；综合分计算时按剩余权重归一化，
  **绝不把缺失维度当 0 分计入**（否则会把数据缺失错判成"评分低"）。
- 态势分同时给出「水位分」与「边际变化」两个数：只有变化才是决策触发点。
"""
from precision import r_price, r_pct, r_money
import json
import math
from datetime import date as _Date

# ==================== 权重配置 ====================

# P0 阶段只启用四个可得维度。权重按持仓周期（horizon）配置，
# 用户已确认以长线为主，故 long 档权重最高权重给到「估值」与「持仓适配」。
# 待 P1 补齐基本面 / 消息面 / 风险后，可在此扩展为六维权重。
# 七维权重（每组合计必须为 100）
#
# 口径来源：设计方案 §2.2 的六维权重先按 70% 折算，另留 30% 固定给「持仓适配」。
# 理由：持仓适配（成本、权重、盈亏贡献）是本模块相对外部看盘工具的核心差异化维度，
#      对本人持仓具有独立于市场的意义，因此单列固定权重而非并入其他维度。
#
#   设计稿 long : 基本面40 估值25 技术5  资金5  消息15 风险10
#   设计稿 mid  : 基本面25 估值25 技术20 资金15 消息10 风险5
#   设计稿 short: 基本面10 估值10 技术35 资金30 消息10 风险5
# 折算后取整补齐到 70，再叠加 position 30。
HORIZON_WEIGHTS = {
    "long":  {"fundamental": 28, "valuation": 18, "technical": 4,  "capital": 4,
              "news": 10, "risk": 6,  "position": 30},
    "mid":   {"fundamental": 18, "valuation": 18, "technical": 14, "capital": 10,
              "news": 7,  "risk": 3,  "position": 30},
    "short": {"fundamental": 7,  "valuation": 7,  "technical": 24, "capital": 21,
              "news": 7,  "risk": 4,  "position": 30},
}

# 维度展示顺序（唯一来源：表格列、雷达图顶点、图例都按此顺序，前端不得自行排序）
DIM_ORDER = ["fundamental", "valuation", "technical", "capital", "news", "risk", "position"]

DIM_LABELS = {
    "fundamental": "基本面",
    "valuation": "估值",
    "technical": "技术面",
    "capital": "资金流向",
    "news": "消息面",
    "risk": "风险",
    "position": "持仓适配",
}

# 数据质量标记
QUALITY_OK = "ok"
QUALITY_PARTIAL = "partial"
QUALITY_STALE = "stale"


# ==================== 基础工具 ====================

def _interp(x, points):
    """分段线性插值。points 按 x 升序；超出范围则取端点值。"""
    if x is None:
        return None
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        if x0 <= x <= x1:
            if x1 == x0:
                return float(y0)
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return float(points[-1][1])


def _clamp(v, lo=0.0, hi=100.0):
    if v is None:
        return None
    return max(lo, min(hi, v))


def _sma(values, n):
    if not values or len(values) < n or n <= 0:
        return None
    return sum(values[-n:]) / float(n)


def _ema_series(values, n):
    """返回 EMA 序列（与输入等长，前 n-1 个为 None）"""
    if not values or len(values) < n or n <= 0:
        return []
    k = 2.0 / (n + 1)
    out = [None] * (n - 1)
    seed = sum(values[:n]) / float(n)
    out.append(seed)
    prev = seed
    for v in values[n:]:
        prev = v * k + prev * (1 - k)
        out.append(prev)
    return out


def _rsi(closes, n=14):
    """Wilder RSI"""
    if not closes or len(closes) < n + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / n
    avg_loss = losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        gain = d if d > 0 else 0.0
        loss = -d if d < 0 else 0.0
        avg_gain = (avg_gain * (n - 1) + gain) / n
        avg_loss = (avg_loss * (n - 1) + loss) / n
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _macd(closes, fast=12, slow=26, signal=9):
    """返回 (dif, dea, hist)；数据不足时返回 (None, None, None)"""
    if not closes or len(closes) < slow + signal:
        return None, None, None
    ema_fast = _ema_series(closes, fast)
    ema_slow = _ema_series(closes, slow)
    dif_series = []
    for a, b in zip(ema_fast, ema_slow):
        if a is None or b is None:
            dif_series.append(None)
        else:
            dif_series.append(a - b)
    valid = [v for v in dif_series if v is not None]
    if not valid:
        return None, None, None
    dea_series = _ema_series(valid, signal)
    dea = dea_series[-1] if dea_series else None
    dif = valid[-1]
    if dea is None:
        return dif, None, None
    return dif, dea, dif - dea


def _atr(highs, lows, closes, n=14):
    if not closes or len(closes) < n + 1:
        return None
    trs = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    if len(trs) < n:
        return None
    return sum(trs[-n:]) / float(n)


# ==================== 技术指标 ====================

def compute_technical(kline):
    """由前复权日 K 线计算技术指标

    kline: [{"date","open","close","high","low","volume"}, ...]（日期正序）
    返回 dict，数据不足的指标为 None（不猜测）。
    """
    if not kline or len(kline) < 2:
        return {"available": False, "bars": len(kline) if kline else 0}

    closes = [k["close"] for k in kline if k.get("close") is not None]
    highs = [k["high"] for k in kline if k.get("high") is not None]
    lows = [k["low"] for k in kline if k.get("low") is not None]
    volumes = [k["volume"] for k in kline if k.get("volume") is not None]
    if len(closes) < 2:
        return {"available": False, "bars": len(kline)}

    price = closes[-1]

    def ma(n):
        v = _sma(closes, n)
        return r_price(v) if v is not None else None

    def ma_prev(n):
        """上一根的均线值：用于把"跌破"判定为真正的边沿事件，而非持续状态"""
        if len(closes) < n + 1:
            return None
        v = _sma(closes[:-1], n)
        return r_price(v) if v is not None else None

    dif, dea, hist = _macd(closes)
    # 上一根的 MACD：用于金叉/死叉判定，由已有 K 线再算一次，不额外采集
    dif_prev, dea_prev, hist_prev = (None, None, None)
    if len(closes) >= 27:
        dif_prev, dea_prev, hist_prev = _macd(closes[:-1])
    rsi14 = _rsi(closes, 14)
    atr14 = _atr(highs, lows, closes, 14) if len(highs) == len(closes) == len(lows) else None

    # 布林带带宽 = (上轨 - 下轨) / 中轨 × 100%
    boll_width = None
    m20 = _sma(closes, 20)
    if m20 and len(closes) >= 20:
        seg = closes[-20:]
        var = sum((c - m20) ** 2 for c in seg) / 20.0
        std = var ** 0.5
        if m20 > 0:
            boll_width = (4 * std) / m20 * 100.0

    # 52 周位置（用近 250 个交易日近似）
    window = kline[-250:] if len(kline) >= 250 else kline
    hi = max((k["high"] for k in window if k.get("high") is not None), default=None)
    lo = min((k["low"] for k in window if k.get("low") is not None), default=None)
    pct_from_high = ((price - hi) / hi * 100.0) if (hi and price) else None
    pct_from_low = ((price - lo) / lo * 100.0) if (lo and price) else None
    # 现价在 52 周区间中的位置：0 = 区间最低，100 = 区间最高
    position_52w = ((price - lo) / (hi - lo) * 100.0) if (hi and lo and hi > lo and price) else None

    # 量比：最新成交量 / 过去 5 日均量
    vol_ratio = None
    if len(volumes) >= 6 and volumes[-6:-1]:
        base = sum(volumes[-6:-1]) / 5.0
        if base > 0:
            vol_ratio = volumes[-1] / base

    return {
        "available": True,
        "bars": len(kline),
        "last_date": kline[-1].get("date"),
        "price": r_price(price),
        "ma5": ma(5),
        "ma20": ma(20),
        "ma60": ma(60),
        "ma250": ma(250),
        "ma5_prev": ma_prev(5),
        "ma20_prev": ma_prev(20),
        "ma60_prev": ma_prev(60),
        "ma250_prev": ma_prev(250),
        "price_prev": r_price(closes[-2]) if len(closes) >= 2 else None,
        "rsi14": r_pct(rsi14),
        "macd_dif": r_price(dif),
        "macd_dea": r_price(dea),
        "macd_hist": r_price(hist),
        "macd_dif_prev": r_price(dif_prev),
        "macd_dea_prev": r_price(dea_prev),
        "macd_hist_prev": r_price(hist_prev),
        "atr14": r_price(atr14),
        "boll_width": r_pct(boll_width),
        "high_52w": r_price(hi),
        "low_52w": r_price(lo),
        "position_52w": r_pct(position_52w),
        "pct_52w_high": r_pct(pct_from_high),
        "pct_52w_low": r_pct(pct_from_low),
        "volume_ratio_5d": r_pct(vol_ratio),
    }


# ==================== 估值分位 ====================

def valuation_percentiles(val_hist, fields=("pe_ttm", "pb", "ps")):
    """计算当前值在历史序列中的分位（0~100，越低越便宜）

    val_hist: get_valuation_history() 的返回（日期正序）
    返回 {field: percentile}，数据不足的字段为 None。至少需要 60 个样本才计算。
    """
    out = {f: None for f in fields}
    if not val_hist or len(val_hist) < 60:
        return out
    latest = val_hist[-1]
    for f in fields:
        cur = latest.get(f)
        series = sorted(v[f] for v in val_hist if v.get(f) is not None)
        if cur is None or len(series) < 60:
            continue
        below = sum(1 for v in series if v <= cur)
        out[f] = r_pct(below / float(len(series)) * 100.0)
    return out


# ==================== 资金流聚合 ====================

def summarize_flow(flow):
    """汇总资金流：多周期主力净额、平均净占比、连续净流入天数"""
    if not flow:
        return {"available": False}
    ordered = sorted(flow, key=lambda x: x.get("date") or "")

    def accum(n):
        seg = ordered[-n:]
        return sum(x.get("main_net") or 0 for x in seg) if len(seg) >= n else None

    def avg_ratio(n):
        seg = [x.get("main_ratio") for x in ordered[-n:] if x.get("main_ratio") is not None]
        return sum(seg) / len(seg) if len(seg) >= min(n, 3) else None

    # 连续净流入（正）/净流出（负）天数，从最近一天往前数
    streak = 0
    sign = 0
    for x in reversed(ordered):
        v = x.get("main_net")
        if v is None:
            break
        s = 1 if v > 0 else (-1 if v < 0 else 0)
        if s == 0:
            break
        if sign == 0:
            sign = s
            streak = 1
        elif s == sign:
            streak += 1
        else:
            break

    return {
        "available": True,
        "days": len(ordered),
        "last_date": ordered[-1].get("date"),
        "main_net_1d": r_money(accum(1)),
        "main_net_5d": r_money(accum(5)),
        "main_net_10d": r_money(accum(10)),
        "main_net_20d": r_money(accum(20)),
        "main_ratio_5d": r_pct(avg_ratio(5)),
        "main_ratio_3d": r_pct(avg_ratio(3)),
        "streak_days": streak * sign,
        "latest_net_ratio": ordered[-1].get("net_ratio"),
    }


# ==================== 分维度评分 ====================

# 估值历史分位 -> 分数（分位越低越便宜，分数越高）
_PCTL_POINTS = [(0, 95), (10, 88), (25, 78), (50, 62), (75, 42), (90, 28), (100, 12)]

# 绝对 PE -> 分数（仅用于无历史分位的港美股，属经验区间，非精确定价）
_PE_POINTS = {
    "A": [(8, 95), (12, 85), (18, 72), (25, 60), (35, 45), (50, 30), (80, 15), (150, 8)],
    "HK": [(5, 95), (8, 85), (12, 72), (18, 58), (25, 45), (35, 30), (60, 15)],
    "US": [(10, 92), (15, 82), (22, 68), (30, 55), (40, 40), (55, 26), (80, 14)],
}

# 技术面子项权重
_TECH_WEIGHTS = {"ma60": 0.25, "ma250": 0.2, "rsi": 0.2, "macd": 0.15, "position": 0.2}


def score_valuation(quote, pctl, market):
    """估值维度评分

    quote: get_quote_extended() 的返回
    pctl:  valuation_percentiles() 的返回（可能全为 None）
    优先用历史分位（真实口径）；无分位时降级为绝对 PE 经验区间，并在 basis 中标注。
    """
    detail = {}
    parts = []
    basis = None

    pe = (quote or {}).get("pe_ttm")
    pb = (quote or {}).get("pb")
    pe_pctl = (pctl or {}).get("pe_ttm")
    pb_pctl = (pctl or {}).get("pb")
    ps_pctl = (pctl or {}).get("ps")

    detail["pe_ttm"] = pe
    detail["pb"] = pb
    detail["pe_pctl"] = pe_pctl
    detail["pb_pctl"] = pb_pctl
    detail["ps_pctl"] = ps_pctl

    # 主口径：PE 历史分位（权重 0.6），辅以 PB 分位（0.25）、PS 分位（0.15）
    if pe_pctl is not None:
        basis = "pctl"
        parts.append((_interp(pe_pctl, _PCTL_POINTS), 0.60))
        if pb_pctl is not None:
            parts.append((_interp(pb_pctl, _PCTL_POINTS), 0.25))
        if ps_pctl is not None:
            parts.append((_interp(ps_pctl, _PCTL_POINTS), 0.15))
    elif pe is not None and pe > 0:
        # 降级：绝对 PE 经验区间（港美股无历史分位时）
        basis = "pe_absolute"
        parts.append((_interp(pe, _PE_POINTS.get(market, _PE_POINTS["A"])), 1.0))
    elif pb is not None and pb > 0:
        # 再降级：仅有 PB（如港股）
        basis = "pb_only"
        pb_score = 70 if pb < 1 else (58 if pb < 2 else (45 if pb < 4 else 30))
        parts.append((pb_score, 1.0))
    else:
        return {"score": None, "basis": None, "detail": detail, "note": "估值数据不足"}

    total_w = sum(w for _, w in parts)
    score = sum(s * w for s, w in parts) / total_w if total_w else None

    note = {
        "pctl": "基于 5 年历史分位",
        "pe_absolute": "港美股无历史估值序列，按绝对 PE 经验区间估算",
        "pb_only": "仅 PB 可用，按绝对水平估算",
    }.get(basis, "")
    return {"score": r_pct(_clamp(score)), "basis": basis, "detail": detail, "note": note}


def score_technical(tech, price):
    """技术面评分（长线视角：位置偏低给高分、超买给低分）

    注意：这是"长线加仓友好度"口径，与短线追强势相反，detail 中标注 stance。
    """
    if not tech or not tech.get("available"):
        return {"score": None, "basis": None, "detail": {}, "note": "K 线数据不足"}

    detail = {
        "ma5": tech.get("ma5"), "ma20": tech.get("ma20"),
        "ma60": tech.get("ma60"), "ma250": tech.get("ma250"),
        "rsi14": tech.get("rsi14"), "macd_hist": tech.get("macd_hist"),
        "boll_width": tech.get("boll_width"), "bars": tech.get("bars"),
        "position_52w": tech.get("position_52w"),
        "pct_52w_high": tech.get("pct_52w_high"), "pct_52w_low": tech.get("pct_52w_low"),
    }
    px = price if price is not None else tech.get("price")
    if px is None:
        return {"score": None, "basis": None, "detail": detail, "note": "缺少现价"}

    parts = []

    if tech.get("ma60"):
        parts.append(("ma60", 72 if px > tech["ma60"] else 38))
        detail["above_ma60"] = px > tech["ma60"]
    if tech.get("ma250"):
        parts.append(("ma250", 74 if px > tech["ma250"] else 34))
        detail["above_ma250"] = px > tech["ma250"]

    rsi = tech.get("rsi14")
    if rsi is not None:
        # 长线视角：超卖偏低是机会；超买是风险
        rsi_score = _interp(rsi, [(20, 88), (35, 78), (50, 62), (65, 48), (75, 35), (85, 22)])
        parts.append(("rsi", rsi_score))

    hist = tech.get("macd_hist")
    if hist is not None:
        parts.append(("macd", 64 if hist > 0 else 42))

    pos = tech.get("position_52w")
    if pos is not None:
        parts.append(("position", _interp(pos, [(0, 85), (25, 72), (50, 60), (75, 46), (100, 32)])))

    if not parts:
        return {"score": None, "basis": None, "detail": detail, "note": "技术指标均不可用"}

    total_w = sum(_TECH_WEIGHTS.get(k, 0.2) for k, _ in parts)
    score = sum(v * _TECH_WEIGHTS.get(k, 0.2) for k, v in parts) / total_w
    return {
        "score": r_pct(_clamp(score)),
        "basis": "long_stance",
        "detail": detail,
        "note": "长线口径：位置偏低/超卖给高分",
    }


def score_capital(flow_summary):
    """资金流向评分

    以主力净占比（已是相对量，跨市值可比）为核心，叠加连续流入天数修正。
    资金分 = 50 + 主力净占比5日均 × 4 + 连续天数修正
    """
    if not flow_summary or not flow_summary.get("available"):
        return {"score": None, "basis": None, "detail": {}, "note": "资金流数据不可用（仅 A 股支持）"}

    ratio5 = flow_summary.get("main_ratio_5d")
    detail = {k: flow_summary.get(k) for k in (
        "main_net_1d", "main_net_5d", "main_net_10d", "main_net_20d",
        "main_ratio_5d", "streak_days", "days")}

    if ratio5 is None:
        return {"score": None, "basis": None, "detail": detail, "note": "主力净占比不可用"}

    score = 50.0 + max(-40.0, min(40.0, ratio5 * 4.0))
    streak = flow_summary.get("streak_days") or 0
    if streak >= 3:
        score += 5
    elif streak <= -3:
        score -= 5

    return {
        "score": r_pct(_clamp(score)),
        "basis": "main_ratio",
        "detail": detail,
        "note": "基于主力净占比相对量，跨市值可比",
    }


def score_position(price, cost, weight_pct):
    """持仓适配评分（本模块的差异化维度）

    - 浮盈浮亏结构：成本附近最舒适，深度亏损或浮盈过大均扣分
    - 仓位权重：单一标的占比过高是集中度风险
    """
    detail = {"price": r_price(price), "cost": r_price(cost), "weight_pct": r_pct(weight_pct)}
    parts = []

    profit_pct = None
    if price is not None and cost:
        profit_pct = (price - cost) / cost * 100.0
        detail["profit_pct"] = r_pct(profit_pct)
        # 长线视角：微幅浮亏/微幅浮盈都属健康；深亏是逻辑受损，大赚是回撤风险
        profit_score = _interp(profit_pct, [
            (-30, 12), (-20, 22), (-12, 36), (-6, 54), (0, 72),
            (15, 76), (40, 68), (80, 52), (150, 40),
        ])
        parts.append((profit_score, 0.6))

    if weight_pct is not None:
        weight_score = _interp(weight_pct, [(0, 78), (10, 80), (20, 66), (30, 44), (45, 26), (60, 15)])
        parts.append((weight_score, 0.4))

    if not parts:
        return {"score": None, "basis": None, "detail": detail, "note": "缺少成本价信息"}

    total_w = sum(w for _, w in parts)
    score = sum(s * w for s, w in parts) / total_w
    return {
        "score": r_pct(_clamp(score)),
        "basis": "cost_and_weight",
        "detail": detail,
        "note": "成本线结构 + 单一标的权重集中度",
    }


# ==================== 综合态势分 ====================


# ==================== P1 新增维度：风险 / 基本面 / 消息面 ====================

# 年化波动率 % -> 分数
_VOL_POINTS = [(12, 95), (20, 86), (28, 74), (38, 60), (50, 44), (70, 26), (100, 10)]
# 最大回撤深度 %（传绝对值）-> 分数
_MDD_POINTS = [(8, 95), (15, 86), (25, 74), (35, 60), (50, 42), (65, 24), (90, 8)]
# Beta -> 分数（长线视野：过低说明与市场脱节，过高会放大组合波动）
_BETA_POINTS = [(0.2, 72), (0.6, 90), (1.0, 90), (1.3, 76), (1.6, 58), (2.0, 40), (3.0, 20)]
# 缩量比（近 20 日均量 / 近 60 日均量）
_VOLRATIO_POINTS = [(0.3, 45), (0.6, 62), (0.85, 88), (1.0, 92), (1.5, 88), (2.2, 72), (3.5, 50)]


def _stdev(xs):
    """样本标准差（n-1 分母），样本不足返回 None"""
    if not xs or len(xs) < 2:
        return None
    m = sum(xs) / float(len(xs))
    return math.sqrt(sum((x - m) ** 2 for x in xs) / float(len(xs) - 1))


def _daily_returns(kline):
    """K 线 -> {date: 日收益率}（小数，如 0.0123）"""
    out = {}
    if not kline or len(kline) < 2:
        return out
    prev = None
    for b in kline:
        d, c = b.get("date"), b.get("close")
        if d is None or c is None:
            continue
        if prev is not None and prev > 0:
            out[d] = (c - prev) / float(prev)
        prev = c
    return out


# 兼容 P0 时期可能写入的英文枚举，以及 SQLite TEXT 亲和性把 int 转成字符串的情况
_IMPORTANCE_MAP = {"low": 0, "medium": 2, "high": 3}
_SENTIMENT_MAP = {"neutral": 0, "positive": 1, "negative": -1}


def _as_int_enum(v, mapping, default=0):
    """把事件表读回来的 importance / sentiment 统一成 int

    track_event 的两列在 P0 建表时声明为 TEXT，SQLite 的 TEXT 亲和性会把写入的
    整数 3 / -1 存成 '3' / '-1'。如果直接拿来做数值比较，'3' >= 3 在 Python 3 里
    会抛 TypeError，'' >= 3 则静默为 True —— 两种情况都错，所以必须在读取侧收敛。
    """
    if v is None:
        return default
    if isinstance(v, str):
        sv = v.strip()
        if sv.lstrip('-').isdigit():
            try:
                return int(sv)
            except ValueError:
                return default
        return mapping.get(sv.lower(), default)
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _as_importance(v):
    return _as_int_enum(v, _IMPORTANCE_MAP, 0)


def _as_sentiment(v):
    return _as_int_enum(v, _SENTIMENT_MAP, 0)


def _days_between(d1, d2):
    """两个 'YYYY-MM-DD' 相差天数（d2 - d1），解析失败返回 None"""
    try:
        a = _Date(int(d1[0:4]), int(d1[5:7]), int(d1[8:10]))
        b = _Date(int(d2[0:4]), int(d2[5:7]), int(d2[8:10]))
        return (b - a).days
    except (TypeError, ValueError, IndexError):
        return None


def compute_risk(kline, bench_kline=None, bench_name=None):
    """风险指标（全部由本地 K 线自算，零新增数据源依赖）

    kline / bench_kline 均为日期正序 K 线列表（与 compute_technical 同构）。
    返回各项指标，数据不足的项为 None，由 score_risk 按剩余要素归一化。
    """
    bars = [b for b in (kline or []) if b.get("close") is not None]
    if len(bars) < 20:
        return {"available": False, "bars": len(bars)}

    closes = [b["close"] for b in bars]
    price = closes[-1]

    rets = []
    for i in range(1, len(closes)):
        p = closes[i - 1]
        rets.append((closes[i] - p) / float(p) if p else None)
    clean = [x for x in rets if x is not None]

    # 年化波动率：近 60 个交易日
    seg = clean[-60:] if len(clean) >= 60 else clean
    sd = _stdev(seg)
    vol_annual = sd * math.sqrt(252) * 100.0 if sd is not None else None

    # 下行波动率：只取负收益（衡量"亏的时候有多疼"）
    downs = [x for x in seg if x < 0]
    dsd = _stdev(downs)
    downside_vol = (dsd * math.sqrt(252) * 100.0) if (dsd is not None and len(downs) >= 5) else None

    # 最大回撤与回撤持续交易日数（全样本）
    peak = closes[0]
    mdd = 0.0
    cur_len = 0
    mdd_len = 0
    for c in closes:
        if c >= peak:
            peak = c
            cur_len = 0
        else:
            cur_len += 1
            dd = (c - peak) / float(peak) * 100.0
            if dd < mdd:
                mdd = dd
                mdd_len = cur_len

    # Beta / 相关系数：与基准按日期对齐，取最近 120 个共同交易日
    beta = None
    corr = None
    bench_bars = len(bench_kline or [])
    if bench_kline:
        br = _daily_returns(bench_kline)
        dr = _daily_returns(bars)
        dates = sorted(d for d in dr if d in br)[-120:]
        if len(dates) >= 30:
            xs = [br[d] for d in dates]
            ys = [dr[d] for d in dates]
            mx = sum(xs) / len(xs)
            my = sum(ys) / len(ys)
            cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / len(xs)
            vx = sum((x - mx) ** 2 for x in xs) / len(xs)
            vy = sum((y - my) ** 2 for y in ys) / len(ys)
            if vx > 0:
                beta = cov / vx
                corr = cov / math.sqrt(vx * vy) if vy > 0 else None

    # 缩量比：近 20 日均量 / 近 60 日均量
    vols = [b.get("volume") for b in bars if b.get("volume")]
    vol_ratio = None
    if len(vols) >= 60:
        a20 = sum(vols[-20:]) / 20.0
        b60 = sum(vols[-60:]) / 60.0
        if b60 > 0:
            vol_ratio = a20 / b60

    # 日内波动幅度：ATR14 / 现价
    atr_pct = None
    if len(bars) >= 15:
        atr = _atr([b["high"] for b in bars if b.get("high") is not None],
                   [b["low"] for b in bars if b.get("low") is not None],
                   closes, 14)
        if atr and price:
            atr_pct = atr / price * 100.0

    return {
        "available": True,
        "bars": len(bars),
        "days": len(clean),
        "price": r_price(price),
        "vol_annual": r_pct(vol_annual),
        "downside_vol": r_pct(downside_vol),
        "max_drawdown": r_pct(mdd),
        "max_dd_days": mdd_len,
        "beta": r_price(beta),
        "corr": r_price(corr),
        "bench_name": bench_name,
        "bench_bars": bench_bars,
        "vol_ratio_20_60": r_price(vol_ratio),
        "atr_pct": r_pct(atr_pct),
    }


def score_risk(risk):
    """风险维度评分：波动越小、回撤越浅、Beta 越贴近市场、量能越正常 -> 分数越高

    重要语义：本维度"高分"= **亏损可能性低**，不代表收益潜力大。
    高波动成长股在本维度天然偏低分，这是设计意图——权重按持仓周期调节，
    长线权重只给 6%，不会主导综合分。
    """
    if not risk or not risk.get("available"):
        return {"score": None, "basis": None, "detail": {},
                "note": "K 线样本不足 20 根，无法计算风险指标"}

    subs = []
    v = risk.get("vol_annual")
    if v is not None:
        subs.append(("vol", _interp(v, _VOL_POINTS), 0.35))
    m = risk.get("max_drawdown")
    if m is not None:
        subs.append(("mdd", _interp(abs(m), _MDD_POINTS), 0.30))
    b = risk.get("beta")
    if b is not None:
        subs.append(("beta", _interp(b, _BETA_POINTS), 0.20))
    vr = risk.get("vol_ratio_20_60")
    if vr is not None:
        subs.append(("volume", _interp(vr, _VOLRATIO_POINTS), 0.15))

    if not subs:
        return {"score": None, "basis": None, "detail": risk, "note": "风险要素均不可得"}

    tw = sum(w for _, _, w in subs)
    score = sum(sv * w for _, sv, w in subs) / tw

    parts = []
    if v is not None:
        parts.append("年化波动 %.2f%%" % v)
    if m is not None:
        parts.append("最大回撤 %.2f%%" % m)
    if b is not None:
        parts.append("Beta %.2f" % b)
    if vr is not None:
        parts.append("缩量比 %.2f" % vr)

    note = None
    if v is not None and v >= 50:
        note = "波动显著高于常态，注意仓位上限"
    elif m is not None and m <= -45:
        note = "历史最大回撤较深，建议预设止损"
    elif b is not None and b >= 1.6:
        note = "Beta 偏高，会放大组合整体波动"

    return {"score": r_pct(_clamp(score)), "basis": " · ".join(parts),
            "detail": risk, "note": note}


# ---- 基本面 ----

# 营收 / 净利同比 % -> 分数
_GROWTH_POINTS = [(-30, 8), (-15, 22), (-5, 40), (0, 50), (5, 62), (15, 78), (30, 90), (60, 97)]
# 加权 ROE（单期口径）-> 分数。中报值天然只有全年一半，阈值按此直觉设定
_ROE_POINTS = [(1, 35), (3, 48), (6, 62), (10, 78), (15, 88), (25, 95)]
# 经营现金流 / 净利润（利润含金量）
_OCF_POINTS = [(-0.5, 10), (0.0, 25), (0.4, 50), (0.8, 72), (1.2, 88), (2.0, 95)]
# 资产负债率 %
_DEBT_POINTS = [(20, 92), (35, 86), (50, 74), (65, 58), (80, 38), (95, 18)]
# 毛利率同比变化（百分点）
_MARGIN_DELTA_POINTS = [(-6, 10), (-3, 28), (-1, 45), (0, 55), (1, 68), (3, 84), (6, 94)]


def score_fundamental(fin):
    """基本面维度评分（仅 A 股可得；港美股无数据 -> score=None 按缺失归一化）

    评分要素与权重：
      growth   成长性 40 —— 优先用**单季度同比**，消除中报/年报累计口径的季节性失真
      quality  盈利质量 30 —— 加权 ROE + 经营现金流/净利润（含金量）
      margin   盈利趋势 15 —— 毛利率同比变化（只在同类报告期间比较）
      balance  财务结构 15 —— 资产负债率（对银行/保险不可比，见 note 提示）
    """
    periods = (fin or {}).get("periods") or []
    if not periods:
        return {"score": None, "basis": None, "detail": {},
                "note": "无财报数据（该接口仅覆盖 A 股）"}

    cur = periods[0]
    # 同报告期去年同期：只有同类型报告期（中报 vs 中报）才可比，避免口径错配
    prev_year = None
    for p in periods[1:]:
        if p.get("report_type") and p.get("report_type") == cur.get("report_type"):
            prev_year = p
            break

    subs = []
    growth_parts = []

    g1 = cur.get("q_revenue_yoy")
    g1_lbl = "单季营收同比"
    if g1 is None:
        g1 = cur.get("revenue_yoy")
        g1_lbl = "营收同比(累计)"
    g2 = cur.get("q_profit_yoy")
    g2_lbl = "单季净利同比"
    if g2 is None:
        g2 = cur.get("profit_yoy")
        g2_lbl = "净利同比(累计)"

    gs = []
    if g1 is not None:
        gs.append((_interp(g1, _GROWTH_POINTS), 0.5))
        growth_parts.append("%s %+.2f%%" % (g1_lbl, g1))
    if g2 is not None:
        gs.append((_interp(g2, _GROWTH_POINTS), 0.5))
        growth_parts.append("%s %+.2f%%" % (g2_lbl, g2))
    if gs:
        gtw = sum(w for _, w in gs)
        subs.append(("growth", sum(sv * w for sv, w in gs) / gtw, 0.40))

    qs = []
    roe = cur.get("roe")
    if roe is not None:
        qs.append((_interp(roe, _ROE_POINTS), 0.5))
    ocf, prof = cur.get("ocf"), cur.get("profit")
    ocf_ratio = None
    if ocf is not None and prof:
        ocf_ratio = ocf / float(prof)
        qs.append((_interp(ocf_ratio, _OCF_POINTS), 0.5))
    if qs:
        qtw = sum(w for _, w in qs)
        subs.append(("quality", sum(sv * w for sv, w in qs) / qtw, 0.30))

    gm = cur.get("gross_margin")
    gm_prev = (prev_year or {}).get("gross_margin")
    if gm is not None and gm_prev is not None:
        subs.append(("margin", _interp(gm - gm_prev, _MARGIN_DELTA_POINTS), 0.15))

    debt = cur.get("debt_ratio")
    if debt is not None:
        subs.append(("balance", _interp(debt, _DEBT_POINTS), 0.15))

    if not subs:
        return {"score": None, "basis": None, "detail": cur, "note": "财报字段缺失，无法评分"}

    tw = sum(w for _, _, w in subs)
    score = sum(sv * w for _, sv, w in subs) / tw

    parts = [cur.get("report_name") or cur.get("report_date") or ""]
    parts.extend(growth_parts)
    if gm is not None:
        if gm_prev is not None:
            parts.append("毛利率 %.2f%%（同比 %+.2f pct）" % (gm, gm - gm_prev))
        else:
            parts.append("毛利率 %.2f%%" % gm)
    if roe is not None:
        parts.append("ROE %.2f%%" % roe)
    if ocf_ratio is not None:
        parts.append("现金流/净利 %.2f" % ocf_ratio)
    if debt is not None:
        parts.append("资产负债率 %.2f%%" % debt)

    note = None
    if g2 is not None and g2 <= -10:
        note = "单季净利同比双位数下滑，需核查原因"
    elif g1 is not None and g1 > 0 and g2 is not None and g2 < 0:
        note = "增收不增利，关注成本与费用端"
    elif debt is not None and debt >= 80:
        note = "资产负债率偏高（金融行业不可比，请自行判断）"

    return {
        "score": r_pct(_clamp(score)),
        "basis": " · ".join([p for p in parts if p]),
        "detail": {
            "latest": cur, "prev_year": prev_year, "report_count": len(periods),
            "g1": g1, "g1_label": g1_lbl if g1 is not None else None,
            "g2": g2, "g2_label": g2_lbl if g2 is not None else None,
        },
        "note": note,
    }


# ---- 消息面 ----

# 公告关键词 -> (情绪 +1/-1/0, 重要性 0-3, 中文标签)
# 匹配范围：公告标题 + 东财分类名。同时覆盖 A 股简体与港股繁体表述。
_ANN_KEYWORDS = [
    ("回购", 1, 2, "回购"),
    ("購回", 1, 2, "股份回购"),
    ("增持", 1, 3, "股东增持"),
    ("减持", -1, 3, "股东减持"),
    ("股权激励", 1, 2, "股权激励"),
    ("激勵", 1, 2, "股权激励"),
    ("预增", 1, 3, "业绩预增"),
    ("預增", 1, 3, "业绩预增"),
    ("预减", -1, 3, "业绩预减"),
    ("預減", -1, 3, "业绩预减"),
    ("预亏", -1, 3, "业绩预亏"),
    ("預虧", -1, 3, "业绩预亏"),
    ("业绩预告", 0, 2, "业绩预告"),
    ("業績預告", 0, 2, "业绩预告"),
    ("分红", 1, 2, "分红派息"),
    ("派息", 1, 2, "分红派息"),
    ("分配方案", 1, 1, "分配方案"),
    ("解禁", -1, 3, "限售解禁"),
    ("质押", -1, 2, "股权质押"),
    ("質押", -1, 2, "股权质押"),
    ("诉讼", -1, 3, "诉讼"),
    ("訴訟", -1, 3, "诉讼"),
    ("立案", -1, 3, "立案调查"),
    ("处罚", -1, 3, "监管处罚"),
    ("處罰", -1, 3, "监管处罚"),
    ("问询", -1, 2, "交易所问询"),
    ("退市", -1, 3, "退市风险"),
    ("重大合同", 1, 3, "重大合同"),
    ("中标", 1, 3, "中标"),
    ("收购", 1, 1, "收购"),
    ("收購", 1, 1, "收购"),
    ("关联交易", 0, 1, "关联交易"),
    ("關連交易", 0, 1, "关联交易"),
    ("關聯交易", 0, 1, "关联交易"),
    ("定增", -1, 1, "定向增发"),
    ("增发", -1, 1, "增发"),
    ("可转债", 0, 1, "可转债"),
    ("高管", 0, 1, "高管变动"),
    ("獨立董事", 0, 0, "独董相关"),
    ("独立董事", 0, 0, "独董相关"),
    ("法律意见书", 0, 0, "法律意见书"),
    ("法律意見書", 0, 0, "法律意见书"),
    ("审计", 0, 0, "审计相关"),
    ("審計", 0, 0, "审计相关"),
    ("年度报告", 0, 2, "年报"),
    ("半年度报告", 0, 2, "中报"),
    ("季度报告", 0, 2, "季报"),
    ("翌日披露報表", 0, 0, "披露报表"),
    ("翌日披露报表", 0, 0, "披露报表"),
    ("股东大", 0, 0, "股东大会"),
    ("股東大", 0, 0, "股东大会"),
    ("ESG", 0, 0, "ESG"),
]

_ANN_DEFAULT = (0, 0, "其他")

# 情绪加权总分 -> 分数
_NEWS_POINTS = [(-8, 6), (-5, 18), (-3, 32), (-1, 44), (0, 50),
                (1, 58), (3, 70), (5, 84), (8, 95)]


def classify_announcement(ann):
    """公告 -> (情绪, 重要性, 中文标签)

    命中多个关键词时：先比重要性，重要性相同则取**关键词更长**的那个（更长 = 更具体）。
    加长度这层的必要性：\"半年度报告\" 字面上包含 \"年度报告\"，只比重要性会让中报被误判成
    年报（两者重要性都是 2），靠关键词表顺序去规避太脆弱，用具体度作 tie-break 才是稳的。

    纯字符串规则，不做语义推断，保证结果可复现、可向用户解释。
    """
    raw_types = ann.get("types")
    if raw_types is None:
        et = ann.get("event_type")
        raw_types = [et] if et else []
    text = "%s %s" % (ann.get("title") or "", " ".join(raw_types))
    best = None
    for kw, senti, imp, label in _ANN_KEYWORDS:
        if kw in text:
            key = (imp, len(kw))
            if best is None or key > best[0]:
                best = (key, (senti, imp, label))
    return best[1] if best else _ANN_DEFAULT


def score_news(anns, today=None, window_days=90):
    """消息面维度评分

    重要语义：**没有公告 != 坏消息**。
      - anns is None  → 该市场无公告数据源（美股），返回 score=None，按剩余权重归一化
      - anns == []    → 数据源可用但期内无公告，给中性 50 分（不惩罚"沉默"）

    负面事件按非对称处理：近 30 日出现高重要性负面公告时，直接封顶 30 分。
    依据是负面消息对价格的冲击普遍大于同等强度的正面消息。
    """
    if anns is None:
        return {"score": None, "basis": None, "detail": {},
                "note": "该市场暂无公告数据源，已按剩余权重归一化"}

    today = today or _Date.today().isoformat()
    recent = []
    for a in anns:
        age = _days_between(a.get("date") or a.get("event_date"), today)
        if age is None:
            continue
        # 负龄说明公告日期晚于本地日期（时区/时钟差异，或数据源已更新到下一交易日）。
        # 按当天处理而不是丢弃——丢掉一条真实公告比多算一天衰减代价大得多。
        if age < 0:
            age = 0
        if age > window_days:
            continue
        senti, imp, label = classify_announcement(a)
        recent.append({
            "date": a.get("date"),
            "title": a.get("title"),
            "type": a.get("type"),
            "label": label,
            "sentiment": senti,
            "importance": imp,
            "age_days": age,
            "url": a.get("url") or "",
        })

    total = 0.0
    for e in recent:
        if e["importance"]:
            decay = max(0.1, 1.0 - e["age_days"] / 60.0)
            total += e["sentiment"] * e["importance"] * decay
    score = _interp(total, _NEWS_POINTS)

    n = len(recent)
    pos = len([e for e in recent if e["sentiment"] > 0])
    neg = len([e for e in recent if e["sentiment"] < 0])
    severe = [e for e in recent
              if e["sentiment"] < 0 and e["importance"] >= 3 and e["age_days"] <= 30]
    if severe:
        score = min(score, 30.0)

    basis = "近 %d 日 %d 条公告" % (window_days, n)
    if n:
        basis += "（利好 %d / 利空 %d）" % (pos, neg)

    note = None
    if severe:
        note = "近 30 日存在高重要性负面公告：%s" % (severe[0]["title"] or "")[:40]
    elif n == 0:
        note = "期内无公告，按中性处理"

    return {
        "score": r_pct(_clamp(score)),
        "basis": basis,
        "detail": {"count": n, "positive": pos, "negative": neg,
                   "events": recent[:20]},
        "note": note,
    }


# ---- 事件时间线 ----

THESIS_VERDICT_LABELS = {
    "valid": "论点成立",
    "weakened": "论点减弱",
    "broken": "论点破坏",
}


def build_event_timeline(anns=None, alerts=None, thesis=None, limit=40):
    """把公告 / 预警 / 论点复核合并成一条按日期倒序的时间线

    三类来源统一为同一结构，kind ∈ {announcement, alert, thesis}。
    时间线是"发生了什么"的单一入口，避免用户在三个列表间来回对照。
    """
    items = []

    # anns 可能是两种结构：crawler.get_announcements 的原始输出（date/types），
    # 或 track_store.get_events 落库后的读取结果（event_date/event_type）。
    # 这里统一归一化，避免时间线因为字段名不同而静默丢掉全部公告。
    for a in (anns or []):
        title = a.get("title") or ""
        raw_types = a.get("types")
        if raw_types is None:
            et = a.get("event_type")
            raw_types = [et] if et else []
        if a.get("importance") is not None and a.get("sentiment") is not None:
            imp = _as_importance(a.get("importance"))
            senti = _as_sentiment(a.get("sentiment"))
            label = a.get("summary") or a.get("label") or "公告"
        else:
            senti, imp, label = classify_announcement({"title": title, "types": raw_types})
        if senti < 0 and imp >= 3:
            level = "P0"
        elif imp >= 2:
            level = "P1"
        else:
            level = "P2"
        items.append({
            "date": (a.get("date") or a.get("event_date") or "")[:10],
            "kind": "announcement", "level": level,
            "title": title, "detail": label,
            "sentiment": senti, "url": a.get("url") or "", "status": None,
        })

    for al in (alerts or []):
        items.append({
            "date": (al.get("triggered_at") or "")[:10], "kind": "alert",
            "level": al.get("level") or "P1",
            "title": al.get("title") or "", "detail": al.get("detail") or "",
            "sentiment": -1 if al.get("level") == "P0" else 0,
            "url": "", "status": al.get("status"),
        })

    for t in (thesis or []):
        v = t.get("verdict")
        items.append({
            "date": (t.get("created_at") or "")[:10], "kind": "thesis",
            "level": "P2",
            "title": t.get("content") or "",
            "detail": THESIS_VERDICT_LABELS.get(v, v or "记录"),
            "sentiment": 1 if v == "valid" else (-1 if v in ("weakened", "broken") else 0),
            "url": "", "status": None,
        })

    items = [i for i in items if i.get("date")]
    items.sort(key=lambda x: (x.get("date") or "", x.get("kind") or ""), reverse=True)
    return items[:limit]

def composite(dims, horizon="long", prev_total=None):
    """汇总四维为态势分

    dims: {"valuation": {...}, "position": {...}, "technical": {...}, "capital": {...}}
    prev_total: 前一交易日的 score_total，用于算边际变化
    返回 {"total","delta","label","tone","weights_used","available_dims","missing_dims"}
    """
    weights = HORIZON_WEIGHTS.get(horizon) or HORIZON_WEIGHTS["long"]
    available = {k: v.get("score") for k, v in (dims or {}).items()
                 if v and v.get("score") is not None}
    missing = [k for k in weights if k not in available]

    if not available:
        return {
            "total": None, "delta": None, "label": "无数据", "tone": "none",
            "weights_used": {}, "available_dims": [], "missing_dims": list(weights.keys()),
        }

    # 关键：仅用可用维度做加权平均（按剩余权重归一化），缺失维度不按 0 分计
    used_w = {k: weights.get(k, 0) for k in available}
    total_w = sum(used_w.values())
    total = sum(available[k] * w for k, w in used_w.items()) / total_w if total_w else None

    delta = None
    if total is not None and prev_total is not None:
        delta = total - prev_total

    label, tone = situation_label(total, delta)
    return {
        "total": r_pct(total),
        "delta": r_pct(delta),
        "label": label,
        "tone": tone,
        "weights_used": {k: r_pct(v / total_w * 100) if total_w else None for k, v in used_w.items()},
        "available_dims": list(available.keys()),
        "missing_dims": missing,
    }


def situation_label(total, delta):
    """态势标签与色调（涨红跌绿口径：好=red，差=green）"""
    if total is None:
        return "无数据", "none"
    if total >= 70:
        return ("强势", "red") if (delta is None or delta >= 0) else ("见顶", "amber")
    if total >= 40:
        if delta is None:
            return "稳健", "gray"
        if delta > 2:
            return "改善", "red"
        if delta < -2:
            return "走弱", "green"
        return "稳健", "gray"
    return ("探底", "amber") if (delta is not None and delta > 2) else ("预警", "green")


# ==================== 预警规则判定 ====================

def _rule_num(v):
    """规则阈值容错：收敛为 float；无法收敛时返回 None。

    规则参数可能来自界面表单或历史数据，界面上用下拉选择的数值型参数
    （RSI 阈值、最低重要性、回看天数等）会以字符串形式回传。
    一条参数形态异常的规则**不应该让整轮刷新挂掉**：转不成数值的阈值视为
    「无法比较」，直接判定不触发，而不是抛 TypeError。
    """
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _cmp_with(fn):
    def _inner(a, b):
        na, nb = _rule_num(a), _rule_num(b)
        if na is None or nb is None:
            return False
        return fn(na, nb)
    return _inner


_CMP = {
    "<=": _cmp_with(lambda a, b: a <= b),
    ">=": _cmp_with(lambda a, b: a >= b),
    "<": _cmp_with(lambda a, b: a < b),
    ">": _cmp_with(lambda a, b: a > b),
}


def evaluate_rules(rules, ctx):
    """按规则集判定触发项（覆盖设计方案 §4.1 的七类规则）

    rules: track_store.get_rules(code) 的返回（params 已解析为 dict）
    ctx:   由 build_analysis 组装的上下文字典

    返回 [{"rule_id","rule_type","level","title","detail","value","threshold","key"}]

    规则类型与参数：
      price       价格     {"op":"<=","value_pct":-8,"ref":"cost"}
      pct_change  涨跌     {"op":"<=","value":-5}
      ma_break    技术-均线 {"ma":60,"op":"cross_down"|"cross_up"|"below"|"above"}
      macd_cross  技术-MACD {"op":"dead"|"golden"}
      rsi         技术-RSI  {"op":">=","value":80}
      valuation   估值     {"metric":"pe_pct_5y"|"pb_pct_5y"|"dy","op":">=","value":80}
      capital     资金     {"metric":"streak_out"|"net_1d"|"net_5d","op":">=","value":3}
      event       事件     {"sentiment":"bad"|"good"|"any","min_importance":3,"window_days":7}
      weight      持仓     {"op":">=","value":25,"scope":"single"|"portfolio"}

    设计取舍：ma_break 的 cross_down / cross_up 是**边沿判定**（当日跌破 + 前一日未跌破），
    只有 below / above 才是持续状态判定。这样同一条规则在价格横盘于均线下时不会反复触发，
    是 P1「预警误报率 < 20%」这一验收标准的主要实现手段。
    """
    hits = []
    code = ctx.get("code")
    price = ctx.get("price")
    price_prev = ctx.get("price_prev")

    def _fire(fired, r, rtype):
        fired.update({
            "rule_id": r.get("id"),
            "rule_type": rtype,
            "level": r.get("level") or "P1",
            "key": "%s:%s" % (r.get("id"), code),
        })
        hits.append(fired)

    for r in rules or []:
        p = r.get("params") or {}
        op = p.get("op")
        rtype = r.get("rule_type")
        cmp_ = _CMP.get(op)
        fired = None

        # ---- 价格类：现价距成本 ----
        if rtype == "price":
            ref = ctx.get("cost") if p.get("ref") == "cost" else None
            if ref and price and cmp_:
                pct = (price - ref) / ref * 100.0
                if cmp_(pct, p.get("value_pct")):
                    fired = {
                        "title": "%s 现价距成本 %+.2f%%（阈值 %s%%）" % (
                            code, pct, p.get("value_pct")),
                        "detail": "现价 %s ／ 成本 %s" % (r_price(price), r_price(ref)),
                        "value": r_price(pct), "threshold": p.get("value_pct"),
                    }

        # ---- 涨跌类：单日涨跌幅 ----
        elif rtype == "pct_change":
            chg = ctx.get("change_pct")
            if chg is not None and cmp_ and cmp_(chg, p.get("value")):
                fired = {
                    "title": "%s 单日涨跌 %+.2f%%（阈值 %s%%）" % (code, chg, p.get("value")),
                    "detail": "当日涨跌幅 %+.2f%%" % chg,
                    "value": r_pct(chg), "threshold": p.get("value"),
                }

        # ---- 技术类：均线 ----
        elif rtype == "ma_break":
            n = int(_rule_num(p.get("ma")) or 60)
            ma = ctx.get("ma%d" % n)
            ma_p = ctx.get("ma%d_prev" % n)
            if ma and price:
                below = price < ma
                if op in ("cross_down", "below") and below:
                    crossed = (price_prev is None or ma_p is None or price_prev >= ma_p)
                    if op == "cross_down" and not crossed:
                        below = False       # 已是持续状态，非本次跌破 -> 不触发
                if below:
                    fired = {
                        "title": "%s 跌破 MA%d" % (code, n),
                        "detail": "现价 %s ／ MA%d %s%s" % (
                            r_price(price), n, r_price(ma),
                            "" if ma_p is None else "（前值 %s）" % r_price(ma_p)),
                        "value": r_price(price), "threshold": r_price(ma),
                    }
                else:
                    above = price > ma
                    if op in ("cross_up", "above") and above:
                        crossed = (price_prev is None or ma_p is None or price_prev <= ma_p)
                        if op == "cross_up" and not crossed:
                            above = False
                    if above:
                        fired = {
                            "title": "%s 站上 MA%d" % (code, n),
                            "detail": "现价 %s ／ MA%d %s" % (r_price(price), n, r_price(ma)),
                            "value": r_price(price), "threshold": r_price(ma),
                        }

        # ---- 技术类：MACD 金叉/死叉 ----
        elif rtype == "macd_cross":
            dif, dea = ctx.get("macd_dif"), ctx.get("macd_dea")
            dif_p, dea_p = ctx.get("macd_dif_prev"), ctx.get("macd_dea_prev")
            if None not in (dif, dea, dif_p, dea_p):
                if op == "dead" and dif_p >= dea_p and dif < dea:
                    fired = {
                        "title": "%s MACD 死叉" % code,
                        "detail": "DIF %s 下穿 DEA %s（前值 %s / %s）" % (
                            r_price(dif), r_price(dea), r_price(dif_p), r_price(dea_p)),
                        "value": r_price(dif), "threshold": r_price(dea),
                    }
                elif op == "golden" and dif_p <= dea_p and dif > dea:
                    fired = {
                        "title": "%s MACD 金叉" % code,
                        "detail": "DIF %s 上穿 DEA %s（前值 %s / %s）" % (
                            r_price(dif), r_price(dea), r_price(dif_p), r_price(dea_p)),
                        "value": r_price(dif), "threshold": r_price(dea),
                    }

        # ---- 技术类：RSI ----
        elif rtype == "rsi":
            v = ctx.get("rsi14")
            if v is not None and cmp_ and cmp_(v, p.get("value")):
                state = "超买" if v >= 70 else ("超卖" if v <= 30 else "中性区")
                fired = {
                    "title": "%s RSI14 = %.2f（阈值 %s）" % (code, v, p.get("value")),
                    "detail": "RSI14 %.2f，处于%s" % (v, state),
                    "value": r_pct(v), "threshold": p.get("value"),
                }

        # ---- 估值类 ----
        elif rtype == "valuation":
            metric = p.get("metric") or "pe_pct_5y"
            v, unit = None, ""
            if metric == "pe_pct_5y":
                v, unit = ctx.get("pe_pct_5y"), "PE 五年分位"
            elif metric == "pb_pct_5y":
                v, unit = ctx.get("pb_pct_5y"), "PB 五年分位"
            elif metric == "dy":
                v, unit = ctx.get("dy_pct_5y"), "股息率"
            elif metric == "pe_ttm":
                v, unit = ctx.get("pe_ttm"), "PE(TTM)"
            if v is not None and cmp_ and cmp_(v, p.get("value")):
                fired = {
                    "title": "%s %s %.2f（阈值 %s）" % (code, unit, v, p.get("value")),
                    "detail": "%s 当前 %.2f，已越过设定阈值 %s" % (unit, v, p.get("value")),
                    "value": r_pct(v), "threshold": p.get("value"),
                }

        # ---- 资金类 ----
        elif rtype == "capital":
            metric = p.get("metric") or "streak_out"
            if metric == "streak_out":
                st = ctx.get("mf_streak") or 0
                v = -st if st < 0 else 0          # 连续净流出天数（正数）
                if cmp_ and v > 0 and cmp_(v, p.get("value")):
                    fired = {
                        "title": "%s 主力连续 %d 日净流出" % (code, v),
                        "detail": "主力资金已连续 %d 个交易日净流出" % v,
                        "value": r_pct(v), "threshold": p.get("value"),
                    }
            else:
                key = {"net_1d": "mf_net_1d", "net_5d": "mf_net_5d",
                       "net_10d": "mf_net_10d", "net_20d": "mf_net_20d"}.get(metric, "mf_net_1d")
                v = ctx.get(key)
                th = _rule_num(p.get("value"))      # 阈值可能以字符串回传，先收敛
                if v is not None and cmp_ and cmp_(v, th):
                    fired = {
                        "title": "%s 主力净额 %.4f 亿（阈值 %.4f 亿）" % (
                            code, v / 1e8, (th or 0) / 1e8),
                        "detail": "%s 累计主力净额 %.4f 亿" % (metric, v / 1e8),
                        "value": r_money(v), "threshold": p.get("value"),
                    }

        # ---- 事件类：新公告 ----
        elif rtype == "event":
            win = int(_rule_num(p.get("window_days")) or 7)
            min_imp = int(_rule_num(p.get("min_importance")) or 0)
            want = p.get("sentiment") or "any"
            types = p.get("types") or []
            for e in (ctx.get("events") or []):
                if e.get("age_days") is None or e["age_days"] > win:
                    continue
                e_imp = _as_importance(e.get("importance"))
                e_senti = _as_sentiment(e.get("sentiment"))
                if e_imp < min_imp:
                    continue
                if want == "bad" and e_senti >= 0:
                    continue
                if want == "good" and e_senti <= 0:
                    continue
                if types and not any(t in (e.get("type") or "") or t in (e.get("label") or "")
                                     for t in types):
                    continue
                fired = {
                    "title": "%s 新公告：%s" % (code, (e.get("title") or "")[:40]),
                    "detail": "【%s】%s（%s，%d 天前）" % (
                        e.get("label") or "公告", e.get("title") or "",
                        e.get("date") or "", e["age_days"]),
                    "value": r_pct(e_imp),
                    "threshold": min_imp,
                }
                break

        # ---- 持仓类：权重 / 组合集中度 ----
        elif rtype == "weight":
            scope = p.get("scope") or "single"
            if scope == "portfolio":
                w, label = ctx.get("top3_weight"), "前三大标的合计权重"
            else:
                w, label = ctx.get("weight_pct"), "单一标的权重"
            if w is not None and cmp_ and cmp_(w, p.get("value")):
                fired = {
                    "title": "%s %s %.2f%%（阈值 %s%%）" % (code, label, w, p.get("value")),
                    "detail": "%s %.2f%%，关注组合集中度风险" % (label, w),
                    "value": r_pct(w), "threshold": p.get("value"),
                }

        if fired:
            _fire(fired, r, rtype)

    return hits


def build_attribution(ctx, flow_summary=None):
    """构建预警归因证据链（只陈述事实，不给模型生成的买卖建议）"""
    items = []

    if flow_summary and flow_summary.get("available"):
        v5 = flow_summary.get("main_net_5d")
        if v5 is not None:
            items.append({
                "kind": "capital",
                "text": "5 日主力净额 %+.4f 亿" % (v5 / 1e8),
            })
        st = flow_summary.get("streak_days") or 0
        if abs(st) >= 3:
            items.append({
                "kind": "capital",
                "text": "主力连续 %d 日%s" % (abs(st), "净流入" if st > 0 else "净流出"),
            })

    price = ctx.get("price")
    if price:
        for n in (20, 60, 250):
            ma = ctx.get("ma%d" % n)
            if ma:
                rel = (price - ma) / ma * 100.0
                items.append({
                    "kind": "technical",
                    "text": "%s MA%d（%+.2f%%）" % ("高于" if rel >= 0 else "低于", n, rel),
                })
                break

    # 风险证据：只在显著异常时才列出，避免证据链噪音
    rv = ctx.get("risk_vol")
    if rv is not None and rv >= 45:
        items.append({"kind": "risk", "text": "年化波动 %.2f%%，高于常态" % rv})
    rm = ctx.get("risk_mdd")
    if rm is not None and rm <= -40:
        items.append({"kind": "risk", "text": "历史最大回撤 %.2f%%" % rm})
    rb = ctx.get("risk_beta")
    if rb is not None and rb >= 1.5:
        items.append({"kind": "risk", "text": "Beta %.2f，放大市场波动" % rb})

    # 事件证据：近 7 日的重要公告；没有也要明说"暂无"，让用户知道不是漏查
    evs = [e for e in (ctx.get("events") or []) if (e.get("age_days") or 999) <= 7
           and _as_importance(e.get("importance")) >= 2]
    if evs:
        for e in evs[:2]:
            items.append({
                "kind": "event",
                "text": "【%s】%s（%s）" % (e.get("label") or "公告",
                                          (e.get("title") or "")[:32], e.get("date") or ""),
            })
    else:
        items.append({"kind": "event", "text": "近 7 日暂无重要公告"})

    if ctx.get("score_delta") is not None:
        items.append({
            "kind": "situation",
            "text": "态势分 %s，较上期 %+.2f" % (ctx.get("score_total"), ctx.get("score_delta")),
        })

    return items


# ==================== 主入口 ====================

def build_analysis(code, market, quote=None, kline=None, val_hist=None, flow=None,
                   holding=None, prev_total=None, horizon="long", weight_pct=None, pctl=None,
                   financials=None, announcements=None, bench_kline=None, bench_name=None,
                   top3_weight=None, today=None):
    """组装单只标的的完整分析结果（供 app 层调用后落库）

    pctl:         可显式传入估值分位。轻量刷新时复用上一快照的分位值，避免因未取
                  历史序列导致估值维度降级、态势分跳变。
    financials:   财报数据（crawler.get_financials），仅 A 股可得。
    announcements: 公告原始列表。**None 表示该市场无数据源**（美股），
                  [] 表示有数据源但期内无公告 —— 两者语义不同，不可混用。
    bench_kline:  基准指数日线，用于风险维度的 Beta；缺失时 Beta 置 None，
                  风险维度按剩余要素（波动/回撤/量能）归一化，不按 0 分计。

    返回 {"snapshot","dims","situation","tech","risk","flow_summary","news",
          "fundamental","ctx","data_quality"}
    """
    tech = compute_technical(kline)
    if pctl is None:
        pctl = valuation_percentiles(val_hist) if val_hist else {"pe_ttm": None, "pb": None, "ps": None}
    flow_sum = summarize_flow(flow)
    risk = compute_risk(kline, bench_kline, bench_name)

    price = (quote or {}).get("price")
    if price is None and kline:
        price = kline[-1].get("close")
    cost = (holding or {}).get("cost_price")

    fund_dim = score_fundamental(financials)
    news_dim = score_news(announcements, today=today)
    events = (news_dim.get("detail") or {}).get("events") or []

    dims = {
        "fundamental": fund_dim,
        "valuation": score_valuation(quote, pctl, market),
        "technical": score_technical(tech, price),
        "capital": score_capital(flow_sum),
        "news": news_dim,
        "risk": score_risk(risk),
        "position": score_position(price, cost, weight_pct) if cost else
                    {"score": None, "basis": None, "detail": {}, "note": "无持仓成本"},
    }
    situation = composite(dims, horizon=horizon, prev_total=prev_total)

    # 数据质量：任一维度缺失即标 partial（UI 必须让用户看见"这个分是几个维度算出来的"）
    quality = QUALITY_OK if not situation["missing_dims"] else (
        QUALITY_STALE if not situation["available_dims"] else QUALITY_PARTIAL)

    f_latest = (fund_dim.get("detail") or {}).get("latest") or {}

    snapshot = {
        "price": r_price(price),
        "change_pct": r_pct((quote or {}).get("change_pct")),
        "turnover_rate": r_pct((quote or {}).get("turnover_rate")),
        "volume_ratio": r_pct((quote or {}).get("volume_ratio")),
        "pe_ttm": r_pct((quote or {}).get("pe_ttm")),
        "pb": r_pct((quote or {}).get("pb")),
        "pe_pct_5y": r_pct(pctl.get("pe_ttm")),
        "pb_pct_5y": r_pct(pctl.get("pb")),
        "ma5": tech.get("ma5"), "ma20": tech.get("ma20"),
        "ma60": tech.get("ma60"), "ma250": tech.get("ma250"),
        "rsi14": tech.get("rsi14"),
        "macd_dif": tech.get("macd_dif"), "macd_dea": tech.get("macd_dea"),
        "macd_hist": tech.get("macd_hist"),
        "atr14": tech.get("atr14"), "boll_width": tech.get("boll_width"),
        "pct_52w_high": tech.get("pct_52w_high"), "pct_52w_low": tech.get("pct_52w_low"),
        "mf_net_1d": flow_sum.get("main_net_1d"),
        "mf_net_5d": flow_sum.get("main_net_5d"),
        "mf_net_10d": flow_sum.get("main_net_10d"),
        "mf_net_20d": flow_sum.get("main_net_20d"),
        "mf_ratio": flow_sum.get("main_ratio_5d"),
        "cost_price": r_price(cost),
        "score_total": situation.get("total"),
        "score_prev": r_pct(prev_total),
        "score_delta": situation.get("delta"),
        # ---- P1 新增：三维分项 + 风险指标 + 基本面指标 ----
        "score_fundamental": (dims["fundamental"] or {}).get("score"),
        "score_news": (dims["news"] or {}).get("score"),
        "score_risk": (dims["risk"] or {}).get("score"),
        "vol_annual": risk.get("vol_annual"),
        "max_drawdown": risk.get("max_drawdown"),
        "beta": risk.get("beta"),
        "rev_yoy": f_latest.get("revenue_yoy"),
        "profit_yoy": f_latest.get("profit_yoy"),
        "gross_margin": f_latest.get("gross_margin"),
        "roe": f_latest.get("roe"),
        "score_json": _dumps({
            "situation": situation,
            "dims": {k: {"score": v.get("score"), "basis": v.get("basis"),
                         "note": v.get("note")}
                     for k, v in dims.items()},
            "labels": DIM_LABELS,
            "order": DIM_ORDER,
        }),
        "extras": _dumps({
            "valuation_basis": dims["valuation"].get("basis"),
            "tech_stance": "long",
            "flow_streak_days": flow_sum.get("streak_days"),
            "bars": tech.get("bars"),
            "volume_ratio_5d": tech.get("volume_ratio_5d"),
            "market_cap": (quote or {}).get("market_cap"),
            "high_52w": (quote or {}).get("high_52w"),
            "low_52w": (quote or {}).get("low_52w"),
            # P1
            "risk": {k: risk.get(k) for k in (
                "downside_vol", "max_dd_days", "corr", "bench_name", "bench_bars",
                "vol_ratio_20_60", "atr_pct", "available")},
            "fundamental": {
                "report_name": f_latest.get("report_name"),
                "report_date": f_latest.get("report_date"),
                "q_revenue_yoy": f_latest.get("q_revenue_yoy"),
                "q_profit_yoy": f_latest.get("q_profit_yoy"),
                "debt_ratio": f_latest.get("debt_ratio"),
                "ocf": f_latest.get("ocf"),
                "available": bool(f_latest),
            },
            "news": {
                "available": announcements is not None,
                "count": (news_dim.get("detail") or {}).get("count"),
                "positive": (news_dim.get("detail") or {}).get("positive"),
                "negative": (news_dim.get("detail") or {}).get("negative"),
            },
            "position_52w": tech.get("position_52w"),
        }),
        "data_quality": quality,
    }

    ctx = {
        "code": code, "price": snapshot["price"], "price_prev": tech.get("price_prev"),
        "cost": cost, "change_pct": snapshot["change_pct"],
        "weight_pct": r_pct(weight_pct), "top3_weight": r_pct(top3_weight),
        "ma20": tech.get("ma20"), "ma20_prev": tech.get("ma20_prev"),
        "ma60": tech.get("ma60"), "ma60_prev": tech.get("ma60_prev"),
        "ma250": tech.get("ma250"), "ma250_prev": tech.get("ma250_prev"),
        "rsi14": tech.get("rsi14"),
        "macd_dif": tech.get("macd_dif"), "macd_dea": tech.get("macd_dea"),
        "macd_hist": tech.get("macd_hist"),
        "macd_dif_prev": tech.get("macd_dif_prev"),
        "macd_dea_prev": tech.get("macd_dea_prev"),
        "pe_ttm": snapshot["pe_ttm"], "pe_pct_5y": snapshot["pe_pct_5y"],
        "pb_pct_5y": snapshot["pb_pct_5y"], "dy_pct_5y": snapshot.get("dy_pct_5y"),
        "mf_net_1d": snapshot["mf_net_1d"], "mf_net_5d": snapshot["mf_net_5d"],
        "mf_net_10d": snapshot["mf_net_10d"], "mf_net_20d": snapshot["mf_net_20d"],
        "mf_streak": flow_sum.get("streak_days"),
        "events": events,
        "risk_vol": risk.get("vol_annual"),
        "risk_mdd": risk.get("max_drawdown"),
        "risk_beta": risk.get("beta"),
        "score_total": situation.get("total"), "score_delta": situation.get("delta"),
    }

    return {
        "code": code,
        "snapshot": snapshot,
        "dims": dims,
        "situation": situation,
        "tech": tech,
        "risk": risk,
        "flow_summary": flow_sum,
        "news": news_dim,
        "fundamental": fund_dim,
        "ctx": ctx,
        "data_quality": quality,
    }


def _dumps(obj):
    return json.dumps(obj, ensure_ascii=False)
