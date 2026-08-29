"""
股票行情爬虫模块
使用新浪财经公开接口获取 A 股 / 港股 / 美股实时行情
支持汇率换算（HKD/CNY、USD/CNY）
使用腾讯 K 线接口回溯历史收盘价
"""
import time
import re
import urllib.parse
import requests
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed


# ========== 市场类型推断 ==========

def detect_market_type(stock_code):
    """根据股票代码推断市场类型
    支持带前缀的格式：如 H02318（港股带H前缀）
    """
    code = stock_code.strip().upper()

    # 处理常见前缀：H=港股, US=美股
    if code.startswith("H") and code[1:].isdigit():
        return "HK"
    if code.startswith(("US", "NASDAQ", "NYSE")):
        return "US"

    if code.isdigit():
        if len(code) == 6:
            return "A"       # A 股：6 位数字
        elif 4 <= len(code) <= 5:
            return "HK"     # 港股：4-5 位数字
    return "US"             # 美股：字母代码（AAPL, NVDA）


# ========== 汇率获取 ==========

# 缓存汇率，避免频繁请求
_exchange_rate_cache = {"HKD_CNY": None, "USD_CNY": None, "ts": 0}

def get_exchange_rate(currency_pair="HKD_CNY"):
    """获取新浪财经外汇接口汇率（返回 CNY 单位）
    currency_pair: 'HKD_CNY' 或 'USD_CNY'
    返回 float，失败返回 None
    缓存 60 秒内有效
    """
    now = time.time()
    if now - _exchange_rate_cache["ts"] < 60:
        cached = _exchange_rate_cache.get(currency_pair)
        if cached:
            return cached

    sina_code = "fx_shkdcnh" if currency_pair == "HKD_CNY" else "fx_susdcnh"
    url = f"https://hq.sinajs.cn/list={sina_code}"
    headers = {
        "Referer": "https://finance.sina.com.cn",
        "User-Agent": "Mozilla/5.0"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        resp.encoding = "utf-8"
        text = resp.text
        # 格式: var hq_str_fx_susdcnh="04:59:51,6.778100,...,离岸人民币（香港）,...";
        #       var hq_str_fx_shkdcnh="06:59:43,0.8646779075,...,港元兑离岸人民币,...";
        match = re.search(r'"(.*?)"', text)
        if not match:
            return None
        parts = match.group(1).split(",")
        for p in parts:
            p = p.strip()
            if not p:
                continue
            try:
                val = float(p)
                if 0.5 < val < 10.0:  # HKD/CNY ~0.86, USD/CNY ~7.25
                    _exchange_rate_cache[currency_pair] = round(val, 4)
                    _exchange_rate_cache["ts"] = now
                    return _exchange_rate_cache[currency_pair]
            except ValueError:
                continue
    except Exception as e:
        print(f"获取 {currency_pair} 汇率失败: {e}")
    return None


# ========== A 股行情 ==========

def get_stock_price_sina(stock_code):
    """
    新浪财经接口获取股票实时价格
    stock_code: 如 600519(A 股), 00700(港股), H02318(港股带H前缀), AAPL(美股)
    返回: {code, name, price, change, change_pct, market, currency}
    """
    code = stock_code.strip()
    market = detect_market_type(code)

    if market == "A":
        return _get_a_share_price(code)
    elif market == "HK":
        # 去掉 H 前缀再请求
        hk_code = code[1:] if code.upper().startswith("H") else code
        return _get_hk_price(hk_code)
    else:
        # 去掉 US/NASDAQ/NYSE 前缀
        us_code = re.sub(r'^(US|NASDAQ|NYSE)\s*', '', code, flags=re.IGNORECASE).strip()
        return _get_us_price(us_code)


def _get_a_share_price(code):
    """获取 A 股价格"""
    if code.startswith("6") or code.startswith("9"):
        prefix = "sh"
    elif code.startswith("0") or code.startswith("3"):
        prefix = "sz"
    else:
        prefix = "sh"

    url = f"https://hq.sinajs.cn/list={prefix}{code}"
    headers = {
        "Referer": "https://finance.sina.com.cn",
        "User-Agent": "Mozilla/5.0"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        resp.encoding = "gbk"
        text = resp.text
        parts = text.split('"')[1].split(",")
        if len(parts) < 4:
            return None
        name = parts[0]
        prev_close = float(parts[2])
        current = float(parts[3])
        # 未开盘/停牌时当前价为 0，用昨收价兜底，避免 0 值落库
        if current <= 0 and prev_close > 0:
            current = prev_close
        change = current - prev_close
        change_pct = (change / prev_close * 100) if prev_close > 0 else 0

        return {
            "code": code,
            "name": name,
            "price": round(current, 2),
            "change": round(change, 2),
            "change_pct": round(change_pct, 2),
            "market": "A",
            "currency": "CNY"
        }
    except Exception as e:
        print(f"A 股获取 {code} 行情失败: {e}")
        return None


# ========== 港股行情 ==========

def _get_hk_price(code):
    """获取港股价格"""
    url = f"https://hq.sinajs.cn/list=rt_hk{code}"
    headers = {
        "Referer": "https://finance.sina.com.cn",
        "User-Agent": "Mozilla/5.0"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        resp.encoding = "gbk"
        text = resp.text
        parts = text.split('"')[1].split(",")
        if len(parts) < 10:
            return None
        # 格式: TENCENT,腾讯控股,488.800,484.000,488.800,458.000,461.600,-22.400,-4.628,...
        #       [0]      [1]          [2]      [3]       [4]      [5]       [6]      [7]     [8]
        name = parts[1]  # 中文名在 index 1
        prev_close = float(parts[3])
        current = float(parts[6])  # parts[6] 是最新价/收盘价，parts[2] 是今开价
        # 未开盘/停牌时当前价为 0，用昨收价兜底，避免 0 值落库
        if current <= 0 and prev_close > 0:
            current = prev_close
        change = float(parts[7]) if parts[7] else 0
        change_pct = float(parts[8]) if parts[8] else 0

        return {
            "code": code,
            "name": name,
            "price": round(current, 2),
            "change": round(change, 2),
            "change_pct": round(change_pct, 2),
            "market": "HK",
            "currency": "HKD"
        }
    except Exception as e:
        print(f"港股获取 {code} 行情失败: {e}")
        return None


# ========== 美股行情 ==========

def _get_us_price(code):
    """获取美股价格"""
    # 美股统一用 gb_ 前缀
    url = f"https://hq.sinajs.cn/list=gb_{code.lower()}"
    headers = {
        "Referer": "https://finance.sina.com.cn",
        "User-Agent": "Mozilla/5.0"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        resp.encoding = "gbk"
        text = resp.text
        parts = text.split('"')[1].split(",")
        if len(parts) < 10:
            return None
        # 格式: 苹果,333.7400,0.14,2026-07-18 09:30:06,0.4800,331.9800,...
        #       [0]    [1]        [2]   [3]                  [4]      [5]
        name = parts[0]
        current = float(parts[1])
        change = float(parts[2])
        prev_close = float(parts[5]) if parts[5] else current - change
        change_pct = (change / prev_close * 100) if prev_close > 0 else 0

        return {
            "code": code.upper(),
            "name": name,
            "price": round(current, 2),
            "change": round(change, 2),
            "change_pct": round(change_pct, 2),
            "market": "US",
            "currency": "USD"
        }
    except Exception as e:
        print(f"美股获取 {code} 行情失败: {e}")
        return None


# ========== 批量更新 ==========

def batch_update_prices(holdings):
    """
    批量更新持仓价格（并行请求，控制并发数 5-8）
    holdings: 持仓列表，每项需含 id, stock_code
    返回: 更新成功数量
    """
    from database import update_holding

    success = 0

    def fetch_one(h):
        code = h["stock_code"]
        result = get_stock_price_sina(code)
        if result:
            update_holding(h["id"], current_price=result["price"])
            return True
        return False

    # 并发数：上限 8，持仓数不足时用实际数量
    max_workers = min(8, len(holdings)) if holdings else 4
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetch_one, h): h for h in holdings}
        for future in as_completed(futures):
            if future.result():
                success += 1

    return success


def batch_update_watchlist_prices(watchlist_items):
    """
    批量更新关注列表的 current_price（并行请求，控制并发数 5-8）
    watchlist_items: 关注列表项，每项需含 id, stock_code
    返回: 更新成功数量
    """
    from database import update_watchlist

    success = 0

    def fetch_one(w):
        code = w["stock_code"]
        result = get_stock_price_sina(code)
        if result:
            div = get_dividend_yield(code, current_price=result["price"])
            update_watchlist(
                w["id"],
                current_price=result["price"],
                dividend_yield=(div["dividend_yield"] if div else None)
            )
            return True
        return False

    max_workers = min(8, len(watchlist_items)) if watchlist_items else 4
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(fetch_one, w): w for w in watchlist_items}
        for future in as_completed(futures):
            if future.result():
                success += 1

    return success


def search_stock(keyword):
    """
    搜索股票（腾讯 smartbox 接口，支持 代码/名称/拼音 双向匹配）
    返回: [ {code, name, market, currency}, ... ]
    """
    keyword = keyword.strip()
    if not keyword:
        return []
    url = "https://smartbox.gtimg.cn/s3/?v=2&q=" + urllib.parse.quote(keyword) + "&t=all"
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        # smartbox 返回的是字面 \uXXXX 转义序列（ASCII 文本），需 unicode_escape 解码成中文
        text = resp.text
        try:
            import codecs
            text = codecs.decode(text, 'unicode_escape')
        except (UnicodeDecodeError, UnicodeError):
            pass
        text = text.strip()
        if not text.startswith('v_hint="'):
            return []
        payload = text[len('v_hint="'):].rstrip('";')
        if not payload or payload == "N":
            return []
        results = []
        for item in payload.split("^"):
            parts = item.split("~")
            if len(parts) < 5:
                continue
            prefix, code, name = parts[0], parts[1], parts[2]
            if not code or not name:
                continue
            if prefix in ("sh", "sz"):
                market = "A"
                currency = "CNY"
            elif prefix == "hk":
                market = "HK"
                currency = "HKD"
            elif prefix == "us":
                market = "US"
                currency = "USD"
                # 去掉交易所后缀（.oq/.n/.ps 等）
                code = re.sub(r'\.(oq|n|ps|as|k)\s*$', '', code, flags=re.IGNORECASE).upper()
            else:
                continue
            results.append({
                "code": code,
                "name": name,
                "market": market,
                "currency": currency,
            })
        return results
    except Exception as e:
        print(f"搜索 {keyword} 失败: {e}")
        return []


# ========== 历史价格回溯（腾讯 K 线） ==========

# 腾讯 K 线请求符号缓存（避免重复尝试美股后缀）
_tencent_symbol_cache = {}


def _to_tencent_symbol(stock_code):
    """将内部代码转换为腾讯 K 线接口的 symbol
    返回 str 或 None；美股会尝试 .OQ / .N 两个后缀并缓存成功值
    """
    code = stock_code.strip()
    market = detect_market_type(code)

    if market == "A":
        prefix = "sh" if code.startswith(("6", "9")) else "sz"
        return f"{prefix}{code}"

    if market == "HK":
        hk = code[1:] if code.upper().startswith("H") else code
        return f"hk{hk}"

    # 美股：需带交易所后缀（.OQ=纳斯达克, .N=纽交所）
    us = re.sub(r'^(US|NASDAQ|NYSE)\s*', '', code, flags=re.IGNORECASE).strip()
    cache_key = code.upper()
    if cache_key in _tencent_symbol_cache:
        return _tencent_symbol_cache[cache_key]

    candidates = [f"us{us}.OQ", f"us{us}.N"]
    for sym in candidates:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,5,bfq"
        try:
            resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
            data = resp.json().get("data", {}).get(sym, {})
            days = data.get("day") or data.get("bfqday") or data.get("qfqday")
            # 有效的后缀应返回多条历史记录；错误的后缀常返回 1 行占位数据，须过滤
            if days and len(days) >= 2:
                _tencent_symbol_cache[cache_key] = sym
                return sym
        except Exception:
            continue
    return None


def get_stock_history_price(stock_code, date_str):
    """回溯指定日期（含）之前最近一个交易日的收盘价

    stock_code: 股票代码（与实时行情同格式）
    date_str:   日期，格式 'YYYY-MM-DD'
    返回: {"price": float, "date": "YYYY-MM-DD", "market": str} 或 None
    价格口径：不复权（bfq），即该交易日真实成交价。
    若目标日期是周末/节假日，自动取之前最近一个交易日。
    """
    symbol = _to_tencent_symbol(stock_code)
    if not symbol:
        return None

    # 向前多拉取一些交易日，确保覆盖节假日/周末
    try:
        target = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return None
    start = (target - timedelta(days=45)).strftime("%Y-%m-%d")

    url = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
           f"param={symbol},day,{start},{date_str},60,bfq")
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        data = resp.json().get("data", {}).get(symbol, {})
        days = data.get("day") or data.get("bfqday") or data.get("qfqday")
        if not days:
            return None
        # 每行: [date, open, close, high, low, volume]
        # 找 <= 目标日期的最晚一天
        picked = None
        for row in days:
            if row and row[0] <= date_str:
                picked = row
        if not picked or len(picked) < 3:
            return None
        try:
            price = float(picked[2])
        except (ValueError, TypeError):
            return None
        return {
            "price": round(price, 3),
            "date": picked[0],
            "market": detect_market_type(stock_code),
        }
    except Exception as e:
        print(f"历史价获取 {stock_code}@{date_str} 失败: {e}")
        return None


