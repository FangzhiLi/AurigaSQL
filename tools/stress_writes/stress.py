"""Stress tests for AurigaSQL's write path (execution, row snapshots, revert/recovery) on SQLite, DuckDB and
Postgres, using the bundled BIRD databases. See README.md.

    PYTHONPATH= python tools/stress_writes/stress.py random --fixtures DIR [--pg-admin-dsn DSN] [--episodes N]
    ... scale | concurrency | crash | all
"""
from __future__ import annotations

import argparse
import json
import os
import random
import signal
import statistics
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import Fixtures, Instance, Tally, literal, norm_row, qi, sqlite_affinity  # noqa: E402
from model import Model, Op, Workload, as_changes, captured  # noqa: E402

from data.writes.guard import WriteRejected  # noqa: E402
from data.writes.log import WriteLog, WriteLogCorrupt  # noqa: E402
from data.writes.service import WriteConflict  # noqa: E402

HERE = Path(__file__).resolve().parent


def writable_tables(inst: Instance) -> list[str]:
    return [t for t, m in inst.tables.items() if m.pk]


def expected_unsafe(inst: Instance, table: str) -> bool:
    """Independent of the adapter: SQLite tables referenced by a cascading foreign key."""
    if inst.engine != "sqlite":
        return False
    for other in inst.tables:
        for fk in inst.query(f"PRAGMA foreign_key_list({qi(other)})")[1]:
            if str(fk[2]).lower() == table.lower() and {str(fk[5]).upper(), str(fk[6]).upper()} & {"CASCADE", "SET NULL", "SET DEFAULT"}:
                return True
    return False


