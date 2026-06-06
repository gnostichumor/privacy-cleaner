"""Seed the database from data/brokers.yaml."""

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

import aiosqlite
import yaml

from app.db import init_db, insert_brokers

logger = logging.getLogger(__name__)


async def main(yaml_path: str = "data/brokers.yaml", db_path: str = "/app/state.db") -> None:
    brokers_path = Path(yaml_path)
    if not brokers_path.exists():
        print(f"{yaml_path} not found")
        sys.exit(1)

    data: dict[str, Any] = yaml.safe_load(brokers_path.read_text()) or {}
    if not data or "brokers" not in data or not data["brokers"]:
        print(f"No brokers defined in {yaml_path}")
        return

    brokers = data["brokers"]

    async with aiosqlite.connect(db_path) as db:
        await init_db(db)
        count = 0
        methods: dict[str, int] = {}
        for broker in brokers:
            try:
                rowid = await insert_brokers(db, [broker])
                if rowid > 0:
                    count += 1
                    m = broker.get("method", "unknown")
                    methods[m] = methods.get(m, 0) + 1
            except KeyError as e:
                logger.warning("Skipping malformed broker entry: missing field %s", e)
            except Exception as e:
                logger.warning("Skipping broker entry due to error: %s", e)

    summary = ", ".join(f"{v} {k}" for k, v in sorted(methods.items()))
    print(f"Imported {count} brokers: {summary}")


if __name__ == "__main__":
    asyncio.run(main())
