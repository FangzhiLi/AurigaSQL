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
Results are compared on the sorted result rows. Writes report.md and results.json to --out.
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


def normalize(result) -> str:
    """Order-insensitive, whitespace-insensitive text form of a result."""
    if result is None:
        return ""
    if isinstance(result, (dict, list)):
        text = json.dumps(result, sort_keys=True, default=str)
    else:
        text = str(result)
    lines = sorted(re.sub(r"\s+", " ", ln).strip() for ln in text.replace("\\n", "\n").splitlines() if ln.strip())
    return "\n".join(lines)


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
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--per-db", type=int, default=3)
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=300)
    args = ap.parse_args()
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

    lines = ["# Demo writes regression", "",
             f"before: {args.before}  after: {args.after}  per-db: {args.per_db}", "",
             "| source | question | before | after | verdict |", "|---|---|---|---|---|"]
    counts = {"same": 0, "different": 0, "error": 0}
    detail = []
    for t in items:
        b, a = results[("before", t["instance_id"])], results[("after", t["instance_id"])]
        if b["status"] == "error" or a["status"] == "error":
            verdict = "error"
        elif b["status"] == a["status"] == "ok" and b["result"] == a["result"]:
            verdict = "same"
        else:
            verdict = "different"
        counts[verdict] += 1
        q = t["amb_user_query"].replace("|", "/")[:70]
        lines.append(f"| {t['source_id']} | {q} | {b['status']} | {a['status']} | {verdict} |")
        if verdict != "same":
            detail.append((t, b, a))
    lines += ["", f"same={counts['same']} different={counts['different']} error={counts['error']}", ""]
    for t, b, a in detail:
        lines += [f"## {t['source_id']}", t["amb_user_query"], ""]
        for name, r in (("before", b), ("after", a)):
            lines += [f"**{name}** status={r['status']} note={r['note']}", "```sql", r["sql"], "```", "```", r["result"][:1500], "```"]
        lines.append("")
    (out_dir / "report.md").write_text("\n".join(lines))
    (out_dir / "results.json").write_text(json.dumps(
        [{"instance_id": k[1], "side": k[0], **v} for k, v in results.items()], indent=1))
    print("\n".join(lines[:4 + len(items) + 4]))
    return 0 if counts["error"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
