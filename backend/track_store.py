"""
标的跟踪模块 —— 存储层
管理跟踪池、指标快照、事件流、预警规则与记录、论点日志。

设计约定：
- 表结构独立于核心账本（holdings/cash/watchlist），本模块可整体移除而不影响主功能。
- 复用 database.get_conn() 与 database.DB_PATH，便于测试时替换数据库路径。
- 所有落库数值按 precision.py 口径取整：价格 3 位 / 金额 3 位 / 百分比 2 位。
"""
import hashlib
import json
from datetime import datetime, timedelta

import database
from precision import r_price, r_money, r_pct

# 快照可写入的列（顺序即写入顺序），按精度类别分组
_SNAPSHOT_PRICE_COLS = [
    "price", "ma5", "ma20", "ma60", "ma250", "atr14",
    "cost_price", "macd_dif", "macd_dea", "macd_hist",
]
_SNAPSHOT_PCT_COLS = [
    "change_pct", "turnover_rate", "volume_ratio", "pe_ttm", "pb", "ps",
    "dividend_yield", "pe_pct_5y", "pb_pct_5y", "dy_pct_5y", "rsi14",
    "boll_width", "pct_52w_high", "pct_52w_low", "mf_ratio",
    "weight_pct", "profit_pct", "profit_contrib",
    "score_total", "score_prev", "score_delta",
    # ---- P1 新增（全部为百分比或比值口径，用 r_pct 统一到 2 位）----
    "score_fundamental", "score_news", "score_risk",
    "vol_annual", "max_drawdown", "beta",
    "rev_yoy", "profit_yoy", "gross_margin", "roe",
]
_SNAPSHOT_MONEY_COLS = ["volume", "quantity", "mf_net_1d", "mf_net_5d", "mf_net_10d", "mf_net_20d"]
_SNAPSHOT_TEXT_COLS = ["score_json", "extras", "data_quality"]

SNAPSHOT_COLUMNS = _SNAPSHOT_PRICE_COLS + _SNAPSHOT_PCT_COLS + _SNAPSHOT_MONEY_COLS + _SNAPSHOT_TEXT_COLS

# 预警状态机
ALERT_STATUS = ["new", "read", "handled", "ignored"]

# 规则类型白名单（对应设计方案 §4.1 的七类规则；新增类型必须同步 tracker.evaluate_rules）
RULE_TYPES = ["price", "pct_change", "ma_break", "macd_cross", "rsi",
              "valuation", "capital", "event", "weight"]

# 规则类型 -> 所属类别（前端分组展示用，唯一来源）
RULE_CATEGORY = {
    "price": "价格",
    "pct_change": "涨跌",
    "ma_break": "技术",
    "macd_cross": "技术",
    "rsi": "技术",
    "valuation": "估值",
    "capital": "资金",
    "event": "事件",
    "weight": "持仓",
}

# P1 新增的快照列（供老库 ALTER TABLE 轻量迁移；新库由建表语句直接带上）
_P1_SNAPSHOT_COLS = [
    ("score_fundamental", "REAL"), ("score_news", "REAL"), ("score_risk", "REAL"),
    ("vol_annual", "REAL"), ("max_drawdown", "REAL"), ("beta", "REAL"),
    ("rev_yoy", "REAL"), ("profit_yoy", "REAL"), ("gross_margin", "REAL"), ("roe", "REAL"),
]