# ========== 股息率计算（腾讯 K 线除权息元数据） ==========

# 各市场分红描述格式：
#   A股:  10派X元
#   港股: 末期息X港元; 中期息X港元; 特别股息X港元
#   港股: 末期息X美元 / 中期息X美元 （如名创优品，美元计价）
#   港股: 末期息X人民币;相当于Y港元
#   美股: 每股分配X美元
# 每个模式返回 (regex, divisor, currency)

_DIV_RE_PATTERNS = [
    # A股：10派X元 → 每股 X/10 元(CNY)
    (re.compile(r'10派([\d.]+)元'), 10.0, 'CNY'),
    # 美股：每股分配X美元
    (re.compile(r'每股分配([\d.]+)美元'), 1.0, 'USD'),
    # 港股：末期息/中期息/特别股息 X港元
    (re.compile(r'(?:末期息|中期息|特别股息|中期股息|末期股息)[^\d]*([\d.]+)港元'), 1.0, 'HKD'),
    # 港股：末期息/中期息/特别股息 X美元 （美元计价）
    (re.compile(r'(?:末期息|中期息|特别股息|中期股息|末期股息)[^\d]*([\d.]+)美元'), 1.0, 'USD'),
    # 港股：末期息X人民币;相当于Y港元 → 优先取港元值
    (re.compile(r'相当于([\d.]+)港元'), 1.0, 'HKD'),
    # 港股：只标人民币（无港元折算）
    (re.compile(r'(?:末期息|中期息|特别股息)[^\d]*([\d.]+)人民币'), 1.0, 'CNY'),
]


