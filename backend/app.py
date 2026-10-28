"""
Flask API 主入口
提供持仓管理、行情更新、资产统计等 REST 接口
"""
import re
import sys
import os
import json
import threading
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import (
    init_db, get_accounts, add_account, update_account, delete_account,
    get_holdings, add_holding, update_holding, delete_holding,
    get_total_asset, save_asset_snapshot, get_asset_history,
    get_cash, upsert_cash, delete_cash,
    get_watchlist, add_watchlist, update_watchlist, delete_watchlist
)
from crawler import (
    batch_update_prices, batch_update_watchlist_prices, get_stock_price_sina,
    get_exchange_rate, detect_market_type, get_stock_history_price, search_stock,
    get_hk_lot_size, get_quote_extended, get_kline, get_valuation_history, get_fund_flow,
    get_announcements, get_financials, get_index_kline, get_benchmark_name
)
from precision import r_price, r_money, r_pct
from market_rules import get_instrument_rule
import track_store
import tracker as tracker_engine

app = Flask(__name__, static_folder='../frontend')
CORS(app)

# 服务端启动时初始化数据库
init_db()


# ---------- 统一错误处理 ----------

class AppError(Exception):
    def __init__(self, message, code="ERROR", status=400):
        self.message = message
        self.code = code
        self.status = status

def ok(data=None):
    """统一成功响应"""
    if data is None:
        return jsonify({"success": True})
    if isinstance(data, dict) and "success" in data:
        return jsonify(data)
    return jsonify({"success": True, "data": data})


def fail(message, code="ERROR", status=400):
    """统一错误响应"""
    return jsonify({"error": True, "code": code, "message": message}), status


@app.errorhandler(AppError)
def handle_app_error(e):
    return jsonify({"error": True, "code": e.code, "message": e.message}), e.status


@app.errorhandler(404)
def handle_not_found(e):
    return jsonify({"error": True, "code": "NOT_FOUND", "message": "接口不存在"}), 404


@app.errorhandler(Exception)
def handle_unexpected(e):
    print(f"[ERROR] 未捕获异常: {e}")
    return jsonify({"error": True, "code": "SERVER_ERROR", "message": "服务器内部错误"}), 500


# ---------- 汇率工具（集中管理，方便维护） ----------

# 汇率兜底默认值：仅在汇率接口异常时启用。
# 说明：刻意贴近「中国外汇交易中心人民币汇率中间价」，避免接口偶发失败时
# 用过期的离岸价把人民币口径的市值/盈亏带偏（详见汇率口径评估报告）。
_FX_FALLBACK = {"HKD_CNY": 0.86325, "USD_CNY": 6.7698}


def _get_fx_rates():
    """获取实时汇率，失败时使用默认值"""
    return {
        "HKD_CNY": get_exchange_rate("HKD_CNY") or _FX_FALLBACK["HKD_CNY"],
        "USD_CNY": get_exchange_rate("USD_CNY") or _FX_FALLBACK["USD_CNY"],
    }


def _market_currency(market):
    return {"A": "CNY", "HK": "HKD", "US": "USD"}.get(market, "CNY")


def _calc_cny(value, market, rates):
    """按市场类型将币种转换为人民币"""
    if market == "HK":
        return value * rates["HKD_CNY"]
    elif market == "US":
        return value * rates["USD_CNY"]
    return value

# Serve 前端页面
@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')

# Catch-all: 其他静态资源 (CSS/JS) 也从前端目录返回
@app.route('/<path:path>')
def static_proxy(path):
    # 排除 API 路由
    if re.match(r'^api/', path):
        return jsonify({"error": "not found"}), 404
    try:
        return send_from_directory(app.static_folder, path)
    except Exception:
        return send_from_directory(app.static_folder, 'index.html')



# ========== 账户接口 ==========
@app.route("/api/accounts", methods=["GET"])
def api_get_accounts():
    return jsonify(get_accounts())


@app.route("/api/accounts", methods=["POST"])
def api_add_account():
    data = request.json
    result = add_account(data.get("name", ""), data.get("broker", ""))
    return jsonify(result)


@app.route("/api/accounts/<int:account_id>", methods=["PUT"])
def api_update_account(account_id):
    data = request.json
    result = update_account(
        account_id,
        data.get("name", ""),
        data.get("broker", "")
    )
    return jsonify(result)


@app.route("/api/accounts/<int:account_id>", methods=["DELETE"])
def api_delete_account(account_id):
    result = delete_account(account_id)
    return jsonify(result)


# ========== 持仓接口 ==========
@app.route("/api/holdings", methods=["GET"])
def api_get_holdings():
    account_id = request.args.get("account_id")
    holdings = get_holdings(int(account_id) if account_id else None)
    rates = _get_fx_rates()
    for h in holdings:
        price = h["current_price"] or h["cost_price"]
        h["current_price"] = r_price(h["current_price"])
        h["cost_price"] = r_price(h["cost_price"])
        h["market_value"] = r_money(h["quantity"] * price)
        h["cost_value"] = r_money(h["quantity"] * h["cost_price"])
        h["profit"] = r_money(h["market_value"] - h["cost_value"])
        h["profit_rate"] = r_pct(h["profit"] / h["cost_value"] * 100) if h["cost_value"] > 0 else 0
        # 推断市场类型和币种
        market = detect_market_type(h["stock_code"])
        h["market"] = market
        h["currency"] = _market_currency(market)
        # 统一换算为人民币
        cny_cost = _calc_cny(h["cost_value"], market, rates)
        cny_market = _calc_cny(h["market_value"], market, rates)
        h["cost_value_cny"] = r_money(cny_cost)
        h["market_value_cny"] = r_money(cny_market)
        h["profit_cny"] = r_money(cny_market - cny_cost)
    return jsonify(holdings)


