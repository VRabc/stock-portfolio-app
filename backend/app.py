"""
Flask API 主入口
提供持仓管理、行情更新、资产统计等 REST 接口
"""
import re
import sys
import os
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
    get_exchange_rate, detect_market_type, get_stock_history_price, search_stock
)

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

def _get_fx_rates():
    """获取实时汇率，失败时使用默认值"""
    return {
        "HKD_CNY": get_exchange_rate("HKD_CNY") or 0.8647,
        "USD_CNY": get_exchange_rate("USD_CNY") or 7.2781,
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
        h["market_value"] = round(h["quantity"] * price, 2)
        h["cost_value"] = round(h["quantity"] * h["cost_price"], 2)
        h["profit"] = round(h["market_value"] - h["cost_value"], 2)
        h["profit_rate"] = round(h["profit"] / h["cost_value"] * 100, 2) if h["cost_value"] > 0 else 0
        # 推断市场类型和币种
        market = detect_market_type(h["stock_code"])
        h["market"] = market
        h["currency"] = _market_currency(market)
        # 统一换算为人民币
        cny_cost = _calc_cny(h["cost_value"], market, rates)
        cny_market = _calc_cny(h["market_value"], market, rates)
        h["cost_value_cny"] = round(cny_cost, 2)
        h["market_value_cny"] = round(cny_market, 2)
        h["profit_cny"] = round(cny_market - cny_cost, 2)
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
        result["current_price"] = current_price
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
        return jsonify({"success": True, "data": info})
    return jsonify({"success": False, "msg": "获取失败"})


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
        market_value = round(qty * price, 2)
        market_value_cny = round(_calc_cny(market_value, market, rates), 2)
        cost_value = round(qty * h["cost_price"], 2)
        profit_rate = round((market_value - cost_value) / cost_value * 100, 2) if cost_value > 0 else 0

        group_key = "A" if market == "A" else "HK_US"
        markets[group_key]["holdings"].append({
            "holding_id": h["id"],
            "stock_code": h["stock_code"],
            "stock_name": h.get("stock_name", ""),
            "currency": _market_currency(market),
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
        pct = round(m["total_cny"] / total_cny * 100, 2) if total_cny > 0 else 0
        # 明细行占比分母：该市场持仓市值 + 该市场币种现金（统一折合人民币）
        base = m["total_cny"] + (cash_a_cny if key == "A" else cash_hkus_cny)
        holding_pcts = []
        for h in m["holdings"]:
            h_pct = round(h["market_value_cny"] / base * 100, 2) if base > 0 else 0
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
                "total_cny": round(amt, 2),
                "pct": round(amt / base * 100, 2) if base > 0 else 0
            }
        result_markets[key] = {
            "name": m["name"],
            "total_cny": round(m["total_cny"], 2),
            "total_with_cash_cny": round(base, 2),
            "percentage": pct,
            "holdings": holding_pcts,
            "categories": categories
        }

    # 现金段
    result_markets["CASH"] = {
        "name": "现金",
        "total_cny": round(cash_cny, 2),
        "percentage": round(cash_cny / total_cny * 100, 2) if total_cny > 0 else 0,
        "holdings": [
            {"currency": cur, "amount": amt, "category": "现金类", "market_value_cny": round(
                amt * rates["HKD_CNY"] if cur == "HKD" else (amt * rates["USD_CNY"] if cur == "USD" else amt), 2
            ), "name": cur + " 现金",
             "percentage": round((amt * rates["HKD_CNY"] if cur == "HKD" else (amt * rates["USD_CNY"] if cur == "USD" else amt)) / total_cny * 100, 2) if total_cny > 0 else 0}
            for cur, amt in cash_items.items() if amt
        ]
    }

    return jsonify({
        "account_name": acc_name,
        "total_cny": round(total_cny, 2),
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
        w["change_pct"] = round(
            ((w["current_price"] or 0) - (w["watched_price"] or 0)) / (w["watched_price"] or 1) * 100, 2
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
        result["watched_price"] = watched_price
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


if __name__ == "__main__":
    print("后端服务启动: http://127.0.0.1:5800")
    app.run(host="127.0.0.1", port=5800, debug=False)
