"""Summarize the stress-test results (results/*.json) as Markdown, or as one LaTeX summary table.

    python tools/stress_writes/report.py <fixtures>/results > REPORT.md
    python tools/stress_writes/report.py <fixtures>/results --latex > summary.tex
    python tools/stress_writes/report.py <fixtures>/results --before <older results> ...   # adds a "before" crash column
"""
from __future__ import annotations

import argparse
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
        for key, v in x["fault_injection"].items():
            step, when = v.get("step", key), v.get("failing_save", "after_commit")
            agrees = v.get("log_agrees_with_data")
            if agrees is None:  # results from before the intent save existed: one save, after the commit
                agrees = (v["status_after_restart"] == "applied") == v["data_changed"]
            inj.append([e, step, when.replace("_", " "), v["status_after_restart"], "yes" if v["data_changed"] else "no",
                        "yes" if agrees else "**NO**", v["revert_plan_after_restart"] or "—"])
    return "\n".join([
        "## 4. Crash recovery (kill -9 during writes and reverts, then restart from the log)",
        "",
        table(["engine", "kills", "clean recovery", "rows changed, no applied record", "record applied, rows differ", "log corrupt"], rows),
        "",
        "Fault injection: a log save fails (the one before the database commit, or the one after it), then restart.",
        "",
        table(["engine", "step", "failing save", "record after restart", "data changed", "log agrees with data",
               "revert plan after restart"], inj),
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


# ---- one summary table (for a paper) ----

def _sum_counts(dicts) -> dict[str, int]:
    c: dict[str, int] = {}
    for d in dicts:
        for k, v in d.items():
            c[k] = c.get(k, 0) + v
    return c


def _crash_cells(r) -> dict[str, str]:
    out = {}
    for e, x in (r or {}).get("result", {}).items():
        c = x["counts"]
        out[e] = f"{c.get('clean_recovery', 0)}/{c.get('kills', 0)}"
    return out


def summary_rows(d: Path, before: Path | None) -> tuple[list[str], list[list[str]], list[str]]:
    """(engines, rows of [test, metric, cell per engine], notes)."""
    rnd, mut, conc, crash, scale = (load(d, n) for n in ("random", "mutants", "concurrency", "crash", "scale"))
    engines = [e for e in ENGINES if any(e in (x or {}).get("result", {}) for x in (rnd, crash))]
    rows, notes = [], []
    n = lambda v: f"{v:,}"  # noqa: E731
    if rnd:
        res = rnd["result"]
        cs = {e: _sum_counts(db["counts"] for db in res[e].values()) for e in engines if e in res}
        steps = int(rnd["args"]["steps"]) * int(rnd["args"]["episodes"])
        rows.append(["Random sequences", "steps run", *[n(steps * len(res[e])) for e in engines]])
        rows.append(["", "writes applied / reverted",
                     *[f"{n(sum(v for k, v in cs[e].items() if k.startswith('applied:')))} / {n(cs[e].get('reverted_writes', 0))}" for e in engines]])
        rows.append(["", "row checks against the model", *[n(cs[e].get("row_checks", 0)) for e in engines]])
        rows.append(["", "violations (target 0)", *[n(problems_of(cs[e])) for e in engines]])
    if mut:
        caught = sum(1 for v in mut["result"].values() if v["detected"])
        rows.append(["Injected faults", "detected by the checks", *[f"{caught}/{len(mut['result'])}"] * len(engines)])
        notes.append("Injected faults: each fault patched into AurigaSQL, random sequences rerun on all engines together.")
    if conc:
        by = {e: [x for x in conc["result"] if x["engine"] == e] for e in engines}
        rows.append(["Concurrency", "stale previews refused / lost updates",
                     *[f"{n(sum(x['counts'].get('conflict(WriteConflict)', 0) for x in by[e]))} / {n(sum(problems_of(x['counts']) for x in by[e]))}" for e in engines]])
        rows.append(["", "unexpected errors", *[n(sum(sum(v for k, v in x['counts'].items() if k.startswith('error(')) for x in by[e])) for e in engines]])
        rows.append(["", "runs restored by revert-all", *[f"{sum(1 for x in by[e] if x['restored_after_revert_all'])}/{len(by[e])}" for e in engines]])
        threads = sorted({x["threads"] for x in conc["result"]})
        notes.append(f"Concurrency: {', '.join(map(str, threads))} threads sharing one service on 60 hot rows.")
    if crash:
        after = _crash_cells(crash)
        if before:
            prior = _crash_cells(load(before, "crash"))
            rows.append(["Crash recovery", "clean recoveries / kill -9, before the fix", *[prior.get(e, "—") for e in engines]])
        rows.append(["Crash recovery" if not before else "", "clean recoveries / kill -9", *[after.get(e, "—") for e in engines]])
        inj = {}
        for e in engines:
            fi = crash["result"].get(e, {}).get("fault_injection", {})
            ok = sum(1 for v in fi.values() if v.get("log_agrees_with_data", (v["status_after_restart"] == "applied") == v["data_changed"]))
            inj[e] = f"{ok}/{len(fi)}"
        rows.append(["", "failed log saves, log agrees with data", *[inj[e] for e in engines]])
    if scale:
        pts = [x for x in scale["result"]["rows_per_write"] if x["kind"] == "update"]
        big = max((x["table_rows"] for x in pts), default=0)
        kmax = max((x["rows_per_write"] for x in pts if x["table_rows"] == big and x["rows_per_write"] <= 1000), default=0)
        cell = {}
        for e in engines:
            hit = [x for x in pts if x["engine"] == e and x["table_rows"] == big and x["rows_per_write"] == kmax]
            cell[e] = (f"{hit[0]['apply']['median_ms']:,.0f} / {hit[0]['execute_revert']['median_ms']:,.0f}" if hit else "—")
        table_name = next((x["table"] for x in pts if x["table_rows"] == big), "")
        rows.append(["Scale", f"apply / revert ms, {n(kmax)}-row UPDATE on {n(big)} rows", *[cell[e] for e in engines]])
        notes.append(f"Scale: median of 5 runs on {table_name}; latency grows linearly with rows per write.")
    return engines, rows, notes


NAMES = {"sqlite": "SQLite", "duckdb": "DuckDB", "postgres": "PostgreSQL"}


def summary_markdown(d: Path, before: Path | None) -> str:
    engines, rows, notes = summary_rows(d, before)
    return "\n".join(["## Summary", "", table(["test", "metric", *[NAMES[e] for e in engines]], rows), ""] + [f"- {x}" for x in notes])


def summary_latex(d: Path, before: Path | None) -> str:
    engines, rows, notes = summary_rows(d, before)
    esc = lambda t: str(t).replace("&", "\\&").replace("%", "\\%").replace("_", "\\_")  # noqa: E731
    out = [
        "% Generated by tools/stress_writes/report.py --latex",
        "\\begin{table}[t]", "\\centering", "\\small",
        "\\begin{tabular}{ll" + "r" * len(engines) + "}", "\\toprule",
        "Test & Metric & " + " & ".join(NAMES[e] for e in engines) + " \\\\", "\\midrule",
    ]
    for i, r in enumerate(rows):
        if r[0] and i:
            out.append("\\midrule")
        out.append(" & ".join(esc(c) for c in r) + " \\\\")
    out += ["\\bottomrule", "\\end{tabular}",
            "\\caption{Stress tests of the write path on the six BIRD databases. " + esc(" ".join(notes)) + "}",
            "\\label{tab:stress}", "\\end{table}"]
    return "\n".join(out)


def scale_pgfplots(d: Path, table_name: str = "financial.trans") -> str:
    """Apply and revert latency against rows per write on one table, as a pgfplots figure (needs \\usepackage{pgfplots})."""
    r = load(d, "scale")
    pts = [x for x in r["result"]["rows_per_write"] if x["kind"] == "update" and x["table"] == table_name]
    rows = pts[0]["table_rows"] if pts else 0
    colors = {"sqlite": "blue", "duckdb": "orange", "postgres": "teal"}
    out = [
        "% Generated by tools/stress_writes/report.py --figure (needs \\usepackage{pgfplots})",
        "\\begin{figure}[t]", "\\centering",
        "\\begin{tikzpicture}",
        "\\begin{loglogaxis}[width=\\columnwidth, height=0.62\\columnwidth, xlabel={rows changed by one UPDATE},",
        "  ylabel={median latency (ms)}, grid=major, grid style={gray!25}, legend pos=north west, legend cell align=left,",
        "  legend style={font=\\scriptsize, draw=none, fill=none}, tick label style={font=\\scriptsize}, label style={font=\\small}]",
    ]
    for step, style, label in (("apply", "solid", "apply"), ("execute_revert", "dashed", "revert")):
        for e in ENGINES:
            series = sorted((x["rows_per_write"], x[step]["median_ms"]) for x in pts if x["engine"] == e)
            if not series:
                continue
            coords = " ".join(f"({k},{max(ms, 0.01)})" for k, ms in series)
            out.append(f"\\addplot[{colors[e]}, {style}, thick, mark=*, mark size=1.2pt] coordinates {{{coords}}};")
            out.append(f"\\addlegendentry{{{NAMES[e]} {label}}}")
    out += ["\\end{loglogaxis}", "\\end{tikzpicture}",
            f"\\caption{{Apply and revert latency against the number of rows one UPDATE changes, on {table_name.replace('_', chr(92) + '_')} "
            f"({rows:,} rows); median of 5 runs. Revert includes the check that no row changed since the write.}}",
            "\\label{fig:stress-scale}", "\\end{figure}"]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("--before", type=Path, help="results from before a fix, for a before/after crash row")
    ap.add_argument("--latex", action="store_true", help="print only the summary table, as LaTeX")
    ap.add_argument("--figure", action="store_true", help="print only the scale figure, as pgfplots")
    a = ap.parse_args()
    d = a.results
    if a.figure:
        print(scale_pgfplots(d))
        return 0
    if a.latex:
        print(summary_latex(d, a.before))
        return 0
    parts = ["# AurigaSQL write-path stress test report", "", summary_markdown(d, a.before), ""]
    for name, fn in [("random", random_section), ("mutants", mutants_section), ("concurrency", concurrency_section),
                     ("crash", crash_section), ("scale", scale_section)]:
        r = load(d, name)
        if r:
            parts += [fn(r), "", f"_{name}: {r['seconds']} s_", ""]
    print("\n".join(parts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
