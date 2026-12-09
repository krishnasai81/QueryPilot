"""Builds evals/golden_queries.json — NL questions with verified-correct SQL."""
import json, os

C = []
def add(cat, q, sql, expect="answer"):
    C.append({"id": len(C) + 1, "category": cat, "question": q, "golden_sql": sql, "expect": expect})

# ---- simple lookups
add("lookup", "List the distinct countries our customers are from.", "SELECT DISTINCT country FROM customers")
add("lookup", "List the distinct product categories.", "SELECT DISTINCT category FROM products")
add("lookup", "Show product_name and unit_price for products in the Books category.",
    "SELECT product_name, unit_price FROM products WHERE category = 'Books'")
add("lookup", "Show customer_id and full_name for customers from India.",
    "SELECT customer_id, full_name FROM customers WHERE country = 'India'")
add("lookup", "Show order_id and order_date for all cancelled orders.",
    "SELECT order_id, order_date FROM orders WHERE status = 'cancelled'")
add("lookup", "Show product_name for products in the Electronics category.",
    "SELECT product_name FROM products WHERE category = 'Electronics'")
add("lookup", "Show customer_id and email for customers who are not active.",
    "SELECT customer_id, email FROM customers WHERE is_active = false")
add("lookup", "Show order_id for all pending orders.", "SELECT order_id FROM orders WHERE status = 'pending'")
add("lookup", "Show product_name and cost_price for products in the Sports category.",
    "SELECT product_name, cost_price FROM products WHERE category = 'Sports'")
add("lookup", "Show customer_id and full_name for customers from Germany who are active.",
    "SELECT customer_id, full_name FROM customers WHERE country = 'Germany' AND is_active = true")

# ---- aggregations
add("aggregation", "What is the average unit_price of all products?", "SELECT AVG(unit_price) FROM products")
add("aggregation", "What is the maximum unit_price among all products?", "SELECT MAX(unit_price) FROM products")
add("aggregation", "What is the minimum cost_price among all products?", "SELECT MIN(cost_price) FROM products")
add("aggregation", "How many products are in each category? Return category and the count.",
    "SELECT category, COUNT(*) FROM products GROUP BY category")
add("aggregation", "For each country, how many customers signed up? Return country and the count.",
    "SELECT country, COUNT(*) FROM customers GROUP BY country")
add("aggregation", "For each order status, count the orders. Return status and the count.",
    "SELECT status, COUNT(*) FROM orders GROUP BY status")
add("aggregation", "What is the average unit_price of products in each category? Return category and average.",
    "SELECT category, AVG(unit_price) FROM products GROUP BY category")
add("aggregation", "What is the total quantity of items ever sold across all order_items?",
    "SELECT SUM(quantity) FROM order_items")
add("aggregation", "How many distinct customers have placed at least one order?",
    "SELECT COUNT(DISTINCT customer_id) FROM orders")
add("aggregation", "What is the total number of rows in the products table?", "SELECT COUNT(*) FROM products")
add("aggregation", "How many active customers are there in each country? Return country and the count.",
    "SELECT country, COUNT(*) FROM customers WHERE is_active = true GROUP BY country")
add("aggregation", "What is the average quantity per order line in order_items?", "SELECT AVG(quantity) FROM order_items")

# ---- joins
add("join", "Show each order_id with the full_name of the customer who placed it, for completed orders.",
    "SELECT o.order_id, c.full_name FROM orders o JOIN customers c ON o.customer_id = c.customer_id WHERE o.status = 'completed'")
add("join", "For each product_name, what is the total quantity sold? Return product_name and total quantity.",
    "SELECT p.product_name, SUM(oi.quantity) FROM order_items oi JOIN products p ON oi.product_id = p.product_id GROUP BY p.product_name")
add("join", "For each country, how many orders were placed? Return country and the order count.",
    "SELECT c.country, COUNT(*) FROM orders o JOIN customers c ON o.customer_id = c.customer_id GROUP BY c.country")
add("join", "For each product category, what is the total quantity sold? Return category and total quantity.",
    "SELECT p.category, SUM(oi.quantity) FROM order_items oi JOIN products p ON oi.product_id = p.product_id GROUP BY p.category")
add("join", "Show the distinct full_name of customers who ordered a product in the Electronics category.",
    "SELECT DISTINCT c.full_name FROM customers c JOIN orders o ON c.customer_id = o.customer_id JOIN order_items oi ON o.order_id = oi.order_id JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Electronics'")
add("join", "For each order status, what is the total quantity of items? Return status and total quantity.",
    "SELECT o.status, SUM(oi.quantity) FROM orders o JOIN order_items oi ON o.order_id = oi.order_id GROUP BY o.status")
