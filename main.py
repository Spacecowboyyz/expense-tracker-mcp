from fastmcp import FastMCP
from datetime import datetime
import calendar
import json
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "expenses.db")
CATEGORIES_PATH = os.path.join(BASE_DIR, "categories.json")

mcp = FastMCP("ExpenseTracker")


# ---------- helpers ----------
def load_categories() -> dict:
    with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def validate_date(value: str) -> str:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"Invalid date '{value}'. Use YYYY-MM-DD.")
    return value


def validate_month(value: str) -> str:
    try:
        datetime.strptime(value, "%Y-%m")
    except ValueError:
        raise ValueError(f"Invalid month '{value}'. Use YYYY-MM.")
    return value


def validate_category(category: str, subcategory: str = ""):
    cats = load_categories()
    category = category.strip().lower()
    subcategory = (subcategory or "").strip().lower()
    if category not in cats:
        raise ValueError(f"Unknown category '{category}'. Valid: {', '.join(cats)}")
    if subcategory and subcategory not in cats[category]:
        raise ValueError(
            f"Unknown subcategory '{subcategory}' for '{category}'. Valid: {', '.join(cats[category])}"
        )
    return category, subcategory


def rows_to_dicts(cur):
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def init_db():
    with sqlite3.connect(DB_PATH) as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS expenses(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                subcategory TEXT DEFAULT '',
                note TEXT DEFAULT ''
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS budgets(
                category TEXT PRIMARY KEY,
                monthly_limit REAL NOT NULL
            )
        """)


init_db()


# ---------- tools ----------
@mcp.tool()
def get_categories() -> dict:
    '''Get all valid expense categories and their subcategories. Call this before add_expense.'''
    return load_categories()


@mcp.tool()
def add_expense(date: str, amount: float, category: str, subcategory: str = "", note: str = ""):
    '''Add an expense. date: YYYY-MM-DD, amount must be > 0. category/subcategory must come from get_categories.'''
    validate_date(date)
    if amount <= 0:
        raise ValueError("Amount must be greater than 0.")
    category, subcategory = validate_category(category, subcategory)
    with sqlite3.connect(DB_PATH) as c:
        cur = c.execute(
            "INSERT INTO expenses(date, amount, category, subcategory, note) VALUES (?,?,?,?,?)",
            (date, amount, category, subcategory, note),
        )
        return {"status": "ok", "id": cur.lastrowid}


@mcp.tool()
def list_expenses(start_date: str, end_date: str, category: str | None = None):
    '''List expenses in an inclusive date range (YYYY-MM-DD). Optionally filter by category.'''
    validate_date(start_date)
    validate_date(end_date)
    query = """
        SELECT id, date, amount, category, subcategory, note
        FROM expenses WHERE date BETWEEN ? AND ?
    """
    params = [start_date, end_date]
    if category:
        query += " AND category = ?"
        params.append(category.strip().lower())
    query += " ORDER BY date ASC, id ASC"
    with sqlite3.connect(DB_PATH) as c:
        return rows_to_dicts(c.execute(query, params))


@mcp.tool()
def update_expense(
    expense_id: int,
    date: str | None = None,
    amount: float | None = None,
    category: str | None = None,
    subcategory: str | None = None,
    note: str | None = None,
):
    '''Update fields of an existing expense by id. Only provided fields change.'''
    with sqlite3.connect(DB_PATH) as c:
        cur = c.execute("SELECT date, amount, category, subcategory, note FROM expenses WHERE id = ?", (expense_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError(f"No expense with id {expense_id}.")
        new_date = validate_date(date) if date else row[0]
        new_amount = amount if amount is not None else row[1]
        if new_amount <= 0:
            raise ValueError("Amount must be greater than 0.")
        new_category, new_sub = validate_category(
            category if category else row[2],
            subcategory if subcategory is not None else row[3],
        )
        new_note = note if note is not None else row[4]
        c.execute(
            "UPDATE expenses SET date=?, amount=?, category=?, subcategory=?, note=? WHERE id=?",
            (new_date, new_amount, new_category, new_sub, new_note, expense_id),
        )
        return {"status": "updated", "id": expense_id}


@mcp.tool()
def delete_expense(expense_id: int):
    '''Delete an expense by id.'''
    with sqlite3.connect(DB_PATH) as c:
        cur = c.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
        if cur.rowcount == 0:
            raise ValueError(f"No expense with id {expense_id}.")
        return {"status": "deleted", "id": expense_id}


@mcp.tool()
def summarize(start_date: str, end_date: str, category: str | None = None):
    '''Total spending per category in an inclusive date range (YYYY-MM-DD).'''
    validate_date(start_date)
    validate_date(end_date)
    query = """
        SELECT category, COUNT(*) AS entries, ROUND(SUM(amount), 2) AS total_amount
        FROM expenses WHERE date BETWEEN ? AND ?
    """
    params = [start_date, end_date]
    if category:
        query += " AND category = ?"
        params.append(category.strip().lower())
    query += " GROUP BY category ORDER BY total_amount DESC"
    with sqlite3.connect(DB_PATH) as c:
        return rows_to_dicts(c.execute(query, params))


@mcp.tool()
def monthly_report(month: str):
    '''Full report for a month (YYYY-MM): total, daily average, category breakdown with %, top 3 expenses.'''
    validate_month(month)
    year, mon = map(int, month.split("-"))
    days = calendar.monthrange(year, mon)[1]
    start, end = f"{month}-01", f"{month}-{days:02d}"
    with sqlite3.connect(DB_PATH) as c:
        total, count = c.execute(
            "SELECT COALESCE(SUM(amount),0), COUNT(*) FROM expenses WHERE date BETWEEN ? AND ?",
            (start, end),
        ).fetchone()
        breakdown = rows_to_dicts(c.execute(
            """SELECT category, ROUND(SUM(amount),2) AS total_amount
               FROM expenses WHERE date BETWEEN ? AND ?
               GROUP BY category ORDER BY total_amount DESC""",
            (start, end),
        ))
        top = rows_to_dicts(c.execute(
            """SELECT id, date, amount, category, subcategory, note
               FROM expenses WHERE date BETWEEN ? AND ?
               ORDER BY amount DESC LIMIT 3""",
            (start, end),
        ))
    for item in breakdown:
        item["percent"] = round(item["total_amount"] / total * 100, 1) if total else 0
    return {
        "month": month,
        "total_spent": round(total, 2),
        "entries": count,
        "daily_average": round(total / days, 2),
        "by_category": breakdown,
        "top_expenses": top,
    }


@mcp.tool()
def set_budget(category: str, monthly_limit: float):
    '''Set or update a monthly budget limit for a category.'''
    if monthly_limit <= 0:
        raise ValueError("Budget must be greater than 0.")
    category, _ = validate_category(category)
    with sqlite3.connect(DB_PATH) as c:
        c.execute(
            "INSERT INTO budgets(category, monthly_limit) VALUES (?,?) "
            "ON CONFLICT(category) DO UPDATE SET monthly_limit=excluded.monthly_limit",
            (category, monthly_limit),
        )
    return {"status": "ok", "category": category, "monthly_limit": monthly_limit}


@mcp.tool()
def budget_status(month: str):
    '''Compare spending vs budget for every budgeted category in a month (YYYY-MM).'''
    validate_month(month)
    year, mon = map(int, month.split("-"))
    start, end = f"{month}-01", f"{month}-{calendar.monthrange(year, mon)[1]:02d}"
    result = []
    with sqlite3.connect(DB_PATH) as c:
        for category, limit_ in c.execute("SELECT category, monthly_limit FROM budgets").fetchall():
            spent = c.execute(
                "SELECT COALESCE(SUM(amount),0) FROM expenses WHERE category=? AND date BETWEEN ? AND ?",
                (category, start, end),
            ).fetchone()[0]
            pct = round(spent / limit_ * 100, 1)
            status = "OVER BUDGET" if spent > limit_ else ("WARNING" if pct >= 80 else "OK")
            result.append({
                "category": category,
                "limit": limit_,
                "spent": round(spent, 2),
                "remaining": round(limit_ - spent, 2),
                "percent_used": pct,
                "status": status,
            })
    return result


# ---------- resource & prompt ----------
@mcp.resource("expense://categories", mime_type="application/json")
def categories():
    with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
        return f.read()


@mcp.prompt()
def monthly_review(month: str) -> str:
    '''Generate a monthly spending review (month: YYYY-MM).'''
    return (
        f"Use monthly_report and budget_status for {month}. Give me a short review: "
        "total spent, biggest categories, any budget warnings, and 3 practical suggestions to save money."
    )


if __name__ == "__main__":
    mcp.run(show_banner=False)