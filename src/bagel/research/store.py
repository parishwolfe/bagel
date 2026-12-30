"""Atomic request checkpoints, versioned snapshots and curated observations."""

import json
import sqlite3
import zlib
from datetime import UTC, datetime
from pathlib import Path

from bagel.config import settings


def now():
    return datetime.now(UTC).isoformat()


def database(root: Path | None = None):
    root = root or settings.catalog_path / "research"
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "history.sqlite", timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS snapshots(
      id INTEGER PRIMARY KEY, series TEXT, contract INTEGER, kind TEXT, request TEXT,
      retrieved TEXT, status TEXT, payload BLOB);
    CREATE INDEX IF NOT EXISTS lookup ON snapshots(request,status,id);
    CREATE INDEX IF NOT EXISTS by_series ON snapshots(series,kind,id);
    CREATE TABLE IF NOT EXISTS bars(
      series TEXT, contract INTEGER, resolution TEXT, field TEXT, rth INTEGER,
      session TEXT, start INTEGER, end INTEGER, usable INTEGER, snapshot INTEGER,
      open REAL, high REAL, low REAL, close REAL, volume REAL, vwap REAL, count INTEGER,
      flags TEXT, PRIMARY KEY(contract,resolution,field,rth,start)) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS history ON bars(series,resolution,session);
    CREATE INDEX IF NOT EXISTS revisions ON bars(snapshot);
    CREATE TABLE IF NOT EXISTS sessions(
      contract INTEGER, rth INTEGER, session TEXT, start INTEGER, end INTEGER, zone TEXT,
      PRIMARY KEY(contract,rth,session,start)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS processed(id INTEGER PRIMARY KEY, status TEXT);
    """)
    return db


def encode(value):
    return json.dumps(value, default=str, sort_keys=True, separators=(",", ":"))


def unpack(row):
    return json.loads(zlib.decompress(row["payload"]))


def save(db, key, cid, kind, params, data, status="ok"):
    with db:
        return db.execute(
            "INSERT INTO snapshots(series,contract,kind,request,retrieved,status,payload) VALUES(?,?,?,?,?,?,?)",
            (
                key,
                cid,
                kind,
                encode([key, cid, kind, params]),
                now(),
                status,
                zlib.compress(encode(data).encode()),
            ),
        ).lastrowid


def cached(db, key, cid, kind, params):
    return db.execute(
        "SELECT * FROM snapshots WHERE request=? AND status='ok' ORDER BY id DESC LIMIT 1",
        (encode([key, cid, kind, params]),),
    ).fetchone()


def replay(source, destination, through):
    """Rebuild the curated state as of a committed research checkpoint."""
    if destination.execute("SELECT 1 FROM snapshots LIMIT 1").fetchone():
        raise ValueError("Replay requires an empty research database")
    if not source.execute("SELECT 1 FROM snapshots WHERE id=?", (through,)).fetchone():
        raise ValueError("Unknown snapshot")
    with destination:
        destination.executemany(
            "INSERT INTO snapshots VALUES(?,?,?,?,?,?,?,?)",
            source.execute(
                "SELECT * FROM snapshots WHERE id<=? ORDER BY id", (through,)
            ),
        )