@app.route("/api/holdings", methods=["POST"])
def api_add_holding():
    data = request.json
    stock_code = data["stock_code"]
    # 权威获取名称与现价（名称缺省时自动补全）
    live = get_stock_price_sina(stock_code)
    stock_name = data.get("stock_name", "").strip() or (live["name"] if live else "")
    current_price = live["price"] if live else None
    result = add_holding(
        account_id=data["account_id"],
        stock_code=stock_code,
        stock_name=stock_name,
        quantity=float(data["quantity"]),
        cost_price=float(data["cost_price"]),
        current_price=current_price
    )
    if result.get("success"):
        result["stock_name"] = stock_name
        result["current_price"] = r_price(current_price)
    return jsonify(result)


@app.route("/api/holdings/<int:holding_id>", methods=["PUT"])
def api_update_holding(holding_id):
    data = request.json
    result = update_holding(
        holding_id,
        account_id=data.get("account_id"),
        stock_code=data.get("stock_code"),
        stock_name=data.get("stock_name"),
        quantity=data.get("quantity"),
        cost_price=data.get("cost_price"),
        category=data.get("category")
    )
    return jsonify(result)


@app.route("/api/holdings/<int:holding_id>", methods=["DELETE"])
def api_delete_holding(holding_id):
    result = delete_holding(holding_id)
    return jsonify(result)


# ========== 行情更新接口 ==========
@app.route("/api/refresh-prices", methods=["POST"])
def api_refresh_prices():
    holdings = get_holdings()
    watchlist_items = get_watchlist()
    holdings_count = 0
    watchlist_count = 0
    if holdings:
        holdings_count = batch_update_prices(holdings)
    if watchlist_items:
        watchlist_count = batch_update_watchlist_prices(watchlist_items)
    # 更新价格后保存资产快照
    save_asset_snapshot()
    return jsonify({
        "success": True,
        "updated": holdings_count,
        "total": len(holdings),
        "wl_updated": watchlist_count,
        "wl_total": len(watchlist_items)
    })


@app.route("/api/stock/<code>", methods=["GET"])
def api_get_stock(code):
    info = get_stock_price_sina(code)
    if info:
        # 附带该标的的券商加仓口径规则（币种/交易单位/最小变动价位）
        info["rule"] = _build_instrument_rule(info)
        return jsonify({"success": True, "data": info})
    return jsonify({"success": False, "msg": "获取失败"})


def _build_instrument_rule(info):
    """按标的所属市场组装交易规则（港股每手股数实时获取）"""
    code = info.get("code") or ""
    market = info.get("market") or detect_market_type(code)
    lot = get_hk_lot_size(code) if market == "HK" else None
    return get_instrument_rule(market, info.get("price"), lot, code)


@app.route("/api/search", methods=["GET"])
def api_search_stock():
    """搜索股票：支持 代码/名称/拼音 双向匹配"""
    keyword = request.args.get("q", "").strip()
    if not keyword:
        return jsonify({"success": True, "data": []})
    results = search_stock(keyword)
    return jsonify({"success": True, "data": results})


@app.route("/api/stock/<code>/history", methods=["GET"])
def api_get_stock_history(code):
    """回溯指定日期的历史收盘价（用于关注列表按关注日期回填价格）
    Query: date=YYYY-MM-DD
    """
    date_str = request.args.get("date", "").strip()
    if not date_str:
        return jsonify({"success": False, "msg": "缺少 date 参数（格式 YYYY-MM-DD）"})
    info = get_stock_history_price(code, date_str)
    if info:
        return jsonify({"success": True, "data": info})
    return jsonify({"success": False, "msg": "获取历史价格失败，请检查代码或日期"})


@app.route("/api/stock/<code>/history-preview", methods=["GET"])
def api_get_stock_history_preview(code):
    """预览：回溯指定日期历史收盘价，并补充当日实时价/名称（供添加关注弹窗使用）"""
    date_str = request.args.get("date", "").strip()
    history = get_stock_history_price(code, date_str) if date_str else None
    live = get_stock_price_sina(code)
    if not history and not live:
        return jsonify({"success": False, "msg": "获取失败"})
    result = {"success": True, "data": {}}
    if history:
        result["data"]["history_price"] = history["price"]
        result["data"]["history_date"] = history["date"]
    if live:
        result["data"]["name"] = live["name"]
        result["data"]["price"] = live["price"]
        result["data"]["market"] = live["market"]
    return jsonify(result)


# ========== 资产统计接口 ==========
@app.route("/api/asset-summary", methods=["GET"])
def api_asset_summary():
    account_id = request.args.get("account_id")
    account_id = int(account_id) if account_id else None
    stats = get_total_asset(account_id)
    rates = _get_fx_rates()
    stats["exchange_rates"] = rates
    return jsonify(stats)


