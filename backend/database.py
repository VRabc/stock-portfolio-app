"""
SQLite 数据库操作模块
管理多账户、持仓记录、价格历史
"""
import sqlite3
import os
from datetime import datetime

from precision import r_price, r_money, r_pct

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portfolio.db")

# 关注列表评级：从高到低的唯一顺序来源（前端 WL_RATING_ORDER 与此保持一致）
RATING_ORDER = ["A+", "A", "A-", "B+", "B", "B-", "C"]


def rating_rank(rating):
    """评级 -> 数值名次（越小评级越高）。空值/未知评级排在最后。"""
    try:
        return RATING_ORDER.index(rating)
    except ValueError:
        return len(RATING_ORDER)


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            broker TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS holdings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            stock_code TEXT NOT NULL,
            stock_name TEXT,
            quantity REAL NOT NULL,
            cost_price REAL NOT NULL,
            current_price REAL,
            category TEXT DEFAULT '',
            last_update TEXT,
            FOREIGN KEY (account_id) REFERENCES accounts (id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS asset_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            total_asset REAL NOT NULL,
            total_cost REAL NOT NULL,
            total_profit REAL NOT NULL
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS cash (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            currency TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 0,
            UNIQUE(account_id, currency),
            FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS watchlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_code TEXT NOT NULL,
            stock_name TEXT,
            watched_at TEXT,
            watched_price REAL,
            current_price REAL,
            dividend_yield REAL,
            note TEXT DEFAULT '',
            rating TEXT DEFAULT 'A'
        )
    """)

    conn.commit()

    # ---------- 轻量迁移：为已存在的库补充新列（不触碰既有数据） ----------
    _migrate_column(c, "holdings", "category", "TEXT DEFAULT ''")
    _migrate_column(c, "watchlist", "dividend_yield", "REAL")

    conn.commit()

    # ---------- 标的跟踪模块的表 ----------
    # 独立模块，建表失败不影响核心账本功能（延迟导入避免循环依赖）
    try:
        import track_store
        track_store.init_track_tables(c)
        conn.commit()
        track_store.ensure_default_rules()
    except Exception as e:
        print(f"[track] 跟踪模块初始化失败: {e}")

    conn.close()


def _migrate_column(cur, table, column, ddl_type):
    """若表中不存在指定列，则执行 ALTER TABLE ADD COLUMN。
    仅新增列、不改动既有行数据；列已存在时静默跳过。
    """
    try:
        cols = {r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")
    except Exception as e:
        print(f"[migrate] {table}.{column} 迁移失败: {e}")


def add_account(name, broker=""):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute("INSERT INTO accounts (name, broker) VALUES (?, ?)", (name, broker))
        conn.commit()
        return {"success": True, "id": c.lastrowid}
    except sqlite3.IntegrityError:
        return {"success": False, "msg": "账户名已存在"}
    finally:
        conn.close()


def get_accounts():
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM accounts ORDER BY id")
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_account(account_id, name, broker=""):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute("UPDATE accounts SET name = ?, broker = ? WHERE id = ?", (name, broker, account_id))
        conn.commit()
        return {"success": True}
    except sqlite3.IntegrityError:
        return {"success": False, "msg": "账户名已存在"}
    finally:
        conn.close()


def delete_account(account_id):
    conn = get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM holdings WHERE account_id = ?", (account_id,))
    c.execute("DELETE FROM cash WHERE account_id = ?", (account_id,))
    c.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    conn.commit()
    conn.close()
    return {"success": True}


def add_holding(account_id, stock_code, stock_name, quantity, cost_price, current_price=None):
    conn = get_conn()
    c = conn.cursor()
    # 价格统一按 3 位小数落库
    cost_price = r_price(cost_price)
    current_price = r_price(current_price)
    c.execute("""
        INSERT INTO holdings (account_id, stock_code, stock_name, quantity, cost_price, current_price)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (account_id, stock_code, stock_name, quantity, cost_price, current_price))
    conn.commit()
    new_id = c.lastrowid
    conn.close()
    return {"success": True, "id": new_id}