def _parse_dividend_amount(fh_content):
    """从单个除权息描述中解析每股分红金额及币种。
    返回 (amount, currency)，无法解析返回 None。
    """
    for pattern, divisor, currency in _DIV_RE_PATTERNS:
        m = pattern.search(fh_content)
        if m:
            try:
                return float(m.group(1)) / divisor, currency
            except (ValueError, TypeError):
                continue
    return None


def _to_hkd(value_cny):
    """人民币 → 港币（用于港股按人民币计息的分红换算）"""
    hkd_cny = get_exchange_rate("HKD_CNY")
    return (value_cny / hkd_cny) if (hkd_cny and value_cny is not None) else value_cny


def _to_market_currency(amount, currency, market):
    """将分红金额统一折算为市场币种（A→CNY, HK→HKD, US→USD）"""
    target = {"A": "CNY", "HK": "HKD", "US": "USD"}.get(market, "CNY")
    if currency == target:
        return amount
    if currency == "USD" and target == "HKD":
        # USD→HKD：7.8 附近，用汇率精确换算
        usd_cny = get_exchange_rate("USD_CNY")
        hkd_cny = get_exchange_rate("HKD_CNY")
        if usd_cny and hkd_cny:
            return amount * (usd_cny / hkd_cny)
        return amount * 7.8
    if currency == "CNY" and target == "HKD":
        converted = _to_hkd(amount)
        return converted if converted is not None else amount
    # 其它组合：港股美元计息等
    return amount


