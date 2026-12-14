"""SQLite data layer and business logic for Daily Brew's 'Where is my order?' support tool."""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = BASE_DIR / "support.db"


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(force_reload: bool = False, db_path: Path = DB_PATH) -> None:
    """Create SQLite tables + B-Tree indexes and load CSVs if empty or forced."""
    if force_reload and db_path.exists():
        db_path.unlink()

    conn = get_connection(db_path)
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                customer_phone TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                courier TEXT,
                awb TEXT,
                pincode TEXT,
                items TEXT,
                total INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_orders_phone_date
                ON orders (customer_phone, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_orders_awb
                ON orders (awb);

            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id TEXT PRIMARY KEY,
                customer_phone TEXT NOT NULL,
                created_at TEXT NOT NULL,
                channel TEXT NOT NULL,
                message TEXT NOT NULL,
                status TEXT NOT NULL,
                sent_reply TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tickets_phone_status
                ON tickets (customer_phone, status);
            """
        )

        order_count = cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        if order_count == 0:
            orders_csv = DATA_DIR / "orders.csv"
            with orders_csv.open("r", encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            cur.executemany(
                """
                INSERT INTO orders (
                    order_id, customer_phone, customer_name, created_at,
                    status, courier, awb, pincode, items, total
                ) VALUES (
                    :order_id, :customer_phone, :customer_name, :created_at,
                    :status, :courier, :awb, :pincode, :items, :total
                )
                """,
                rows,
            )

        ticket_count = cur.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
        if ticket_count == 0:
            tickets_csv = DATA_DIR / "tickets.csv"
            with tickets_csv.open("r", encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            cur.executemany(
                """
                INSERT INTO tickets (
                    ticket_id, customer_phone, created_at, channel, message, status, sent_reply
                ) VALUES (
                    :ticket_id, :customer_phone, :created_at, :channel, :message, :status, ''
                )
                """,
                rows,
            )

        conn.commit()
    finally:
        conn.close()


def _parse_dt(iso_str: str) -> datetime:
    return datetime.strptime(iso_str[:19], "%Y-%m-%dT%H:%M:%S")


def is_delayed_shipped(order: dict, as_of: datetime) -> tuple[bool, int]:
    """Return (is_delayed_gt_7_days, age_days) for shipped orders."""
    age_days = max(0, (as_of - _parse_dt(order["created_at"])).days)
    delayed = order["status"].lower() == "shipped" and age_days > 7
    return delayed, age_days


def build_suggested_reply(customer_name: str, order: dict | None, delayed: bool, age_days: int) -> str:
    """Generate an editable status-aware support reply."""
    first_name = (customer_name or "there").split()[0]
    if not order:
        return (
            f"Hi {first_name}, thanks for reaching out to Daily Brew! "
            "Could you please confirm your order ID or registered phone number so we can look this up right away?"
        )

    oid = order["order_id"]
    status = order["status"].lower()
    courier = order.get("courier") or "our courier partner"
    awb = order.get("awb") or "pending AWB"
    items = order.get("items") or "your Daily Brew order"

    if status == "packed":
        return (
            f"Hi {first_name}, your order {oid} ({items}) is packed and ready at our warehouse! "
            "Orders ship within 1–2 business days, and you'll receive your tracking link as soon as it's picked up."
        )
    if status == "shipped":
        if delayed:
            return (
                f"Hi {first_name}, we're really sorry for the delay on order {oid} ({items}) — "
                f"it shipped {age_days} days ago via {courier} (AWB: {awb}) and is taking longer than our usual 3–7 business days. "
                "We've escalated this with the courier hub for priority delivery and will update you within 24 hours (or arrange a replacement if stuck)."
            )
        return (
            f"Hi {first_name}, your order {oid} ({items}) is on the way via {courier} (AWB: {awb}). "
            "Standard delivery takes 3–7 business days depending on pin code—let us know if you need any further help!"
        )
    if status == "delivered":
        return (
            f"Hi {first_name}, our courier ({courier}, AWB: {awb}) marked order {oid} ({items}) as delivered. "
            "Could you please check with your building security or family members? If it's still missing, reply here and we'll raise a courier POD check immediately."
        )
    if status == "returned":
        return (
            f"Hi {first_name}, it looks like order {oid} ({items}) was returned to our facility by {courier} (AWB: {awb}). "
            "Would you prefer us to reship it right away (please confirm your address/pin code) or process a full refund?"
        )
    return f"Hi {first_name}, we are checking the status of your order {oid} ({items}) and will get back to you shortly."


def _enrich_order(row: sqlite3.Row, as_of: datetime, matched_query: str = "") -> dict:
    d = dict(row)
    delayed, age_days = is_delayed_shipped(d, as_of)
    d["age_days"] = age_days
    d["delayed_gt_7_days"] = delayed
    q_up = matched_query.strip().upper()
    d["is_matched"] = bool(
        q_up and (d["order_id"].upper() == q_up or (d["awb"] or "").upper() == q_up)
    )
    return d


def search_customer_orders(query: str, as_of: datetime | None = None) -> dict:
    """Search by phone number, order ID, or AWB; return all orders of matched customer(s), newest first."""
    as_of = as_of or datetime.now()
    q = query.strip()
    if not q:
        return {"query": q, "customers": [], "total_orders": 0}

    conn = get_connection()
    try:
        cur = conn.cursor()
        q_upper = q.upper()
        # Try exact indexed matches on order_id, awb, or customer_phone first
        phones_rows = cur.execute(
            """
            SELECT DISTINCT customer_phone FROM orders
            WHERE order_id = ? COLLATE NOCASE
               OR awb = ? COLLATE NOCASE
               OR customer_phone = ?
            """,
            (q_upper, q_upper, q),
        ).fetchall()

        # Fallback partial phone/order/awb match if exact yields nothing
        if not phones_rows:
            like = f"%{q}%"
            phones_rows = cur.execute(
                """
                SELECT DISTINCT customer_phone FROM orders
                WHERE customer_phone LIKE ?
                   OR order_id LIKE ? COLLATE NOCASE
                   OR awb LIKE ? COLLATE NOCASE
                LIMIT 10
                """,
                (like, like, like),
            ).fetchall()

        phones = [r["customer_phone"] for r in phones_rows]
        customers = []
        total_orders = 0

        for phone in phones:
            order_rows = cur.execute(
                """
                SELECT * FROM orders
                WHERE customer_phone = ?
                ORDER BY created_at DESC
                """,
                (phone,),
            ).fetchall()
            orders = [_enrich_order(r, as_of, q) for r in order_rows]
            total_orders += len(orders)

            open_tickets = cur.execute(
                "SELECT COUNT(*) FROM tickets WHERE customer_phone = ? AND status = 'open'",
                (phone,),
            ).fetchone()[0]

            customers.append(
                {
                    "customer_phone": phone,
                    "customer_name": orders[0]["customer_name"] if orders else "",
                    "open_ticket_count": open_tickets,
                    "multi_ticket_flag": open_tickets > 1,
                    "has_delayed_order": any(o["delayed_gt_7_days"] for o in orders),
                    "orders": orders,
                }
            )

        return {"query": q, "customers": customers, "total_orders": total_orders}
    finally:
        conn.close()


def get_dashboard_data(as_of: datetime | None = None) -> dict:
    """Return open tickets (with latest order, suggested reply, and flags) plus delayed-shipped summary."""
    as_of = as_of or datetime.now()
    conn = get_connection()
    try:
        cur = conn.cursor()
        # Count open tickets per customer
        counts = {
            r["customer_phone"]: r["cnt"]
            for r in cur.execute(
                "SELECT customer_phone, COUNT(*) AS cnt FROM tickets WHERE status = 'open' GROUP BY customer_phone"
            ).fetchall()
        }

        ticket_rows = cur.execute(
            """
            SELECT * FROM tickets
            ORDER BY CASE WHEN status = 'open' THEN 0 ELSE 1 END, created_at DESC
            """
        ).fetchall()

        tickets_out = []
        for t in ticket_rows:
            td = dict(t)
            phone = td["customer_phone"]
            open_cnt = counts.get(phone, 0)
            latest_row = cur.execute(
                """
                SELECT * FROM orders
                WHERE customer_phone = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (phone,),
            ).fetchone()

            latest_order = _enrich_order(latest_row, as_of) if latest_row else None
            customer_name = latest_order["customer_name"] if latest_order else "Customer"
            delayed = latest_order["delayed_gt_7_days"] if latest_order else False
            age_days = latest_order["age_days"] if latest_order else 0

            # Also check if ANY of the customer's orders is shipped >7 days
            all_orders_rows = cur.execute(
                "SELECT * FROM orders WHERE customer_phone = ? ORDER BY created_at DESC",
                (phone,),
            ).fetchall()
            all_orders = [_enrich_order(r, as_of) for r in all_orders_rows]
            any_delayed = any(o["delayed_gt_7_days"] for o in all_orders)

            td["customer_name"] = customer_name
            td["open_ticket_count"] = open_cnt
            td["multi_ticket_flag"] = open_cnt > 1
            td["latest_order"] = latest_order
            td["all_orders_count"] = len(all_orders)
            td["delayed_gt_7_days"] = delayed or any_delayed
            td["suggested_reply"] = td["sent_reply"] or build_suggested_reply(
                customer_name, latest_order, delayed, age_days
            )
            tickets_out.append(td)

        # Delayed shipped orders list (shipped > 7 days ago and still not delivered)
        shipped_rows = cur.execute(
            "SELECT * FROM orders WHERE status = 'shipped' ORDER BY created_at ASC"
        ).fetchall()
        delayed_orders = []
        for r in shipped_rows:
            o = _enrich_order(r, as_of)
            if o["delayed_gt_7_days"]:
                delayed_orders.append(o)

        total_orders = cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        open_tickets_total = sum(counts.values())
        multi_ticket_customers = sum(1 for c in counts.values() if c > 1)

        return {
            "as_of": as_of.strftime("%Y-%m-%d %H:%M"),
            "stats": {
                "total_orders": total_orders,
                "open_tickets": open_tickets_total,
                "delayed_shipped_orders": len(delayed_orders),
                "multi_ticket_customers": multi_ticket_customers,
            },
            "tickets": tickets_out,
            "delayed_orders": delayed_orders,
        }
    finally:
        conn.close()


def resolve_ticket(ticket_id: str, reply_text: str) -> dict:
    """Save the support agent's edited reply and mark ticket resolved."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE tickets SET status = 'resolved', sent_reply = ? WHERE ticket_id = ?",
            (reply_text.strip(), ticket_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise KeyError(f"Ticket {ticket_id} not found")
        return {"ok": True, "ticket_id": ticket_id, "status": "resolved"}
    finally:
        conn.close()
