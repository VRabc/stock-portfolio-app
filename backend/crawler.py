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

from precision import r_price, r_money, r_pct, r_fx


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
                    _exchange_rate_cache[currency_pair] = r_fx(val)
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
            "price": r_price(current),
            "change": r_price(change),
            "change_pct": r_pct(change_pct),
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
            "price": r_price(current),
            "change": r_price(change),
            "change_pct": r_pct(change_pct),
            "market": "HK",
            "currency": "HKD"
        }
    except Exception as e:
        print(f"港股获取 {code} 行情失败: {e}")
        return None


# 港股每手股数缓存（因股而异，1 小时内复用）
_hk_lot_cache = {}


def get_hk_lot_size(code):
    """获取港股每手股数（腾讯行情接口第 61 个字段）

    code: 港股代码（如 00700 / H00700）
    返回 int（每手股数），失败返回 None

    说明：港股「每手股数」由发行人自行设定，各股不同
    （腾讯 100 / 汇丰 400 / 恒基 1000 / 中国移动 500），
    必须实时取数，不能统一按 100 计算，否则加仓数量与券商口径不符。
    """
    digits = re.sub(r'\D', '', str(code))
    if not digits:
        return None
    key = digits.zfill(5)

    cached = _hk_lot_cache.get(key)
    if cached and time.time() - cached["ts"] < 3600:
        return cached["value"]

    url = f"https://qt.gtimg.cn/q=hk{key}"
    headers = {
        "Referer": "https://finance.qq.com",
        "User-Agent": "Mozilla/5.0"
    }
    try:
        resp = requests.get(url, headers=headers, timeout=5)
        resp.encoding = "gbk"
        text = resp.text
        if '"' not in text:
            return None
        parts = text.split('"')[1].split("~")
        # 第 61 个字段（索引 60）= 每手股数
        if len(parts) >= 61:
            raw = parts[60].strip()
            if raw.isdigit() and int(raw) > 0:
                lot = int(raw)
                _hk_lot_cache[key] = {"ts": time.time(), "value": lot}
                return lot
    except Exception as e:
        print(f"港股每手股数获取 {code} 失败: {e}")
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
            "price": r_price(current),
            "change": r_price(change),
            "change_pct": r_pct(change_pct),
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
            "price": r_price(price),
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
                "dividend_yield": r_pct(yield_pct) if yield_pct is not None else None,
                "dividend_per_share": r_money(dps),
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


# ==================== 标的跟踪模块采集 ====================
# 以下函数服务于「标的跟踪」模块，均为公开行情接口。
# 约定：采集层只负责取数，绝不做指标计算与评分（分析在 tracker.py）。
#
# 数据源选择依据（2026-09-18 实测）：
#   估值快照 —— 腾讯行情：A股/港股/美股均提供 PE，一次请求取全价格/市值/52周高低
#   估值历史 —— 东财数据中心：A 股 5 年日频 PE/PB/PS 序列，用于算真实历史分位
#   资金流向 —— 新浪财经：A 股 120 日主力净额（东财 push2 域在本环境不可达）
#   前复权K线 —— 腾讯 K 线：三个市场均可用（美股须带 .OQ / .N 后缀）

_QUOTE_EXT_CACHE = {}
_VAL_HIST_CACHE = {}
_FLOW_CACHE = {}
_TENCENT_KLINE_CACHE = {}

# 腾讯行情字段索引表
# 注意：港美股在索引 46 位置放的是英文名，导致其后字段整体后移一位。
# PB 在港美股该位置并非市净率（语义未确认），一律不取，返回 None 而不猜测。
_TX_FIELDS = {
    "A":  {"pe": 39, "pb": 46, "cap": 45, "turnover": 38, "high52": 47, "low52": 48, "vol_ratio": 49},
    "HK": {"pe": 39, "pb": None, "cap": 45, "turnover": None, "high52": 48, "low52": 49, "vol_ratio": 50},
    "US": {"pe": 39, "pb": None, "cap": 45, "turnover": 38, "high52": 48, "low52": 49, "vol_ratio": 50},
}


def _quote_symbol(code):
    """内部代码 -> 腾讯行情 symbol（如 sh600519 / hk00700 / usAAPL）"""
    market = detect_market_type(code)
    if market == "A":
        return ("sh" if code.startswith(("6", "9")) else "sz") + code
    if market == "HK":
        return "hk" + re.sub(r'\D', '', code).zfill(5)
    us = re.sub(r'^(US|NASDAQ|NYSE)\s*', '', code, flags=re.IGNORECASE).strip().upper()
    return "us" + us


