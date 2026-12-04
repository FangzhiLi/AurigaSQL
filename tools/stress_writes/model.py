"""Random row-local writes and an independent model of what they, and reverting them, must do.

The model never looks at what AurigaSQL captured. It starts from rows read straight from the database,
evaluates its own operations (with each engine's storage rules), and from that predicts the preview,
the stored changes, the revert plan (cascade and blocked status) and the rows after every step.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from common import Instance, Table, literal, norm_row, qi, sqlite_affinity

TEXTS = ["plain {n}", "O'Brien ☃ \"q\" ;-- {n}", "", "  spaced {n}  ", "long " + "x" * 300 + " {n}", "new\nline {n}"]
INTS = [0, -1, 7, 2**40]
FLOATS = [0.1, 0.30000000000000004, 1e300, -2.5, 123456789.125]


@dataclass
class Op:
    kind: str  # update | move | delete | insert
    table: str
    keys: list[tuple] = field(default_factory=list)
    assigns: dict[str, tuple[str, Any]] = field(default_factory=dict)  # col -> (lit|add|mul|cat, value)
    move: tuple[str, str, Any] | None = None  # (pk column, add|cat, value)
    rows: list[dict] = field(default_factory=list)

    def sql(self, inst: Instance) -> str:
        t = inst.tables[self.table]
        e = inst.engine

        def where() -> str:
            one = lambda k: "(" + " AND ".join(f"{qi(c)} = {literal(e, v)}" for c, v in zip(t.pk, k)) + ")"
            return " OR ".join(one(k) for k in dict.fromkeys(self.keys))

        def expr(col: str, how: str, v: Any) -> str:
            if how == "lit":
                return literal(e, v)
            if how == "add":
                return f"{qi(col)} + {v}"
            if how == "mul":
                return f"{qi(col)} * {v!r}"
            return f"{qi(col)} || {literal(e, v)}"

        if self.kind == "update":
            sets = ", ".join(f"{qi(c)} = {expr(c, h, v)}" for c, (h, v) in self.assigns.items())
            return f"UPDATE {qi(self.table)} SET {sets} WHERE {where()}"
        if self.kind == "move":
            col, how, v = self.move
            return f"UPDATE {qi(self.table)} SET {qi(col)} = {expr(col, how, v)} WHERE {where()}"
        if self.kind == "delete":
            return f"DELETE FROM {qi(self.table)} WHERE {where()}"
        cols = [c["name"] for c in t.columns]
        values = ", ".join("(" + ", ".join(literal(e, r[c]) for c in cols) + ")" for r in self.rows)
        return f"INSERT INTO {qi(self.table)} ({', '.join(qi(c) for c in cols)}) VALUES {values}"


def store(engine: str, col: dict, v: Any) -> Any:
    """The value the engine keeps when v is written to this column."""
    if v is None:
        return None
    if engine == "sqlite":
        aff = sqlite_affinity(col["declared"])
        if aff in ("integer", "numeric") and isinstance(v, float) and v.is_integer() and abs(v) < 2**63:
            return int(v)
        if aff == "real" and isinstance(v, int):
            return float(v)
        if aff == "text" and isinstance(v, (int, float)):
            return str(v)
        return v
    if col["kind"] == "float" and isinstance(v, int):
        return float(v)
    return v


@dataclass
class Write:
    wid: str
    seq: int
    found: dict[tuple, dict | None]  # (table, key) -> row before the write (None: no row)
    touched: set[tuple]


class Model:
    def __init__(self, inst: Instance):
        self.inst = inst
        self.engine = inst.engine
        self.rows: dict[tuple, dict | None] = {}
        self.applied: dict[str, Write] = {}
        self.ext: dict[tuple, list[int]] = {}
        self.seq = 0
        self.counter = 0

    def load(self, table: str, keys: list[tuple]) -> None:
        found = self.inst.rows_by_keys(table, keys)
        for k in keys:
            self.rows[(table, k)] = found.get(k)

    def keys(self, table: str) -> list[tuple]:
        return [k for (t, k) in self.rows if t == table]

    def exists(self, table: str, key: tuple) -> bool:
        return self.rows.get((table, key)) is not None

    def fresh(self) -> int:
        self.counter += 1
        return self.counter

    # ---- prediction ----

    def _assign(self, t: Table, row: dict, col: str, how: str, v: Any) -> Any:
        c = t.col(col)
        cur = row[col]
        if how == "lit":
            return store(self.engine, c, v)
        if cur is None:
            return None
        if how == "add":
            return store(self.engine, c, cur + v)
        if how == "mul":
            return store(self.engine, c, cur * v)
        return store(self.engine, c, str(cur) + v)

    def predict(self, op: Op) -> list[tuple[tuple | None, dict | None, tuple | None, dict | None]]:
        """(old key, old row, new key, new row) per row the statement changes."""
        t = self.inst.tables[op.table]
        out = []
        if op.kind == "insert":
            for r in op.rows:
                row = {c["name"]: store(self.engine, c, r[c["name"]]) for c in t.columns}
                out.append((None, None, tuple(row[c] for c in t.pk), row))
            return out
        for k in dict.fromkeys(op.keys):
            row = self.rows.get((op.table, k))
            if row is None:
                continue
            if op.kind == "delete":
                out.append((k, row, None, None))
            elif op.kind == "update":
                new = dict(row)
                for col, (how, v) in op.assigns.items():
                    new[col] = self._assign(t, row, col, how, v)
                out.append((k, row, k, new))
            else:
                col, how, v = op.move
                new = dict(row)
                new[col] = self._assign(t, row, col, how, v)
                out.append((k, row, tuple(new[c] for c in t.pk), new))
        return out

    # ---- events ----

    def commit(self, wid: str, table: str, effects) -> None:
        self.seq += 1
        found: dict[tuple, dict | None] = {}
        for old_k, old, new_k, _new in effects:
            if old_k is not None:
                found[(table, old_k)] = old
            if new_k is not None:
                found.setdefault((table, new_k), self.rows.get((table, new_k)))
        for old_k, _old, _new_k, _new in effects:
            if old_k is not None:
                self.rows[(table, old_k)] = None
        for _old_k, _old, new_k, new in effects:
            if new_k is not None:
                self.rows[(table, new_k)] = new
        self.applied[wid] = Write(wid, self.seq, found, set(found))

    def external(self, table: str, key: tuple, col: str, value: Any) -> None:
        self.seq += 1
        row = dict(self.rows[(table, key)])
        row[col] = store(self.engine, self.inst.tables[table].col(col), value)
        self.rows[(table, key)] = row
        self.ext.setdefault((table, key), []).append(self.seq)

    def closure(self, targets: list[str]) -> list[Write]:
        """Targets plus every later applied write that changed a row of one already chosen, newest first."""
        chosen = {w: self.applied[w] for w in targets}
        start = min(w.seq for w in chosen.values())
        later = [w for w in self.applied.values() if w.seq > start]
        grew = True
        while grew:
            grew = False
            for w in later:
                if w.wid not in chosen and any(w.seq > c.seq and w.touched & c.touched for c in list(chosen.values())):
                    chosen[w.wid] = w
                    grew = True
        return sorted(chosen.values(), key=lambda w: w.seq, reverse=True)

    def blocked(self, writes: list[Write]) -> bool:
        """Some row of these writes was changed outside AurigaSQL after one of them wrote it."""
        return any(s > w.seq for w in writes for kid in w.touched for s in self.ext.get(kid, ()))

    def revert(self, writes: list[Write]) -> None:
        self.seq += 1
        for w in writes:  # newest first
            for kid, row in w.found.items():
                self.rows[kid] = row
            del self.applied[w.wid]


def as_changes(effects) -> list[tuple]:
    """Comparable multiset of (before, after) for predicted effects."""
    return sorted((repr(norm_row(old)), repr(norm_row(new))) for _ok, old, _nk, new in effects)


def captured(changes) -> list[tuple]:
    from data.writes.adapters import decode_value

    def dec(row):
        return None if row is None else {k: decode_value(v) for k, v in row.items()}

    return sorted((repr(norm_row(dec(c.before))), repr(norm_row(dec(c.after)))) for c in changes)


class Workload:
    """Generates operations on a few tables, from keys the model knows about."""

    def __init__(self, inst: Instance, model: Model, rng, tables: list[str], max_rows: int = 200):
        self.inst, self.model, self.rng, self.tables, self.max_rows = inst, model, rng, tables, max_rows
        self.maxes = {
            (t, c["name"]): inst.max_value(t, c["name"])
            for t in tables for c in inst.tables[t].columns if c["name"] in inst.tables[t].pk and c["kind"] == "int"
        }

    def size(self) -> int:
        return self.rng.choice([1, 1, 1, 1, 2, 3, 5, 10, 20, 50, 100, self.max_rows])

    def value(self, col: dict) -> Any:
        n = self.model.fresh()
        kind = col["kind"]
        if self.rng.random() < 0.08:
            return None
        if self.inst.engine == "sqlite" and sqlite_affinity(col["declared"]) == "text":
            kind = "text"  # numbers would be stored as text with SQLite's own float formatting
        if kind == "text":
            return self.rng.choice(TEXTS).format(n=n)
        if kind == "int":
            return self.rng.choice(INTS + [n])
        if kind == "float":
            return self.rng.choice(FLOATS + [n + 0.5])
        d = date(2000, 1, 1) + timedelta(days=n)
        return d.isoformat() if self.inst.engine == "sqlite" else d

    def unique_key_value(self, table: str, col: dict, n: int) -> Any:
        if col["kind"] == "int":
            return (self.maxes.get((table, col["name"])) or 0) + 10**9 + n
        return f"stress~{n}"

    def movable(self, t: Table) -> dict | None:
        cols = [c for c in t.columns if c["name"] in t.pk and c["kind"] in ("int", "text")]
        if self.inst.engine == "sqlite":
            cols = [c for c in cols if c["kind"] == "int" or sqlite_affinity(c["declared"]) == "text"]
        return self.rng.choice(cols) if cols else None

    def existing(self, table: str, k: int) -> list[tuple]:
        keys = self.model.keys(table)
        live = [x for x in keys if self.model.exists(table, x)]
        dead = [x for x in keys if not self.model.exists(table, x)]
        picked = self.rng.sample(live, min(k, len(live)))
        if dead and self.rng.random() < 0.2:  # sometimes include a key that is gone
            picked.append(self.rng.choice(dead))
        return picked

    def op(self, table: str | None = None, kinds: tuple = ("update", "update", "update", "move", "delete", "insert")) -> Op | None:
        table = table or self.rng.choice(self.tables)
        t = self.inst.tables[table]
        kind = self.rng.choice(kinds)
        if kind == "update" and not t.non_pk:
            kind = "delete"
        if kind == "move" and not self.movable(t):
            kind = "update" if t.non_pk else "delete"
        keys = self.existing(table, self.size())
        if kind == "insert":
            live = [x for x in self.model.keys(table) if self.model.exists(table, x)]
            col = self.movable(t)
            if not live or col is None:
                return None
            rows = []
            for _ in range(self.rng.choice([1, 1, 2, 5, 20])):
                row = dict(self.model.rows[(table, self.rng.choice(live))])
                row[col["name"]] = self.unique_key_value(table, col, self.model.fresh())
                rows.append(row)
            new_keys = [tuple(r[c] for c in t.pk) for r in rows]
            for k in new_keys:
                self.model.rows.setdefault((table, k), None)
            return Op("insert", table, rows=rows)
        if not keys:
            return None
        if kind == "delete":
            return Op("delete", table, keys)
        if kind == "move":
            col = self.movable(t)
            n = self.model.fresh()
            how, v = ("add", 10**12 + n * 10**6) if col["kind"] == "int" else ("cat", f"~m{n}")
            op = Op("move", table, keys, move=(col["name"], how, v))
            for _ok, _o, nk, _n in self.model.predict(op):
                self.model.rows.setdefault((table, nk), None)
            return op
        assigns = {}
        for c in self.rng.sample(t.non_pk, min(len(t.non_pk), self.rng.choice([1, 1, 2, 3]))):
            vals = [self.model.rows[(table, k)][c["name"]] for k in keys if self.model.exists(table, k)]
            r = self.rng.random()
            if r < 0.2 and c["kind"] == "int" and all(isinstance(v, int) or v is None for v in vals):
                assigns[c["name"]] = ("add", 1)
            elif r < 0.35 and c["kind"] == "float" and all(isinstance(v, (int, float)) or v is None for v in vals) and (
                self.inst.engine != "sqlite" or sqlite_affinity(c["declared"]) != "text"
            ):
                assigns[c["name"]] = ("mul", 1.5)
            elif r < 0.5 and all(isinstance(v, str) or v is None for v in vals) and c["kind"] == "text":
                assigns[c["name"]] = ("cat", f"_{self.model.fresh()}")
            else:
                assigns[c["name"]] = ("lit", self.value(c))
        return Op("update", table, keys, assigns=assigns)

    def external_value(self, col: dict) -> Any:
        n = self.model.fresh()
        if self.inst.engine == "sqlite" and sqlite_affinity(col["declared"]) == "text":
            return f"ext~{n}"
        return {
            "text": f"ext~{n}", "int": 5 * 10**12 + n, "float": n + 0.25,
        }.get(col["kind"], (date(1800, 1, 1) + timedelta(days=n)).isoformat() if self.inst.engine == "sqlite"
              else date(1800, 1, 1) + timedelta(days=n))
