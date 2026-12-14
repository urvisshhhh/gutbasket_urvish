"""Zero-dependency HTTP server and CLI for Daily Brew's 'Where is my order?' support tool.

Usage:
    python server.py              # Starts web dashboard at http://localhost:8000
    python server.py --port 8080  # Custom port
    python server.py --reset-db   # Rebuilds SQLite DB from CSVs before starting
    python server.py --search DB10231  # Quick CLI lookup mode
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import db

STATIC_DIR = Path(__file__).resolve().parent / "static"


class SupportHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path, content_type: str) -> None:
        if not file_path.is_file():
            self.send_error(404, "Not found")
            return
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args) -> None:
        # Keep console output clean
        pass

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return
        if parsed.path == "/api/dashboard":
            self._send_json(200, db.get_dashboard_data())
            return
        if parsed.path == "/api/search":
            params = parse_qs(parsed.query)
            q = params.get("q", [""])[0]
            self._send_json(200, db.search_customer_orders(q))
            return
        self.send_error(404, "Endpoint not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/tickets/resolve":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            try:
                body = json.loads(raw)
                ticket_id = body["ticket_id"]
                reply = body.get("reply", "")
                res = db.resolve_ticket(ticket_id, reply)
                self._send_json(200, res)
            except (KeyError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            return
        self.send_error(404, "Endpoint not found")


def run_cli_search(query: str) -> None:
    res = db.search_customer_orders(query)
    if not res["customers"]:
        print(f"No customer/order found for '{query}'")
        return
    for cust in res["customers"]:
        flags = []
        if cust["multi_ticket_flag"]:
            flags.append(f"FLAG: {cust['open_ticket_count']} OPEN TICKETS")
        if cust["has_delayed_order"]:
            flags.append("FLAG: SHIPPED >7 DAYS")
        flag_str = f" [{' | '.join(flags)}]" if flags else ""
        print(f"\nCustomer: {cust['customer_name']} ({cust['customer_phone']}){flag_str}")
        print("-" * 72)
        for o in cust["orders"]:
            marker = "*" if o["is_matched"] else " "
            delay = f" [DELAYED {o['age_days']}d]" if o["delayed_gt_7_days"] else ""
            print(
                f"{marker} {o['order_id']} | {o['created_at']} | {o['status']:9s} | "
                f"{o['courier'] or '-':12s} | {o['awb'] or '-':10s} | {o['items']} (Rs.{o['total']}){delay}"
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reset-db", action="store_true", help="Reload SQLite DB from CSV files")
    parser.add_argument("--search", type=str, default="", help="Run CLI lookup instead of web server")
    args = parser.parse_args()

    db.init_db(force_reload=args.reset_db)

    if args.search:
        run_cli_search(args.search)
        return

    server = ThreadingHTTPServer(("127.0.0.1", args.port), SupportHandler)
    print(f"Daily Brew Support Tool running at http://127.0.0.1:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.server_close()


if __name__ == "__main__":
    main()