@app.route("/api/position-summary", methods=["GET"])
def api_position_summary():
    """获取仓位统计（按账户、市场分组），含现金"""
    account_id = request.args.get("account_id")
    rates = _get_fx_rates()

    if account_id:
        holdings = get_holdings(int(account_id))
        accounts = get_accounts()
        acc = next((a for a in accounts if a["id"] == int(account_id)), None)
        acc_name = acc["name"] if acc else ""
        cash_records = get_cash(int(account_id))
    else:
        holdings = get_holdings()
        acc_name = "全部账户"
        cash_records = get_cash(None)

    # 按市场分组持仓（即使无持仓也继续，因为可能有现金）
    markets = {"A": {"name": "A 股", "holdings": [], "total_cny": 0},
               "HK_US": {"name": "港美股", "holdings": [], "total_cny": 0}}

    for h in holdings:
        market = detect_market_type(h["stock_code"])
        price = h["current_price"] or h["cost_price"]
        qty = h["quantity"]
        market_value = r_money(qty * price)
        market_value_cny = r_money(_calc_cny(market_value, market, rates))
        cost_value = r_money(qty * h["cost_price"])
        profit_rate = r_pct((market_value - cost_value) / cost_value * 100) if cost_value > 0 else 0

        group_key = "A" if market == "A" else "HK_US"
        markets[group_key]["holdings"].append({
            "holding_id": h["id"],
            "stock_code": h["stock_code"],
            "stock_name": h.get("stock_name", ""),
            "currency": _market_currency(market),
            "market": market,
            # 供建仓测算「已有数量」直接复用现有持仓数量
            "quantity": qty,
            "current_price": r_price(price),
            "category": h.get("category", "") or "",
            "market_value": market_value,
            "market_value_cny": market_value_cny,
            "profit_rate": profit_rate,
        })
        markets[group_key]["total_cny"] += market_value_cny

    # 处理现金
    cash_cny = 0
    cash_items = {"CNY": 0, "HKD": 0, "USD": 0}
    for c in cash_records:
        cur = c["currency"]
        amt = c["amount"]
        cash_items[cur] = cash_items.get(cur, 0) + amt
        if cur == "HKD":
            cash_cny += amt * rates["HKD_CNY"]
        elif cur == "USD":
            cash_cny += amt * rates["USD_CNY"]
        else:
            cash_cny += amt

    # 计算百分比（含现金）
    holdings_total = sum(m["total_cny"] for m in markets.values())
    total_cny = holdings_total + cash_cny

    # 明细占比分母：按市场归属拆分现金（A股市场含 CNY 现金，港美股市场含 HKD+USD 现金）
    cash_a_cny = cash_items.get("CNY", 0)
    cash_hkus_cny = (cash_items.get("HKD", 0) * rates["HKD_CNY"]
                     + cash_items.get("USD", 0) * rates["USD_CNY"])

    result_markets = {}
    for key, m in markets.items():
        # 市场级占比：仍占账户总资金（含全部现金）
        pct = r_pct(m["total_cny"] / total_cny * 100) if total_cny > 0 else 0
        # 明细行占比分母：该市场持仓市值 + 该市场币种现金（统一折合人民币）
        base = m["total_cny"] + (cash_a_cny if key == "A" else cash_hkus_cny)
        holding_pcts = []
        for h in m["holdings"]:
            h_pct = r_pct(h["market_value_cny"] / base * 100) if base > 0 else 0
            holding_pcts.append({**h, "percentage": h_pct})
        # 按类别聚合（含该市场对应现金作为"现金类"）
        cat_amounts = {"股权类": 0.0, "债权类": 0.0, "未分类": 0.0}
        for h in m["holdings"]:
            cat = h.get("category", "") or ""
            if cat in ("股权类", "债权类"):
                cat_amounts[cat] += h["market_value_cny"]
            else:
                cat_amounts["未分类"] += h["market_value_cny"]
        cash_this_market = cash_a_cny if key == "A" else cash_hkus_cny
        cat_amounts["现金类"] = cash_this_market
        # 计算各类占比（分母=该市场持仓+对应现金）
        categories = {}
        for cat, amt in cat_amounts.items():
            if amt <= 0:
                continue
            categories[cat] = {
                "total_cny": r_money(amt),
                "pct": r_pct(amt / base * 100) if base > 0 else 0
            }
        result_markets[key] = {
            "name": m["name"],
            "total_cny": r_money(m["total_cny"]),
            "total_with_cash_cny": r_money(base),
            "percentage": pct,
            "holdings": holding_pcts,
            "categories": categories
        }

    # 现金段
    cash_holdings = []
    for cur, amt in cash_items.items():
        if not amt:
            continue
        amt_cny = amt * rates["HKD_CNY"] if cur == "HKD" else (amt * rates["USD_CNY"] if cur == "USD" else amt)
        cash_holdings.append({
            "currency": cur,
            "amount": r_money(amt),
            "category": "现金类",
            "market_value_cny": r_money(amt_cny),
            "name": cur + " 现金",
            "percentage": r_pct(amt_cny / total_cny * 100) if total_cny > 0 else 0
        })
    result_markets["CASH"] = {
        "name": "现金",
        "total_cny": r_money(cash_cny),
        "percentage": r_pct(cash_cny / total_cny * 100) if total_cny > 0 else 0,
        "holdings": cash_holdings
    }

    return jsonify({
        "account_name": acc_name,
        "total_cny": r_money(total_cny),
        # 供前端建仓测算做「原生币种 ↔ 人民币」换算
        "exchange_rates": rates,
        "markets": result_markets
    })


@app.route("/api/asset-history", methods=["GET"])
def api_asset_history():
    days = int(request.args.get("days", 30))
    return jsonify(get_asset_history(days))


# ========== 现金管理接口 ==========
@app.route("/api/cash", methods=["GET"])
def api_get_cash():
    account_id = request.args.get("account_id")
    return jsonify(get_cash(int(account_id) if account_id else None))


@app.route("/api/cash", methods=["POST"])
def api_upsert_cash():
    data = request.json
    result = upsert_cash(
        account_id=data["account_id"],
        currency=data["currency"],
        amount=float(data.get("amount", 0))
    )
    return jsonify(result)


@app.route("/api/cash/<int:account_id>/<currency>", methods=["DELETE"])
def api_delete_cash(account_id, currency):
    result = delete_cash(account_id, currency)
    return jsonify(result)


# ========== 关注列表接口 ==========
@app.route("/api/watchlist", methods=["GET"])
def api_get_watchlist():
    items = get_watchlist()
    for w in items:
        market = detect_market_type(w["stock_code"])
        w["market"] = market
        w["currency"] = _market_currency(market)
        w["watched_price"] = r_price(w["watched_price"])
        w["current_price"] = r_price(w["current_price"])
        w["change_pct"] = r_pct(
            ((w["current_price"] or 0) - (w["watched_price"] or 0)) / (w["watched_price"] or 1) * 100
        ) if w["watched_price"] else 0
    return jsonify(items)


