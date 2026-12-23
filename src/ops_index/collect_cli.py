"""Wiring for `ops-index collect`: environment, config, logging. Kept apart from collect.py so the
collection logic can be tested without touching the environment."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from ops_index.collect import run_collect
from ops_index.config import ConfigError, load_parks
from ops_index.http import HttpClient, user_agent
from ops_index.schedule import window_from
from ops_index.schedule_store import schedules_for
from ops_index.sources import ALL_SOURCES
from ops_index.storage import Storage, StorageConfigError, slot_for

EXIT_CONFIG_ERROR = 2


def run_collect_command(parks_path: Path, dry_run: bool, ignore_window: bool = False) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    contact = os.environ.get("CONTACT_EMAIL", "").strip()
    if not contact:
        # CLAUDE.md: the User-Agent must carry the contact email. Never poll anonymously.
        print("error: CONTACT_EMAIL is not set; refusing to poll without a contact address.")
        return EXIT_CONFIG_ERROR
    try:
        parks = load_parks(parks_path)
        storage = None if dry_run else Storage.from_env(os.environ)
    except (ConfigError, StorageConfigError) as e:
        print(f"error: {e}")
        return EXIT_CONFIG_ERROR
    now = datetime.now(UTC)
    # Schedules are read even on a dry run when R2 credentials are present, so a dry run shows
    # the real window. Without credentials every park uses the default window.
    reader = storage if storage is not None else _optional_storage()
    lookup = schedules_for(reader, parks, slot_for(now).date())
    summary = run_collect(
        parks,
        ALL_SOURCES,
        HttpClient(user_agent(contact)),
        storage,
        now=now,
        window=(lambda _park, _slot: True) if ignore_window else window_from(lookup.schedules),
    )
    print(summary.render())
    print(
        f"  schedules: {lookup.found}/{len(parks)} parks have a stored schedule"
        + (
            f", {lookup.errors} read errors (those parks used the default window)"
            if lookup.errors
            else ""
        )
    )
    return summary.exit_code


def _optional_storage() -> Storage | None:
    try:
        return Storage.from_env(os.environ)
    except StorageConfigError:
        return None
