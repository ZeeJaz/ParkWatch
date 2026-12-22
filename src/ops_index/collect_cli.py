"""Wiring for `ops-index collect`: environment, config, logging. Kept apart from collect.py so the
collection logic can be tested without touching the environment."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from ops_index.collect import run_collect
from ops_index.config import ConfigError, load_parks
from ops_index.http import HttpClient, user_agent
from ops_index.schedule import default_window
from ops_index.sources import ALL_SOURCES
from ops_index.storage import Storage, StorageConfigError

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
    summary = run_collect(
        parks,
        ALL_SOURCES,
        HttpClient(user_agent(contact)),
        storage,
        window=(lambda _park, _slot: True) if ignore_window else default_window,
    )
    print(summary.render())
    return summary.exit_code