class Episode:
    """One random sequence of writes, previews, outside changes and reverts on a fresh database copy."""

    def __init__(self, fx: Fixtures, engine: str, db: str, workdir: Path, rng: random.Random, *, steps: int, external: bool):
        self.fx, self.engine, self.db, self.rng, self.steps, self.external = fx, engine, db, rng, steps, external
        self.inst = Instance(fx, engine, db, workdir)
        self.svc = self.inst.service()
        self.model = Model(self.inst)
        self.tally = Tally()
        self.turn = 0
        self.errors: list[str] = []

    # ---- checks ----

    def check_keys(self, table: str, keys, where: str) -> bool:
        keys = list(dict.fromkeys(keys))
        db = self.inst.rows_by_keys(table, keys)
        for k in keys:
            want = norm_row(self.model.rows.get((table, k)))
            got = norm_row(db.get(k))
            if want != got:
                self.tally.problem("rows_differ_from_model", where=where, table=table, key=k, want=want, got=got)
                self.model.rows[(table, k)] = db.get(k)  # resync so one bug is reported once
                return False
        self.tally.add("row_checks", len(keys))
        return True

    def check_log_on_disk(self, where: str) -> None:
        """A process killed now restarts from the file: it must hold what the service holds (bar pending,
        which a restart discards on purpose)."""
        if not self.inst.log_path.exists():
            return
        disk = {r["id"]: r["status"] for r in json.loads(self.inst.log_path.read_text(encoding="utf-8"))["records"]}
        mem = {r.id: r.status for r in self.svc.log._records.values()}
        diff = {k: (mem.get(k), disk.get(k)) for k in set(mem) | set(disk) if mem.get(k) != disk.get(k)}
        if diff:
            self.tally.problem("log_on_disk_lags_memory", where=where, diff=diff)
        else:
            self.tally.add("log_checks")

    def check_all(self, where: str) -> None:
        for t in self.tables:
            self.check_keys(t, self.model.keys(t), where)

    def op_keys(self, op: Op, effects) -> list[tuple]:
        keys = list(op.keys) + [nk for _ok, _o, nk, _n in effects if nk is not None]
        return keys

    # ---- actions ----

    def write(self, discard: bool = False) -> None:
        op = self.work.op()
        if op is None:
            return
        effects = self.model.predict(op)
        sql = op.sql(self.inst)
        self.turn += 1
        try:
            rec = self.svc.preview(task_id="stress", turn=self.turn, sql=sql)
        except WriteRejected as exc:
            expected = (
                (exc.category == "no_rows" and not effects)
                or (exc.category == "already_matches" and op.kind == "update" and all(o == n for _a, o, _b, n in effects))
            )
            self.tally.add(f"preview_rejected:{exc.category}" + ("" if expected else ":UNEXPECTED"))
            if not expected:
                self.tally.problem("unexpected_rejection", sql=sql[:300], error=exc, predicted=len(effects))
            self.check_keys(op.table, self.op_keys(op, effects), "after rejected preview")
            return
        except Exception as exc:  # engine errors (constraint, overflow...): must leave no trace
            self.tally.add(f"preview_error:{type(exc).__name__}")
            self.errors.append(f"{type(exc).__name__}: {str(exc)[:200]} <- {sql[:200]}")
            self.check_keys(op.table, self.op_keys(op, effects), "after failed preview")
            return
        if captured(rec.preview) != as_changes(effects):
            self.tally.problem("preview_differs_from_model", sql=sql[:300], captured=captured(rec.preview)[:3], model=as_changes(effects)[:3])
        self.tally.add("previews")
        self.check_keys(op.table, self.op_keys(op, effects), "after preview (must not change data)")
        if discard:
            self.svc.discard(rec.id)
            self.tally.add("discarded")
            return
        try:
            applied = self.svc.apply(rec.id)
        except Exception as exc:
            self.tally.problem("apply_failed", sql=sql[:300], error=exc)
            self.check_keys(op.table, self.op_keys(op, effects), "after failed apply")
            return
        if captured(applied.changes) != as_changes(effects):
            self.tally.problem("stored_changes_differ_from_model", sql=sql[:300])
        self.model.commit(applied.id, op.table, effects)
        self.tally.add(f"applied:{op.kind}")
        self.tally.add("applied_rows", len(effects))
        self.check_keys(op.table, self.op_keys(op, effects), "after apply")

    def outside_change(self) -> tuple[str, tuple] | None:
        """Change a row outside AurigaSQL; mostly one an applied write touched, so its revert is blocked."""
        touched = [kid for w in self.model.applied.values() for kid in w.touched if self.model.rows.get(kid) is not None]
        touched = [kid for kid in touched if self.inst.tables[kid[0]].non_pk]
        if touched and self.rng.random() < 0.7:
            t, key = self.rng.choice(touched)
        else:
            t = self.rng.choice(self.tables)
            live = [k for k in self.model.keys(t) if self.model.exists(t, k)]
            if not live or not self.inst.tables[t].non_pk:
                return None
            key = self.rng.choice(live)
        meta = self.inst.tables[t]
        col = self.rng.choice(meta.non_pk)
        value = self.work.external_value(col)
        where = " AND ".join(f"{qi(c)} = {literal(self.engine, v)}" for c, v in zip(meta.pk, key))
        self.inst.execute(f"UPDATE {qi(t)} SET {qi(col['name'])} = {literal(self.engine, value)} WHERE {where}")
        self.model.external(t, key, col["name"], value)
        self.tally.add("outside_changes")
        return t, key

    def stale_apply(self) -> None:
        """Preview, change one of the previewed rows outside AurigaSQL, then apply: must conflict."""
        t = self.rng.choice(self.tables)
        meta = self.inst.tables[t]
        if not meta.non_pk:
            return
        op = self.work.op(t, kinds=("update", "delete"))
        if op is None:
            return
        effects = self.model.predict(op)
        if not effects:
            return
        self.turn += 1
        try:
            rec = self.svc.preview(task_id="stress", turn=self.turn, sql=op.sql(self.inst))
        except (WriteRejected, Exception):
            return
        key = self.rng.choice([ok for ok, _o, _nk, _n in effects])
        col = self.rng.choice(meta.non_pk)
        value = self.work.external_value(col)
        where = " AND ".join(f"{qi(c)} = {literal(self.engine, v)}" for c, v in zip(meta.pk, key))
        self.inst.execute(f"UPDATE {qi(t)} SET {qi(col['name'])} = {literal(self.engine, value)} WHERE {where}")
        self.model.external(t, key, col["name"], value)
        try:
            self.svc.apply(rec.id)
            self.tally.problem("stale_apply_not_refused", sql=op.sql(self.inst)[:300])
        except WriteConflict:
            self.tally.add("stale_apply_refused")
        except Exception as exc:
            self.tally.add(f"stale_apply_error:{type(exc).__name__}")
        if self.svc.log.get(rec.id).status != "discarded":
            self.tally.problem("stale_apply_left_record", status=self.svc.log.get(rec.id).status)
        self.check_keys(t, self.op_keys(op, effects), "after refused stale apply")

    def revert(self, targets: list[str] | None = None) -> None:
        if not self.model.applied:
            return
        targets = targets or self.rng.sample(sorted(self.model.applied), min(len(self.model.applied), self.rng.choice([1, 1, 2, 3])))
        want = self.model.closure(targets)
        want_blocked = self.model.blocked(want)
        try:
            plan = self.svc.plan_revert(targets)
        except Exception as exc:
            self.tally.problem("plan_failed", error=exc, targets=targets)
            return
        got_ids, want_ids = sorted(w.id for w in plan.writes), sorted(w.wid for w in want)
        if got_ids != want_ids:
            self.tally.problem("cascade_differs_from_model", targets=targets, got=got_ids, want=want_ids)
        want_status = "blocked" if want_blocked else ("cascade" if len(want) > len(targets) else "ok")
        if plan.status != want_status:
            self.tally.problem("plan_status_differs_from_model", got=plan.status, want=want_status, targets=targets)
        self.tally.add(f"plan:{plan.status}")
        self.tally.add("plan_cascade_writes", len(plan.writes) - len(targets))
        keys = {}
        for w in want:
            for (t, k) in w.touched:
                keys.setdefault(t, []).append(k)
        if plan.status == "blocked":
            self.svc.forget_plan(plan.id)
            for t, ks in keys.items():
                self.check_keys(t, ks, "after blocked plan")
            return
        try:
            self.svc.execute_revert(plan.id)
        except Exception as exc:
            self.tally.problem("revert_failed", error=exc, targets=targets)
            return
        self.model.revert(want)
        self.tally.add("reverted_writes", len(want))
        for t, ks in keys.items():
            self.check_keys(t, ks, "after revert")

    def probes(self) -> None:
        """Statements that must be refused without touching anything."""
        nopk = [t for t, m in self.inst.tables.items() if not m.pk]
        if nopk:
            t = self.rng.choice(nopk)
            col = self.inst.tables[t].columns[0]["name"]
            try:
                self.svc.preview(task_id="stress", turn=0, sql=f"UPDATE {qi(t)} SET {qi(col)} = {qi(col)}")
                self.tally.problem("no_pk_table_not_refused", table=t)
            except WriteRejected as exc:
                self.tally.add(f"probe_refused:{exc.category}")
        big = [t for t in self.tables if self.inst.tables[t].rows > 1000]
        if big:
            t = self.rng.choice(big)
            try:
                self.svc.preview(task_id="stress", turn=0, sql=f"DELETE FROM {qi(t)}")
                self.tally.problem("too_many_rows_not_refused", table=t)
            except WriteRejected as exc:
                self.tally.add(f"probe_refused:{exc.category}")

    # ---- run ----

    def setup(self, n_tables: int = 3, pool: int = 300) -> bool:
        candidates = writable_tables(self.inst)
        self.rng.shuffle(candidates)
        self.tables = []
        for t in candidates:
            if len(self.tables) >= n_tables:
                break
            try:
                self.svc.adapter.check_table(t)
                if expected_unsafe(self.inst, t):
                    self.tally.problem("unsafe_table_accepted", table=t)
                    continue
            except WriteRejected as exc:
                self.tally.add(f"table_refused:{exc.category}")
                if not expected_unsafe(self.inst, t):
                    self.tally.problem("safe_table_refused", table=t, error=exc)
                continue
            self.tables.append(t)
        if not self.tables:
            return False
        self.start_hashes = {}
        for t in self.tables:
            keys = self.inst.sample_keys(t, pool, self.rng)
            if len(keys) < min(pool, self.inst.tables[t].rows):
                self.tally.problem("harness_sampled_too_few_keys", table=t, got=len(keys))
            self.model.load(t, keys)
            self.start_hashes[t] = self.inst.table_hashes(t, exclude=set(keys))
        self.pools = {t: set(self.model.keys(t)) for t in self.tables}
        self.work = Workload(self.inst, self.model, self.rng, self.tables)
        return True

    def run(self) -> Tally:
        t0 = time.perf_counter()
        try:
            if not self.setup():
                return self.tally
            actions = ["write"] * 45 + ["revert"] * 18 + ["discard"] * 4 + ["probe"] * 2
            if self.external:
                actions += ["outside"] * 7 + ["stale"] * 5
            for i in range(self.steps):
                a = self.rng.choice(actions)
                try:
                    if a == "write":
                        self.write()
                    elif a == "discard":
                        self.write(discard=True)
                    elif a == "revert":
                        self.revert()
                    elif a == "outside":
                        self.outside_change()
                    elif a == "stale":
                        self.stale_apply()
                    else:
                        self.probes()
                except Exception as exc:
                    self.tally.problem("harness_or_system_exception", action=a, error=exc, tb=traceback.format_exc()[-1500:])
                self.check_log_on_disk(f"after {a} (step {i})")
                if i % 10 == 9:
                    self.check_all(f"checkpoint step {i}")
            self.check_all("end")
            self.finish()
        finally:
            self.tally.add("episode_seconds_x1000", int((time.perf_counter() - t0) * 1000))
            self.inst.drop()
        return self.tally

    def finish(self) -> None:
        # The log on disk must say what the service says (a restart loads it).
        reloaded = WriteLog(self.inst.log_path)
        mem = {r.id: r.status for r in self.svc.log._records.values()}
        disk = {r.id: r.status for r in reloaded._records.values()}
        if mem != disk:
            self.tally.problem("log_on_disk_differs", diff={k: (mem.get(k), disk.get(k)) for k in set(mem) | set(disk) if mem.get(k) != disk.get(k)})
        if not self.external:
            if self.model.applied:
                self.revert(sorted(self.model.applied))
            for t in self.tables:
                full, _ = self.inst.table_hashes(t)
                if full != self.start_hashes[t][0]:
                    self.tally.problem("revert_all_did_not_restore_original", table=t)
                else:
                    self.tally.add("revert_all_restored_table")
        else:
            for t in self.tables:
                _, rest = self.inst.table_hashes(t, exclude=set(self.model.keys(t)))
                if rest != self.start_hashes[t][1]:
                    self.tally.problem("rows_outside_the_workload_changed", table=t)
                else:
                    self.tally.add("untouched_rows_intact")


