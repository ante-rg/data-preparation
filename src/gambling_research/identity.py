"""Exact source-identity checks for a batch of admitted observations."""
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
import sqlite3


class EventIdentityRegistry:
    """Track event IDs on scratch disk without retaining the corpus in memory."""

    def __init__(self, scratch_path: Path):
        self.scratch_path = scratch_path
        self.sources: dict[str, int] = {}
        self.accounts: dict[str, str] = {}

    def __enter__(self):
        self.connection = sqlite3.connect(self.scratch_path)
        try:
            # The registry is disposable and never read by a published bundle.
            self.connection.execute("PRAGMA synchronous = OFF")
            self.connection.execute(
                "CREATE TABLE events (event_id TEXT PRIMARY KEY, source INTEGER NOT NULL, "
                "record INTEGER NOT NULL) WITHOUT ROWID"
            )
        except BaseException:
            self.connection.close()
            raise
        return self

    def __exit__(self, *exc):
        self.connection.close()

    def add_account(self, player_id: str, source: str) -> None:
        if not player_id.strip():
            raise ValueError(f"Blank player_id in account mapping for {source}")
        previous = self.accounts.setdefault(player_id, source)
        if previous != source:
            raise ValueError(f"Player ID {player_id!r} appears in multiple histories: {previous}, {source}")
        self.sources.setdefault(source, len(self.sources))

    def add_events(self, source: str, events: Iterable[tuple[str, int]]) -> None:
        """Idempotently register one window's (event ID, physical CSV record) pairs."""
        source_id = self.sources[source]
        rows = [(event_id, source_id, int(record)) for event_id, record in events]
        if not rows:
            return
        with self.connection, closing(self.connection.cursor()) as cursor:
            cursor.executemany(
                "INSERT INTO events VALUES (?, ?, ?) ON CONFLICT(event_id) DO NOTHING", rows
            )
            if cursor.rowcount == len(rows):
                return
            # Slow path handles overlapping windows and explains actual conflicts.
            for event_id, file_id, record in rows:
                previous = cursor.execute(
                    "SELECT source, record FROM events WHERE event_id = ?", (event_id,)
                ).fetchone()
                if previous != (file_id, record):
                    previous_file, previous_record = previous
                    previous_source = next(key for key, value in self.sources.items() if value == previous_file)
                    raise ValueError(
                        f"Duplicate event_id {event_id!r} at {previous_source} record "
                        f"{previous_record} and {source} record {record}"
                    )
