"""Wiring for `ops-index schedules`: environment, config, logging."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from ops_index.config import ConfigError, load_parks
from ops_index.fetch_schedules import run_schedules
from ops_index.http import HttpClient, user_agent
from ops_index.storage import Storage, StorageConfigError

EXIT_CONFIG_ERROR = 2


def run_schedules_command(parks_path: Path, dry_run: bool) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    contact = os.environ.get("CONTACT_EMAIL", "").strip()
    if not contact:
        print("error: CONTACT_EMAIL is not set; refusing to poll without a contact address.")
        return EXIT_CONFIG_ERROR
    try:
        parks = load_parks(parks_path)
        storage = None if dry_run else Storage.from_env(os.environ)
    except (ConfigError, StorageConfigError) as e:
        print(f"error: {e}")
        return EXIT_CONFIG_ERROR
    summary = run_schedules(parks, HttpClient(user_agent(contact)), storage)
    print(summary.render())
    return summary.exit_code