def get_quote_extended(code):
    """估值与交易维度快照（腾讯行情，一次请求取全）

    返回 dict：name / price / pe_ttm / pb / turnover_rate / market_cap
               / high_52w / low_52w / volume_ratio

    可得性（实测）：
      - PE(39)、市值(45)、52 周高低：A 股 / 港股 / 美股均可用
      - PB(46)：仅 A 股可用；港美股该位置语义不同，返回 None（不猜测）
      - 换手率(38)：港股恒为 0，按缺失处理
      - 市值单位为「标的所在市场的本币亿元」
    缓存 4 小时。
    """
    key = code.upper()
    cached = _QUOTE_EXT_CACHE.get(key)
    if cached and time.time() - cached["ts"] < 14400:
        return cached["value"]

    market = detect_market_type(code)
    idx = _TX_FIELDS.get(market, _TX_FIELDS["A"])
    url = "https://qt.gtimg.cn/q=%s" % _quote_symbol(code)
    out = None
    try:
        resp = requests.get(url, headers={
            "Referer": "https://finance.qq.com",
            "User-Agent": "Mozilla/5.0",
        }, timeout=6)
        resp.encoding = "gbk"
        parts = resp.text.split('"')[1].split("~") if '"' in resp.text else []

        def pick(i, scale=1.0):
            """取字段并转数值；空串 / '-' / 0 一律视为缺失，返回 None"""
            if i is None or i >= len(parts):
                return None
            raw = (parts[i] or "").strip()
            if raw in ("", "-", "0", "0.00", "0.000"):
                return None
            try:
                return float(raw) / scale
            except ValueError:
                return None

        if len(parts) > 40:
            cap_yi = pick(idx["cap"])
            price = pick(3)
            prev_close = pick(4)        # 昨收：索引 4，各市场一致
            change_pct = None
            if price is not None and prev_close:
                change_pct = (price - prev_close) / prev_close * 100.0
            out = {
                "name": parts[1],
                "price": r_price(price),
                "change_pct": r_pct(change_pct),
                "pe_ttm": r_pct(pick(idx["pe"])),
                "pb": r_pct(pick(idx["pb"])),
                "turnover_rate": r_pct(pick(idx["turnover"])),
                # 接口返回单位为「亿元」，统一转为元存储
                "market_cap": r_money(cap_yi * 1e8) if cap_yi else None,
                "high_52w": r_price(pick(idx["high52"])),
                "low_52w": r_price(pick(idx["low52"])),
                "volume_ratio": r_pct(pick(idx["vol_ratio"])),
            }
    except Exception as e:
        print(f"腾讯估值快照 {code} 获取失败: {e}")
        return None

    if out:
        _QUOTE_EXT_CACHE[key] = {"ts": time.time(), "value": out}
    return out


def get_valuation_history(code, years=5):
    """A 股历史估值序列（东方财富数据中心，日频，用于算真实历史分位）

    返回按日期正序的 list：[{"date","close","pe_ttm","pb","ps"}]
    仅支持 A 股；港股/美股该接口不覆盖，返回 None（调用方须降级）。
    缓存 4 小时。
    """
    if detect_market_type(code) != "A":
        return None
    cached = _VAL_HIST_CACHE.get(code)
    if cached and time.time() - cached["ts"] < 14400:
        return cached["value"]

    start = (datetime.now() - timedelta(days=int(years * 365.25) + 10)).strftime("%Y-%m-%d")
    base = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
            "?reportName=RPT_VALUEANALYSIS_DET"
            "&columns=SECURITY_CODE,TRADE_DATE,CLOSE_PRICE,PE_TTM,PB_MRQ,PS_TTM"
            "&filter=(SECURITY_CODE%3D%22{code}%22)(TRADE_DATE%3E%3D%27{start}%27)"
            "&pageSize=500&sortColumns=TRADE_DATE&sortTypes=-1&pageNumber={page}")
    rows = []
    try:
        for page in range(1, 8):
            resp = requests.get(base.format(code=code, start=start, page=page), headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://data.eastmoney.com/",
            }, timeout=12)
            result = (resp.json() or {}).get("result") or {}
            data = result.get("data") or []
            if not data:
                break
            rows.extend(data)
            if page >= int(result.get("pages") or 1):
                break
    except Exception as e:
        print(f"东财估值历史 {code} 获取失败: {e}")
        return None

    out = []
    for r in rows:
        try:
            out.append({
                "date": (r.get("TRADE_DATE") or "")[:10],
                "close": r_price(r.get("CLOSE_PRICE")),
                "pe_ttm": r_pct(r.get("PE_TTM")),
                "pb": r_pct(r.get("PB_MRQ")),
                "ps": r_pct(r.get("PS_TTM")),
            })
        except Exception:
            continue
    out.reverse()
    if out:
        _VAL_HIST_CACHE[code] = {"ts": time.time(), "value": out}
    return out or None


