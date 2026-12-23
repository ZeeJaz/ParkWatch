"""R2 (S3-compatible) storage for raw snapshots and raw responses.

Paths (PLAN §5.1), all UTC:
    raw/{source}/{YYYY}/{MM}/{DD}/{park_id}/{HHMM}.jsonl.gz           parsed snapshots
    raw_response/{source}/{YYYY}/{MM}/{DD}/{park_id}/{HHMM}.json.gz   the response as received

`HHMM` is the poll *slot*, not the exact poll time. Slots are 15 minutes wide and anchored to the
cron minutes (07, 22, 37, 52). That makes a re-run of the same slot overwrite its files instead of
adding a second poll, which would otherwise double-count in completeness (K6) and split downtime
runs (K2). The exact time is kept in each row's `polled_at`. A run delayed past its slot boundary
(over 15 minutes) overwrites the next slot's file; `concurrency: collect` limits how often that can
happen, and K6 would show the missing poll.

Operating schedules (PLAN §5.2, M1.5), one file per park per UTC fetch date:
    schedules/{source}/{YYYY}/{MM}/{DD}/{park_id}.json.gz     parsed ScheduleRecord
    raw_response/schedules/{source}/{YYYY}/{MM}/{DD}/{park_id}.json.gz   the response as received
A re-run on the same day overwrites the same file. Older files are never changed, so the schedule
that was in force on any past day can always be reconstructed.

Raw responses are kept 60 days (PLAN §5.1). Expiry is an R2 lifecycle rule on the `raw_response/`
prefix, set in the Cloudflare dashboard. This module does not delete anything.

Credentials come only from environment variables (CLAUDE.md).
"""

from __future__ import annotations

import gzip
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

import boto3
from botocore.config import Config

from ops_index.models import ScheduleRecord, Snapshot, require_utc

SLOT_MINUTES = 15
SLOT_ANCHOR_MINUTE = 7  # first cron minute; PLAN §7 M1.4 uses 7, 22, 37, 52

REQUIRED_ENV = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")


class StorageConfigError(RuntimeError):
    pass


def slot_for(polled_at: datetime) -> datetime:
    """Start of the 15-minute slot containing `polled_at`, in UTC.

    Examples: 08:07:00 -> 08:07; 08:21:59 -> 07:52; 08:22:00 -> 08:22; 00:03 -> 23:52 the day
    before. Slots roll back across the hour and the date, so the path date is the slot's date.
    """
    t = require_utc(polled_at)
    minutes = t.hour * 60 + t.minute
    offset = (minutes - SLOT_ANCHOR_MINUTE) % SLOT_MINUTES
    return t.replace(second=0) - timedelta(minutes=offset)


def _key(prefix: str, source: str, park_id: str, slot: datetime, ext: str) -> str:
    s = require_utc(slot)
    return f"{prefix}/{source}/{s:%Y}/{s:%m}/{s:%d}/{park_id}/{s:%H%M}.{ext}"


def snapshots_key(source: str, park_id: str, slot: datetime) -> str:
    return _key("raw", source, park_id, slot, "jsonl.gz")


def raw_response_key(source: str, park_id: str, slot: datetime) -> str:
    return _key("raw_response", source, park_id, slot, "json.gz")


def _day_key(prefix: str, source: str, day: date, park_id: str) -> str:
    return f"{prefix}/{source}/{day:%Y}/{day:%m}/{day:%d}/{park_id}.json.gz"


def schedule_key(source: str, park_id: str, day: date) -> str:
    return _day_key("schedules", source, day, park_id)


def schedule_raw_key(source: str, park_id: str, day: date) -> str:
    return _day_key("raw_response/schedules", source, day, park_id)


def _gzip(data: bytes) -> bytes:
    return gzip.compress(data, mtime=0)  # mtime=0: same input gives byte-identical output


class Storage:
    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self.bucket = bucket

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Storage:
        missing = [k for k in REQUIRED_ENV if not env.get(k)]
        if missing:
            raise StorageConfigError(f"missing environment variables: {', '.join(missing)}")
        client = boto3.client(
            "s3",
            endpoint_url=f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
            aws_access_key_id=env["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=env["R2_SECRET_ACCESS_KEY"],
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                connect_timeout=10,
                read_timeout=30,
                retries={"max_attempts": 3, "mode": "standard"},
                # boto3 >= 1.36 adds CRC checksums by default; only send them when required.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        return cls(client, env["R2_BUCKET"])

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        # put_object replaces any existing object, which is what makes re-runs idempotent.
        self._client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=content_type)

    def put_snapshots(self, source: str, park_id: str, slot: datetime, rows: list[Snapshot]) -> str:
        if not rows:
            raise ValueError("refusing to write an empty snapshot file")
        key = snapshots_key(source, park_id, slot)
        text = "\n".join(r.to_json() for r in rows) + "\n"
        self._put(key, _gzip(text.encode("utf-8")), "application/gzip")
        return key

    def put_raw_response(self, source: str, park_id: str, slot: datetime, body: bytes) -> str:
        key = raw_response_key(source, park_id, slot)
        self._put(key, _gzip(body), "application/gzip")
        return key

    def put_schedule(self, record: ScheduleRecord) -> str:
        key = schedule_key(record.source, record.park_id, record.fetch_date)
        self._put(key, _gzip(record.to_json().encode("utf-8")), "application/gzip")
        return key

    def put_schedule_raw(self, source: str, park_id: str, day: date, body: bytes) -> str:
        key = schedule_raw_key(source, park_id, day)
        self._put(key, _gzip(body), "application/gzip")
        return key

    def read_schedule(self, key: str) -> ScheduleRecord:
        return ScheduleRecord.from_json(self.read_object(key).decode("utf-8"))

    def read_object(self, key: str) -> bytes:
        resp = self._client.get_object(Bucket=self.bucket, Key=key)
        body: bytes = resp["Body"].read()
        return gzip.decompress(body)

    def read_snapshots(self, key: str) -> list[Snapshot]:
        text = self.read_object(key).decode("utf-8")
        return [Snapshot.from_json(line) for line in text.splitlines() if line]

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            resp = self._client.list_objects_v2(**kwargs)
            keys.extend(o["Key"] for o in resp.get("Contents", []))
            if not resp.get("IsTruncated"):
                return keys
            token = resp["NextContinuationToken"]