def update_holding(holding_id, account_id=None, stock_code=None, stock_name=None, quantity=None, cost_price=None, current_price=None, category=None):
    conn = get_conn()
    c = conn.cursor()
    fields = []
    values = []
    if account_id is not None:
        fields.append("account_id = ?")
        values.append(account_id)
    if stock_code is not None:
        fields.append("stock_code = ?")
        values.append(stock_code)
    if stock_name is not None:
        fields.append("stock_name = ?")
        values.append(stock_name)
    if quantity is not None:
        fields.append("quantity = ?")
        values.append(quantity)
    if cost_price is not None:
        fields.append("cost_price = ?")
        values.append(r_price(cost_price))
    if current_price is not None:
        fields.append("current_price = ?")
        fields.append("last_update = ?")
        values.append(r_price(current_price))
        values.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if category is not None:
        fields.append("category = ?")
        values.append(category)
    if not fields:
        conn.close()
        return {"success": False, "msg": "无更新字段"}
    values.append(holding_id)
    sql = f"UPDATE holdings SET {', '.join(fields)} WHERE id = ?"
    c.execute(sql, values)
    conn.commit()
    conn.close()
    return {"success": True}


def delete_holding(holding_id):
    conn = get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))
    conn.commit()
    conn.close()
    return {"success": True}


def get_holdings(account_id=None):
    conn = get_conn()
    c = conn.cursor()
    if account_id:
        c.execute("""
            SELECT h.*, a.name as account_name
            FROM holdings h JOIN accounts a ON h.account_id = a.id
            WHERE h.account_id = ?
            ORDER BY h.id
        """, (account_id,))
    else:
        c.execute("""
            SELECT h.*, a.name as account_name
            FROM holdings h JOIN accounts a ON h.account_id = a.id
            ORDER BY a.id, h.id
        """)
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_total_asset(account_id=None):
    conn = get_conn()
    c = conn.cursor()
    if account_id:
        c.execute("SELECT stock_code, quantity, cost_price, current_price FROM holdings WHERE account_id = ?", (account_id,))
    else:
        c.execute("SELECT stock_code, quantity, cost_price, current_price FROM holdings")
    rows = c.fetchall()

    # 引入汇率换算
    from crawler import detect_market_type, get_exchange_rate
    hkd_cny = get_exchange_rate("HKD_CNY") or 0.8647
    usd_cny = get_exchange_rate("USD_CNY") or 7.2781

    total_cost = 0.0
    total_asset = 0.0
    for r in rows:
        scode, qty, cost, cur = r
        market = detect_market_type(scode)
        if market == "HK":
            fx = hkd_cny
        elif market == "US":
            fx = usd_cny
        else:
            fx = 1

        cost_cny = qty * cost * fx
        asset_cny = (qty * cur if cur else qty * cost) * fx
        total_cost += cost_cny
        total_asset += asset_cny

    total_profit = total_asset - total_cost
    profit_rate = (total_profit / total_cost * 100) if total_cost > 0 else 0

    # 加入现金（按账户过滤时也查对应现金）
    total_cash_cny = 0
    if account_id:
        c.execute("SELECT currency, amount FROM cash WHERE account_id = ?", (account_id,))
    else:
        c.execute("SELECT currency, amount FROM cash")
    for row_c in c.fetchall():
        cur, amt = row_c
        if cur == "HKD":
            total_cash_cny += amt * hkd_cny
        elif cur == "USD":
            total_cash_cny += amt * usd_cny
        else:
            total_cash_cny += amt
    total_asset += total_cash_cny

    conn.close()

    return {
        "total_asset": r_money(total_asset),
        "total_cost": r_money(total_cost),
        "total_profit": r_money(total_profit),
        "profit_rate": r_pct(profit_rate)
    }


