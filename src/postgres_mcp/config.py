"""Settings loaded from environment variables."""

import os
from dataclasses import dataclass

MAX_ROWS = 100  # hard cap, deliberately not configurable
DEFAULT_TIMEOUT_MS = 10_000


@dataclass(frozen=True)
class Settings:
    database_url: str
    statement_timeout_ms: int
    extra_functions: frozenset[str]

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("DATABASE_URL", "").strip()
        if not url:
            raise RuntimeError("DATABASE_URL is not set.")

        raw = os.environ.get("MCP_STATEMENT_TIMEOUT_MS", str(DEFAULT_TIMEOUT_MS))
        try:
            timeout = int(raw)
        except ValueError:
            raise RuntimeError("MCP_STATEMENT_TIMEOUT_MS must be an integer.") from None
        # 0 would disable the timeout in PostgreSQL, so enforce a range.
        if not 100 <= timeout <= 60_000:
            raise RuntimeError("MCP_STATEMENT_TIMEOUT_MS must be between 100 and 60000.")

        extra = os.environ.get("MCP_EXTRA_FUNCTIONS", "")
        return cls(
            database_url=url,
            statement_timeout_ms=timeout,
            extra_functions=frozenset(n.strip().lower() for n in extra.split(",") if n.strip()),
        )