def get_fund_flow(code, days=120):
    """个股资金流向（新浪财经，日频，最多 120 个交易日）

    返回按日期正序的 list，金额单位：元
      [{"date","close","change_pct","turnover","main_net","main_ratio",
        "net_amount","net_ratio"}]
      main_net   —— 主力（超大单）净额，r0_net
      net_amount —— 全部资金净流入额，netamount
    仅支持 A 股；港股/美股该接口返回空，此时返回 None。缓存 10 分钟。
    """
    if detect_market_type(code) != "A":
        return None
    cached = _FLOW_CACHE.get(code)
    if cached and time.time() - cached["ts"] < 600:
        return cached["value"]

    url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "MoneyFlow.ssl_qsfx_zjlrqs?page=1&num=%d&sort=opendate&asc=0&daima=%s"
           % (days, _quote_symbol(code)))
    out = []
    try:
        resp = requests.get(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://finance.sina.com.cn",
        }, timeout=10)
        rows = resp.json() or []
        for r in rows:
            try:
                out.append({
                    "date": r.get("opendate"),
                    "close": r_price(float(r.get("trade"))),
                    "change_pct": r_pct(float(r.get("changeratio", 0)) * 100),
                    "turnover": r_pct(float(r.get("turnover", 0))),
                    "main_net": r_money(float(r.get("r0_net", 0))),
                    "main_ratio": r_pct(float(r.get("r0_ratio", 0)) * 100),
                    "net_amount": r_money(float(r.get("netamount", 0))),
                    "net_ratio": r_pct(float(r.get("ratioamount", 0)) * 100),
                })
            except (TypeError, ValueError):
                continue
    except Exception as e:
        print(f"新浪资金流 {code} 获取失败: {e}")
        return None

    out.reverse()   # 接口按日期倒序返回，转正序以便累计
    if out:
        _FLOW_CACHE[code] = {"ts": time.time(), "value": out}
    return out or None


def get_kline(code, days=250):
    """前复权日 K 线（腾讯）

    返回按日期正序的 list：[{"date","open","close","high","low","volume"}]
    实测 A 股 / 港股 / 美股均可用（美股须带 .OQ / .N 后缀，由 _to_tencent_symbol 处理）。
    调用方仍须检测长度：数据不足时无法计算中长期均线，应降级。缓存 1 小时。
    """
    key = "%s:%d" % (code.upper(), days)
    cached = _TENCENT_KLINE_CACHE.get(key)
    if cached and time.time() - cached["ts"] < 3600:
        return cached["value"]

    sym = _to_tencent_symbol(code)
    if not sym:
        return None
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq" % (sym, days)
    out = []
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        d = (resp.json() or {}).get("data", {}).get(sym, {})
        bars = d.get("qfqday") or d.get("day") or []
        for b in bars:
            if len(b) < 6:
                continue
            try:
                out.append({
                    "date": b[0],
                    "open": r_price(float(b[1])),
                    "close": r_price(float(b[2])),
                    "high": r_price(float(b[3])),
                    "low": r_price(float(b[4])),
                    "volume": r_money(float(b[5])),
                })
            except (TypeError, ValueError):
                continue
    except Exception as e:
        print(f"腾讯K线 {code} 获取失败: {e}")
        return None

    if out:
        _TENCENT_KLINE_CACHE[key] = {"ts": time.time(), "value": out}
    return out or None


