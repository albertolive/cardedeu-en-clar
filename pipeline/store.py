"""Small, portable SQL boundary. Identical statements on SQLite and D1."""

import json
import os
import re
import sqlite3
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / "var"


def town_dir(town):
    if not re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", town):
        raise ValueError("Identificador de municipi invàlid")
    return ROOT / "municipis" / town


def config(town):
    return json.loads((town_dir(town) / "municipi.json").read_text())


class Local:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row

    def execute(self, sql, *params):
        with self.db:
            return [dict(row) for row in self.db.execute(sql, params)]

    def close(self):
        self.db.close()


class D1:
    def __init__(self, *, read_only=False):
        self.read_only = read_only
        account = os.environ["CF_ACCOUNT_ID"]
        database = os.environ["D1_DATABASE_ID"]
        self.url = (
            f"https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{database}/query"
        )
        self.client = httpx.Client(
            headers={
                "Authorization": "Bearer "
                + os.environ["D1_READ_TOKEN" if read_only else "D1_TOKEN"]
            },
            timeout=35,
        )

    def execute(self, sql, *params):
        if self.read_only and (not re.match(r"^\s*SELECT\s", sql, re.IGNORECASE) or ";" in sql):
            raise ValueError("L’accés de lectura només admet una consulta SELECT")
        response = self.client.post(self.url, json={"sql": sql, "params": params})
        response.raise_for_status()
        payload = response.json()
        if not payload.get("success") or not payload["result"][0]["success"]:
            raise RuntimeError("Error de consulta D1")
        return payload["result"][0]["results"]

    def close(self):
        self.client.close()


def migrate(db):
    for migration in sorted((ROOT / "pipeline" / "migrations").glob("*.sql")):
        for statement in migration.read_text().split(";"):
            if statement.strip():
                db.execute(statement)


def connect():
    VAR.mkdir(exist_ok=True)
    if os.getenv("STORAGE", "sqlite") not in ("sqlite", "d1"):
        raise ValueError("STORAGE ha de ser sqlite o d1")
    db = D1() if os.getenv("STORAGE") == "d1" else Local(VAR / "ledger.sqlite")
    migrate(db)
    return db
