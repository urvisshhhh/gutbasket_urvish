"""Generate realistic Daily Brew orders.csv (1,000 rows) and tickets.csv starting from the exact starter rows."""

from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"

STARTER_ORDERS = [
    ["DB10231", "9876500011", "Asha R", "2026-11-20T10:12:00", "shipped", "Delhivery", "DL883201", "560034", "Cold Brew 6-pack x1", "540"],
    ["DB10232", "9876500022", "Rohit K", "2026-11-21T14:40:00", "delivered", "BlueDart", "BD772110", "400050", "Beans 250g x2", "798"],
    ["DB10233", "9876500011", "Asha R", "2026-11-25T09:05:00", "packed", "", "", "560034", "Instant Coffee x3", "747"],
    ["DB10234", "9876500033", "Meera S", "2026-11-18T18:22:00", "returned", "Delhivery", "DL883355", "110017", "Cold Brew 6-pack x1", "540"],
]

STARTER_TICKETS = [
    ["T501", "9876500011", "2026-11-26T11:00:00", "whatsapp", "where is my order??", "open"],
    ["T502", "9876500033", "2026-11-26T12:30:00", "email", "I never got my coffee, refund please", "open"],
]

FIRST_NAMES = [
    "Aarav", "Ananya", "Vikram", "Priya", "Karan", "Sneha", "Nikhil", "Divya",
    "Rohan", "Pooja", "Siddharth", "Neha", "Aditya", "Kavya", "Arjun", "Ritu",
    "Manish", "Shreya", "Varun", "Isha", "Deepak", "Nandini", "Rahul", "Tanvi",
]
LAST_INITIALS = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

CATALOG = [
    ("Cold Brew 6-pack", 540),
    ("Hazelnut Cold Brew 6-pack", 590),
    ("Beans 250g", 399),
    ("Instant Coffee", 249),
]

COURIERS = [
    ("Delhivery", "DL"),
    ("BlueDart", "BD"),
    ("Xpressbees", "XB"),
    ("Ecom Express", "EX"),
]

PINCODES = ["560034", "400050", "110017", "500081", "600001", "411001", "700001", "380015", "302001", "560001"]

TICKET_MESSAGES = {
    "packed": [
        "Hi, placed my order 2 days ago, when will it ship?",
        "Has my coffee been dispatched yet?",
    ],
    "shipped": [
        "Where is my order?? Tracking hasn't moved!",
        "Order is delayed, please check with courier.",
        "Can you share an update on my shipment?",
    ],
    "delivered": [
        "App shows delivered but I didn't receive it at my gate.",
        "Received my order, checking if invoice is available.",
    ],
    "returned": [
        "My order says returned to origin, please resend or refund.",
        "Courier never called and marked it returned!",
    ],
}


def main() -> None:
    rng = random.Random(42)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Build a pool of ~550 customers so many have repeat orders
    customers = [
        ("9876500011", "Asha R", "560034"),
        ("9876500022", "Rohit K", "400050"),
        ("9876500033", "Meera S", "110017"),
    ]
    used_phones = {c[0] for c in customers}
    while len(customers) < 550:
        phone = f"98{rng.randint(10000000, 99999999)}"
        if phone in used_phones:
            continue
        used_phones.add(phone)
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_INITIALS)}"
        pincode = rng.choice(PINCODES)
        customers.append((phone, name, pincode))

    orders = list(STARTER_ORDERS)
    anchor_now = datetime(2026, 12, 14, 10, 0, 0)
    statuses = ["delivered", "delivered", "delivered", "shipped", "packed", "returned"]

    for i in range(996):
        order_id = f"DB{10235 + i}"
        phone, name, pincode = rng.choice(customers)
        days_ago = rng.randint(0, 40)
        created_dt = anchor_now - timedelta(
            days=days_ago,
            hours=rng.randint(0, 23),
            minutes=rng.randint(0, 59),
        )
        # Ensure realistic status distribution including some shipped >7 days ago
        if days_ago >= 10:
            status = rng.choices(["delivered", "shipped", "returned"], weights=[78, 12, 10])[0]
        elif days_ago >= 3:
            status = rng.choices(["delivered", "shipped", "packed", "returned"], weights=[45, 35, 10, 10])[0]
        else:
            status = rng.choices(["packed", "shipped", "delivered"], weights=[55, 35, 10])[0]

        if status == "packed":
            courier, awb = "", ""
        else:
            courier_name, prefix = rng.choice(COURIERS)
            courier = courier_name
            awb = f"{prefix}{100000 + i * 7 + rng.randint(0, 5)}"

        product, unit_price = rng.choice(CATALOG)
        qty = rng.choices([1, 2, 3], weights=[65, 25, 10])[0]
        items = f"{product} x{qty}"
        total = str(unit_price * qty)

        orders.append([
            order_id,
            phone,
            name,
            created_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            status,
            courier,
            awb,
            pincode,
            items,
            total,
        ])

    orders_path = DATA_DIR / "orders.csv"
    with orders_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["order_id", "customer_phone", "customer_name", "created_at", "status", "courier", "awb", "pincode", "items", "total"])
        writer.writerows(orders)

    # Build tickets.csv starting from starter rows + realistic open & closed tickets
    tickets = list(STARTER_TICKETS)
    # Give Asha R (9876500011) a second open ticket to exercise multi-ticket flag right away
    tickets.append(["T503", "9876500011", "2026-12-13T16:20:00", "email", "Still waiting on tracking for DB10231!", "open"])

    # Pick 17 more orders from distinct + repeat customers to create realistic tickets
    sample_orders = orders[4:80]
    chosen_indices = [2, 5, 9, 12, 12, 18, 22, 27, 31, 35, 35, 40, 45, 50, 55, 62, 70]
    for idx_num, ord_idx in enumerate(chosen_indices, start=504):
        row = sample_orders[ord_idx]
        phone = row[1]
        ord_dt = datetime.strptime(row[3], "%Y-%m-%dT%H:%M:%S")
        t_dt = min(anchor_now, ord_dt + timedelta(days=rng.randint(1, 5), hours=rng.randint(1, 8)))
        status = row[4]
        msg = rng.choice(TICKET_MESSAGES[status])
        channel = rng.choice(["whatsapp", "email", "chat"])
        t_status = "open" if idx_num <= 517 else "closed"
        tickets.append([f"T{idx_num}", phone, t_dt.strftime("%Y-%m-%dT%H:%M:%S"), channel, msg, t_status])

    tickets_path = DATA_DIR / "tickets.csv"
    with tickets_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["ticket_id", "customer_phone", "created_at", "channel", "message", "status"])
        writer.writerows(tickets)

    print(f"Generated {len(orders)} orders -> {orders_path}")
    print(f"Generated {len(tickets)} tickets -> {tickets_path}")


if __name__ == "__main__":
    main()