# ==================== 标的跟踪模块：P1 采集层 ====================
#
# 三个采集函数，供「标的跟踪」P1 的信息聚合与事件能力使用：
#   get_announcements(code, limit)  公告事件流（A 股 / 港股）
#   get_financials(code, periods)   财报主要指标（仅 A 股）
#   get_index_kline(market, days)   基准指数日线（用于 Beta / 相对强弱）
#
# 可得性（2026-09-20 实测）：
#   - 公告：A 股 ✅ / 港股 ✅（繁体标题，多为披露类）/ 美股 ❌ 接口返回空 → 返回 None
#   - 财报：仅 A 股 ✅（东财 F10 主要指标，SECUCODE 形如 600519.SH）；港股/美股无数据
#   - 指数：sh000300 / hkHSI / us.INX 均稳定；usIXIC 实测仅 1 根 → 美股基准用 .INX
#
# 缺失时一律返回 None，由 tracker 层按「缺失维度归一化」处理，不做任何猜测补值。

_ANN_CACHE = {}
_FIN_CACHE = {}
_INDEX_KLINE_CACHE = {}

_ANN_TTL = 1800         # 公告 30 分钟
_FIN_TTL = 43200        # 财报 12 小时
_INDEX_TTL = 7200       # 指数日线 2 小时

# 市场 -> (腾讯指数 symbol, 中文名)
BENCHMARK_INDEX = {
    "A":  ("sh000300", "沪深300"),
    "HK": ("hkHSI", "恒生指数"),
    "US": ("us.INX", "标普500"),
}


def _em_secucode(code):
    """内部代码 -> 东财 F10 的 SECUCODE（仅 A 股有意义，如 600519.SH）

    非 A 股返回 None（该接口对港美股无数据，直接短路避免无谓请求）。
    """
    code = (code or "").strip().upper()
    if not (code.isdigit() and len(code) == 6):
        return None
    if code.startswith(("6", "9")):
        return code + ".SH"
    if code.startswith(("4", "8")):
        return code + ".BJ"
    return code + ".SZ"


def _em_ann_param(code):
    """内部代码 -> 东财公告接口的 (ann_type, stock_list)"""
    market = detect_market_type(code)
    if market == "A":
        return "A", code
    if market == "HK":
        return "H", re.sub(r'\D', '', code).zfill(5)
    return "US", re.sub(r'^(US|NASDAQ|NYSE)\s*', '', code, flags=re.IGNORECASE).strip().upper()


def get_announcements(code, limit=30):
    """个股公告事件流（东财，A 股 / 港股）

    返回按日期倒序的 list：
      [{"date","title","types":[...],"type":"主分类","art_code","url"}]
    美股返回 None（东财无覆盖，不猜测）。缓存 30 分钟。
    """
    key = "%s:%d" % (code.upper(), limit)
    cached = _ANN_CACHE.get(key)
    if cached and time.time() - cached["ts"] < _ANN_TTL:
        return cached["value"]

    ann_type, stock_list = _em_ann_param(code)
    if ann_type == "US":
        return None

    url = ("https://np-anotice-stock.eastmoney.com/api/security/ann"
           "?sr=-1&page_size=%d&page_index=1&ann_type=%s&client_source=web"
           "&stock_list=%s&f_node=0&s_node=0" % (limit, ann_type, stock_list))
    out = []
    try:
        resp = requests.get(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://data.eastmoney.com/",
        }, timeout=10)
        lst = ((resp.json() or {}).get("data") or {}).get("list") or []
        for it in lst:
            types = [c.get("column_name") for c in (it.get("columns") or [])
                     if c.get("column_name")]
            notice = (it.get("notice_date") or "")[:10]
            title = (it.get("title") or "").strip()
            if not notice or not title:
                continue
            art = it.get("art_code") or ""
            out.append({
                "date": notice,
                "title": title,
                "types": types,
                "type": types[0] if types else "其他",
                "art_code": art,
                "url": ("https://data.eastmoney.com/notices/detail/%s/%s.html"
                        % (stock_list, art)) if art else "",
            })
    except Exception as e:
        print(f"东财公告 {code} 获取失败: {e}")
        return None

    if out:
        _ANN_CACHE[key] = {"ts": time.time(), "value": out}
    return out or None