# 每股分红缓存（避免高频请求），key=(symbol), 60 分钟有效
_dividend_cache = {}
_DIV_CACHE_TTL = 3600


def get_dividend_yield(stock_code, current_price=None):
    """计算年度股息率（%）。

    从腾讯 K 线接口近 12 个月除权息元数据中提取所有每股分红并求和，
    再除以当前价格。返回 {"dividend_yield": float|None, "dividend_per_share": float,
    "currency": str, "market": str}。
    """
    symbol = _to_tencent_symbol(stock_code)
    if not symbol:
        return None
    market = detect_market_type(stock_code)

    now_ts = time.time()
    cached = _dividend_cache.get(symbol)
    if cached and now_ts - cached["ts"] < _DIV_CACHE_TTL:
        return cached["result"]

    # 拉取近一年（14 个月缓冲）K 线，bfq 不含复权（保留原始除权息元数据）
    today = datetime.now()
    start = (today - timedelta(days=420)).strftime("%Y-%m-%d")
    end = today.strftime("%Y-%m-%d")
    url = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
           f"param={symbol},day,{start},{end},400,bfq")

    result = None
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        data = resp.json().get("data", {}).get(symbol, {})
        days = data.get("day") or data.get("bfqday") or data.get("qfqday")
        dps = 0.0
        count = 0
        cutoff = (today - timedelta(days=365)).strftime("%Y-%m-%d")
        for row in days:
            if len(row) > 6 and isinstance(row[6], dict):
                fh = row[6].get("FHcontent") or ""
                if fh:
                    parsed = _parse_dividend_amount(fh)
                    if parsed is not None and row[0] >= cutoff:
                        amt, currency = parsed
                        # 统一折算为市场币种后再累加
                        dps += _to_market_currency(amt, currency, market)
                        count += 1
        if count > 0:
            price = current_price
            if price is None and days:
                try:
                    price = float(days[-1][2])
                except (ValueError, IndexError):
                    price = None
            yield_pct = (dps / price * 100) if price else None
            result = {
                "dividend_yield": round(yield_pct, 2) if yield_pct is not None else None,
                "dividend_per_share": round(dps, 4),
                "dividends_count": count,
                "market": market,
                "currency": _market_currency_local(market),
            }
    except Exception as e:
        print(f"股息率获取 {stock_code} 失败: {e}")

    _dividend_cache[symbol] = {"ts": now_ts, "result": result}
    return result


def _market_currency_local(market):
    return {"A": "CNY", "HK": "HKD", "US": "USD"}.get(market, "CNY")


if __name__ == "__main__":
    # 测试
    print("A 股:", get_stock_price_sina("600519"))
    print("港股:", get_stock_price_sina("00700"))
    print("美股:", get_stock_price_sina("AAPL"))
    print("汇率 HKD/CNY:", get_exchange_rate("HKD_CNY"))
    print("汇率 USD/CNY:", get_exchange_rate("USD_CNY"))
    print("历史价 A:", get_stock_history_price("600519", "2026-01-06"))
    print("历史价 HK:", get_stock_history_price("H00700", "2026-01-05"))
    print("历史价 US:", get_stock_history_price("AAPL", "2026-01-06"))
    print("股息率 A 茅台:", get_dividend_yield("600519"))
    print("股息率 A 青岛啤酒:", get_dividend_yield("600600"))
    print("股息率 HK 腾讯:", get_dividend_yield("00700"))
    print("股息率 US 苹果:", get_dividend_yield("AAPL"))
    print("股息率 US 债券ETF:", get_dividend_yield("TLT"))
