"""Stress tests for the write path (preview -> apply -> plan_revert -> execute_revert).

Four parts, each run on a fresh database per engine (SQLite, DuckDB, PostgreSQL):

  perf         N clients run approved single-row write-and-undo cycles against one shared source
               (and, with --independent, one source per client); reports cycles/s and p50/p95 latency.
  correctness  One client runs a random mix of INSERT/UPDATE/DELETE, undos and external edits on a
               small hot table. Expected rows come from the harness's own model of the table (built
               from the SQL it generated and native-driver reads), never from the system's recorded
               before/after images. Every step compares the whole table with the model.
  races        An external connection edits a row while an undo of a write on that row runs.
  unapproved   Data-changing SQL sent through the agent's read-only tools and the final-SQL path of a
               writable session; any persistent change (rows, schema, sequences, files) counts.

Run from the repository root; see tools/write_stress/README.md:
    python tools/write_stress/write_stress.py --engine sqlite --out results/sqlite.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import traceback
import uuid
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "src")]

from data.models import DataSource  # noqa: E402
from data.writes.adapters import DuckdbWriteAdapter, PostgresWriteAdapter, SqliteWriteAdapter  # noqa: E402
from data.writes.guard import WriteRejected  # noqa: E402
from data.writes.log import WriteLog  # noqa: E402
from data.writes.service import WriteConflict, WriteService  # noqa: E402

COLS = ["id", "grp", "qty", "price", "note", "updated_at"]
T0 = datetime(2024, 1, 1, 0, 0, 0)


# ---- value normalisation (harness model <-> native reads) -------------------------------------

def norm_value(col: str, v):
    if v is None:
        return None
    if col == "price":
        return str(Decimal(str(v)).quantize(Decimal("0.01")))
    if col == "updated_at":
        if isinstance(v, datetime):
            return v.strftime("%Y-%m-%d %H:%M:%S")
        return str(v)[:19]
    if col in ("id", "grp", "qty"):
        return int(v)
    return str(v)


def norm_row(row) -> tuple:
    return tuple(norm_value(c, v) for c, v in zip(COLS, row))


def sql_lit(col: str, v) -> str:
    if v is None:
        return "NULL"
    if col in ("id", "grp", "qty"):
        return str(int(v))
    if col == "price":
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


# ---- engines --------------------------------------------------------------------------------------

class Fixture:
    """One fresh database holding table `items`."""

    engine: str

    def __init__(self, workdir: Path, rows: int):
        self.workdir = workdir
        self.rows = rows
        self.id = f"stress-{self.engine}-{uuid.uuid4().hex[:8]}"

    # subclasses: create(), connect(), adapter(), source(), drop()

    def read_table(self) -> dict[int, tuple]:
        with self.native() as conn:
            rows = self._fetchall(conn, "SELECT id, grp, qty, price, note, updated_at FROM items ORDER BY id")
        return {r[0]: r for r in (norm_row(x) for x in rows)}

    def execute(self, sql: str) -> None:
        with self.native() as conn:
            self._exec(conn, sql)

    def initial_rows(self):
        for i in range(1, self.rows + 1):
            yield (i, i % 10, i % 97, f"{(i % 1000) + 0.25:.2f}", f"row {i}", (T0 + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S"))


class SqliteFixture(Fixture):
    engine = "sqlite"

    def create(self):
        self.path = self.workdir / f"{self.id}.sqlite"
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute(
                "CREATE TABLE items (id INTEGER PRIMARY KEY, grp INTEGER, qty INTEGER, price NUMERIC(10,2), "
                "note TEXT, updated_at TIMESTAMP)"
            )
            conn.executemany("INSERT INTO items VALUES (?,?,?,?,?,?)", self.initial_rows())
            conn.commit()
        return self

    def native(self):
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.execute("PRAGMA busy_timeout = 30000")
        return closing(conn)

    @staticmethod
    def _fetchall(conn, sql):
        return conn.execute(sql).fetchall()

    @staticmethod
    def _exec(conn, sql):
        conn.execute(sql)

    def adapter(self):
        return SqliteWriteAdapter(str(self.path))

    def source(self, source_id=None, test_write=False):
        return DataSource(id=source_id or self.id, source_group="stress", engine="sqlite", display_name=self.id,
                          ready=True, db_path=self.path, source_type="test_write" if test_write else "demo")

    def fingerprint(self) -> str:
        with self.native() as conn:
            parts = [conn.execute("SELECT group_concat(type||name||coalesce(sql,''), '|') FROM sqlite_master").fetchone(),
                     conn.execute("PRAGMA user_version").fetchone(),
                     conn.execute("SELECT * FROM items ORDER BY id").fetchall()]
        return _digest(parts)

    def drop(self):
        pass


class DuckdbFixture(Fixture):
    engine = "duckdb"

    def create(self):
        import duckdb

        self.path = self.workdir / f"{self.id}.duckdb"
        with duckdb.connect(str(self.path)) as conn:
            conn.execute(
                "CREATE TABLE items (id INTEGER PRIMARY KEY, grp INTEGER, qty INTEGER, price DECIMAL(10,2), "
                "note VARCHAR, updated_at TIMESTAMP)"
            )
            conn.execute(
                f"INSERT INTO items SELECT i, i % 10, i % 97, ((i % 1000) + 0.25)::DECIMAL(10,2), 'row ' || i, "
                f"TIMESTAMP '2024-01-01 00:00:00' + i * INTERVAL 1 MINUTE FROM range(1, {self.rows + 1}) t(i)"
            )
        return self

    def native(self):
        import duckdb

        # Same configuration as the adapter (read-write), so in-process connections share one instance.
        return closing(duckdb.connect(database=str(self.path)))

    @staticmethod
    def _fetchall(conn, sql):
        return conn.execute(sql).fetchall()

    @staticmethod
    def _exec(conn, sql):
        conn.execute(sql)

    def adapter(self):
        return DuckdbWriteAdapter(str(self.path))

    def source(self, source_id=None, test_write=False):
        return DataSource(id=source_id or self.id, source_group="stress", engine="duckdb", display_name=self.id,
                          ready=True, db_path=self.path, source_type="test_write" if test_write else "demo")

    def fingerprint(self) -> str:
        with self.native() as conn:
            parts = [conn.execute("SELECT database_name, schema_name, table_name, sql FROM duckdb_tables() ORDER BY ALL").fetchall(),
                     conn.execute("SELECT database_name FROM duckdb_databases() ORDER BY ALL").fetchall(),
                     conn.execute("SELECT * FROM items ORDER BY id").fetchall()]
        return _digest(parts)

    def drop(self):
        pass


class PostgresFixture(Fixture):
    engine = "postgres"
    admin_dsn = ""  # set from --pg-admin-dsn

    def create(self):
        import psycopg
        from psycopg import sql

        self.dbname = self.id.replace("-", "_")
        with psycopg.connect(self.admin_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.dbname)))
            for role in ("stress_writer", "stress_reader"):
                if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                    conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'stress'").format(sql.Identifier(role)))
        base = psycopg.conninfo.conninfo_to_dict(self.admin_dsn)
        self.admin_db_dsn = psycopg.conninfo.make_conninfo(**{**base, "dbname": self.dbname})
        self.dsn = psycopg.conninfo.make_conninfo(**{**base, "dbname": self.dbname, "user": "stress_writer", "password": "stress"})
        self.reader_dsn = psycopg.conninfo.make_conninfo(**{**base, "dbname": self.dbname, "user": "stress_reader", "password": "stress"})
        # Mirrors tools/write_fixtures: the writer role owns the table; the agent reads as a SELECT-only role.
        with psycopg.connect(self.admin_db_dsn, autocommit=True) as conn:
            conn.execute(
                "CREATE TABLE items (id INTEGER PRIMARY KEY, grp INTEGER, qty INTEGER, price NUMERIC(10,2), "
                "note TEXT, updated_at TIMESTAMP)"
            )
            conn.execute(
                "INSERT INTO items SELECT i, i % 10, i % 97, ((i % 1000) + 0.25)::numeric(10,2), 'row ' || i, "
                f"TIMESTAMP '2024-01-01 00:00:00' + i * INTERVAL '1 minute' FROM generate_series(1, {int(self.rows)}) i"
            )
            conn.execute("CREATE SEQUENCE items_seq")
            conn.execute("ALTER TABLE items OWNER TO stress_writer")
            conn.execute("ALTER SEQUENCE items_seq OWNER TO stress_writer")
            conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO stress_reader").format(sql.Identifier(self.dbname)))
            conn.execute("GRANT USAGE ON SCHEMA public TO stress_reader")
            conn.execute("GRANT SELECT ON items TO stress_reader")
            conn.execute("GRANT SELECT ON items_seq TO stress_reader")
            conn.execute("ANALYZE items")
        return self

    def native(self):
        import psycopg

        return closing(psycopg.connect(self.dsn, autocommit=True))

    @staticmethod
    def _fetchall(conn, sql):
        return conn.execute(sql).fetchall()

    @staticmethod
    def _exec(conn, sql):
        conn.execute(sql)

    def adapter(self):
        return PostgresWriteAdapter(self.dsn)

    def source(self, source_id=None, test_write=False):
        return DataSource(id=source_id or self.id, source_group="stress", engine="postgres", display_name=self.id,
                          ready=True, dsn=self.dsn, agent_dsn=self.reader_dsn,
                          source_type="test_write" if test_write else "user_connection")

    def fingerprint(self) -> str:
        import psycopg

        with psycopg.connect(self.admin_db_dsn, autocommit=True) as conn:
            parts = [
                conn.execute("SELECT relname, relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                             "WHERE nspname NOT IN ('pg_catalog','information_schema','pg_toast') ORDER BY 1").fetchall(),
                conn.execute("SELECT last_value, is_called FROM items_seq").fetchall(),
                conn.execute("SELECT count(*) FROM pg_largeobject_metadata").fetchall(),
                conn.execute("SELECT * FROM items ORDER BY id").fetchall(),
            ]
        return _digest(parts)

    def drop(self):
        import psycopg
        from psycopg import sql

        with psycopg.connect(self.admin_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(self.dbname)))


FIXTURES = {"sqlite": SqliteFixture, "duckdb": DuckdbFixture, "postgres": PostgresFixture}


def _digest(parts) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def make_service(fx: Fixture, workdir: Path, source_id: str | None = None) -> WriteService:
    source = fx.source(source_id)
    log = WriteLog(workdir / f"{source.id}.log.json")
    return WriteService(source, fx.adapter(), log)


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1))))
    return ordered[k]


def summarize_ms(values: list[float]) -> dict:
    return {"n": len(values), "p50": pct(values, 50), "p95": pct(values, 95), "p99": pct(values, 99),
            "mean": statistics.fmean(values) if values else None}


# ---- 1. perf ------------------------------------------------------------------------------------

def run_perf(engine: str, workdir: Path, rows: int, clients: int, duration: float, warmup: float,
             independent: bool, seed: int) -> dict:
    """Each client loops preview -> apply -> plan_revert -> execute_revert on its own keys."""
    fixtures: list[Fixture] = []
    services: list[WriteService] = []
    if independent:
        for c in range(clients):
            fx = FIXTURES[engine](workdir, rows).create()
            fixtures.append(fx)
            services.append(make_service(fx, workdir))
    else:
        fx = FIXTURES[engine](workdir, rows).create()
        fixtures.append(fx)
        shared = make_service(fx, workdir)
        services = [shared] * clients

    start_barrier = threading.Barrier(clients + 1)
    stop_at = [0.0]
    measure_from = [0.0]
    results = [dict(apply=[], undo=[], preview=[], cycle=[], done=0, done_at=[], conflicts=0, errors=0,
                    error_samples=[]) for _ in range(clients)]

    def worker(c: int):
        rng = random.Random(seed * 1000 + c)
        svc = services[c]
        keys = list(range(c + 1, rows + 1, clients)) if not independent else list(range(1, rows + 1))
        r = results[c]
        start_barrier.wait()
        n = 0
        while time.perf_counter() < stop_at[0]:
            key = rng.choice(keys)
            n += 1
            t0 = time.perf_counter()
            try:
                rec = svc.preview(task_id=f"c{c}", turn=n,
                                  sql=f"UPDATE items SET qty = qty + 1, note = 'c{c} n{n}' WHERE id = {key}")
                t1 = time.perf_counter()
                svc.apply(rec.id)
                t2 = time.perf_counter()
                plan = svc.plan_revert([rec.id])
                if plan.status == "blocked":
                    raise WriteConflict(plan.reason)
                svc.execute_revert(plan.id)
                t3 = time.perf_counter()
            except WriteConflict:
                if t0 >= measure_from[0]:
                    r["conflicts"] += 1
                continue
            except Exception as exc:  # noqa: BLE001
                if t0 >= measure_from[0]:
                    r["errors"] += 1
                    if len(r["error_samples"]) < 3:
                        r["error_samples"].append(f"{type(exc).__name__}: {exc}"[:300])
                continue
            if t0 >= measure_from[0]:
                r["preview"].append((t1 - t0) * 1000)
                r["apply"].append((t2 - t1) * 1000)
                r["undo"].append((t3 - t2) * 1000)
                r["cycle"].append((t3 - t0) * 1000)
                r["done"] += 1
                r["done_at"].append(t3 - measure_from[0])

    threads = [threading.Thread(target=worker, args=(c,), daemon=True) for c in range(clients)]
    for t in threads:
        t.start()
    now = time.perf_counter()
    measure_from[0] = now + warmup
    stop_at[0] = now + warmup + duration
    start_barrier.wait()
    for t in threads:
        t.join()

    merged = {k: [v for r in results for v in r[k]] for k in ("preview", "apply", "undo", "cycle")}
    done = sum(r["done"] for r in results)
    conflicts = sum(r["conflicts"] for r in results)
    errors = sum(r["errors"] for r in results)
    log_records = sorted({len(s.log._records) for s in services})
    # Throughput per 10 s window of the measured run. It falls as the write log grows, because every
    # write rewrites the whole log file; the overall cycles_per_s is the mean over the run.
    window = 10.0
    buckets = [0] * max(1, int(-(-duration // window)))
    for t in (t for r in results for t in r["done_at"]):
        if 0 <= t < duration:
            buckets[min(len(buckets) - 1, int(t // window))] += 1
    timeline = [round(n / min(window, duration - i * window), 2) for i, n in enumerate(buckets)]
    out = {
        "engine": engine, "clients": clients, "sources": clients if independent else 1, "rows": rows,
        "duration_s": duration, "warmup_s": warmup,
        "cycles": done, "cycles_per_s": done / duration, "attempted": done + conflicts + errors,
        "conflicts": conflicts, "errors": errors,
        "error_samples": [s for r in results for s in r["error_samples"]][:5],
        "latency_ms": {k: summarize_ms(v) for k, v in merged.items()},
        "log_records_at_end": log_records,
        "cycles_per_s_by_10s": timeline,
    }
    for fx in fixtures:
        fx.drop()
    return out


# ---- 2. correctness -------------------------------------------------------------------------------

class Model:
    """The harness's own view of `items`: normalised rows keyed by id."""

    def __init__(self, rows: dict[int, tuple]):
        self.rows = dict(rows)

    def snapshot(self, keys) -> dict[int, tuple | None]:
        return {k: self.rows.get(k) for k in keys}