def _ensure_snapshot_columns(cur):
    """老库轻量迁移：只 ADD COLUMN，不动既有数据

    P0 建库的用户库里 track_snapshot 没有 P1 的 10 列，CREATE TABLE IF NOT EXISTS
    不会补列，因此必须显式 ALTER。ADD COLUMN 是常数时间操作，SQLite 不会重写全表。
    """
    try:
        cur.execute("PRAGMA table_info(track_snapshot)")
        have = {row[1] for row in cur.fetchall()}
    except Exception:
        return 0
    added = 0
    for col, typ in _P1_SNAPSHOT_COLS:
        if col not in have:
            cur.execute("ALTER TABLE track_snapshot ADD COLUMN %s %s" % (col, typ))
            added += 1
    return added


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _round_by_col(col, value):
    """按列的数据类别套用统一精度口径"""
    if value is None:
        return None
    try:
        if col in _SNAPSHOT_PRICE_COLS:
            return r_price(value)
        if col in _SNAPSHOT_PCT_COLS:
            return r_pct(value)
        if col in _SNAPSHOT_MONEY_COLS:
            return r_money(value)
    except (TypeError, ValueError):
        return None
    return value


# ==================== 建表 ====================

def init_track_tables(cur):
    """建跟踪模块的表。传入 database.init_db() 的 cursor，由调用方 commit。

    业务表 6 张 + 元数据表 track_meta 1 张（存默认规则播种版本等，纯内部用途）。
    """
    cur.execute("""
        CREATE TABLE IF NOT EXISTS track_item (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_code TEXT NOT NULL UNIQUE,
            stock_name TEXT,
            market TEXT,
            source TEXT DEFAULT 'holding',
            account_id INTEGER,
            status TEXT DEFAULT 'active',
            horizon TEXT DEFAULT 'long',
            tags TEXT DEFAULT '',
            thesis TEXT DEFAULT '',
            opened_at TEXT,
            updated_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS track_snapshot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            captured_at TEXT,
            price REAL, change_pct REAL, volume REAL, turnover_rate REAL, volume_ratio REAL,
            pe_ttm REAL, pb REAL, ps REAL, dividend_yield REAL,
            pe_pct_5y REAL, pb_pct_5y REAL, dy_pct_5y REAL,
            ma5 REAL, ma20 REAL, ma60 REAL, ma250 REAL,
            rsi14 REAL, macd_dif REAL, macd_dea REAL, macd_hist REAL,
            atr14 REAL, boll_width REAL, pct_52w_high REAL, pct_52w_low REAL,
            mf_net_1d REAL, mf_net_5d REAL, mf_net_10d REAL, mf_net_20d REAL, mf_ratio REAL,
            quantity REAL, cost_price REAL, weight_pct REAL, profit_pct REAL, profit_contrib REAL,
            score_total REAL, score_prev REAL, score_delta REAL,
            score_fundamental REAL, score_news REAL, score_risk REAL,
            vol_annual REAL, max_drawdown REAL, beta REAL,
            rev_yoy REAL, profit_yoy REAL, gross_margin REAL, roe REAL,
            score_json TEXT DEFAULT '{}',
            extras TEXT DEFAULT '{}',
            data_quality TEXT DEFAULT 'ok',
            UNIQUE(code, trade_date)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_code_date ON track_snapshot(code, trade_date DESC)")
    _ensure_snapshot_columns(cur)     # 老库补列（幂等）

    cur.execute("""
        CREATE TABLE IF NOT EXISTS track_event (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            event_date TEXT,
            event_type TEXT,
            title TEXT,
            summary TEXT,
            url TEXT,
            importance TEXT DEFAULT 'low',
            sentiment TEXT DEFAULT 'neutral',
            source TEXT,
            raw_hash TEXT UNIQUE,
            created_at TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_event_code_date ON track_event(code, event_date DESC)")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS track_rule (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT,
            rule_type TEXT NOT NULL,
            params TEXT DEFAULT '{}',
            level TEXT DEFAULT 'P1',
            enabled INTEGER DEFAULT 1,
            cooldown_min INTEGER DEFAULT 240,
            note TEXT,
            last_fired_at TEXT,
            created_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS track_alert (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT,
            rule_id INTEGER,
            level TEXT,
            title TEXT,
            detail TEXT,
            value REAL,
            threshold REAL,
            attribution TEXT DEFAULT '{}',
            triggered_at TEXT,
            status TEXT DEFAULT 'new',
            handled_note TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_alert_status ON track_alert(status, triggered_at DESC)")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS track_thesis_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            log_date TEXT,
            kind TEXT,
            content TEXT,
            verdict TEXT,
            score_at_log REAL,
            created_at TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_thesis_code ON track_thesis_log(code, log_date DESC)")


# ==================== 跟踪池 ====================

def _market_of(code):
    try:
        from crawler import detect_market_type
        return detect_market_type(code)
    except Exception:
        return "A"


def sync_pool_from_holdings():
    """把所有持仓标的同步进跟踪池。已存在的标的只补 market/name，不覆盖用户自定义设置。"""
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT stock_code, stock_name, account_id FROM holdings ORDER BY account_id, id")
    rows = c.fetchall()
    added = 0
    now = _now()
    for r in rows:
        code = (r["stock_code"] or "").strip()
        if not code:
            continue
        cur = c.execute("""
            INSERT OR IGNORE INTO track_item
                (stock_code, stock_name, market, source, account_id, status, opened_at, updated_at)
            VALUES (?, ?, ?, 'holding', ?, 'active', ?, ?)
        """, (code, r["stock_name"] or code, _market_of(code), r["account_id"], now[:10], now))
        added += cur.rowcount
    # 补齐名称/市场（历史数据可能缺）
    c.execute("""
        UPDATE track_item SET stock_name = COALESCE(NULLIF(stock_name, ''), stock_code),
                              market = COALESCE(NULLIF(market, ''), ?), updated_at = ?
        WHERE market IS NULL OR market = ''
    """, ("A", now))
    conn.commit()
    conn.close()
    return added


def get_track_pool(status="active"):
    conn = database.get_conn()
    c = conn.cursor()
    if status:
        c.execute("SELECT * FROM track_item WHERE status = ? ORDER BY id", (status,))
    else:
        c.execute("SELECT * FROM track_item ORDER BY id")
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_track_item_by_code(code):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM track_item WHERE stock_code = ?", (code,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def get_track_item(item_id):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM track_item WHERE id = ?", (item_id,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def add_track_item(code, name="", market=None, source="manual", account_id=None, tags="", thesis="", horizon="long"):
    """加入跟踪池。已归档的标的会被复活；已在跟踪中的直接返回提示。"""
    code = (code or "").strip()
    if not code:
        return {"success": False, "msg": "股票代码不能为空"}
    existing = get_track_item_by_code(code)
    now = _now()
    if existing:
        if existing["status"] == "archived":
            update_track_item(existing["id"], status="active", source=source)
            return {"success": True, "id": existing["id"], "msg": "已恢复跟踪"}
        return {"success": False, "msg": "该标的已在跟踪池中", "id": existing["id"]}

    conn = database.get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT INTO track_item
            (stock_code, stock_name, market, source, account_id, status, horizon, tags, thesis, opened_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)
    """, (code, name or code, market or _market_of(code), source, account_id,
          horizon, tags, thesis, now[:10], now))
    conn.commit()
    new_id = c.lastrowid
    conn.close()
    return {"success": True, "id": new_id}


def update_track_item(item_id, **kwargs):
    allowed = ["stock_name", "market", "source", "status", "horizon", "tags", "thesis"]
    fields, values = [], []
    for k in allowed:
        if k in kwargs and kwargs[k] is not None:
            fields.append(k + " = ?")
            values.append(kwargs[k])
    if not fields:
        return {"success": False, "msg": "无更新字段"}
    fields.append("updated_at = ?")
    values.append(_now())
    values.append(item_id)
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("UPDATE track_item SET " + ", ".join(fields) + " WHERE id = ?", values)
    conn.commit()
    conn.close()
    return {"success": True}


def delete_track_item(item_id):
    """软删除：标为 archived，保留历史快照与论点日志"""
    return update_track_item(item_id, status="archived")


# ==================== 指标快照 ====================

def upsert_snapshot(code, trade_date, payload):
    """写入/更新某标的某交易日的指标快照（同一天多次刷新覆盖）。"""
    cols, values = [], []
    for col in SNAPSHOT_COLUMNS:
        if col in payload:
            cols.append(col)
            values.append(_round_by_col(col, payload[col]))

    conn = database.get_conn()
    c = conn.cursor()
    if not cols:
        conn.close()
        return {"success": False, "msg": "无快照字段"}

    insert_cols = ["code", "trade_date", "captured_at"] + cols
    placeholders = ", ".join(["?"] * len(insert_cols))
    updates = ", ".join("%s = excluded.%s" % (col, col) for col in cols)
    sql = ("INSERT INTO track_snapshot (%s) VALUES (%s) "
           "ON CONFLICT(code, trade_date) DO UPDATE SET %s") % (
        ", ".join(insert_cols), placeholders, updates)
    c.execute(sql, [code, trade_date, _now()] + values)
    conn.commit()
    conn.close()
    return {"success": True}


def get_snapshot(code, trade_date=None):
    conn = database.get_conn()
    c = conn.cursor()
    if trade_date:
        c.execute("SELECT * FROM track_snapshot WHERE code = ? AND trade_date = ?", (code, trade_date))
    else:
        c.execute("SELECT * FROM track_snapshot WHERE code = ? ORDER BY trade_date DESC LIMIT 1", (code,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def get_prev_snapshot(code, before_date):
    """取指定日期之前最近的一条快照，用于计算边际变化。"""
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM track_snapshot WHERE code = ? AND trade_date < ? "
              "ORDER BY trade_date DESC LIMIT 1", (code, before_date))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None


def get_snapshot_series(code, days=60):
    """按时间正序返回最近 N 条快照，用于趋势图。"""
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM track_snapshot WHERE code = ? ORDER BY trade_date DESC LIMIT ?", (code, days))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


# ==================== 事件流 ====================

def _event_hash(code, date, title, art_code=""):
    """事件去重哈希：同标的 + 同日期 + 同标题（或公告编号）视为同一条"""
    raw = "%s|%s|%s|%s" % (code, date or "", art_code or "", title or "")
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def upsert_event(code, event):
    """写入事件；按 raw_hash 去重，重复采集不产生新记录。返回 (id, 是否新增)。

    去重必须由存储层自己兜住：raw_hash 缺省时按 (code, 日期, 公告编号, 标题) 现算。
    如果指望调用方传哈希，只要漏传一次，NULL 在 SQLite 唯一索引里互不相等，
    INSERT OR IGNORE 就完全拦不住，每次刷新都会插入一份重复公告。
    同时兼容 date/type 与 event_date/event_type 两种字段名。
    """
    date = event.get("event_date") or event.get("date")
    raw_hash = event.get("raw_hash") or _event_hash(
        code, date, event.get("title"), event.get("art_code"))
    conn = database.get_conn()
    c = conn.cursor()
    try:
        cur = c.execute("""
            INSERT OR IGNORE INTO track_event
                (code, event_date, event_type, title, summary, url, importance, sentiment, source, raw_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (code, date, event.get("event_type") or event.get("type") or "announcement",
              event.get("title", ""), event.get("summary", ""), event.get("url", ""),
              event.get("importance", "low"), event.get("sentiment", "neutral"),
              event.get("source", ""), raw_hash, _now()))
        conn.commit()
        return c.lastrowid, cur.rowcount > 0
    finally:
        conn.close()


def get_latest_events(codes=None):
    """{code: 最近一条事件}，供跟踪池列表的事件列使用

    一次查询取回，避免逐个标的查询造成 N+1。判重口径与列表展示一致：
    先按事件日期、再按自增 id 取最新。
    """
    conn = database.get_conn()
    c = conn.cursor()
    sql = ("SELECT e.* FROM track_event e WHERE e.id = ("
           "  SELECT e2.id FROM track_event e2 WHERE e2.code = e.code"
           "  ORDER BY COALESCE(e2.event_date, '') DESC, e2.id DESC LIMIT 1)")
    args = []
    if codes:
        marks = ", ".join(["?"] * len(codes))
        sql = ("SELECT e.* FROM track_event e WHERE e.code IN (%s) AND e.id = ("
               "  SELECT e2.id FROM track_event e2 WHERE e2.code = e.code"
               "  ORDER BY COALESCE(e2.event_date, '') DESC, e2.id DESC LIMIT 1)") % marks
        args = list(codes)
    c.execute(sql, args)
    rows = c.fetchall()
    conn.close()
    return {r["code"]: dict(r) for r in rows}


def get_events(code=None, limit=50, status=None):
    conn = database.get_conn()
    c = conn.cursor()
    if code:
        c.execute("SELECT * FROM track_event WHERE code = ? ORDER BY event_date DESC, id DESC LIMIT ?", (code, limit))
    else:
        c.execute("SELECT * FROM track_event ORDER BY event_date DESC, id DESC LIMIT ?", (limit,))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ==================== 预警规则 ====================

# 默认规则集按版本播种。版本号存在 track_meta 表，只补播新增版本，
# **不会**重播用户可能已经删掉的旧规则。
DEFAULT_RULES_VERSION = 2

# v1 —— P0 六条基础规则（价格 / 涨跌 / 均线 / 权重）
DEFAULT_RULES_V1 = [
    {"rule_type": "price", "params": {"op": "<=", "value_pct": -8, "ref": "cost"},
     "level": "P0", "note": "跌破成本 -8%，考虑减仓或设硬止损"},
    {"rule_type": "price", "params": {"op": ">=", "value_pct": 20, "ref": "cost"},
     "level": "P1", "note": "盈利超过 20%，评估是否分批止盈"},
    {"rule_type": "pct_change", "params": {"op": "<=", "value": -5},
     "level": "P0", "note": "单日跌幅超 5%，查看归因"},
    {"rule_type": "pct_change", "params": {"op": ">=", "value": 5},
     "level": "P2", "note": "单日涨幅超 5%，留意异动原因"},
    {"rule_type": "ma_break", "params": {"ma": 60, "op": "cross_down"},
     "level": "P1", "note": "跌破 MA60，中长期趋势转弱信号"},
    {"rule_type": "weight", "params": {"op": ">=", "value": 25},
     "level": "P1", "note": "单一标的权重超 25%，关注集中度风险"},
]

# v2 —— P1 补齐技术 / 估值 / 资金 / 事件 / 组合集中度，七类规则全覆盖
DEFAULT_RULES_V2 = [
    {"rule_type": "macd_cross", "params": {"op": "dead"},
     "level": "P1", "note": "MACD 死叉，中期动能转弱"},
    {"rule_type": "rsi", "params": {"op": ">=", "value": 80},
     "level": "P2", "note": "RSI14 进入超买区，留意回调"},
    {"rule_type": "valuation", "params": {"metric": "pe_pct_5y", "op": ">=", "value": 80},
     "level": "P1", "note": "PE 处于五年 80% 分位以上，估值偏高"},
    {"rule_type": "capital", "params": {"metric": "streak_out", "op": ">=", "value": 3},
     "level": "P1", "note": "主力连续 3 日净流出，资金面转弱"},
    {"rule_type": "weight", "params": {"op": ">=", "value": 60, "scope": "portfolio"},
     "level": "P1", "note": "前三大标的合计权重超 60%，组合集中度偏高"},
    {"rule_type": "event", "params": {"sentiment": "bad", "min_importance": 3, "window_days": 7},
     "level": "P0", "note": "近 7 日出现高重要性负面公告，需当日核查"},
]

DEFAULT_RULES = DEFAULT_RULES_V1 + DEFAULT_RULES_V2


def ensure_default_rules():
    """按版本播种默认规则集，返回本次新增条数。

    版本记录在 track_meta(key='rules_version')：
      - 全新库：cur_ver=0 -> 播种 v1 + v2，共 12 条
      - P0 老库（有规则但无版本标记）：视为 v1 -> 只补播 v2 的 6 条
      - 已到 v2：不做任何事
    这样修掉了"仅当规则表为空才播种"的缺陷——老用户永远拿不到新增的默认规则，
    同时也不会把用户主动删掉的旧规则又塞回去。
    """
    conn = database.get_conn()
    c = conn.cursor()
    # 自足性保证：本函数可能被独立调用（如维护脚本 / 未来的修复接口），
    # 若业务表尚未建立则先补建，避免直接抛 "no such table: track_rule"。
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='track_rule'").fetchone():
        init_track_tables(c)
    c.execute("CREATE TABLE IF NOT EXISTS track_meta (key TEXT PRIMARY KEY, value TEXT)")
    row = c.execute("SELECT value FROM track_meta WHERE key = 'rules_version'").fetchone()
    if row is None:
        # 无版本标记：规则表非空说明是 P0 老库，按 v1 处理，避免重播六条基础规则
        n = c.execute("SELECT COUNT(*) AS n FROM track_rule").fetchone()["n"]
        cur_ver = 1 if n > 0 else 0
    else:
        try:
            cur_ver = int(row["value"])
        except (TypeError, ValueError):
            cur_ver = 0

    if cur_ver >= DEFAULT_RULES_VERSION:
        conn.close()
        return 0

    now = _now()
    added = 0
    for ver, rules in ((1, DEFAULT_RULES_V1), (2, DEFAULT_RULES_V2)):
        if ver <= cur_ver:
            continue
        for r in rules:
            c.execute("""
                INSERT INTO track_rule (code, rule_type, params, level, enabled, cooldown_min, note, created_at)
                VALUES (NULL, ?, ?, ?, 1, 240, ?, ?)
            """, (r["rule_type"], json.dumps(r["params"], ensure_ascii=False),
                  r["level"], r["note"], now))
            added += 1
    c.execute("INSERT INTO track_meta (key, value) VALUES ('rules_version', ?) "
              "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
              (str(DEFAULT_RULES_VERSION),))
    conn.commit()
    conn.close()
    return added


def get_rules(code=None, enabled_only=True):
    """返回通用规则（code IS NULL）与指定标的的专属规则。"""
    conn = database.get_conn()
    c = conn.cursor()
    sql = "SELECT * FROM track_rule WHERE 1=1"
    args = []
    if code:
        sql += " AND (code IS NULL OR code = ?)"
        args.append(code)
    if enabled_only:
        sql += " AND enabled = 1"
    sql += " ORDER BY id"
    c.execute(sql, args)
    rows = c.fetchall()
    conn.close()
    items = []
    for r in rows:
        item = dict(r)
        try:
            item["params"] = json.loads(item.get("params") or "{}")
        except (ValueError, TypeError):
            item["params"] = {}
        items.append(item)
    return items


def add_rule(rule_type, params=None, level="P1", code=None, cooldown_min=240, note="", enabled=1):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT INTO track_rule (code, rule_type, params, level, enabled, cooldown_min, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (code, rule_type, json.dumps(params or {}, ensure_ascii=False),
          level, 1 if enabled else 0, cooldown_min, note, _now()))
    conn.commit()
    new_id = c.lastrowid
    conn.close()
    return {"success": True, "id": new_id}


def update_rule(rule_id, **kwargs):
    allowed = ["rule_type", "params", "level", "enabled", "cooldown_min", "note", "code"]
    fields, values = [], []
    for k in allowed:
        if k in kwargs and kwargs[k] is not None:
            v = kwargs[k]
            if k == "params" and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            if k == "enabled":
                v = 1 if v else 0
            fields.append(k + " = ?")
            values.append(v)
    if not fields:
        return {"success": False, "msg": "无更新字段"}
    values.append(rule_id)
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("UPDATE track_rule SET " + ", ".join(fields) + " WHERE id = ?", values)
    conn.commit()
    conn.close()
    return {"success": True}


def delete_rule(rule_id):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM track_rule WHERE id = ?", (rule_id,))
    conn.commit()
    conn.close()
    return {"success": True}


def mark_rule_fired(rule_id):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("UPDATE track_rule SET last_fired_at = ? WHERE id = ?", (_now(), rule_id))
    conn.commit()
    conn.close()


# ==================== 预警记录 ====================

def add_alert(code, rule_id, level, title, detail="", value=None, threshold=None, attribution=None):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT INTO track_alert (code, rule_id, level, title, detail, value, threshold, attribution, triggered_at, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')
    """, (code, rule_id, level, title, detail, r_price(value), r_price(threshold),
          json.dumps(attribution or {}, ensure_ascii=False), _now()))
    conn.commit()
    new_id = c.lastrowid
    conn.close()
    return {"success": True, "id": new_id}


def has_recent_alert(rule_id, code, cooldown_min):
    """冷却判断：同一规则 + 同一标的在冷却期内是否已触发过。"""
    cutoff = (datetime.now() - timedelta(minutes=int(cooldown_min or 0))).strftime("%Y-%m-%d %H:%M:%S")
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT id FROM track_alert WHERE rule_id = ? AND code = ? AND triggered_at >= ? LIMIT 1",
              (rule_id, code, cutoff))
    row = c.fetchone()
    conn.close()
    return bool(row)


def get_alerts(status=None, code=None, limit=100):
    conn = database.get_conn()
    c = conn.cursor()
    sql = "SELECT * FROM track_alert WHERE 1=1"
    args = []
    if status:
        sql += " AND status = ?"
        args.append(status)
    if code:
        sql += " AND code = ?"
        args.append(code)
    sql += " ORDER BY triggered_at DESC, id DESC LIMIT ?"
    args.append(limit)
    c.execute(sql, args)
    rows = c.fetchall()
    conn.close()
    items = []
    for r in rows:
        item = dict(r)
        try:
            item["attribution"] = json.loads(item.get("attribution") or "{}")
        except (ValueError, TypeError):
            item["attribution"] = {}
        items.append(item)
    return items


def count_alerts_today(level=None):
    """统计今日已产生的预警条数（用于 P0 每日推送上限的节流判断）"""
    conn = database.get_conn()
    c = conn.cursor()
    sql = "SELECT COUNT(*) AS n FROM track_alert WHERE substr(triggered_at, 1, 10) = ?"
    args = [_today()]
    if level:
        sql += " AND level = ?"
        args.append(level)
    c.execute(sql, args)
    n = c.fetchone()["n"]
    conn.close()
    return n


def get_unread_count():
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) AS n FROM track_alert WHERE status = 'new'")
    n = c.fetchone()["n"]
    conn.close()
    return n


def update_alert_status(alert_id, status, note=""):
    if status not in ALERT_STATUS:
        return {"success": False, "msg": "无效状态：%s" % status}
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("UPDATE track_alert SET status = ?, handled_note = ? WHERE id = ?", (status, note, alert_id))
    conn.commit()
    conn.close()
    return {"success": True}


def mark_all_alerts_read():
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("UPDATE track_alert SET status = 'read' WHERE status = 'new'")
    conn.commit()
    conn.close()
    return {"success": True}


# ==================== 论点与跟踪日志 ====================

def add_thesis_log(code, kind="note", content="", verdict=None, score_at_log=None):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT INTO track_thesis_log (code, log_date, kind, content, verdict, score_at_log, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (code, _today(), kind, content, verdict,
          r_pct(score_at_log) if score_at_log is not None else None, _now()))
    conn.commit()
    new_id = c.lastrowid
    conn.close()
    return {"success": True, "id": new_id}


def get_thesis_logs(code, limit=50):
    conn = database.get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM track_thesis_log WHERE code = ? ORDER BY log_date DESC, id DESC LIMIT ?", (code, limit))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]