@app.route("/api/watchlist", methods=["POST"])
def api_add_watchlist():
    data = request.json
    code = data["stock_code"]
    watched_at = data.get("watched_at", "")
    # 关注价格：优先按关注日期回溯历史收盘价；失败或无日期时用当前价
    watched_price = None
    if watched_at:
        hist = get_stock_history_price(code, watched_at)
        if hist:
            watched_price = hist["price"]
    info = get_stock_price_sina(code)
    if watched_price is None and info:
        watched_price = info["price"]
    name = info["name"] if info else data.get("stock_name", "")
    result = add_watchlist(
        stock_code=code,
        stock_name=name,
        watched_at=watched_at,
        watched_price=watched_price,
        note=data.get("note", ""),
        rating=data.get("rating", "A")
    )
    if result.get("success"):
        result["watched_price"] = r_price(watched_price)
    return jsonify(result)


@app.route("/api/watchlist/<int:wl_id>", methods=["PUT"])
def api_update_watchlist(wl_id):
    data = request.json
    payload = {k: data[k] for k in data if data[k] is not None}
    # 修改关注日期时：自动回溯该日期的历史价作为新的关注价格（除非调用方显式指定了 watched_price）
    if "watched_at" in payload and "watched_price" not in payload:
        code = payload.get("stock_code")
        if not code:
            item = get_watchlist()
            match = next((w for w in item if w["id"] == wl_id), None)
            code = match["stock_code"] if match else None
        if code:
            hist = get_stock_history_price(code, payload["watched_at"])
            if hist:
                payload["watched_price"] = hist["price"]
    result = update_watchlist(wl_id, **payload)
    return jsonify(result)


@app.route("/api/watchlist/<int:wl_id>", methods=["DELETE"])
def api_delete_watchlist(wl_id):
    result = delete_watchlist(wl_id)
    return jsonify(result)


# ==================== 标的跟踪模块 ====================

TRACK_MAX_WORKERS = 8       # 并发上限，与行情批量更新保持一致
_TRACK_DEPTHS = ("light", "full")


def _code_key(code):
    """归一化代码，用于跨来源匹配（持仓 / 关注列表 / 手动添加）

    H00700 / 00700 / 700 视为同一标的；US AAPL / AAPL 视为同一标的。
    """
    c = (code or "").strip().upper()
    c = re.sub(r'^(US|NASDAQ|NYSE)\s*', '', c)
    if c.startswith("H") and c[1:].isdigit():
        c = c[1:]
    if c.isdigit() and len(c) < 6:
        c = c.zfill(5)
    return c


def _today_str():
    return datetime.now().strftime("%Y-%m-%d")


# 规则参数模板：前端据此渲染"参数 → 值"的下拉，避免在 JS 里复制一份参数语义。
# 每项：[参数键, 中文名, 可选项 [(值, 显示名)], 默认值]
TRACK_RULE_TEMPLATES = {
    "price": [["op", "方向", [["<=", "跌破"], [">=", "突破"]], "<="],
              ["value_pct", "距成本 %", None, -8]],
    "pct_change": [["op", "方向", [["<=", "跌幅超过"], [">=", "涨幅超过"]], "<="],
                   ["value", "幅度 %", None, -5]],
    "ma_break": [["op", "判定", [["cross_down", "跌破（边沿）"], ["cross_up", "站上（边沿）"],
                                ["below", "持续在下方"], ["above", "持续在上方"]], "cross_down"],
                 ["ma", "均线", [[5, "MA5"], [20, "MA20"], [60, "MA60"], [250, "MA250"]], 60]],
    "macd_cross": [["op", "形态", [["dead", "死叉"], ["golden", "金叉"]], "dead"]],
    "rsi": [["op", "方向", [[">=", "高于"], ["<=", "低于"]], ">="],
            ["value", "RSI 值", [[70, "70"], [80, "80"], [20, "20"], [30, "30"]], 80]],
    "valuation": [["metric", "指标", [["pe_pct_5y", "PE 五年分位"],
                                      ["pb_pct_5y", "PB 五年分位"],
                                      ["dy", "股息率"],
                                      ["pe_ttm", "PE(TTM)"]], "pe_pct_5y"],
                  ["op", "方向", [[">=", "高于"], ["<=", "低于"]], ">="],
                  ["value", "阈值", None, 80]],
    "capital": [["metric", "指标", [["streak_out", "连续净流出天数"],
                                    ["net_1d", "单日主力净额(元)"],
                                    ["net_5d", "5 日主力净额(元)"]], "streak_out"],
                ["op", "方向", [[">=", "大于"], ["<=", "小于"]], ">="],
                ["value", "阈值", None, 3]],
    "event": [["sentiment", "方向", [["bad", "负面"], ["good", "正面"], ["any", "全部"]], "bad"],
              ["min_importance", "最低重要性", [[3, "高"], [2, "中"], [0, "不限"]], 3],
              ["window_days", "回看天数", [[7, "7 日"], [30, "30 日"], [90, "90 日"]], 7]],
    "weight": [["scope", "口径", [["single", "单一标的"], ["portfolio", "前三大合计"]], "single"],
               ["op", "方向", [[">=", "大于"], ["<=", "小于"]], ">="],
               ["value", "阈值 %", None, 25]],
}

class _P0Quota:
    """P0 系统通知的当日剩余配额（线程安全）

    刷新走 ThreadPoolExecutor，多个标的可能同时触发 P0。若只用一个 list 做
    "先查长度再追加"，在并发下会超出上限，所以把判断和扣减放进同一把锁。
    """

    def __init__(self, remaining):
        self._lock = threading.Lock()
        self.remaining = max(0, int(remaining or 0))
        self.used = []

    def take(self, code):
        with self._lock:
            if self.remaining <= 0:
                return False
            self.remaining -= 1
            self.used.append(code)
            return True