def get_financials(code, periods=8):
    """财报主要指标（东财 F10，仅 A 股）

    返回 {"available","market","periods":[...],"latest":{...}}
    periods 按报告期倒序（新 -> 旧），每期字段：
      report_date / report_name / report_type / notice_date
      revenue        营业总收入（元）
      revenue_yoy    营收同比（%）
      profit         归母净利润（元）
      profit_yoy     净利同比（%）
      q_revenue_yoy  单季度营收同比（%）—— 消除累计口径的季节性失真，判断拐点用这个
      q_profit_yoy   单季度净利同比（%）
      gross_margin   毛利率（%）
      roe            加权 ROE（%）
      roe_yoy        ROE 同比变化（百分点）
      debt_ratio     资产负债率（%）
      ocf            经营活动现金流净额（元）
      eps / bps      每股收益 / 每股净资产（元）
      total_assets / liability  总资产 / 总负债（元）

    港股 / 美股该接口无数据 -> 返回 None。缓存 12 小时。
    """
    sec = _em_secucode(code)
    if not sec:
        return None

    cached = _FIN_CACHE.get(sec)
    if cached and time.time() - cached["ts"] < _FIN_TTL:
        return cached["value"]

    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
           "?reportName=RPT_F10_FINANCE_MAINFINADATA&columns=ALL"
           "&filter=(SECUCODE%%3D%%22%s%%22)&pageNumber=1&pageSize=%d"
           "&sortTypes=-1&sortColumns=REPORT_DATE&source=HSF10&client=PC"
           % (sec, periods))

    def _num(v):
        try:
            if v is None:
                return None
            return float(v)
        except (TypeError, ValueError):
            return None

    rows = []
    try:
        resp = requests.get(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://emweb.securities.eastmoney.com/",
        }, timeout=12)
        rows = ((resp.json() or {}).get("result") or {}).get("data") or []
    except Exception as e:
        print(f"东财财报 {code} 获取失败: {e}")
        return None

    out = []
    for r in rows:
        rd = (r.get("REPORT_DATE") or "")[:10]
        if not rd:
            continue
        out.append({
            "report_date": rd,
            "report_name": r.get("REPORT_DATE_NAME") or "",
            "report_type": r.get("REPORT_TYPE") or "",
            "notice_date": (r.get("NOTICE_DATE") or "")[:10],
            "revenue": _num(r.get("OPERATE_INCOME_PK") or r.get("TOTAL_OPERATE_INCOME")),
            "revenue_yoy": _num(r.get("TOTALOPERATEREVETZ")),
            "profit": _num(r.get("PARENTNETPROFIT")),
            "profit_yoy": _num(r.get("PARENTNETPROFITTZ")),
            "q_revenue_yoy": _num(r.get("DJD_TOI_YOY")),
            "q_profit_yoy": _num(r.get("DJD_DPNP_YOY")),
            "gross_margin": _num(r.get("XSMLL")),
            "roe": _num(r.get("ROEJQ")),
            "roe_yoy": _num(r.get("ROEJQTZ")),
            "debt_ratio": _num(r.get("ZCFZL")),
            "ocf": _num(r.get("NETCASH_OPERATE_PK")),
            "eps": _num(r.get("EPSJB")),
            "bps": _num(r.get("BPS")),
            "total_assets": _num(r.get("TOTAL_ASSETS_PK")),
            "liability": _num(r.get("LIABILITY")),
        })

    if not out:
        return None

    value = {"available": True, "market": "A", "periods": out, "latest": out[0]}
    _FIN_CACHE[sec] = {"ts": time.time(), "value": value}
    return value


def get_index_kline(market, days=250):
    """基准指数日线（腾讯），结构与 get_kline 一致（按日期正序）

    market: "A" / "HK" / "US"。失败返回 None。缓存 2 小时。
    """
    info = BENCHMARK_INDEX.get(market)
    if not info:
        return None
    sym = info[0]
    key = "%s:%d" % (sym, days)
    cached = _INDEX_KLINE_CACHE.get(key)
    if cached and time.time() - cached["ts"] < _INDEX_TTL:
        return cached["value"]

    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq" % (sym, days)
    out = []
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        d = (resp.json() or {}).get("data", {}).get(sym, {})
        bars = d.get("qfqday") or d.get("day") or []
        for b in bars:
            if len(b) < 6:
                continue
            try:
                out.append({
                    "date": b[0],
                    "open": r_price(float(b[1])),
                    "close": r_price(float(b[2])),
                    "high": r_price(float(b[3])),
                    "low": r_price(float(b[4])),
                    "volume": r_money(float(b[5])),
                })
            except (TypeError, ValueError):
                continue
    except Exception as e:
        print(f"腾讯指数K线 {sym} 获取失败: {e}")
        return None

    if out:
        _INDEX_KLINE_CACHE[key] = {"ts": time.time(), "value": out}
    return out or None


def get_benchmark_name(market):
    """市场 -> 基准指数中文名（UI 展示用）"""
    info = BENCHMARK_INDEX.get(market)
    return info[1] if info else None