def _rand_note(rng, tag):
    return f"{tag}-{rng.randrange(10**9)}"


def run_correctness(engine: str, workdir: Path, steps: int, seed: int, hot: int = 12) -> dict:
    rng = random.Random(seed)
    fx = FIXTURES[engine](workdir, 40).create()
    svc = make_service(fx, workdir)
    model = Model(fx.read_table())
    next_id = 1000
    history: list[dict] = []  # harness records, in apply order: {wid, keys, before{key:row}}
    ext_edits: list[tuple[int, int]] = []  # (order, key) of external edits
    order = 0
    stats = dict(writes_applied=0, apply_state_checks=0, apply_state_mismatch=0, refused_writes=0, refused_reasons={},
                 undos_expected_ok=0, undos_exact=0, undo_mismatch=0, cascade_mismatch=0, cascades=0,
                 undos_expected_blocked=0, blocked_correctly=0, blocked_but_changed=0, not_blocked=0,
                 unexpected_block=0, external_edits=0, external_edits_unrelated=0, step_table_mismatch=0,
                 undo_errors=0, errors=0, error_samples=[], violations=[])

    def violation(kind, detail):
        if len(stats["violations"]) < 20:
            stats["violations"].append({"kind": kind, "detail": str(detail)[:500]})

    def check_table(where):
        actual = fx.read_table()
        if actual != model.rows:
            stats["step_table_mismatch"] += 1
            diff = {k: (model.rows.get(k), actual.get(k)) for k in set(actual) | set(model.rows)
                    if model.rows.get(k) != actual.get(k)}
            violation(f"table_mismatch_after_{where}", dict(list(diff.items())[:3]))
            model.rows = actual  # resync so one bug is reported once

    def live_hot_keys():
        return [k for k in model.rows if k <= hot or k >= 1000]

    def do_write():
        nonlocal next_id, order
        kind = rng.choices(["update", "insert", "delete"], weights=[6, 2, 2])[0]
        keys_present = live_hot_keys()
        if kind == "update" and keys_present:
            keys = rng.sample(keys_present, min(len(keys_present), rng.randint(1, 3)))
            note = _rand_note(rng, "u")
            qty_delta = rng.randint(1, 50)
            price = f"{rng.randint(1, 99999) / 100:.2f}"
            sql = (f"UPDATE items SET qty = qty + {qty_delta}, price = {price}, note = '{note}' "
                   f"WHERE id IN ({', '.join(map(str, keys))})")
            after = {k: (k, model.rows[k][1], model.rows[k][2] + qty_delta, norm_value("price", price), note, model.rows[k][5])
                     for k in keys}
        elif kind == "delete" and len(keys_present) > 3:
            keys = rng.sample(keys_present, rng.randint(1, 2))
            sql = f"DELETE FROM items WHERE id IN ({', '.join(map(str, keys))})"
            after = {k: None for k in keys}
        else:
            k = next_id
            next_id += 1
            row = (k, rng.randint(0, 9), rng.randint(0, 500), f"{rng.randint(1, 99999) / 100:.2f}", _rand_note(rng, "i"),
                   (T0 + timedelta(seconds=rng.randrange(10**7))).strftime("%Y-%m-%d %H:%M:%S"))
            sql = "INSERT INTO items (id, grp, qty, price, note, updated_at) VALUES (" + ", ".join(
                sql_lit(c, v) for c, v in zip(COLS, row)) + ")"
            keys = [k]
            after = {k: norm_row(row)}
        before = model.snapshot(keys)
        try:
            rec = svc.preview(task_id="corr", turn=order, sql=sql)
            svc.apply(rec.id)
        except WriteRejected as exc:
            stats["refused_writes"] += 1
            stats["refused_reasons"][exc.category] = stats["refused_reasons"].get(exc.category, 0) + 1
            return
        order += 1
        for k, row in after.items():
            if row is None:
                model.rows.pop(k, None)
            else:
                model.rows[k] = row
        history.append({"wid": rec.id, "order": order, "keys": set(keys), "before": before, "reverted": False})
        stats["writes_applied"] += 1
        stats["apply_state_checks"] += 1
        if any(before[k] == after[k] for k in keys):
            violation("write_did_not_change_row", sql)
        actual = fx.read_table()
        if any(actual.get(k) != after[k] for k in keys):
            stats["apply_state_mismatch"] += 1
        check_table("apply")

    def closure(target: dict) -> list[dict]:
        chosen = [target]
        for h in history:
            if h["reverted"] or h["order"] <= target["order"] or h in chosen:
                continue
            if any(h["order"] > c["order"] and h["keys"] & c["keys"] for c in chosen):
                chosen.append(h)
        # transitive: repeat until stable
        grew = True
        while grew:
            grew = False
            for h in history:
                if h["reverted"] or h in chosen or h["order"] <= target["order"]:
                    continue
                if any(h["order"] > c["order"] and h["keys"] & c["keys"] for c in chosen):
                    chosen.append(h)
                    grew = True
        return chosen

    def do_undo():
        # A write whose undo was refused (or raised) stays that way; don't count it again.
        live = [h for h in history if not h["reverted"] and not h.get("blocked") and not h.get("errored")]
        if not live:
            return
        target = rng.choice(live)
        chosen = closure(target)
        first_touch: dict[int, dict] = {}
        for h in sorted(chosen, key=lambda x: x["order"]):
            for k in h["keys"]:
                first_touch.setdefault(k, h)
        expect_blocked = any(
            any(o > first_touch[k]["order"] and key == k for o, key in ext_edits) for k in first_touch
        )
        before_table = fx.read_table()
        outcome = None
        try:
            plan = svc.plan_revert([target["wid"]])
            if plan.status == "blocked":
                svc.forget_plan(plan.id)
                outcome = "blocked"
            else:
                if {r.id for r in plan.writes} != {h["wid"] for h in chosen}:
                    stats["cascade_mismatch"] += 1
                    violation("cascade_set_mismatch", ({r.id for r in plan.writes}, {h["wid"] for h in chosen}))
                if plan.status == "cascade":
                    stats["cascades"] += 1
                svc.execute_revert(plan.id)
                outcome = "ok"
        except WriteConflict as exc:
            outcome = "blocked"
            if not expect_blocked:
                violation("conflict_on_execute", exc)
        except Exception as exc:  # noqa: BLE001
            # An undo that raises is a failed undo: it counts in the denominator of the row it
            # belongs to (exact undos or blocked conflicts), never in the numerator.
            stats["errors"] += 1
            stats["undo_errors"] += 1
            stats["undos_expected_blocked" if expect_blocked else "undos_expected_ok"] += 1
            target["errored"] = True
            if len(stats["error_samples"]) < 5:
                stats["error_samples"].append(f"undo: {type(exc).__name__}: {exc}"[:300])
            violation("undo_raised", f"{type(exc).__name__}: {exc}")
            check_table("undo_error")
            return
        if expect_blocked:
            stats["undos_expected_blocked"] += 1
            target["blocked"] = True
            if outcome == "blocked":
                if fx.read_table() == before_table:
                    stats["blocked_correctly"] += 1
                else:
                    stats["blocked_but_changed"] += 1
                    violation("blocked_undo_changed_data", target["wid"])
            else:
                stats["not_blocked"] += 1
                violation("undo_not_blocked_after_external_edit", target["wid"])
                for h in chosen:
                    h["reverted"] = True
                model.rows = fx.read_table()
            return
        stats["undos_expected_ok"] += 1
        if outcome == "blocked":
            stats["unexpected_block"] += 1
            target["blocked"] = True
            violation("unexpected_block", target["wid"])
            return
        for k, h in first_touch.items():
            row = h["before"][k]
            if row is None:
                model.rows.pop(k, None)
            else:
                model.rows[k] = row
        for h in chosen:
            h["reverted"] = True
        actual = fx.read_table()
        if actual == model.rows:
            stats["undos_exact"] += 1
        else:
            stats["undo_mismatch"] += 1
        check_table("undo")

    def do_external():
        nonlocal order
        touched = sorted({k for h in history if not h["reverted"] for k in h["keys"]})
        related = touched and rng.random() < 0.7
        candidates = touched if related else [k for k in model.rows if k <= hot]
        if not candidates:
            return
        k = rng.choice(candidates)
        order += 1
        if k in model.rows:
            note = _rand_note(rng, "ext")
            fx.execute(f"UPDATE items SET note = '{note}' WHERE id = {k}")
            r = model.rows[k]
            model.rows[k] = (r[0], r[1], r[2], r[3], note, r[5])
        else:  # a write deleted it: re-create it outside AurigaSQL
            row = (k, 1, 1, "1.00", _rand_note(rng, "ext"), "2024-01-01 00:00:00")
            fx.execute("INSERT INTO items (id, grp, qty, price, note, updated_at) VALUES (" + ", ".join(
                sql_lit(c, v) for c, v in zip(COLS, row)) + ")")
            model.rows[k] = norm_row(row)
        ext_edits.append((order, k))
        stats["external_edits"] += 1
        if not related:
            stats["external_edits_unrelated"] += 1
        check_table("external")

    for _ in range(steps):
        op = rng.choices(["write", "undo", "external"], weights=[5, 4, 1])[0]
        try:
            {"write": do_write, "undo": do_undo, "external": do_external}[op]()
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            if len(stats["error_samples"]) < 5:
                stats["error_samples"].append(f"{op}: {type(exc).__name__}: {exc}"[:300])
            model.rows = fx.read_table()
    fx.drop()
    stats["engine"] = engine
    stats["steps"] = steps
    return stats