# P0 预警每日推送上限（设计方案 §4.3「每日节流」）；
# 超出后预警仍会入库并在应用内可见，只是不再弹系统通知，避免疲劳。
TRACK_P0_PUSH_DAILY_CAP = 5


def _portfolio_top3(index):
    """前三大标的合计权重（%），用于组合集中度规则

    返回 None 表示权重不可计算（无持仓或无总资产），此时该规则不判定，
    避免把"算不出来"误判成"不集中"。
    """
    ws = [v.get("weight_pct") for v in (index or {}).values()
          if v.get("weight_pct") is not None]
    if not ws:
        return None
    ws.sort(reverse=True)
    return r_pct(sum(ws[:3]))


def _holding_index(account_id=None):
    """持仓索引：{归一化代码: 持仓明细}

    weight_pct 是该标的市值占账户总资产的比例（人民币口径），
    作为「持仓适配」维度与仓位集中度预警的输入。
    返回 (index, rates, total_cny)。
    """
    rates = _get_fx_rates()
    total_cny = (get_total_asset(account_id) or {}).get("total_asset") or 0
    index = {}
    for h in get_holdings(account_id):
        code = h.get("stock_code")
        if not code:
            continue
        market = detect_market_type(code)
        price = h.get("current_price") or h.get("cost_price") or 0
        cost = h.get("cost_price")
        fx = rates["HKD_CNY"] if market == "HK" else (rates["USD_CNY"] if market == "US" else 1)
        mv_cny = (h.get("quantity") or 0) * price * fx
        profit_pct = ((price - cost) / cost * 100.0) if cost else None
        index[_code_key(code)] = {
            "holding_id": h.get("id"),
            "stock_code": code,
            "stock_name": h.get("stock_name"),
            "account_id": h.get("account_id"),
            "account_name": h.get("account_name"),
            "quantity": h.get("quantity"),
            "cost_price": r_price(cost),
            "current_price": r_price(h.get("current_price")),
            "market": market,
            "currency": _market_currency(market),
            "market_value_cny": r_money(mv_cny),
            "weight_pct": r_pct(mv_cny / total_cny * 100.0) if total_cny else None,
            "profit_pct": r_pct(profit_pct),
        }
    return index, rates, total_cny


def _json_field(raw, fallback):
    try:
        v = json.loads(raw or "")
    except (ValueError, TypeError):
        return fallback
    return v if isinstance(v, type(fallback)) else fallback


def _track_item_view(item, snap, holding, alerts, latest_event=None):
    """组装跟踪池列表项：跟踪项 + 最新快照 + 持仓适配 + 未读预警"""
    snap = snap or {}
    score_json = _json_field(snap.get("score_json"), {})
    situation = score_json.get("situation") or {}
    dims = score_json.get("dims") or {}
    dim_labels = score_json.get("labels") or {}
    extras = _json_field(snap.get("extras"), {})
    return {
        "id": item["id"],
        "stock_code": item["stock_code"],
        "stock_name": item["stock_name"],
        "market": item.get("market"),
        "source": item.get("source"),
        "status": item.get("status"),
        "horizon": item.get("horizon"),
        "tags": item.get("tags") or "",
        "thesis": item.get("thesis") or "",
        "opened_at": item.get("opened_at"),
        # 快照
        "trade_date": snap.get("trade_date"),
        "price": snap.get("price"),
        "change_pct": snap.get("change_pct"),
        "pe_ttm": snap.get("pe_ttm"),
        "pb": snap.get("pb"),
        "pe_pct_5y": snap.get("pe_pct_5y"),
        "rsi14": snap.get("rsi14"),
        "ma20": snap.get("ma20"),
        "ma60": snap.get("ma60"),
        "ma250": snap.get("ma250"),
        "mf_net_5d": snap.get("mf_net_5d"),
        "mf_ratio": snap.get("mf_ratio"),
        "score_total": snap.get("score_total"),
        "score_delta": snap.get("score_delta"),
        "score": situation,
        "dims": dims,
        "dim_labels": dim_labels,
        "dim_order": score_json.get("order") or list(dims.keys()),
        "extras": extras,
        "data_quality": snap.get("data_quality") or "none",
        # P1 三维分项与关键指标（供列表展示与排序）
        "score_fundamental": snap.get("score_fundamental"),
        "score_news": snap.get("score_news"),
        "score_risk": snap.get("score_risk"),
        "vol_annual": snap.get("vol_annual"),
        "max_drawdown": snap.get("max_drawdown"),
        "beta": snap.get("beta"),
        "rev_yoy": snap.get("rev_yoy"),
        "profit_yoy": snap.get("profit_yoy"),
        "gross_margin": snap.get("gross_margin"),
        "roe": snap.get("roe"),
        # 持仓适配
        "cost_price": (holding or {}).get("cost_price") if holding else snap.get("cost_price"),
        "quantity": (holding or {}).get("quantity") if holding else snap.get("quantity"),
        "weight_pct": (holding or {}).get("weight_pct") if holding else snap.get("weight_pct"),
        "profit_pct": (holding or {}).get("profit_pct") if holding else snap.get("profit_pct"),
        "holding": holding,
        "alerts": alerts or [],
        "alert_count": len(alerts or []),
        # P1：最近一条公告（列表「近期事件」列）
        "latest_event": latest_event,
    }