def save_asset_snapshot():
    stats = get_total_asset()
    today = datetime.now().strftime("%Y-%m-%d")
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT id FROM asset_history WHERE date = ?", (today,))
    row = c.fetchone()
    if row:
        c.execute("""
            UPDATE asset_history SET total_asset = ?, total_cost = ?, total_profit = ?
            WHERE date = ?
        """, (stats["total_asset"], stats["total_cost"], stats["total_profit"], today))
    else:
        c.execute("""
            INSERT INTO asset_history (date, total_asset, total_cost, total_profit)
            VALUES (?, ?, ?, ?)
        """, (today, stats["total_asset"], stats["total_cost"], stats["total_profit"]))
    conn.commit()
    conn.close()
    return {"success": True}


def get_asset_history(days=30):
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM asset_history ORDER BY date DESC LIMIT ?", (days,))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


# ========== 现金管理 ==========

def get_cash(account_id):
    conn = get_conn()
    c = conn.cursor()
    if account_id:
        c.execute("SELECT * FROM cash WHERE account_id = ?", (account_id,))
    else:
        c.execute("SELECT * FROM cash ORDER BY account_id")
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def upsert_cash(account_id, currency, amount):
    conn = get_conn()
    c = conn.cursor()
    amount = r_money(amount)
    c.execute("""
        INSERT INTO cash (account_id, currency, amount)
        VALUES (?, ?, ?)
        ON CONFLICT(account_id, currency) DO UPDATE SET amount = ?
    """, (account_id, currency, amount, amount))
    conn.commit()
    conn.close()
    return {"success": True}


def delete_cash(account_id, currency):
    conn = get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM cash WHERE account_id = ? AND currency = ?", (account_id, currency))
    conn.commit()
    conn.close()
    return {"success": True}


# ========== 关注列表 ==========

def get_watchlist():
    conn = get_conn()
    c = conn.cursor()
    # 按评级从高到低排序；同评级保持原添加顺序（id 升序），排序稳定可预期。
    # 未知/空评级排在所有已知评级之后（不受 RATING_ORDER 增删影响）。
    whens = " ".join("WHEN ? THEN %d" % i for i in range(len(RATING_ORDER)))
    order_sql = "CASE rating %s ELSE %d END, id" % (whens, len(RATING_ORDER))
    c.execute("SELECT * FROM watchlist ORDER BY " + order_sql, tuple(RATING_ORDER))
    rows = c.fetchall()
    conn.close()
    items = []
    for r in rows:
        item = dict(r)
        item["rating_rank"] = rating_rank(item.get("rating"))
        items.append(item)
    return items


def add_watchlist(stock_code, stock_name="", watched_at="", watched_price=None, note="", rating="A"):
    conn = get_conn()
    c = conn.cursor()
    watched_price = r_price(watched_price)
    c.execute("""
        INSERT INTO watchlist (stock_code, stock_name, watched_at, watched_price, note, rating)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (stock_code, stock_name, watched_at, watched_price, note, rating))
    conn.commit()
    new_id = c.lastrowid
    conn.close()
    return {"success": True, "id": new_id}


def update_watchlist(wl_id, **kwargs):
    conn = get_conn()
    c = conn.cursor()
    fields = []
    values = []
    for k in ["stock_code", "stock_name", "watched_at", "watched_price", "current_price", "dividend_yield", "note", "rating"]:
        if k in kwargs and kwargs[k] is not None:
            fields.append(k + " = ?")
            value = kwargs[k]
            if k in ("watched_price", "current_price"):
                value = r_price(value)
            elif k == "dividend_yield":
                value = r_pct(value)
            elif k == "rating" and value not in RATING_ORDER:
                conn.close()
                return {"success": False, "msg": "无效评级：%s" % value}
            values.append(value)
    if not fields:
        conn.close()
        return {"success": False, "msg": "无更新字段"}
    values.append(wl_id)
    c.execute("UPDATE watchlist SET " + ", ".join(fields) + " WHERE id = ?", values)
    conn.commit()
    conn.close()
    return {"success": True}


def delete_watchlist(wl_id):
    conn = get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM watchlist WHERE id = ?", (wl_id,))
    conn.commit()
    conn.close()
    return {"success": True}


if __name__ == "__main__":
    init_db()
    print("数据库初始化完成")