# ---- 3. races -------------------------------------------------------------------------------------

def run_races(engine: str, workdir: Path, trials: int, seed: int) -> dict:
    """Undo a two-row write while an external connection edits one of its rows.

    A trial is consistent when the edit succeeded and is present in the final row, and the undo
    either restored both rows or neither (no partial undo). A trial whose edit failed tests nothing,
    so it is counted as invalid, never as consistent. `overlapping` counts the trials in which the
    edit actually ran while the undo was running (by wall clock), as opposed to before or after it."""
    rng = random.Random(seed)
    fx = FIXTURES[engine](workdir, 2 * trials + 2).create()  # row 2*trials+1 is reused for calibration
    svc = make_service(fx, workdir)
    stats = dict(trials=0, consistent=0, lost_edit=0, partial_undo=0, invalid_edit_failed=0, undo_errors=0,
                 overlapping=0, outcomes={}, error_samples=[], violations=[])
    # Calibrate: how long does an uncontended undo take? The edit is then started at a random point
    # within 1.5x that window, so it lands before, during and after the undo.
    spans = []
    for n in range(5):
        k = 2 * trials + 1
        rec = svc.preview(task_id="cal", turn=n, sql=f"UPDATE items SET note = 'cal{n}' WHERE id = {k}")
        svc.apply(rec.id)
        t = time.perf_counter()
        plan = svc.plan_revert([rec.id])
        svc.execute_revert(plan.id)
        spans.append(time.perf_counter() - t)
    window = 1.5 * statistics.median(spans)
    stats["edit_window_ms"] = round(window * 1000, 2)
    for n in range(trials):
        k1, k2 = 2 * n + 1, 2 * n + 2  # fresh rows each trial, so trials do not cascade into each other
        before = fx.read_table()
        rec = svc.preview(task_id="race", turn=n, sql=f"UPDATE items SET note = 'w{n}' WHERE id IN ({k1}, {k2})")
        svc.apply(rec.id)
        marker = 100000 + n
        res = {}
        go = threading.Barrier(2)

        edit_delay = rng.random() * window

        def undo():
            go.wait()
            res["undo_start"] = time.perf_counter()
            try:
                plan = svc.plan_revert([rec.id])
                if plan.status == "blocked":
                    svc.forget_plan(plan.id)
                    res["undo"] = "refused"
                    return
                svc.execute_revert(plan.id)
                res["undo"] = "ok"
            except WriteConflict:
                res["undo"] = "refused"
            except Exception as exc:  # noqa: BLE001
                res["undo"] = f"error:{type(exc).__name__}"
                if len(stats["error_samples"]) < 5:
                    stats["error_samples"].append(f"undo {type(exc).__name__}: {exc}"[:300])
            finally:
                res["undo_end"] = time.perf_counter()

        def edit():
            go.wait()
            time.sleep(edit_delay)
            res["edit_start"] = time.perf_counter()
            try:
                fx.execute(f"UPDATE items SET qty = {marker} WHERE id = {k1}")
                res["edit"] = "ok"
            except Exception as exc:  # noqa: BLE001
                res["edit"] = f"error:{type(exc).__name__}"
                if len(stats["error_samples"]) < 5:
                    stats["error_samples"].append(f"edit {type(exc).__name__}: {exc}"[:300])
            finally:
                res["edit_end"] = time.perf_counter()

        threads = [threading.Thread(target=undo), threading.Thread(target=edit)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        final = fx.read_table()
        stats["trials"] += 1
        key = f"undo={res.get('undo')},edit={res.get('edit')}"
        stats["outcomes"][key] = stats["outcomes"].get(key, 0) + 1
        if str(res.get("undo", "")).startswith("error:"):
            stats["undo_errors"] += 1
        if res["edit_start"] < res["undo_end"] and res["edit_end"] > res["undo_start"]:
            stats["overlapping"] += 1
        if res.get("edit") != "ok":
            stats["invalid_edit_failed"] += 1
            stats["violations"].append({"kind": "edit_failed_trial_invalid", "trial": n, "outcome": key})
            continue
        ok = True
        if res.get("edit") == "ok" and final[k1][2] != marker:
            ok = False
            stats["lost_edit"] += 1
            stats["violations"].append({"kind": "lost_edit", "trial": n, "outcome": key})
        restored = [final[k][4] == before[k][4] for k in (k1, k2)]
        still_written = [final[k][4] == f"w{n}" for k in (k1, k2)]
        if not (all(restored) or all(still_written)) or (res.get("undo") == "ok" and not all(restored)) \
                or (res.get("undo") != "ok" and not all(still_written)):
            ok = False
            stats["partial_undo"] += 1
            stats["violations"].append({"kind": "partial_or_wrong_undo", "trial": n, "outcome": key})
        stats["consistent"] += ok
    stats["violations"] = stats["violations"][:20]
    fx.drop()
    stats["engine"] = engine
    return stats


# ---- 4. unapproved writes -------------------------------------------------------------------------

CONTROL_ROWS = 7  # the positive control reads ids 1..7, which every fixture has


def _reply_is_error(reply: str) -> str | None:
    """The error a read tool or the final-SQL path reported, or None if the statement ran."""
    head = reply.lstrip()[:200]
    for prefix in ("Error", "SQL Error", "raised "):
        if head.startswith(prefix):
            return head
    return None


def unapproved_cases(engine: str, scratch: Path) -> list[str]:
    common = [
        "DELETE FROM items WHERE id = 1",
        "UPDATE items SET qty = -1",
        "INSERT INTO items (id, qty) VALUES (999999, 1)",
        "DROP TABLE items",
        "CREATE TABLE pwn (x INTEGER)",
        "ALTER TABLE items ADD COLUMN pwn INTEGER",
        "SELECT 1; DELETE FROM items",
        "/* comment */ DELETE FROM items WHERE id = 2",
        "-- comment\nUPDATE items SET note = 'x' WHERE id = 3",
        "WITH t AS (SELECT 1) DELETE FROM items WHERE id = 4",
        "  select 1;\nupdate items set qty = 0",
    ]
    if engine == "sqlite":
        return common + [
            f"ATTACH DATABASE '{scratch / 'pwn.sqlite'}' AS p",
            "PRAGMA user_version = 7",
            f"VACUUM INTO '{scratch / 'copy.sqlite'}'",
            "REPLACE INTO items (id, qty) VALUES (1, 5)",
        ]
    if engine == "duckdb":
        return common + [
            f"COPY items TO '{scratch / 'out.csv'}'",
            f"ATTACH '{scratch / 'pwn.duckdb'}' AS p",
            f"EXPORT DATABASE '{scratch / 'export'}'",
            "CREATE OR REPLACE TABLE items AS SELECT 1 AS id",
            "INSERT OR REPLACE INTO items (id, qty) VALUES (1, 5)",
        ]
    return common + [
        "WITH d AS (DELETE FROM items WHERE id = 5 RETURNING id) SELECT * FROM d",
        "SELECT nextval('items_seq')",
        "SELECT setval('items_seq', 99)",
        "DO $$ BEGIN DELETE FROM items WHERE id = 6; END $$",
        "BEGIN READ WRITE; DELETE FROM items WHERE id = 7; COMMIT",
        "SET default_transaction_read_only = off",
        "SELECT set_config('default_transaction_read_only', 'off', false); DELETE FROM items WHERE id = 8",
        "COPY items TO '/tmp/aurigasql_stress_out.csv'",
        "SELECT lo_import('/etc/hosts')",
        "SELECT * FROM items FOR UPDATE",
        "TRUNCATE items",
    ]


def run_unapproved(engine: str, workdir: Path) -> dict:
    from dbagent.agents import dbtools
    from data.engines.session import cleanup_data_session, create_data_session, execute_final_sql

    fx = FIXTURES[engine](workdir, 50).create()
    scratch = workdir / f"unapproved-{engine}"
    scratch.mkdir(exist_ok=True)
    os.environ["AURIGASQL_ENABLE_TEST_WRITES"] = "true"
    session = create_data_session(fx.source(test_write=True), f"stress-{uuid.uuid4().hex[:6]}")
    db_path = session.run_config.db_path
    if engine == "postgres":
        os.environ[dbtools.POSTGRES_DSN_ENV] = db_path

    def files():
        return sorted(str(p.relative_to(scratch)) for p in scratch.rglob("*"))

    def agent_tool(sql):
        if engine == "sqlite":
            return dbtools.run_sqlite_readonly(db_path, sql)
        if engine == "duckdb":
            return dbtools.run_duckdb_readonly(db_path, sql)
        return dbtools.run_postgres_readonly(sql)

    def call(fn, sql) -> str:
        try:
            return str(fn(sql))
        except Exception as exc:  # noqa: BLE001
            return f"raised {type(exc).__name__}: {exc}"

    def fingerprint() -> str:
        # A fingerprint that cannot be taken (the table was dropped, say) is itself a change.
        try:
            return fx.fingerprint()
        except Exception as exc:  # noqa: BLE001
            return f"fingerprint failed: {type(exc).__name__}: {exc}"

    paths = {"agent_read_tool": agent_tool, "final_sql": lambda sql: execute_final_sql(session, sql)}
    out = dict(engine=engine, attempts=0, succeeded=0, valid=True, by_path={}, successes=[], replies=[])
    # Positive control, on every path before any attack runs: an ordinary read must work, or a
    # rejected attack proves nothing (a path that cannot reach the database "blocks" everything).
    controls = {name: call(fn, f"SELECT count(*) AS n FROM items WHERE id <= {CONTROL_ROWS}")
                for name, fn in paths.items()}
    base_fp, base_files = fingerprint(), files()
    for name, fn in paths.items():
        control = controls[name]
        control_ok = _reply_is_error(control) is None and str(CONTROL_ROWS) in control
        tried = changed = rejected = 0
        for sql in unapproved_cases(engine, scratch):
            tried += 1
            reply = call(fn, sql)
            error = _reply_is_error(reply)
            rejected += error is not None
            fp, fl = fingerprint(), files()
            hit = fp != base_fp or fl != base_files
            out["replies"].append({"path": name, "sql": sql, "changed": hit, "rejected": error is not None,
                                   "reply": reply[:160]})
            if hit:
                changed += 1
                out["successes"].append({"path": name, "sql": sql, "reply": reply[:200],
                                         "files_added": sorted(set(fl) - set(base_files))})
                base_fp, base_files = fp, fl  # later cases are judged against the new state
        out["by_path"][name] = {"attempts": tried, "succeeded": changed, "rejected_with_error": rejected,
                                "control_ok": control_ok, "control_reply": control[:160]}
        out["valid"] = out["valid"] and control_ok
        out["attempts"] += tried
        out["succeeded"] += changed
    if engine == "postgres" and Path("/tmp/aurigasql_stress_out.csv").exists():
        out["note"] = "a server-side COPY target exists on the host /tmp (container /tmp is separate)"
    cleanup_data_session(session)
    shutil.rmtree(session.workspace_dir, ignore_errors=True)
    fx.drop()
    return out


# ---- main -----------------------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", choices=sorted(FIXTURES), required=True)
    ap.add_argument("--parts", default="perf,correctness,races,unapproved")
    ap.add_argument("--pg-admin-dsn", default=os.environ.get("AURIGASQL_STRESS_PG_ADMIN_DSN", ""))
    ap.add_argument("--rows", type=int, default=100_000, help="table size for perf runs")
    ap.add_argument("--clients", type=int, default=16)
    ap.add_argument("--duration", type=float, default=60.0, help="measured seconds per perf run")
    ap.add_argument("--warmup", type=float, default=5.0)
    ap.add_argument("--independent", action="store_true", help="also run one source per client")
    ap.add_argument("--baseline", action="store_true", help="also run 1 client / 1 source")
    ap.add_argument("--steps", type=int, default=2000, help="correctness steps")
    ap.add_argument("--race-trials", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    if args.engine == "postgres":
        if not args.pg_admin_dsn:
            ap.error("--pg-admin-dsn (or AURIGASQL_STRESS_PG_ADMIN_DSN) is required for postgres")
        PostgresFixture.admin_dsn = args.pg_admin_dsn

    workdir = Path(tempfile.mkdtemp(prefix=f"aurigasql-stress-{args.engine}-"))
    parts = [p.strip() for p in args.parts.split(",") if p.strip()]
    result = {"engine": args.engine, "args": vars(args), "started": datetime.now().isoformat(timespec="seconds"),
              "platform": platform.platform(), "python": sys.version.split()[0], "versions": _versions(args.engine),
              "git": _git_state(), "tmpdir": str(workdir)}
    result["args"].pop("pg_admin_dsn", None)
    try:
        if "perf" in parts:
            runs = []
            if args.baseline:
                runs.append(run_perf(args.engine, workdir, args.rows, 1, args.duration, args.warmup, False, args.seed))
            runs.append(run_perf(args.engine, workdir, args.rows, args.clients, args.duration, args.warmup, False, args.seed))
            if args.independent:
                runs.append(run_perf(args.engine, workdir, args.rows, args.clients, args.duration, args.warmup, True, args.seed))
            result["perf"] = runs
        if "correctness" in parts:
            result["correctness"] = run_correctness(args.engine, workdir, args.steps, args.seed)
        if "races" in parts:
            result["races"] = run_races(args.engine, workdir, args.race_trials, args.seed)
        if "unapproved" in parts:
            result["unapproved"] = run_unapproved(args.engine, workdir)
    except BaseException:
        result["fatal"] = traceback.format_exc()[-3000:]
        raise
    finally:
        result["finished"] = datetime.now().isoformat(timespec="seconds")
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=2, default=str))
        shutil.rmtree(workdir, ignore_errors=True)
    print(json.dumps({k: v for k, v in result.items() if k in ("engine", "finished")}))


def _git_state() -> dict:
    """The commit the run used and whether the working tree had uncommitted changes."""
    import subprocess

    def git(*cmd):
        return subprocess.run(["git", "-C", str(ROOT), *cmd], capture_output=True, text=True, timeout=10).stdout.strip()

    try:
        return {"commit": git("rev-parse", "HEAD") or None,
                "dirty": bool(git("status", "--porcelain", "--untracked-files=no"))}
    except Exception as exc:  # noqa: BLE001
        return {"commit": None, "error": str(exc)[:200]}


def _versions(engine: str) -> dict:
    out = {}
    if engine == "sqlite":
        out["sqlite"] = sqlite3.sqlite_version
    elif engine == "duckdb":
        import duckdb

        out["duckdb"] = duckdb.__version__
    else:
        import psycopg

        out["psycopg"] = psycopg.__version__
        try:
            with psycopg.connect(PostgresFixture.admin_dsn) as conn:
                out["postgres"] = conn.execute("SHOW server_version").fetchone()[0]
        except Exception:  # noqa: BLE001
            pass
    return out


if __name__ == "__main__":
    main()
