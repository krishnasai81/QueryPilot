"""
db_setup.py
-----------
Creates and seeds a DuckDB database with a small but realistic e-commerce
schema (customers, products, orders, order_items). This stands in for
"a real database" so the rest of the pipeline (schema extraction, prompt
construction, SQL generation) has something real to introspect and query
against, instead of a toy single-table SQLite file.

Run directly to (re)build the database:
    python app/db_setup.py
"""

from __future__ import annotations

import os
import random
from datetime import datetime, timedelta

import duckdb

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "shop.duckdb")
DB_PATH = os.path.abspath(DB_PATH)

SCHEMA_SQL = """
CREATE TABLE customers (
    customer_id     INTEGER PRIMARY KEY,
    full_name       VARCHAR NOT NULL,
    email           VARCHAR NOT NULL,
    country         VARCHAR NOT NULL,      -- categorical: sample values help the LLM disambiguate filters
    signup_date     DATE NOT NULL,
    is_active       BOOLEAN NOT NULL
);

CREATE TABLE products (
    product_id      INTEGER PRIMARY KEY,
    product_name    VARCHAR NOT NULL,
    category        VARCHAR NOT NULL,      -- categorical
    unit_price      DECIMAL(10,2) NOT NULL,
    cost_price      DECIMAL(10,2) NOT NULL -- lets 'revenue' vs 'profit' ambiguity be demonstrated
);

CREATE TABLE orders (
    order_id        INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date      DATE NOT NULL,
    status          VARCHAR NOT NULL       -- categorical: 'completed','cancelled','refunded','pending'
);

CREATE TABLE order_items (
    order_item_id   INTEGER PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders(order_id),
    product_id      INTEGER NOT NULL REFERENCES products(product_id),
    quantity        INTEGER NOT NULL,
    unit_price_at_sale DECIMAL(10,2) NOT NULL -- price can differ from products.unit_price (discounts)
);
"""

COUNTRIES = ["USA", "India", "UK", "Germany", "Canada", "Australia"]
CATEGORIES = ["Electronics", "Home & Kitchen", "Sports", "Books", "Apparel"]
STATUSES = ["completed", "completed", "completed", "cancelled", "refunded", "pending"]


def _rand_date(start: datetime, end: datetime) -> str:
    delta = end - start
    return (start + timedelta(days=random.randint(0, delta.days))).date().isoformat()


def build_database(path: str = DB_PATH, seed: int = 42) -> None:
    random.seed(seed)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)

    con = duckdb.connect(path)
    con.execute(SCHEMA_SQL)

    start, end = datetime(2023, 1, 1), datetime(2026, 8, 1)

    # customers
    customers = []
    for i in range(1, 201):
        customers.append((
            i,
            f"Customer {i}",
            f"customer{i}@example.com",
            random.choice(COUNTRIES),
            _rand_date(start, end),
            random.random() > 0.15,
        ))
    con.executemany(
        "INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?)", customers
    )

    # products
    products = []
    for i in range(1, 61):
        cost = round(random.uniform(5, 200), 2)
        products.append((
            i,
            f"Product {i}",
            random.choice(CATEGORIES),
            round(cost * random.uniform(1.3, 2.2), 2),  # unit_price > cost_price
            cost,
        ))
    con.executemany(
        "INSERT INTO products VALUES (?, ?, ?, ?, ?)", products
    )

    # orders + order_items
    orders = []
    order_items = []
    order_item_id = 1
    for order_id in range(1, 1201):
        cust_id = random.randint(1, 200)
        order_date = _rand_date(start, end)
        status = random.choice(STATUSES)
        orders.append((order_id, cust_id, order_date, status))

        for _ in range(random.randint(1, 4)):
            prod_id = random.randint(1, 60)
            qty = random.randint(1, 5)
            base_price = products[prod_id - 1][3]
            sale_price = round(float(base_price) * random.uniform(0.85, 1.0), 2)
            order_items.append((order_item_id, order_id, prod_id, qty, sale_price))
            order_item_id += 1

    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", orders)
    con.executemany(
        "INSERT INTO order_items VALUES (?, ?, ?, ?, ?)", order_items
    )

    con.close()
    print(f"Database built at {path}")
    print(f"  customers={len(customers)} products={len(products)} "
          f"orders={len(orders)} order_items={len(order_items)}")


if __name__ == "__main__":
    build_database()