def _refresh_one(item, depth, holding, rules, top3_weight=None, p0_quota=None):
    """刷新单只标的：采集 → 分析 → 落库 → 预警判定

    采集失败不抛异常：缺失维度交给 tracker 按剩余权重归一化，并标记数据质量。

    depth 两档（设计方案 §3.1）：
      light  L1 行情 + L2 资金流 + L3 技术指标 + 公告 + 基准指数，跳过 5 年估值历史，
             并复用上一快照的估值分位，避免分数因缺数据跳变
      full   在 light 基础上补 5 年估值历史，现场重算分位

    财报与公告虽然属于 L4，但采集端有 12 小时 / 30 分钟缓存，进程内重复调用命中缓存、
    不产生额外请求，因此两档都取——这样轻量刷新不会因为"少了两维"而让态势分跳变。
    冷启动首次刷新的开销由 ThreadPoolExecutor 并发摊薄。
    """
    code = item["stock_code"]
    market = item.get("market") or detect_market_type(code)
    today = _today_str()

    quote = get_quote_extended(code)
    kline = get_kline(code, 250)
    flow = get_fund_flow(code)                       # 仅 A 股，其他市场返回 None
    announcements = get_announcements(code)          # A 股 / 港股；美股返回 None
    financials = get_financials(code)                # 仅 A 股，其他市场返回 None
    bench_kline = get_index_kline(market, 250)       # 基准指数（同市场共享缓存）
    prev = track_store.get_prev_snapshot(code, today)

    # 估值分位：full 现场计算；light 复用上一快照，避免分数因缺数据而跳变
    pctl = None
    if depth == "full":
        val_hist = get_valuation_history(code)        # 仅 A 股，其他市场返回 None
        if val_hist:
            pctl = tracker_engine.valuation_percentiles(val_hist)
    if pctl is None and prev:
        pctl = {"pe_ttm": prev.get("pe_pct_5y"), "pb": prev.get("pb_pct_5y"), "ps": None}

    trade_date = (kline[-1]["date"] if kline else today)
    weight_pct = (holding or {}).get("weight_pct")

    result = tracker_engine.build_analysis(
        code, market, quote=quote, kline=kline, flow=flow, holding=holding,
        prev_total=(prev or {}).get("score_total"),
        horizon=item.get("horizon") or "long",
        weight_pct=weight_pct, pctl=pctl,
        financials=financials, announcements=announcements,
        bench_kline=bench_kline, bench_name=get_benchmark_name(market),
        top3_weight=top3_weight, today=today,
    )

    snap = dict(result["snapshot"])
    snap["trade_date"] = trade_date
    if holding:
        snap["quantity"] = holding.get("quantity")
        snap["cost_price"] = holding.get("cost_price")
        snap["weight_pct"] = holding.get("weight_pct")
        snap["profit_pct"] = holding.get("profit_pct")
    track_store.upsert_snapshot(code, trade_date, snap)

    # 公告入库：raw_hash 唯一索引去重，重复采集不会产生新记录（见 track_store.upsert_event）
    for a in (announcements or []):
        senti, imp, label = tracker_engine.classify_announcement(a)
        track_store.upsert_event(code, {
            "event_date": a.get("date"), "event_type": a.get("type") or "其他",
            "title": a.get("title") or "", "summary": label,
            "url": a.get("url") or "", "importance": imp, "sentiment": senti,
            "source": "eastmoney", "art_code": a.get("art_code") or "",
        })

    # 预警判定：只应用通用规则与该标的的专属规则；同规则同标的冷却期内不重复
    key = _code_key(code)
    applicable = [r for r in rules if not r.get("code") or _code_key(r["code"]) == key]
    rule_map = {r["id"]: r for r in applicable}
    fired, skipped = 0, 0
    pushed = []
    for hit in tracker_engine.evaluate_rules(applicable, result["ctx"]):
        rule = rule_map.get(hit["rule_id"]) or {}
        if track_store.has_recent_alert(hit["rule_id"], code, rule.get("cooldown_min", 240)):
            skipped += 1
            continue
        attribution = tracker_engine.build_attribution(result["ctx"], result["flow_summary"])
        res_alert = track_store.add_alert(
            code, hit["rule_id"], hit["level"], hit["title"],
            hit["detail"], hit.get("value"), hit.get("threshold"), attribution)
        track_store.mark_rule_fired(hit["rule_id"])
        fired += 1
        # 系统通知只推 P0，且受当日配额约束（超出仍入库，应用内仍可见）
        if hit["level"] == "P0" and p0_quota is not None and p0_quota.take(code):
            pushed.append({
                "id": (res_alert or {}).get("id"),
                "code": code, "name": item.get("stock_name") or code,
                "level": "P0", "title": hit["title"], "detail": hit["detail"],
                "attribution": attribution,
            })

    situation = result["situation"]
    return {
        "code": code, "ok": True, "trade_date": trade_date,
        "score": situation.get("total"),
        "delta": situation.get("delta"),
        "label": situation.get("label"),
        "tone": situation.get("tone"),
        "data_quality": result["data_quality"],
        "missing_dims": situation.get("missing_dims"),
        "dim_scores": {k: (v or {}).get("score") for k, v in result["dims"].items()},
        "alerts_fired": fired, "alerts_skipped": skipped,
        "notifications": pushed,
    }