def run_random(fx: Fixtures, args) -> dict:
    out = {}
    jobs = [(e, db, i) for e in fx.engines() for db in sorted(fx.dbs) for i in range(args.episodes)]
    for e, db, i in jobs:
        seed = hash((args.seed, e, db, i)) & 0xFFFFFFFF
        ep = Episode(fx, e, db, args.workdir, random.Random(seed), steps=args.steps, external=(i % 2 == 1))
        tally = ep.run()
        cell = out.setdefault(e, {}).setdefault(db, Tally())
        cell.merge(tally)
        bad = sum(v for k, v in tally.counts.items() if k.startswith("PROBLEM"))
        print(f"[random] {e:8s} {db:20s} ep{i} seed={seed} tables={getattr(ep, 'tables', [])} "
              f"applied={sum(v for k, v in tally.counts.items() if k.startswith('applied:'))} "
              f"reverted={tally.counts.get('reverted_writes', 0)} problems={bad}", flush=True)
    return {e: {db: {"counts": t.counts, "problems": t.problems} for db, t in dbs.items()} for e, dbs in out.items()}


# ---- mutants: known bugs patched into AurigaSQL, each of which the checks must catch ----

def _mutants():
    from unittest import mock

    from data.writes import adapters, log as log_mod, service

    def drop_last_change(real):
        def run(self, stmt, *, commit, verify=None):
            def v(changes):
                if verify:
                    verify(changes[:-1] if len(changes) > 1 else changes)
            out = real(self, stmt, commit=commit, verify=v)
            return out[:-1] if len(out) > 1 else out
        return run

    def skip_one_restore(tx, rec):
        real_update = tx.update
        tx.update = lambda table, pk, rows: real_update(table, pk, rows[1:]) + (1 if rows else 0)
        try:
            return _real_compensate(tx, rec)
        finally:
            tx.update = real_update

    _real_compensate = service._compensate
    real_save = log_mod.WriteLog._save
    saves = {"n": 0}

    def save_stops(self):
        # The log stops reaching the disk after a while (say the disk filled up and the error was swallowed).
        saves["n"] += 1
        if saves["n"] <= 25:
            return real_save(self)

    patches = {
        "capture_drops_a_row": [mock.patch.object(cls, "run_captured", drop_last_change(cls.run_captured))
                                for cls in (adapters.SqliteWriteAdapter, adapters.DuckDbWriteAdapter, adapters.PostgresWriteAdapter)],
        "revert_skips_one_restore": [mock.patch.object(service, "_compensate", skip_one_restore)],
        "no_cascade": [mock.patch.object(service.WriteService, "_closure", lambda self, targets: sorted(targets, key=service._order, reverse=True))],
        "ignores_outside_changes": [mock.patch.object(service, "_changed_rows", lambda tx, writes: [])],
        "stale_preview_applies": [mock.patch.object(service, "same_effect", lambda *a: True)],
        "log_stops_reaching_disk": [mock.patch.object(log_mod.WriteLog, "_save", save_stops)],
    }
    return patches


