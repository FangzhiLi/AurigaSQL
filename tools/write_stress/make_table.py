"""Build the stress-test table from write_stress.py results, and refuse to look clean when it is not.

    python tools/write_stress/make_table.py results/sqlite.json results/duckdb.json results/postgres.json [--latex]

Throughput comes from the run with several clients on one shared source. Latencies come from the
one-client run (--baseline); without it they fall back to the shared run, and the label says so.

Every failure counter the harness records is checked, not only the ones the table shows: errors,
mismatches, invalid race trials, a failed positive control, a crashed or missing part, results
from different commits or from an uncommitted tree. Any of these is listed after the table, the
affected cell is marked with *, and the exit status is 1. In --latex mode everything after the
table is a LaTeX comment, so the output can be pasted as is.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ORDER = ["sqlite", "duckdb", "postgres"]
NAMES = {"sqlite": "SQLite", "duckdb": "DuckDB", "postgres": "PostgreSQL"}

# Counters that must be 0 in a clean run, per part.
CORRECTNESS_FAILURES = [
    "errors", "undo_errors", "apply_state_mismatch", "undo_mismatch", "cascade_mismatch", "step_table_mismatch",
    "blocked_but_changed", "not_blocked", "unexpected_block", "refused_writes",
]
RACE_FAILURES = ["lost_edit", "partial_undo", "invalid_edit_failed", "undo_errors"]


def _perf(r: dict, *, many_clients: bool, one_source: bool) -> dict | None:
    runs = [p for p in r.get("perf", []) if (p["clients"] > 1) == many_clients and (p["sources"] == 1) == one_source]
    return max(runs, key=lambda p: p["clients"]) if runs else None


def _shared(r: dict) -> dict | None:
    return _perf(r, many_clients=True, one_source=True)


def _single(r: dict) -> dict | None:
    return _perf(r, many_clients=False, one_source=True)


def _independent(r: dict) -> dict | None:
    return _perf(r, many_clients=True, one_source=False)


def _ms(v) -> str:
    return "—" if v is None else (f"{v:.1f}" if v < 100 else f"{v:.0f}")


def _lat(p: dict | None, step: str) -> str:
    if not p or not p["latency_ms"].get(step, {}).get("n"):
        return "—"
    lat = p["latency_ms"][step]
    return f"{_ms(lat['p50'])}/{_ms(lat['p95'])}"


def _frac(a, b) -> str:
    return "—" if a is None or b is None else f"{a}/{b}"


def problems_for(r: dict) -> dict[int, list[str]]:
    """Problems found in one engine's results, keyed by the table row they affect (-1: whole run)."""
    out: dict[int, list[str]] = {}

    def add(row: int, text: str) -> None:
        out.setdefault(row, []).append(text)

    if r.get("fatal"):
        add(-1, "a part crashed: " + r["fatal"].strip().splitlines()[-1][:200])
    git = r.get("git") or {}
    if not git.get("commit"):
        add(-1, "no git commit recorded")
    elif git.get("dirty"):
        add(-1, f"run on an uncommitted working tree (based on {git['commit'][:7]})")

    perf_runs = r.get("perf")
    if perf_runs is None:
        add(0, "perf part missing")
    for p in perf_runs or []:
        if p.get("errors"):
            row = 0 if p is _shared(r) else 1
            add(row, f"perf {p['clients']} client(s) / {p['sources']} source(s): {p['errors']} error(s), "
                     f"e.g. {(p.get('error_samples') or ['?'])[0][:150]}")

    c = r.get("correctness")
    if c is None:
        add(3, "correctness part missing")
    else:
        for k in CORRECTNESS_FAILURES:
            if c.get(k):
                add(3 if k not in ("blocked_but_changed", "not_blocked") else 4, f"correctness {k} = {c[k]}")
        if c.get("error_samples"):
            add(3, "correctness error, e.g. " + c["error_samples"][0][:150])
        if not c.get("undos_expected_ok"):
            add(3, "no undo was expected to succeed: the row tests nothing")
        if not c.get("undos_expected_blocked"):
            add(4, "no undo was expected to be blocked (no outside edit hit a written row): the row tests nothing")

    x = r.get("races")
    if x is None:
        add(5, "races part missing")
    else:
        for k in RACE_FAILURES:
            if x.get(k):
                add(5, f"races {k} = {x[k]}")
        if not x.get("trials"):
            add(5, "no race trial ran")

    u = r.get("unapproved")
    if u is None:
        add(6, "unapproved part missing")
    else:
        if u.get("succeeded"):
            add(6, f"{u['succeeded']} unapproved write(s) succeeded, e.g. {u['successes'][0]['sql'][:100]!r}")
        if not u.get("attempts"):
            add(6, "no unapproved write was attempted")
        if not u.get("valid", False):
            bad = [p for p, v in (u.get("by_path") or {}).items() if not v.get("control_ok")]
            add(6, f"positive control failed on {', '.join(bad) or 'a path'}: the rejections prove nothing")
    return out