@app.route("/api/track/pool", methods=["GET"])
def api_track_pool():
    """跟踪池列表（持仓自动同步 + 手动/关注加入），附最新快照与未读预警"""
    account_id = request.args.get("account_id", type=int)
    track_store.sync_pool_from_holdings()

    holding_index, rates, _total = _holding_index(account_id)
    items = track_store.get_track_pool()

    alerts_by_code = {}
    for a in track_store.get_alerts(status="new", limit=300):
        alerts_by_code.setdefault(_code_key(a.get("code")), []).append(a)

    # 最近一条事件：一次查询取回后再分发，避免逐个标的查库
    latest_events = track_store.get_latest_events([it["stock_code"] for it in items])

    views, scores = [], []
    for it in items:
        key = _code_key(it["stock_code"])
        view = _track_item_view(it, track_store.get_snapshot(it["stock_code"]),
                                holding_index.get(key), alerts_by_code.get(key),
                                latest_events.get(it["stock_code"]))
        views.append(view)
        if view["score_total"] is not None:
            scores.append(view["score_total"])

    # 默认按态势分降序；无分标的排在最后，前端可另行排序
    views.sort(key=lambda v: (v["score_total"] is None, -(v["score_total"] or 0)))

    return ok({
        "items": views,
        "exchange_rates": rates,
        "stats": {
            "count": len(views),
            "holding_count": sum(1 for v in views if v.get("holding")),
            "unread_alerts": track_store.get_unread_count(),
            "avg_score": r_pct(sum(scores) / len(scores)) if scores else None,
            "last_trade_date": max([v.get("trade_date") or "" for v in views] or [""]),
        },
    })


@app.route("/api/track/pool", methods=["POST"])
def api_track_add():
    """加入跟踪池"""
    data = request.json or {}
    code = (data.get("code") or "").strip()
    if not code:
        return fail("缺少股票代码", "BAD_PARAM")
    name = data.get("name") or code
    if not data.get("name"):
        info = get_stock_price_sina(code)
        if info and info.get("name"):
            name = info["name"]
    result = track_store.add_track_item(
        code, name, market=detect_market_type(code),
        source=data.get("source") or "manual",
        tags=data.get("tags") or "", thesis=data.get("thesis") or "",
        horizon=data.get("horizon") or "long")
    if not result.get("success"):
        return fail(result.get("msg", "加入失败"), "TRACK_EXISTS")
    return ok(result)


@app.route("/api/track/pool/<int:item_id>", methods=["PUT"])
def api_track_update(item_id):
    data = request.json or {}
    allowed = {k: v for k, v in data.items()
               if k in ("stock_name", "status", "horizon", "tags", "thesis", "source")}
    if not allowed:
        return fail("无有效更新字段", "BAD_PARAM")
    return ok(track_store.update_track_item(item_id, **allowed))


@app.route("/api/track/pool/<int:item_id>", methods=["DELETE"])
def api_track_delete(item_id):
    """软删除：标的移出跟踪池，历史快照与论点日志保留"""
    return ok(track_store.delete_track_item(item_id))


@app.route("/api/track/refresh", methods=["POST"])
def api_track_refresh():
    """刷新跟踪池指标快照

    body: {"depth": "light"|"full", "account_id": int, "codes": [...]}
      light —— 行情 / 估值快照 / 技术指标 / 资金流 / 公告 / 财报 / 基准指数（默认）
               估值分位复用上一快照，避免分数跳变
      full  —— 额外拉取 5 年估值历史以重算真实分位（首次较慢，之后有缓存）

    返回额外带 notifications（本次新产生的 P0 系统通知，受当日 5 条上限约束）
    与 top3_weight（组合前三大集中度）。
    """
    data = request.json or {}
    depth = data.get("depth") or "light"
    if depth not in _TRACK_DEPTHS:
        return fail("depth 只能是 light 或 full", "BAD_PARAM")

    track_store.sync_pool_from_holdings()
    items = track_store.get_track_pool()
    codes = data.get("codes")
    if codes:
        wanted = {_code_key(c) for c in codes}
        items = [it for it in items if _code_key(it["stock_code"]) in wanted]
    if not items:
        return ok({"total": 0, "succeeded": 0, "failed": 0, "alerts_fired": 0,
                   "alerts_skipped": 0, "unread": track_store.get_unread_count(),
                   "results": [], "depth": depth, "elapsed_sec": 0})

    holding_index, _rates, _total = _holding_index(data.get("account_id"))
    rules = track_store.get_rules(enabled_only=True)
    top3 = _portfolio_top3(holding_index)
    # 当日 P0 系统通知配额：扣掉今天已经推过的，刷新多次不会重复占用额度
    _p0_today = track_store.count_alerts_today("P0")
    quota = _P0Quota(max(0, TRACK_P0_PUSH_DAILY_CAP - _p0_today))
    started = datetime.now()

    results = []
    with ThreadPoolExecutor(max_workers=min(TRACK_MAX_WORKERS, len(items))) as executor:
        future_map = {
            executor.submit(_refresh_one, it, depth,
                            holding_index.get(_code_key(it["stock_code"])), rules,
                            top3, quota): it
            for it in items
        }
        for future in as_completed(future_map):
            it = future_map[future]
            try:
                results.append(future.result())
            except Exception as e:
                print(f"[track] 刷新 {it.get('stock_code')} 失败: {e}")
                results.append({"code": it.get("stock_code"), "ok": False, "msg": str(e)})

    failed = [r for r in results if not r.get("ok")]
    return ok({
        "total": len(results),
        "succeeded": len(results) - len(failed),
        "failed": len(failed),
        "depth": depth,
        "elapsed_sec": round((datetime.now() - started).total_seconds(), 2),
        "alerts_fired": sum(r.get("alerts_fired", 0) for r in results),
        "alerts_skipped": sum(r.get("alerts_skipped", 0) for r in results),
        "unread": track_store.get_unread_count(),
        "notifications": [n for r in results for n in (r.get("notifications") or [])],
        "p0_pushed": len(quota.used),
        "p0_cap": TRACK_P0_PUSH_DAILY_CAP,
        "top3_weight": top3,
        "results": sorted(results, key=lambda r: r.get("code") or ""),
    })