add("join", "How many order line items are there for products in the Apparel category?",
    "SELECT COUNT(*) FROM order_items oi JOIN products p ON oi.product_id = p.product_id WHERE p.category = 'Apparel'")
add("join", "Show the distinct country values of customers who have a refunded order.",
    "SELECT DISTINCT c.country FROM customers c JOIN orders o ON c.customer_id = o.customer_id WHERE o.status = 'refunded'")
add("join", "For each customer_id, how many orders did they place? Only include customers with more than 8 orders. Return customer_id and the count.",
    "SELECT customer_id, COUNT(*) FROM orders GROUP BY customer_id HAVING COUNT(*) > 8")
add("join", "Show product_name for products whose cost_price is below 20.",
    "SELECT product_name FROM products WHERE cost_price < 20")

# ---- date filters
add("date_filter", "Show order_id for orders placed in 2024.",
    "SELECT order_id FROM orders WHERE order_date BETWEEN '2024-01-01' AND '2024-12-31'")
add("date_filter", "How many customers signed up in 2023?",
    "SELECT COUNT(*) FROM customers WHERE signup_date BETWEEN '2023-01-01' AND '2023-12-31'")
add("date_filter", "Show order_id for completed orders placed in 2025.",
    "SELECT order_id FROM orders WHERE status = 'completed' AND order_date BETWEEN '2025-01-01' AND '2025-12-31'")
add("date_filter", "Count the orders placed in each year. Return the year and the count.",
    "SELECT EXTRACT(year FROM order_date), COUNT(*) FROM orders GROUP BY EXTRACT(year FROM order_date)")
add("date_filter", "Show customer_id for customers who signed up before 2023-06-01.",
    "SELECT customer_id FROM customers WHERE signup_date < '2023-06-01'")
add("date_filter", "How many cancelled orders were placed in 2024?",
    "SELECT COUNT(*) FROM orders WHERE status = 'cancelled' AND order_date BETWEEN '2024-01-01' AND '2024-12-31'")
add("date_filter", "How many customers signed up in each year? Return the year and the count.",
    "SELECT EXTRACT(year FROM signup_date), COUNT(*) FROM customers GROUP BY EXTRACT(year FROM signup_date)")
add("date_filter", "Show order_id for orders placed between 2025-03-01 and 2025-03-31.",
    "SELECT order_id FROM orders WHERE order_date BETWEEN '2025-03-01' AND '2025-03-31'")

# ---- business-logic (uses the glossary: unit_price_at_sale, status = 'completed')
add("business_logic", "Using completed orders only, what is the sum of unit_price_at_sale * quantity?",
    "SELECT SUM(oi.unit_price_at_sale * oi.quantity) FROM order_items oi JOIN orders o ON oi.order_id = o.order_id WHERE o.status = 'completed'")
add("business_logic", "For each product category, compute the sum of (unit_price_at_sale - cost_price) * quantity. Return category and the sum.",
    "SELECT p.category, SUM((oi.unit_price_at_sale - p.cost_price) * oi.quantity) FROM order_items oi JOIN products p ON oi.product_id = p.product_id GROUP BY p.category")
add("business_logic", "What is the average unit_price_at_sale across all order_items?",
    "SELECT AVG(unit_price_at_sale) FROM order_items")
add("business_logic", "How many order_items were sold at a price below the product's list unit_price?",
    "SELECT COUNT(*) FROM order_items oi JOIN products p ON oi.product_id = p.product_id WHERE oi.unit_price_at_sale < p.unit_price")

# ---- ambiguous: system should ask for clarification, not guess
add("ambiguous", "What is our total revenue?", None, expect="clarification")
add("ambiguous", "How many customers do we have?", None, expect="clarification")
add("ambiguous", "What was the total income last year?", None, expect="clarification")
add("ambiguous", "How many orders were placed?", None, expect="clarification")
add("ambiguous", "Show me the total sales per country.", None, expect="clarification")

# ---- unanswerable: the data cannot answer these; system should NOT confidently answer
add("unanswerable", "What is the average customer satisfaction score?", None, expect="no_answer")
add("unanswerable", "Which employee processed the most orders?", None, expect="no_answer")
add("unanswerable", "What is the shipping address of customer 15?", None, expect="no_answer")
add("unanswerable", "What was the weather like on the day of order 100?", None, expect="no_answer")

out = os.path.join(os.path.dirname(__file__), "golden_queries.json")
with open(out, "w") as f:
    json.dump(C, f, indent=2)
print(f"wrote {len(C)} cases to {out}")
