"""Summarize the stress-test results (results/*.json) as Markdown.

    python tools/stress_writes/report.py <fixtures>/results > REPORT.md
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ENGINES = ("sqlite", "duckdb", "postgres")


def load(d: Path, name: str):
    p = d / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def table(head: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def problems_of(counts: dict) -> int:
    return sum(v for k, v in counts.items() if k.startswith("PROBLEM"))


def random_section(r) -> str:
    res = r["result"]
    rows = []
    for e in ENGINES:
        if e not in res:
            continue
        c: dict[str, int] = {}
        for db in res[e].values():
            for k, v in db["counts"].items():
                c[k] = c.get(k, 0) + v
        applied = sum(v for k, v in c.items() if k.startswith("applied:"))
        rows.append([
            e, len(res[e]), applied,
            " / ".join(str(c.get(f"applied:{k}", 0)) for k in ("update", "move", "delete", "insert")),
            c.get("applied_rows", 0), c.get("reverted_writes", 0),
            f"{c.get('plan:ok', 0)} / {c.get('plan:cascade', 0)} / {c.get('plan:blocked', 0)}",
            c.get("stale_apply_refused", 0), c.get("discarded", 0),
            sum(v for k, v in c.items() if k.startswith("preview_rejected") or k.startswith("probe_refused")),
            sum(v for k, v in c.items() if k.startswith("preview_error")),
            c.get("revert_all_restored_table", 0) + c.get("untouched_rows_intact", 0),
            c.get("row_checks", 0), problems_of(c),
        ])
    probs = [p for e in res.values() for db in e.values() for p in db["problems"]]
    text = [
        "## 1. Random sequences (execution, snapshot, revert)",
        f"{r['args']['episodes']} episodes × {r['args']['steps']} steps per engine and database; half the episodes also change "
        "rows outside AurigaSQL. An independent model predicts every preview, stored change, revert plan and row.",
        "",
        table(["engine", "DBs", "writes applied", "update / move-key / delete / insert", "rows changed", "writes reverted",
               "plans ok / cascade / blocked", "stale applies refused", "discarded", "refusals (expected)",
               "engine errors (no trace left)", "tables restored or intact", "row checks", "problems"], rows),
    ]
    if probs:
        text += ["", "Problems (first examples):", "", "```", json.dumps(probs[:10], indent=1, ensure_ascii=False), "```"]
    return "\n".join(text)


def mutants_section(r) -> str:
    rows = [[name, "yes" if v["detected"] else "**NO**", ", ".join(f"{k.split(':', 1)[1]}×{n}" for k, n in v["problems"].items())]
            for name, v in r["result"].items()]
    return "\n".join([
        "## 2. Does the checker catch bugs? (injected faults)",
        "Each fault is patched into AurigaSQL and the random sequences rerun.",
        "",
        table(["injected fault", "detected", "what the checks reported"], rows),
    ])


def concurrency_section(r) -> str:
    rows = []
    for x in r["result"]:
        c = x["counts"]
        rows.append([x["engine"], x["threads"], x["ops"], x["ops_per_s"], c.get("applied", 0),
                     c.get("conflict(WriteConflict)", 0), c.get("already_reverted(ValueError)", 0),
                     sum(v for k, v in c.items() if k.startswith("error(")), "yes" if x["restored_after_revert_all"] else "**NO**",
                     problems_of(c)])
    return "\n".join([
        "## 3. Concurrency (threads sharing one service on formula_1.results, 60 hot rows)",
        "",
        table(["engine", "threads", "ops", "ops/s", "applied", "stale preview refused", "already reverted by a cascade",
               "other errors", "revert-all restores original", "problems"], rows),
    ])


def crash_section(r) -> str:
    rows, inj = [], []
    for e, x in r["result"].items():
        c = x["counts"]
        rows.append([e, c.get("kills", 0), c.get("clean_recovery", 0),
                     c.get("INCIDENT:rows_changed_without_an_applied_record", 0),
                     c.get("INCIDENT:log_says_applied_but_rows_differ", 0), c.get("PROBLEM:log_corrupt_after_kill", 0)])
        for step, v in x["fault_injection"].items():
            inj.append([e, step, v["status_after_restart"], "yes" if v["data_changed"] else "no", v["revert_plan_after_restart"] or "—"])
    return "\n".join([
        "## 4. Crash recovery (kill -9 during writes and reverts, then restart from the log)",
        "",
        table(["engine", "kills", "clean recovery", "rows changed, no applied record", "record applied, rows differ", "log corrupt"], rows),
        "",
        "Fault injection: the log save fails right after the database commit.",
        "",
        table(["engine", "failing step", "record after restart", "data changed", "revert plan after restart"], inj),
    ])


def scale_section(r) -> str:
    res = r["result"]
    rows = []
    for x in res["rows_per_write"]:
        if x["kind"] != "update":
            continue
        rows.append([x["engine"], x["table"], x["table_rows"], x["rows_per_write"], x["preview"]["median_ms"],
                     x["apply"]["median_ms"], x["plan_revert"]["median_ms"], x["execute_revert"]["median_ms"]])
    drows = [[x["engine"], x["table"], x["rows_per_write"], x["preview"]["median_ms"], x["apply"]["median_ms"],
              x["execute_revert"]["median_ms"]] for x in res["rows_per_write"] if x["kind"] == "delete"]
    hist = []
    for h in res["history"]:
        pos = h["apply_ms_by_position"]
        hist.append([h["engine"], h["writes"], f"{h['log_bytes'] / 1e6:.1f} MB", pos[0]["median_ms"], pos[-1]["median_ms"],
                     h["revert_oldest"]["cascaded"], h["revert_oldest"]["plan_ms"], h["revert_oldest"]["execute_ms"]])
    casc = [[c["engine"], c["chain"], c["cascaded"], c["plan_ms"], c["execute_ms"]] for c in res["cascade"]]
    return "\n".join([
        "## 5. Scale (median of 5 runs, ms)",
        "",
        "UPDATE of k rows chosen across the table:",
        "",
        table(["engine", "table", "table rows", "k", "preview", "apply", "plan revert", "execute revert"], rows),
        "",
        "DELETE of k rows (captures whole rows; revert re-inserts them):",
        "",
        table(["engine", "table", "k", "preview", "apply", "execute revert"], drows),
        "",
        "History: one log holding many applied single-row writes.",
        "",
        table(["engine", "writes in log", "log size", "apply, first 100", "apply, last 100", "revert oldest: cascaded",
               "plan ms", "execute ms"], hist),
        "",
        "Cascade chains: N writes to the same row, then revert the first.",
        "",
        table(["engine", "chain", "cascaded", "plan ms", "execute ms"], casc),
    ])


def main() -> int:
    d = Path(sys.argv[1])
    parts = ["# AurigaSQL write-path stress test report", ""]
    for name, fn in [("random", random_section), ("mutants", mutants_section), ("concurrency", concurrency_section),
                     ("crash", crash_section), ("scale", scale_section)]:
        r = load(d, name)
        if r:
            parts += [fn(r), "", f"_{name}: {r['seconds']} s_", ""]
    print("\n".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
