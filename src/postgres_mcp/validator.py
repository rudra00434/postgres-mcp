"""Strict SELECT/WITH validation using PostgreSQL's own parser (libpg_query)."""

from collections.abc import Iterator

from pglast import ast, parse_sql
from pglast.parser import ParseError, scan

MAX_SQL_LENGTH = 10_000

# Allowlist, not denylist: anything unknown is rejected. This keeps out functions
# that sleep, read files, open new connections, or run SQL passed as a string
# (pg_sleep, pg_read_file, dblink, query_to_xml, ts_stat, ...).
ALLOWED_FUNCTIONS = frozenset("""
count sum avg min max array_agg string_agg json_agg jsonb_agg json_object_agg
jsonb_object_agg bool_and bool_or every stddev stddev_pop stddev_samp variance
var_pop var_samp corr covar_pop covar_samp percentile_cont percentile_disc mode
row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value
last_value nth_value
abs ceil ceiling floor round trunc mod power sqrt cbrt exp ln log sign
width_bucket random
lower upper initcap length char_length character_length octet_length substring
substr left right trim ltrim rtrim btrim lpad rpad concat concat_ws replace
translate split_part position strpos overlay reverse format md5 starts_with
regexp_replace regexp_match regexp_matches regexp_split_to_array
regexp_split_to_table regexp_count regexp_like regexp_substr like_escape
similar_to_escape normalize is_normalized
to_char to_number to_date to_timestamp date text int4 int8 float8 numeric
now date_trunc date_part date_bin extract age timezone overlaps make_date
make_interval make_timestamp make_timestamptz clock_timestamp justify_days
justify_hours justify_interval isfinite
generate_series unnest array_length cardinality array_position array_to_string
string_to_array array_upper array_lower
to_json to_jsonb row_to_json json_build_object jsonb_build_object
json_build_array jsonb_build_array json_extract_path json_extract_path_text
jsonb_extract_path jsonb_extract_path_text json_array_length jsonb_array_length
json_array_elements jsonb_array_elements json_array_elements_text
jsonb_array_elements_text json_each jsonb_each json_each_text jsonb_each_text
json_object_keys jsonb_object_keys json_typeof jsonb_typeof jsonb_pretty
jsonb_strip_nulls jsonb_path_query jsonb_path_exists
to_tsvector to_tsquery plainto_tsquery websearch_to_tsquery ts_rank ts_rank_cd
gen_random_uuid pg_typeof
""".split())


class QueryRejected(ValueError):
    """The SQL is not an allowed read-only query."""


def _walk(node: object) -> Iterator[ast.Node]:
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, ast.Node):
            yield item
            stack.extend(getattr(item, name) for name in item)
        elif isinstance(item, (tuple, list)):
            stack.extend(item)


def _check_function(call: ast.FuncCall, allowed: frozenset[str]) -> None:
    parts = [part.sval for part in call.funcname]
    name = parts[-1].lower()
    if len(parts) > 1 and (len(parts) != 2 or parts[0] != "pg_catalog"):
        raise QueryRejected(f"Schema-qualified function '{'.'.join(parts)}' is not allowed.")
    if name not in allowed:
        raise QueryRejected(
            f"Function '{name}' is not on the allowlist. Rewrite the query without it, "
            "or ask the operator to add it to MCP_EXTRA_FUNCTIONS."
        )


def validate_select(sql: str, extra_functions: frozenset[str] = frozenset()) -> str:
    """Return the SQL unchanged if it is a single safe SELECT/WITH query."""
    if not sql.strip():
        raise QueryRejected("The query is empty.")
    if len(sql) > MAX_SQL_LENGTH:
        raise QueryRejected(f"The query is longer than {MAX_SQL_LENGTH} characters.")
    if "\x00" in sql:
        raise QueryRejected("The query contains a NUL character.")

    try:
        statements = parse_sql(sql)
        tokens = [t for t in scan(sql) if "COMMENT" not in t.name]
    except (ParseError, RecursionError) as exc:
        raise QueryRejected(f"SQL could not be parsed: {exc}") from None

    if len(statements) != 1:
        raise QueryRejected("Send exactly one statement.")
    root = statements[0].stmt
    # VALUES and TABLE also parse as SelectStmt, so check the keyword too.
    if not isinstance(root, ast.SelectStmt) or tokens[0].name not in ("SELECT", "WITH"):
        raise QueryRejected("Only queries starting with SELECT or WITH are allowed.")

    allowed = ALLOWED_FUNCTIONS | extra_functions
    for node in _walk(root):
        kind = type(node).__name__
        if kind.endswith("Stmt") and not isinstance(node, ast.SelectStmt):
            raise QueryRejected(f"{kind.removesuffix('Stmt').upper()} is not allowed, even inside WITH.")
        if isinstance(node, ast.SelectStmt) and node.intoClause is not None:
            raise QueryRejected("SELECT INTO is not allowed.")
        if isinstance(node, ast.LockingClause):
            raise QueryRejected("Row locking (FOR UPDATE / FOR SHARE) is not allowed.")
        if isinstance(node, ast.FuncCall):
            _check_function(node, allowed)
        if isinstance(node, ast.RangeVar):
            schema = node.schemaname or ""
            if schema.startswith("pg_") or node.relname.startswith("pg_"):
                raise QueryRejected("System catalogs are not accessible. Use list_tables or describe_table.")
    return sql