@app.route("/api/track/<code>/detail", methods=["GET"])
def api_track_detail(code):
    """标的详情：快照时序 + 评分明细 + 事件 + 预警 + 论点日志 + 适用规则"""
    item = track_store.get_track_item_by_code(code)
    if not item:
        return fail("该标的未在跟踪池中", "NOT_FOUND", 404)

    days = request.args.get("days", 60, type=int)
    limit_tl = request.args.get("timeline", 40, type=int)
    series = [{
        "date": s.get("trade_date"),
        "price": s.get("price"),
        "score_total": s.get("score_total"),
        "score_fundamental": s.get("score_fundamental"),
        "score_news": s.get("score_news"),
        "score_risk": s.get("score_risk"),
        "pe_ttm": s.get("pe_ttm"),
        "pe_pct_5y": s.get("pe_pct_5y"),
        "mf_net_5d": s.get("mf_net_5d"),
        "rsi14": s.get("rsi14"),
        "vol_annual": s.get("vol_annual"),
        "max_drawdown": s.get("max_drawdown"),
        "beta": s.get("beta"),
    } for s in track_store.get_snapshot_series(code, days)]

    snap = track_store.get_snapshot(code) or {}
    try:
        score_json = json.loads(snap.get("score_json") or "{}")
    except (ValueError, TypeError):
        score_json = {}

    holding_index, rates, _total = _holding_index(request.args.get("account_id", type=int))
    key = _code_key(code)
    item_rules = [r for r in track_store.get_rules(enabled_only=False)
                  if not r.get("code") or _code_key(r["code"]) == key]

    events = track_store.get_events(code, 60)
    alerts = track_store.get_alerts(code=code, limit=30)
    thesis_logs = track_store.get_thesis_logs(code, 30)

    # 事件时间线：公告 / 预警 / 论点复核三类合并，前端不再需要在三个列表间对照
    timeline = tracker_engine.build_event_timeline(
        anns=events, alerts=alerts, thesis=thesis_logs, limit=limit_tl)

    return ok({
        "item": item,
        "snapshot": snap,
        "score_detail": score_json,
        "series": series,
        "events": events,
        "timeline": timeline,
        "alerts": alerts,
        "thesis_logs": thesis_logs,
        "holding": holding_index.get(key),
        "rules": item_rules,
        "rule_types": track_store.RULE_TYPES,
        "rule_category": track_store.RULE_CATEGORY,
        "dim_order": tracker_engine.DIM_ORDER,
        "exchange_rates": rates,
    })


@app.route("/api/track/<code>/thesis", methods=["POST"])
def api_track_thesis_add(code):
    """记录论点 / 复核（kind: thesis|check|action|note）"""
    data = request.json or {}
    kind = data.get("kind") or "note"
    if kind not in ("thesis", "check", "action", "note"):
        return fail("kind 非法", "BAD_PARAM")
    verdict = data.get("verdict")
    if verdict is not None and verdict not in ("valid", "weakened", "broken"):
        return fail("verdict 非法", "BAD_PARAM")
    return ok(track_store.add_thesis_log(code, kind, data.get("content") or "",
                                         verdict, data.get("score_at_log")))


@app.route("/api/track/rule-meta", methods=["GET"])
def api_track_rule_meta():
    """规则类型 / 类别 / 各类参数模板（前端表单用，唯一来源在后端）"""
    return ok({
        "types": track_store.RULE_TYPES,
        "category": track_store.RULE_CATEGORY,
        "templates": TRACK_RULE_TEMPLATES,
        "levels": ["P0", "P1", "P2"],
    })


@app.route("/api/track/rules", methods=["GET"])
def api_track_rules_list():
    code = request.args.get("code")
    enabled_only = request.args.get("enabled_only", "true") != "false"
    return ok(track_store.get_rules(code, enabled_only=enabled_only))


@app.route("/api/track/rules", methods=["POST"])
def api_track_rules_add():
    data = request.json or {}
    if not data.get("rule_type"):
        return fail("缺少 rule_type", "BAD_PARAM")
    if data["rule_type"] not in track_store.RULE_TYPES:
        return fail("不支持的 rule_type：%s（可选 %s）" % (
            data["rule_type"], " / ".join(track_store.RULE_TYPES)), "BAD_PARAM")
    if data.get("level") and data["level"] not in ("P0", "P1", "P2"):
        return fail("level 只能是 P0 / P1 / P2", "BAD_PARAM")
    return ok(track_store.add_rule(
        data["rule_type"], data.get("params"), data.get("level") or "P1",
        data.get("code"), int(data.get("cooldown_min") or 240),
        data.get("note") or "", data.get("enabled", 1)))


@app.route("/api/track/rules/<int:rule_id>", methods=["PUT"])
def api_track_rules_update(rule_id):
    data = request.json or {}
    if data.get("level") and data["level"] not in ("P0", "P1", "P2"):
        return fail("level 只能是 P0 / P1 / P2", "BAD_PARAM")
    return ok(track_store.update_rule(rule_id, **data))


@app.route("/api/track/rules/<int:rule_id>", methods=["DELETE"])
def api_track_rules_delete(rule_id):
    return ok(track_store.delete_rule(rule_id))


@app.route("/api/track/alerts", methods=["GET"])
def api_track_alerts():
    return ok({
        "items": track_store.get_alerts(
            status=request.args.get("status"),
            code=request.args.get("code"),
            limit=request.args.get("limit", 100, type=int)),
        "unread": track_store.get_unread_count(),
    })


@app.route("/api/track/alerts/read-all", methods=["POST"])
def api_track_alerts_read_all():
    return ok(track_store.mark_all_alerts_read())


@app.route("/api/track/alerts/<int:alert_id>", methods=["POST"])
def api_track_alert_update(alert_id):
    data = request.json or {}
    result = track_store.update_alert_status(
        alert_id, data.get("status") or "read", data.get("note") or "")
    if not result.get("success"):
        return fail(result.get("msg", "更新失败"), "BAD_PARAM")
    return ok(result)


if __name__ == "__main__":
    print("后端服务启动: http://127.0.0.1:5800")
    app.run(host="127.0.0.1", port=5800, debug=False)
