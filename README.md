# postgres-mcp

A read-only PostgreSQL MCP server for Claude, built with FastMCP and run over stdio.

| Kind | Name | Purpose |
|---|---|---|
| Tool | `list_tables` | Tables and views in `public` |
| Tool | `describe_table` | Columns and constraints |
| Tool | `run_select` | One `SELECT`/`WITH` query, at most 100 rows |
| Resource | `db://schema` | Public schema with column metadata |
| Prompt | `sql_helper` | Inspect the schema, then answer |

## Setup

Needs [uv](https://docs.astral.sh/uv/), Python 3.10+ and PostgreSQL.

```bash
cd postgres-mcp
uv sync
uv run pytest
```

To recreate the project from scratch instead:

```bash
uv init --package postgres-mcp && cd postgres-mcp
uv add "mcp[cli]>=1.28,<2" "psycopg[binary]>=3.2,<4" "pglast>=7,<9"
uv add --dev pytest
```

Create the database role (do not connect Claude as `postgres` or the table owner):

```bash
psql -d mydb -v password='use-a-long-random-password' -f sql/create_readonly_role.sql
```

Run by hand (it waits silently for an MCP client; Ctrl+C to stop):

```bash
export DATABASE_URL="postgresql://mcp_readonly:PASSWORD@localhost:5432/mydb"
uv run postgres-mcp
```

PowerShell: `$env:DATABASE_URL="postgresql://..."`. Percent-encode special characters
in the password (`@` is `%40`). For a remote database, add `?sslmode=verify-full`
(or at least `sslmode=require`).

Test interactively (needs Node.js):

```bash
npx @modelcontextprotocol/inspector uv run postgres-mcp
```

## Claude Desktop

Open the config with **Settings > Desktop app > Manage (next to Extensions) >
Local MCP servers > Edit config**. Merge in `claude_desktop_config.example.json`,
using the absolute project path (on Windows, double each backslash). Then quit
Claude completely and reopen it. If `uv` is not found, use its full path
(`which uv`, or `where uv` on Windows).

## Claude Code

```bash
claude mcp add --env DATABASE_URL="postgresql://mcp_readonly:PASSWORD@localhost:5432/mydb" \
  --transport stdio postgres -- uv --directory /ABSOLUTE/PATH/TO/postgres-mcp run postgres-mcp
```

Keep another option between `--env` and the server name, as above. Check with `/mcp`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | required | Connection string |
| `MCP_STATEMENT_TIMEOUT_MS` | `10000` | 100 to 60000 |
| `MCP_EXTRA_FUNCTIONS` | empty | Comma-separated function names to allow. Add only side-effect-free ones |

## Security layers

1. A least-privilege database role (the real boundary).
2. `BEGIN READ ONLY`, always rolled back, on a fresh connection per call.
3. Parser-based validation: one `SELECT`/`WITH`, no DML in CTEs, no `INTO` or locks,
   function allowlist, no `pg_*` relations.
4. Server-side cursor, 100-row cap, cell and result size caps, statement and lock timeouts.

## Limits to know

- The validator cannot see inside views, custom operators or casts. `alias.func`
  attribute notation can also call a function that takes a row. Don't grant the
  role access to anything that reaches unsafe functions.
- Query results are sent to the model. Don't grant access to secrets or personal
  data Claude should not see. Stored text can contain prompt injection.
- `pglast` is GPLv3+. Check that this suits you before redistributing.