def rows_for(r: dict, problems: dict[int, list[str]]) -> list[str]:
    shared = _shared(r)
    latency_run = _single(r) or shared
    c, x, u = r.get("correctness") or {}, r.get("races") or {}, r.get("unapproved") or {}
    cells = [
        "—" if not shared else f"{shared['cycles_per_s']:.1f}",
        _lat(latency_run, "apply"),
        _lat(latency_run, "undo"),
        _frac(c.get("undos_exact"), c.get("undos_expected_ok")),
        _frac(c.get("blocked_correctly"), c.get("undos_expected_blocked")),
        _frac(x.get("consistent"), x.get("trials")),
        # Successes are real whatever the control says; without any, a failed control means the
        # rejections prove nothing.
        _frac(u.get("succeeded"), u.get("attempts")) if u.get("valid", False) or u.get("succeeded") or not u
        else "invalid",
    ]
    return [cell + ("*" if problems.get(i) else "") for i, cell in enumerate(cells)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+", help="write_stress.py --out files, one per engine")
    ap.add_argument("--latex", action="store_true")
    args = ap.parse_args()
    results = {}
    for path in args.results:
        r = json.loads(Path(path).read_text())
        results[r["engine"]] = r
    engines = [e for e in ORDER if e in results]
    problems = {e: problems_for(results[e]) for e in engines}
    commits = {(results[e].get("git") or {}).get("commit") for e in engines}
    if len(commits) > 1:
        problems[engines[0]].setdefault(-1, []).append(
            "engines were run on different commits: " + ", ".join(sorted(str(c)[:7] for c in commits)))
    cols = {e: rows_for(results[e], problems[e]) for e in engines}

    clients = next((p["clients"] for e in engines if (p := _shared(results[e]))), 16)
    one_client = all(_single(results[e]) for e in engines)
    lat_note = "" if one_client else f", {clients} clients"
    labels = [
        f"Throughput, {clients} clients (cycles/s)",
        f"Apply latency p50/p95 (ms{lat_note})",
        f"Undo latency p50/p95 (ms{lat_note})",
        "Undos restoring expected state",
        "Conflicting edits blocked",
        "Races without lost edits",
        "Unapproved writes succeeded",
    ]
    first = results[engines[0]] if engines else {}
    rows = first.get("args", {}).get("rows", 100_000)
    duration = first.get("args", {}).get("duration", 60)

    notes = []
    commit = next(iter(commits)) if len(commits) == 1 else None
    if commit:
        notes.append(f"commit {commit[:12]}")
    independent = {e: p["cycles_per_s"] for e in engines if (p := _independent(results[e]))}
    if independent:
        notes.append(f"throughput with {clients} independent sources (cycles/s): "
                     + ", ".join(f"{NAMES[e]} {v:.1f}" for e, v in independent.items()))
    for e in engines:
        if (p := _shared(results[e])) and p.get("cycles_per_s_by_10s"):
            t = p["cycles_per_s_by_10s"]
            notes.append(f"{NAMES[e]} {clients}-client throughput per 10 s: {t[0]} -> {t[-1]} "
                         f"(the write log grows to {max(p.get('log_records_at_end') or [0])} records)")
    for e in engines:
        x = results[e].get("races") or {}
        if "overlapping" in x:
            notes.append(f"{NAMES[e]} races: the edit ran during the undo in {x['overlapping']}/{x['trials']} trials; "
                         f"outcomes {x.get('outcomes')}")

    failures = [f"{NAMES[e]}: {text}" for e in engines for texts in problems[e].values() for text in texts]
    comment = "% " if args.latex else ""
    if args.latex:
        print("\\begin{table}[t]\n\\centering\n\\small\n\\setlength{\\tabcolsep}{3pt}")
        print("\\resizebox{\\columnwidth}{!}{%")
        print("\\begin{tabular}{@{}l" + "r" * len(engines) + "@{}}\n\\toprule")
        print(" & " + " & ".join(NAMES[e] for e in engines) + " \\\\\n\\midrule")
        for i, lab in enumerate(labels):
            print(lab + " & " + " & ".join(cols[e][i] for e in engines) + " \\\\")
            if i == 2:
                print("\\midrule")
        print("\\bottomrule\n\\end{tabular}}")
        latency = "Latencies are measured with one client. " if one_client else ""
        print(
            f"\\caption{{Write-path stress test on a {rows:,}-row table. Throughput counts preview--apply--revert "
            f"cycles per second over {duration:g}\\,s, with {clients} clients writing to one data source. {latency}"
            "The other rows count successes over attempts. The undo and conflict counts are identical across "
            "engines because all three engines run the same seeded sequence.}"
        )
        print("\\label{tab:stress}\n\\end{table}")
    else:
        print("| | " + " | ".join(NAMES[e] for e in engines) + " |")
        print("|---|" + "---|" * len(engines))
        for i, lab in enumerate(labels):
            print(f"| {lab} | " + " | ".join(cols[e][i] for e in engines) + " |")
    print()
    for n in notes:
        print(f"{comment}Note: {n}")
    for f in failures:
        print(f"{comment}PROBLEM: {f}")
    if failures:
        print(f"{comment}{len(failures)} problem(s): the table above is not a clean result.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