def run_mutants(fx: Fixtures, args) -> dict:
    out = {}
    for name, patches in _mutants().items():
        for p in patches:
            p.start()
        try:
            total = Tally()
            for e in fx.engines():
                for db in sorted(fx.dbs):
                    for i in range(args.episodes):
                        seed = hash((args.seed, name, e, db, i)) & 0xFFFFFFFF
                        total.merge(Episode(fx, e, db, args.workdir, random.Random(seed), steps=args.steps, external=True).run())
        finally:
            for p in patches:
                p.stop()
        found = {k: v for k, v in total.counts.items() if k.startswith("PROBLEM")}
        out[name] = {"detected": bool(found), "problems": found}
        print(f"[mutants] {name:28s} detected={bool(found)} {found}", flush=True)
    return out


# ---- scale: latency against table size, rows per write and history length ----

SCALE_TABLES = [("superhero", "colour"), ("formula_1", "drivers"), ("formula_1", "results"), ("financial", "trans")]
SCALE_ROWS = [1, 10, 100, 1000, 5000]


def _in_list(inst: Instance, table: str, keys: list[tuple]) -> str:
    (col,) = inst.tables[table].pk
    return f"{qi(col)} IN ({', '.join(literal(inst.engine, k[0]) for k in keys)})"


def _timed(fn, *a, **k):
    t0 = time.perf_counter()
    out = fn(*a, **k)
    return out, (time.perf_counter() - t0) * 1000


