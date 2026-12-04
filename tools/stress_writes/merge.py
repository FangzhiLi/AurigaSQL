"""Merge results that ran as parallel shards (one engine, or one engine and database, per job) into one
<mode>.json per mode, the way report.py reads them.

    python tools/stress_writes/merge.py <run>/shards <run>/results

<run>/shards/<job>/<mode>.json are the shards. random and crash results are keyed by engine (random also by
database), so shards are combined key by key. mutants results are keyed by fault: a fault counts as detected if
any shard detected it, and its problem counts add up. seconds is the longest shard: the shards ran side by side.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _merge_random(a: dict, b: dict) -> dict:
    out = {e: dict(dbs) for e, dbs in a.items()}
    for e, dbs in b.items():
        for db, v in dbs.items():
            if db in out.setdefault(e, {}):
                raise SystemExit(f"random: {e}/{db} is in two shards")
            out[e][db] = v
    return out


def _merge_by_engine(a: dict, b: dict) -> dict:
    clash = set(a) & set(b)
    if clash:
        raise SystemExit(f"crash: {sorted(clash)} in two shards")
    return {**a, **b}


def _merge_mutants(a: dict, b: dict) -> dict:
    out = {k: {"detected": v["detected"], "problems": dict(v["problems"])} for k, v in a.items()}
    for k, v in b.items():
        cur = out.setdefault(k, {"detected": False, "problems": {}})
        cur["detected"] = cur["detected"] or v["detected"]
        for p, n in v["problems"].items():
            cur["problems"][p] = cur["problems"].get(p, 0) + n
    return out


MERGERS = {"random": _merge_random, "crash": _merge_by_engine, "mutants": _merge_mutants}


def main() -> int:
    shards, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for mode, merge in MERGERS.items():
        files = sorted(shards.glob(f"*/{mode}.json"))
        if not files:
            continue
        parts = [json.loads(f.read_text(encoding="utf-8")) for f in files]
        result: dict = {}
        for p in parts:
            result = merge(result, p["result"])
        args = dict(parts[0]["args"])
        args["engine"] = args["db"] = "None (merged shards)"
        payload = {"mode": mode, "seconds": max(p["seconds"] for p in parts), "args": args,
                   "shards": len(parts), "result": result}
        (out / f"{mode}.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
        print(f"{mode}: merged {len(parts)} shards")
    return 0


if __name__ == "__main__":
    sys.exit(main())
