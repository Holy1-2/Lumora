"""Allow ``python -m app`` to launch Lumora."""

from __future__ import annotations

from app.application import run

if __name__ == "__main__":
    raise SystemExit(run())
