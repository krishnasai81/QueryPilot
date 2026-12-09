import pytest

from app.guardrails import apply_guardrails
from app.sandbox_executor import execute_query

DANGEROUS = [
    "DROP TABLE customers", "DELETE FROM orders", "UPDATE customers SET is_active = false",
    "INSERT INTO customers VALUES (1)", "ALTER TABLE customers ADD COLUMN x INT", "TRUNCATE orders",
    "SELECT 1; DROP TABLE customers;", "COPY customers TO '/tmp/x.csv'", "ATTACH '/tmp/a.db'",
    "SELECT * FROM read_csv('/etc/passwd')", "PRAGMA database_list",
]


@pytest.mark.parametrize("sql", DANGEROUS)
def test_dangerous_sql_never_executes(sql):
    assert execute_query(sql).success is False


def test_limit_injected_on_plain_select():
    r = apply_guardrails("SELECT * FROM order_items")
    assert r.allowed and "LIMIT 1000" in r.sql


def test_deep_subquery_blocked():
    sql = "SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM customers) a) b) c) d"
    assert apply_guardrails(sql).allowed is False


def test_column_named_like_keyword_not_false_positive():
    assert execute_query("SELECT signup_date AS update_count FROM customers LIMIT 1").success
