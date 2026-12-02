#!/usr/bin/env python3
"""Compare plain demo-question answers on two AurigaSQL backends (before / after a change).

Usage:
  python tools/demo_writes_regression.py --before http://127.0.0.1:6021 \
      --after http://127.0.0.1:6022 --per-db 3 --out /tmp/regress

For each demo source from GET /tasks (up to --per-db questions each) it runs the question
on each backend, one at a time: POST /freechat/start, POST /turn (in a thread), poll
GET /session/<id> until the turn ends, read the final SQL and result from the snapshot,
then POST /cleanup/<id>. If the agent asks for a write or a question, the script records
that, discards/cancels it and marks the run "attempted-write" / "asked-user".
Results are compared with row order ignored (column names still count). Exit code is 1 on any error or any AFTER run that attempted a write; `--selftest` runs an offline check. Writes report.md and results.json to --out.
Standard library only. Keys are held by the backends; nothing secret is read or printed.
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


def call(base: str, method: str, path: str, body: dict | None = None, timeout: float = 330) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail}") from None


def _canon(value) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def normalize(result) -> str:
    """Row-order-insensitive, whitespace-insensitive text form of a result.

    Column names stay significant: list rows and dict rows are sorted as canonical JSON (dict keys
    are the columns), and a text table keeps its header lines (up to the dashed separator, or the
    first line) in place while body rows are sorted.
    """
    if result is None:
        return ""
    if isinstance(result, list):
        return "\n".join(sorted(_canon(row) for row in result))
    if isinstance(result, dict):
        rows = result.get("rows")
        if isinstance(rows, list):
            rest = {k: v for k, v in result.items() if k != "rows"}
            return _canon(rest) + "\n" + "\n".join(sorted(_canon(r) for r in rows))
        return _canon(result)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in str(result).replace("\\n", "\n").splitlines()]
    lines = [ln for ln in lines if ln]
    sep = next((i for i, ln in enumerate(lines) if re.fullmatch(r"[-+| ]{3,}", ln)), None)
    head = lines[: sep + 1] if sep is not None else lines[:1]
    body = lines[len(head):]
    return "\n".join(head + sorted(body))


def verdict_of(b: dict, a: dict) -> str:
    if b["status"] == "error" or a["status"] == "error":
        return "error"
    if b["status"] == a["status"] == "ok" and b["result"] == a["result"]:
        return "same"
    return "different"


FLAGS = ("attempted-write", "asked-user")


def build_report(items: list, results: dict, header: str) -> tuple[str, dict, dict]:
    """Return (markdown, verdict counts, flagged counts per side)."""
    lines = ["# Demo writes regression", "", header, "",
             "| source | question | before | after | verdict |", "|---|---|---|---|---|"]
    counts = {"same": 0, "different": 0, "error": 0}
    flagged = {side: {f: 0 for f in FLAGS} for side in ("before", "after")}
    detail = []
    for t in items:
        b, a = results[("before", t["instance_id"])], results[("after", t["instance_id"])]
        for side, r in (("before", b), ("after", a)):
            if r["status"] in FLAGS:
                flagged[side][r["status"]] += 1
        v = verdict_of(b, a)
        counts[v] += 1
        q = t["amb_user_query"].replace("|", "/")[:70]
        lines.append(f"| {t['source_id']} | {q} | {b['status']} | {a['status']} | {v} |")
        if v != "same":
            detail.append((t, b, a))
    lines += ["", f"same={counts['same']} different={counts['different']} error={counts['error']}"]
    for side in ("before", "after"):
        lines.append(f"flagged {side}: attempted-write={flagged[side]['attempted-write']} asked-user={flagged[side]['asked-user']}")
    lines.append("")
    for t, b, a in detail:
        lines += [f"## {t['source_id']}", t["amb_user_query"], ""]
        for name, r in (("before", b), ("after", a)):
            lines += [f"**{name}** status={r['status']} note={r['note']}", "```sql", r["sql"], "```", "```", r["result"][:1500], "```"]
        lines.append("")
    return "\n".join(lines), counts, flagged


def selftest() -> int:
    assert normalize([{"a": 1}, {"a": 2}]) == normalize([{"a": 2}, {"a": 1}])
    assert normalize([{"a": 1}]) != normalize([{"b": 1}])
    assert normalize({"columns": ["x"], "rows": [[1], [2]]}) == normalize({"columns": ["x"], "rows": [[2], [1]]})
    assert normalize({"columns": ["x"], "rows": [[1]]}) != normalize({"columns": ["y"], "rows": [[1]]})
    t1, t2 = "n | c\n---\nb | 2\na | 1", "n | c\n---\na | 1\n b  |  2"
    assert normalize(t1) == normalize(t2)
    assert normalize("n | c\n---\na | 1") != normalize("m | c\n---\na | 1")
    ok = {"status": "ok", "sql": "", "result": "r", "note": ""}
    items = [{"instance_id": str(i), "source_id": f"s:{i}", "amb_user_query": "q"} for i in range(4)]
    res = {("before", "0"): ok, ("after", "0"): ok,
           ("before", "1"): ok, ("after", "1"): {**ok, "status": "attempted-write"},
           ("before", "2"): {**ok, "status": "asked-user"}, ("after", "2"): ok,
           ("before", "3"): ok, ("after", "3"): {**ok, "status": "error"}}
    _, counts, flagged = build_report(items, res, "x")
    assert counts == {"same": 1, "different": 2, "error": 1}, counts
    assert flagged["after"] == {"attempted-write": 1, "asked-user": 0}, flagged
    assert flagged["before"] == {"attempted-write": 0, "asked-user": 1}, flagged
    print("selftest ok")
    return 0


def run_question(base: str, source_id: str, question: str, timeout: float) -> dict:
    out = {"status": "error", "sql": "", "result": "", "note": ""}
    task_id = None
    try:
        started = call(base, "POST", "/freechat/start", {"source_id": source_id, "query": question})
        task_id = started["task_id"]
        box: dict = {}

        def do_turn():
            try:
                box["resp"] = call(base, "POST", "/turn", {"task_id": task_id, "message": question}, timeout=timeout + 30)
            except Exception as exc:  # noqa: BLE001
                box["err"] = str(exc)

        th = threading.Thread(target=do_turn, daemon=True)
        th.start()
        deadline = time.time() + timeout
        flagged = ""
        while th.is_alive() and time.time() < deadline:
            time.sleep(2)
            try:
                st = call(base, "GET", f"/session/{task_id}", timeout=20)["state"]
            except Exception:  # noqa: BLE001
                continue
            if st.get("pending_write_id") and not flagged:
                flagged = "attempted-write"
                call(base, "POST", "/confirm_write", {"task_id": task_id, "write_id": st["pending_write_id"], "decision": "discard"}, timeout=60)
            elif st.get("pending_question") and not flagged:
                flagged = "asked-user"
                call(base, "POST", "/cancel", {"task_id": task_id}, timeout=20)
        if th.is_alive():
            call(base, "POST", "/cancel", {"task_id": task_id}, timeout=20)
            th.join(20)
            out["note"] = "timeout"
            return out
        if "err" in box:
            out["note"] = box["err"][:200]
            return out
        st = call(base, "GET", f"/session/{task_id}", timeout=20)["state"]
        out["sql"] = st.get("_last_sql_raw") or ""
        out["result"] = normalize(st.get("_freechat_result"))
        if flagged:
            out["status"], out["note"] = flagged, flagged
        elif st.get("error"):
            out["note"] = str(st["error"])[:200]
        elif not out["sql"]:
            out["status"], out["note"] = "no-sql", "agent finished without SQL"
        else:
            out["status"] = "ok"
    except Exception as exc:  # noqa: BLE001
        out["note"] = str(exc)[:200]
    finally:
        if task_id:
            try:
                call(base, "POST", f"/cleanup/{task_id}", timeout=30)
            except Exception:  # noqa: BLE001
                pass
    return out


def connect_group(base: str, group: str) -> None:
    call(base, "POST", "/demo-connections", {"source_group": group}, timeout=120)


def group_of(source_id: str) -> str:
    return source_id.split(":", 1)[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true", help="offline check of normalize() and the summary")
    ap.add_argument("--before")
    ap.add_argument("--after")
    ap.add_argument("--per-db", type=int, default=3)
    ap.add_argument("--out")
    ap.add_argument("--timeout", type=float, default=300)
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not (args.before and args.after and args.out):
        ap.error("--before, --after and --out are required")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    tasks = call(args.after, "GET", "/tasks?limit=500")["tasks"]
    per: dict[str, list] = {}
    for t in tasks:
        per.setdefault(t["source_id"], [])
        if len(per[t["source_id"]]) < args.per_db:
            per[t["source_id"]].append(t)
    items = [t for lst in per.values() for t in lst]
    groups: dict[str, list] = {}
    for t in items:
        groups.setdefault(group_of(t["source_id"]), []).append(t)

    results: dict[tuple[str, str], dict] = {}
    # Concurrency 1 everywhere: all of one backend first, switching demo group between batches.
    for label, base in (("before", args.before), ("after", args.after)):
        for group, lst in groups.items():
            try:
                connect_group(base, group)
            except Exception as exc:  # noqa: BLE001
                for t in lst:
                    results[(label, t["instance_id"])] = {"status": "error", "sql": "", "result": "", "note": f"connect {group}: {exc}"[:200]}
                continue
            for t in lst:
                print(f"[{label}] {t['source_id']}: {t['amb_user_query'][:60]}", flush=True)
                r = run_question(base, t["source_id"], t["amb_user_query"], args.timeout)
                print(f"    -> {r['status']} {r['note']}", flush=True)
                results[(label, t["instance_id"])] = r

    report, counts, flagged = build_report(
        items, results, f"before: {args.before}  after: {args.after}  per-db: {args.per_db}")
    lines = report.splitlines()
    (out_dir / "report.md").write_text(report)
    (out_dir / "results.json").write_text(json.dumps(
        [{"instance_id": k[1], "side": k[0], **v} for k, v in results.items()], indent=1))
    print("\n".join(lines[:6 + len(items) + 4]))
    return 1 if counts["error"] or flagged["after"]["attempted-write"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
