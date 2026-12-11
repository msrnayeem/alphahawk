from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class AuditLog:
    """Append-only JSONL record of every decision and order."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def write(self, event: str, **data: Any) -> None:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "event": event,
            **data,
        }
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, default=str) + "\n")
        except OSError:
            # Never let logging break trading logic.
            pass
