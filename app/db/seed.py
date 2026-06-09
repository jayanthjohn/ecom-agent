import random
import uuid
from datetime import datetime, timedelta
from faker import Faker
from app.db.database import init_db, db_cursor

fake = Faker()

PRODUCTS = [
    "Wireless Headphones", "Mechanical Keyboard", "USB-C Hub", "Webcam 1080p",
    "Laptop Stand", "Mouse Pad XL", "Monitor 27inch", "Desk Lamp LED",
    "Cable Organizer", "Power Bank 20000mAh", "Smart Watch", "Bluetooth Speaker",
    "Phone Case", "Screen Protector", "Charging Cable", "Earbuds Pro",
    "Gaming Chair", "Standing Desk", "Keyboard Wrist Rest", "Monitor Arm",
]

STATUSES = ["pending", "shipped", "delivered", "cancelled", "refunded"]
STATUS_WEIGHTS = [0.15, 0.20, 0.40, 0.15, 0.10]


def seed_orders(count: int = 1000):
    init_db()
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM orders")
        existing = cur.fetchone()[0]
        if existing >= count:
            print(f"Database already has {existing} orders — skipping seed.")
            return

        rows = []
        for _ in range(count):
            created_at = fake.date_time_between(
                start_date="-2y", end_date="now"
            ).isoformat()
            rows.append((
                str(uuid.uuid4()),
                fake.name(),
                random.choice(PRODUCTS),
                round(random.uniform(9.99, 499.99), 2),
                random.choices(STATUSES, weights=STATUS_WEIGHTS)[0],
                created_at,
            ))

        cur.executemany(
            "INSERT INTO orders (order_id, customer, product, amount, status, created_at) VALUES (?,?,?,?,?,?)",
            rows,
        )
        print(f"Seeded {count} orders into the database.")


if __name__ == "__main__":
    seed_orders()
