import pytest

from postgres_mcp.validator import QueryRejected, validate_select


@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "select * from orders where note = 'please delete; drop table x'",
    "-- comment\nSELECT count(*) FROM orders;",
    "WITH t AS (SELECT id FROM orders) SELECT * FROM t",
    "SELECT EXTRACT(year FROM now()), date(now()), coalesce(NULL, 1)",
    "SELECT trim(both ' ' from name), substring(name from 1 for 2) FROM customers",
    "SELECT row_number() OVER (ORDER BY id) FROM orders",
])
def test_allows_reads(sql):
    assert validate_select(sql) == sql


@pytest.mark.parametrize("sql", [
    "",
    "DELETE FROM orders",
    "SELECT 1; DROP TABLE orders",
    "SELECT 1; COMMIT; DELETE FROM orders",
    "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
    "WITH a AS (WITH b AS (UPDATE orders SET id = 1 RETURNING *) SELECT * FROM b) SELECT * FROM a",
    "WITH x AS (SELECT 1) DELETE FROM orders",
    "SELECT * INTO new_table FROM orders",
    "SELECT * FROM orders FOR UPDATE",
    "EXPLAIN ANALYZE DELETE FROM orders",
    "VALUES (1)",
    "TABLE orders",
    "SELECT pg_sleep(100)",
    "SELECT * FROM orders WHERE id IN (SELECT pg_terminate_backend(1))",
    "SELECT set_config('statement_timeout', '0', false)",
    "SELECT query_to_xml('select pg_sleep(1)', true, true, '')",
    "SELECT * FROM ts_stat('select 1')",
    "SELECT dblink_exec('dbname=x', 'DROP TABLE y')",
    "SELECT public.lower('A')",
    "SELECT * FROM pg_catalog.pg_authid",
    "SELECT * FROM pg_stat_activity",
    "not sql at all",
])
def test_rejects_everything_else(sql):
    with pytest.raises(QueryRejected):
        validate_select(sql)


def test_extra_functions_extend_allowlist():
    with pytest.raises(QueryRejected):
        validate_select("SELECT st_area(geom) FROM parcels")
    validate_select("SELECT st_area(geom) FROM parcels", frozenset({"st_area"}))
