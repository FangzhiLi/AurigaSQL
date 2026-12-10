"""Build the stress-test table from write_stress.py results.

    python tools/write_stress/make_table.py results/sqlite.json results/duckdb.json results/postgres.json [--latex]

Throughput comes from the run with several clients on one shared source. Latencies come from the
one-client run (--baseline); without it they fall back to the shared run, and the label says so.
The throughput of the --independent run (one source per client) is printed after the table.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ORDER = ["sqlite", "duckdb", "postgres"]
NAMES = {"sqlite": "SQLite", "duckdb": "DuckDB", "postgres": "PostgreSQL"}


def _perf(r: dict, *, clients_gt_1: bool, sources: str) -> dict | None:
    runs = [
        p for p in r.get("perf", [])
        if (p["clients"] > 1) == clients_gt_1 and ((p["sources"] == 1) == (sources == "one"))
    ]
    return max(runs, key=lambda p: p["clients"]) if runs else None


def _shared(r: dict) -> dict | None:
    return _perf(r, clients_gt_1=True, sources="one")


def _single(r: dict) -> dict | None:
    return _perf(r, clients_gt_1=False, sources="one")


def _independent(r: dict) -> dict | None:
    return _perf(r, clients_gt_1=True, sources="many")


def _ms(v) -> str:
    return "—" if v is None else (f"{v:.1f}" if v < 100 else f"{v:.0f}")


def _lat(p: dict | None, step: str) -> str:
    if not p or not p["latency_ms"].get(step, {}).get("n"):
        return "—"
    lat = p["latency_ms"][step]
    return f"{_ms(lat['p50'])}/{_ms(lat['p95'])}"


def _frac(a, b) -> str:
    return "—" if a is None or b is None else f"{a}/{b}"


def rows_for(r: dict) -> list[str]:
    shared = _shared(r)
    latency_run = _single(r) or shared
    c, x, u = r.get("correctness", {}), r.get("races", {}), r.get("unapproved", {})
    return [
        "—" if not shared else f"{shared['cycles_per_s']:.1f}",
        _lat(latency_run, "apply"),
        _lat(latency_run, "undo"),
        _frac(c.get("undos_exact"), c.get("undos_expected_ok")),
        _frac(c.get("blocked_correctly"), c.get("undos_expected_blocked")),
        _frac(x.get("consistent"), x.get("trials")),
        _frac(u.get("succeeded"), u.get("attempts")),
    ]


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
    cols = {e: rows_for(results[e]) for e in engines}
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
    rows = results[engines[0]].get("args", {}).get("rows", 100_000) if engines else 100_000
    independent = {e: p["cycles_per_s"] for e in engines if (p := _independent(results[e]))}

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
            f"\\caption{{Write-path stress test on a {rows:,}-row table. Throughput counts "
            f"preview--apply--revert cycles per second, with {clients} clients writing to one data source. "
            f"{latency}The other rows count successes over attempts. They are identical across engines "
            "because all three engines run the same seeded sequence.}"
        )
        print("\\label{tab:stress}\n\\end{table}")
    else:
        print("| | " + " | ".join(NAMES[e] for e in engines) + " |")
        print("|---|" + "---|" * len(engines))
        for i, lab in enumerate(labels):
            print(f"| {lab} | " + " | ".join(cols[e][i] for e in engines) + " |")
    if independent:
        print()
        print(f"Throughput with {clients} independent sources (cycles/s): "
              + ", ".join(f"{NAMES[e]} {v:.1f}" for e, v in independent.items()))


if __name__ == "__main__":
    main()