def _stats(ms: list[float]) -> dict:
    ms = sorted(ms)
    return {"median_ms": round(statistics.median(ms), 2), "max_ms": round(ms[-1], 2), "n": len(ms)}


def run_scale(fx: Fixtures, args) -> dict:
    os.environ["AURIGASQL_TEST_WRITE_MAX_ROWS"] = str(max(SCALE_ROWS))
    rng = random.Random(args.seed)
    out = {"rows_per_write": [], "history": [], "cascade": []}
    for e in fx.engines():
        for db, table in SCALE_TABLES:
            if db not in fx.dbs:
                continue
            inst = Instance(fx, e, db, args.workdir)
            try:
                svc = inst.service()
                meta = inst.tables[table]
                col = next(c for c in meta.non_pk if c["kind"] in ("int", "text"))
                keys = inst.sample_keys(table, max(SCALE_ROWS), rng)
                original = inst.table_hashes(table)[0]
                for k in [k for k in SCALE_ROWS if k <= len(keys)]:
                    for kind in ("update", "delete"):
                        times = {"preview": [], "apply": [], "plan_revert": [], "execute_revert": []}
                        for rep in range(args.reps):
                            ks = rng.sample(keys, k)
                            if kind == "update":
                                v = literal(e, f"s{rep}") if col["kind"] == "text" else str(10**9 + rep)
                                sql = f"UPDATE {qi(table)} SET {qi(col['name'])} = {v} WHERE {_in_list(inst, table, ks)}"
                            else:
                                sql = f"DELETE FROM {qi(table)} WHERE {_in_list(inst, table, ks)}"
                            rec, t = _timed(svc.preview, task_id="scale", turn=rep, sql=sql)
                            times["preview"].append(t)
                            rec, t = _timed(svc.apply, rec.id)
                            times["apply"].append(t)
                            plan, t = _timed(svc.plan_revert, [rec.id])
                            times["plan_revert"].append(t)
                            _, t = _timed(svc.execute_revert, plan.id)
                            times["execute_revert"].append(t)
                        row = {"engine": e, "table": f"{db}.{table}", "table_rows": meta.rows, "rows_per_write": k, "kind": kind,
                               **{f"{step}": _stats(v) for step, v in times.items()}}
                        out["rows_per_write"].append(row)
                        print(f"[scale] {e:8s} {db}.{table:8s} rows={meta.rows:<8d} k={k:<5d} {kind:6s} "
                              + " ".join(f"{s}={row[s]['median_ms']}ms" for s in times), flush=True)
                if inst.table_hashes(table)[0] != original:
                    out.setdefault("problems", []).append(f"{e} {db}.{table}: not restored after scale runs")
            finally:
                inst.drop()

        # history: many applied writes in one log; and long chains that cascade
        inst = Instance(fx, e, "formula_1", args.workdir)
        try:
            svc = inst.service()
            keys = inst.sample_keys("results", 2000, rng)
            lat = []
            for i in range(args.history):
                sql = f"UPDATE \"results\" SET \"points\" = {i + 0.5} WHERE {_in_list(inst, 'results', [rng.choice(keys)])}"
                rec = svc.preview(task_id="hist", turn=i, sql=sql)
                _, t = _timed(svc.apply, rec.id)
                lat.append(t)
            buckets = [(a, min(a + 100, len(lat))) for a in range(0, len(lat), max(1, len(lat) // 5))]
            plan, tp = _timed(svc.plan_revert, [svc.log._records[f"W{1}"].id])
            _, tx = _timed(svc.execute_revert, plan.id)
            out["history"].append({
                "engine": e, "writes": len(lat), "log_bytes": inst.log_path.stat().st_size,
                "apply_ms_by_position": [{"from": a, "to": b, **_stats(lat[a:b])} for a, b in buckets],
                "revert_oldest": {"cascaded": len(plan.writes), "plan_ms": round(tp, 1), "execute_ms": round(tx, 1)},
            })
            print(f"[scale] {e:8s} history {len(lat)} writes, log {inst.log_path.stat().st_size/1e6:.1f} MB, "
                  f"apply first100={_stats(lat[:100])['median_ms']}ms last100={_stats(lat[-100:])['median_ms']}ms "
                  f"revert-oldest cascade={len(plan.writes)} plan={tp:.0f}ms exec={tx:.0f}ms", flush=True)
            for length in args.chains:
                key = [rng.choice(keys)]
                ids = []
                for i in range(length):
                    rec = svc.preview(task_id="chain", turn=i, sql=f"UPDATE \"results\" SET \"points\" = {i + 0.25} WHERE {_in_list(inst, 'results', key)}")
                    ids.append(svc.apply(rec.id).id)
                plan, tp = _timed(svc.plan_revert, [ids[0]])
                _, tx = _timed(svc.execute_revert, plan.id)
                out["cascade"].append({"engine": e, "chain": length, "cascaded": len(plan.writes), "plan_ms": round(tp, 1), "execute_ms": round(tx, 1)})
                print(f"[scale] {e:8s} chain {length}: cascaded {len(plan.writes)} plan={tp:.0f}ms exec={tx:.0f}ms", flush=True)
        finally:
            inst.drop()
    return out


# ---- concurrency: several threads sharing one service, as the API does ----

def run_concurrency(fx: Fixtures, args) -> dict:
    out = []
    for e in fx.engines():
        for threads in args.threads:
            inst = Instance(fx, e, "formula_1", args.workdir)
            try:
                svc = inst.service()
                rng0 = random.Random(args.seed + threads)
                pool = inst.sample_keys("results", 60, rng0)  # small pool: threads collide on rows
                original = inst.table_hashes("results")[0]
                tally, lock = Tally(), threading.Lock()

                def worker(n: int):
                    rng = random.Random(args.seed * 1000 + n)
                    mine = []
                    for i in range(args.ops):
                        try:
                            r = rng.random()
                            if r < 0.2 and mine:
                                wid = mine.pop(rng.randrange(len(mine)))
                                plan = svc.plan_revert([wid])
                                if plan.status == "blocked":
                                    svc.forget_plan(plan.id)
                                    name = "revert_blocked"
                                else:
                                    svc.execute_revert(plan.id)
                                    name = f"revert_{plan.status}"
                            else:
                                ks = rng.sample(pool, rng.choice([1, 2, 5]))
                                if r < 0.85:
                                    sql = f"UPDATE \"results\" SET \"points\" = {n * 1000 + i + 0.5}, \"laps\" = {i} WHERE {_in_list(inst, 'results', ks)}"
                                elif r < 0.93:
                                    sql = f"DELETE FROM \"results\" WHERE {_in_list(inst, 'results', ks)}"
                                else:
                                    sql = ("INSERT INTO \"results\" (\"resultId\", \"raceId\", \"driverId\", \"constructorId\", \"grid\", \"positionOrder\", \"points\", \"laps\", \"statusId\") "
                                           f"VALUES ({10**9 + n * 10**6 + i}, 1, 1, 1, 1, 1, 0.0, 0, 1)")
                                rec = svc.preview(task_id=f"t{n}", turn=i, sql=sql)
                                mine.append(svc.apply(rec.id).id)
                                name = "applied"
                        except WriteConflict:
                            name = "conflict(WriteConflict)"
                        except WriteRejected as exc:
                            name = f"rejected({exc.category})"
                        except ValueError as exc:
                            name = "already_reverted(ValueError)" if "not applied" in str(exc) else "ValueError"
                        except Exception as exc:
                            name = f"error({type(exc).__name__})"
                            with lock:
                                tally.problem("unexpected_error", error=f"{type(exc).__name__}: {exc}")
                        with lock:
                            tally.add(name)

                t0 = time.perf_counter()
                ts = [threading.Thread(target=worker, args=(n,)) for n in range(threads)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join()
                wall = time.perf_counter() - t0
                applied = sorted(r.id for r in svc.log._records.values() if r.status == "applied")
                restored = None
                if applied:
                    plan = svc.plan_revert(applied)
                    if plan.status == "blocked":
                        tally.problem("final_revert_blocked_without_outside_changes", rows=plan.blocked_rows[:2])
                    else:
                        svc.execute_revert(plan.id)
                restored = inst.table_hashes("results")[0] == original
                if not restored:
                    tally.problem("revert_all_did_not_restore_original")
                ops = sum(v for k, v in tally.counts.items() if not k.startswith("PROBLEM"))
                row = {"engine": e, "threads": threads, "ops": ops, "seconds": round(wall, 2), "ops_per_s": round(ops / wall, 1),
                       "restored_after_revert_all": restored, "counts": tally.counts, "problems": tally.problems}
                out.append(row)
                print(f"[concurrency] {e:8s} threads={threads} ops/s={row['ops_per_s']} restored={restored} {tally.counts}", flush=True)
            finally:
                inst.drop()
    return out


# ---- crash: kill -9 a process in the middle of writes and reverts, then recover from the log ----

CRASH_TABLES = {"superhero": ["superhero", "colour", "publisher"]}


def crash_child(spec: dict) -> None:
    fx = Fixtures(Path(spec["fixtures"]), spec.get("pg"))
    inst = Instance(fx, spec["engine"], spec["db"], Path(spec["workdir"]), existing=spec["handle"])
    inst.log_path = Path(spec["log"])
    svc = inst.service()
    rng = random.Random(spec["seed"])
    tables = CRASH_TABLES[spec["db"]]
    keys = {t: inst.sample_keys(t, 40, rng) for t in tables}
    applied = []
    i = 0
    while True:
        i += 1
        t = rng.choice(tables)
        meta = inst.tables[t]
        try:
            if applied and rng.random() < 0.3:
                ws = rng.sample(applied, min(len(applied), rng.choice([1, 2, 4])))
                plan = svc.plan_revert(ws)
                if plan.status != "blocked":
                    svc.execute_revert(plan.id)
                for w in plan.writes:
                    if w.id in applied:
                        applied.remove(w.id)
                continue
            ks = rng.sample(keys[t], rng.choice([1, 3, 10]))
            col = next(c for c in meta.non_pk if c["kind"] in ("int", "text"))
            v = literal(inst.engine, f"c{i}") if col["kind"] == "text" else str(i)
            sql = (f"DELETE FROM {qi(t)} WHERE {_in_list(inst, t, ks)}" if rng.random() < 0.2
                   else f"UPDATE {qi(t)} SET {qi(col['name'])} = {v} WHERE {_in_list(inst, t, ks)}")
            rec = svc.preview(task_id="crash", turn=i, sql=sql)
            applied.append(svc.apply(rec.id).id)
        except (WriteRejected, WriteConflict, ValueError):
            pass


def _recover(inst: Instance, originals: dict, tally: Tally) -> bool:
    """Restart: load the log, revert everything it says is applied, compare with the original. True if clean."""
    try:
        log = WriteLog(inst.log_path)
    except WriteLogCorrupt as exc:
        tally.problem("log_corrupt_after_kill", error=exc)
        return False
    svc = inst.service(log)
    applied = sorted((r.id for r in log._records.values() if r.status == "applied"), key=lambda w: int(w[1:]))
    tally.add("records_applied_at_kill", len(applied))
    if applied:
        plan = svc.plan_revert(applied)
        if plan.status == "blocked":
            tally.add("INCIDENT:log_says_applied_but_rows_differ")
            tally.problems.append({"kind": "log_says_applied_but_rows_differ", "rows": str(plan.blocked_rows[:2])[:600]})
            return False
        svc.execute_revert(plan.id)
    for t, h in originals.items():
        if inst.table_hashes(t)[0] != h:
            tally.add("INCIDENT:rows_changed_without_an_applied_record")
            tally.problems.append({"kind": "rows_changed_without_an_applied_record", "table": t})
            return False
    tally.add("clean_recovery")
    return True


def run_crash(fx: Fixtures, args) -> dict:
    out = {}
    db = "superhero"
    for e in fx.engines():
        tally = Tally()
        inst = Instance(fx, e, db, args.workdir)
        originals = {t: inst.table_hashes(t)[0] for t in CRASH_TABLES[db]}
        rng = random.Random(args.seed)
        try:
            for k in range(args.kills):
                spec = {"fixtures": str(args.fixtures), "pg": fx.pg_admin_dsn, "engine": e, "db": db, "workdir": str(args.workdir),
                        "handle": inst.handle(), "log": str(inst.log_path), "seed": rng.randrange(2**31)}
                child = subprocess.Popen([sys.executable, str(HERE / "stress.py"), "_crash-child", json.dumps(spec)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env={**os.environ, "PYTHONPATH": ""})
                time.sleep(rng.uniform(1.0, 3.0))
                alive = child.poll() is None
                child.send_signal(signal.SIGKILL)
                _, err = child.communicate()
                if not alive:
                    tally.problem("child_exited_early", stderr=err.decode()[-800:])
                tally.add("kills")
                if not _recover(inst, originals, tally):
                    inst.drop()
                    inst = Instance(fx, e, db, args.workdir)
                if k % 10 == 9:
                    print(f"[crash] {e:8s} {k + 1} kills {tally.counts}", flush=True)
        finally:
            inst.drop()
        out[e] = {"counts": tally.counts, "problems": tally.problems[:10], "fault_injection": inject_log_failures(fx, e, args)}
        print(f"[crash] {e:8s} done {tally.counts} injection={out[e]['fault_injection']}", flush=True)
    return out


def inject_log_failures(fx: Fixtures, engine: str, args) -> dict:
    """Make a log save fail during an apply, and during a revert, then restart from the log.

    An apply or revert saves the log before its database commit (the intent) and after it. The failing
    save is the first one ("before_commit": the disk is full from the start) or the second ("after_commit":
    only the save after the commit fails). After the restart the log must agree with the data.
    """
    from unittest import mock

    from data.writes import log as log_mod

    res = {}
    for step in ("apply", "revert"):
        for when, nth in (("before_commit", 1), ("after_commit", 2)):
            inst = Instance(fx, engine, "superhero", args.workdir)
            try:
                svc = inst.service()
                original = inst.table_hashes("colour")[0]
                rec = svc.preview(task_id="inj", turn=1, sql="UPDATE \"colour\" SET \"colour\" = 'injected' WHERE \"id\" IN (1, 2)")
                if step == "revert":
                    svc.apply(rec.id)
                    plan = svc.plan_revert([rec.id])
                real_save = log_mod.WriteLog._save
                saves = {"n": 0}

                def save(self):
                    saves["n"] += 1
                    if saves["n"] >= nth:
                        raise OSError("disk full (injected)")
                    return real_save(self)

                error = None
                with mock.patch.object(log_mod.WriteLog, "_save", save):
                    try:
                        svc.apply(rec.id) if step == "apply" else svc.execute_revert(plan.id)
                    except OSError as exc:
                        error = str(exc)
                # A restart: a new log and service, as service_for builds them (the service settles the log).
                restarted = WriteLog(inst.log_path)
                svc2 = inst.service(restarted)
                status = restarted.get(rec.id).status
                data_changed = inst.table_hashes("colour")[0] != original
                agrees = (status == "applied") == data_changed and status in ("applied", "discarded", "reverted")
                can_revert = svc2.plan_revert([rec.id]).status if status == "applied" else None
                res[f"{step}:{when}"] = {
                    "step": step, "failing_save": when, "error_raised": error is not None,
                    "status_after_restart": status, "data_changed": data_changed,
                    "log_agrees_with_data": agrees, "revert_plan_after_restart": can_revert,
                }
                if not agrees:
                    print(f"[crash] {engine} injection {step}:{when} log disagrees: {res[f'{step}:{when}']}", flush=True)
            finally:
                inst.drop()
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["random", "mutants", "scale", "concurrency", "crash", "all", "_crash-child"])
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--pg-admin-dsn")
    ap.add_argument("--engine", action="append", help="only these engines")
    ap.add_argument("--db", action="append", help="only these BIRD databases")
    ap.add_argument("--episodes", type=int, default=2)
    ap.add_argument("--steps", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--reps", type=int, default=5, help="scale: repetitions per cell")
    ap.add_argument("--history", type=int, default=1000, help="scale: writes kept in one log")
    ap.add_argument("--chains", type=int, nargs="*", default=[10, 50, 200], help="scale: cascade chain lengths")
    ap.add_argument("--threads", type=int, nargs="*", default=[1, 2, 4, 8], help="concurrency: thread counts")
    ap.add_argument("--ops", type=int, default=60, help="concurrency: operations per thread")
    ap.add_argument("--kills", type=int, default=30, help="crash: kill -9 rounds per engine")
    ap.add_argument("--out", type=Path, help="results directory (default: <fixtures>/results)")
    if argv is None and len(sys.argv) == 3 and sys.argv[1] == "_crash-child":
        crash_child(json.loads(sys.argv[2]))
        return 0
    args = ap.parse_args(argv)

    fx = Fixtures(args.fixtures, args.pg_admin_dsn)
    if args.engine:
        fx.engines = (lambda keep: (lambda: [e for e in Fixtures.engines(fx) if e in keep]))(set(args.engine))
    if args.db:
        fx.dbs = {k: v for k, v in fx.dbs.items() if k in args.db}
    args.out = args.out or args.fixtures / "results"
    args.out.mkdir(parents=True, exist_ok=True)
    args.workdir = args.fixtures / "work"
    args.workdir.mkdir(parents=True, exist_ok=True)

    modes = ["random", "mutants", "scale", "concurrency", "crash"] if args.mode == "all" else [args.mode]
    for mode in modes:
        t0 = time.time()
        result = {"random": run_random, "mutants": run_mutants, "scale": run_scale,
                  "concurrency": run_concurrency, "crash": run_crash}[mode](fx, args)
        payload = {"mode": mode, "seconds": round(time.time() - t0, 1), "args": {k: str(v) for k, v in vars(args).items() if k != "pg_admin_dsn"}, "result": result}
        path = args.out / f"{mode}.json"
        path.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
        print(f"[{mode}] wrote {path} in {payload['seconds']} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
