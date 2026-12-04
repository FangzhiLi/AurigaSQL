#!/usr/bin/env bash
# One full stress run, the configuration whose numbers go in the paper:
#   random   30 episodes x 200 steps per engine and database (18 parallel jobs)
#   mutants  2 episodes per engine (3 parallel jobs)
#   crash    200 kill -9 rounds per engine, plus the log-save failure injection (3 parallel jobs)
#   concurrency  1 2 4 8 16 threads x 100 operations (alone, after the parallel jobs)
#   scale    5 reps, a 1,000-write log, cascade chains 10 50 200 (alone, last: it measures latency)
#
# Run from the repository root:
#   PY=backend/.venv-runtime/bin/python PG_ADMIN_DSN=postgresql://postgres:PW@127.0.0.1:5432/postgres \
#       tools/stress_writes/run_full.sh
#
# Settings (environment):
#   PY            python with duckdb, psycopg and sqlglot (default: backend/.venv-runtime/bin/python)
#   PG_ADMIN_DSN  Postgres admin DSN; empty runs SQLite and DuckDB only
#   FIXTURES      fixture directory, built here if it has no fixtures.json (default: /tmp/aurigasql-stress)
#   OUT           run directory (default: ../stress-results/full-<date>-<time>)
#   PARALLEL      parallel jobs in the first phase (default: 15)
#   ONLY          only these modes, e.g. "crash" or "random mutants" (default: all five)
#   BEFORE        an earlier run's results/ directory: the summary table then gets a "before" crash row
#   SKIP_SMOKE=1  skip the smoke test
set -euo pipefail

cd "$(dirname "$0")/../.."
REPO=$(pwd)
PY=${PY:-backend/.venv-runtime/bin/python}
PG_ADMIN_DSN=${PG_ADMIN_DSN:-}
FIXTURES=${FIXTURES:-/tmp/aurigasql-stress}
OUT=${OUT:-$REPO/../stress-results/full-$(date +%Y%m%d-%H%M)}
PARALLEL=${PARALLEL:-15}
ONLY=${ONLY:-random mutants crash concurrency scale}
BEFORE=${BEFORE:-}
export PYTHONPATH=
# random and mutants derive episode seeds with hash() of strings: a fixed hash seed makes every run repeat
# the same sequences (the 5070 runs used 0), so a before/after pair replays the same episodes.
export PYTHONHASHSEED=${PYTHONHASHSEED:-0}

S=tools/stress_writes
PGARG=()
[ -n "$PG_ADMIN_DSN" ] && PGARG=(--pg-admin-dsn "$PG_ADMIN_DSN")
want() { [[ " $ONLY " == *" $1 "* ]]; }
mkdir -p "$OUT/logs" "$OUT/shards" "$OUT/results"
log() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$OUT/progress.log"; }

# ---- what ran, and on what ----
{
  date -Iseconds
  git log --oneline -1
  git status --short | sed 's/^/dirty: /'
  uname -a
  lscpu | grep -E '^(CPU\(s\)|Model name|CPU max MHz)' || true
  cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null | sed 's/^/governor: /' || true
  free -g | head -2
  df -h "$FIXTURES" 2>/dev/null | tail -1 || df -h /tmp | tail -1
  "$PY" -c 'import sys, duckdb, psycopg, sqlglot; print(sys.version.split()[0], "duckdb", duckdb.__version__, "psycopg", psycopg.__version__, "sqlglot", sqlglot.__version__)'
  if [ -n "$PG_ADMIN_DSN" ]; then
    "$PY" -c 'import sys, psycopg; c = psycopg.connect(sys.argv[1]); print("postgres", c.execute("show server_version").fetchone()[0])' "$PG_ADMIN_DSN"
  fi
  echo "ONLY=$ONLY PARALLEL=$PARALLEL PYTHONHASHSEED=$PYTHONHASHSEED"
} > "$OUT/env.txt" 2>&1
cat "$OUT/env.txt"
if [ "$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo unknown)" != performance ]; then
  echo "note: the CPU governor is not 'performance'; scale latencies will read slower (sudo cpupower frequency-set -g performance)"
fi

# ---- fixtures ----
if [ ! -f "$FIXTURES/fixtures.json" ]; then
  log "building fixtures in $FIXTURES"
  "$PY" $S/load_bird.py --out "$FIXTURES" "${PGARG[@]}" > "$OUT/logs/load_bird.log" 2>&1
fi
A=(--fixtures "$FIXTURES" "${PGARG[@]}")

# ---- smoke test: a short run of each mode that must come out clean, before spending an hour ----
if [ "${SKIP_SMOKE:-}" != 1 ]; then
  log "smoke test"
  "$PY" $S/stress.py random "${A[@]}" --db superhero --episodes 1 --steps 30 --out "$OUT/smoke" > "$OUT/logs/smoke.log" 2>&1
  "$PY" $S/stress.py crash "${A[@]}" --kills 3 --out "$OUT/smoke" >> "$OUT/logs/smoke.log" 2>&1
  "$PY" - "$OUT/smoke" <<'EOF'
import json, sys
from pathlib import Path
d = Path(sys.argv[1])
bad = []
for e, dbs in json.loads((d / "random.json").read_text())["result"].items():
    for db, v in dbs.items():
        bad += [f"random {e}/{db}: {k}={n}" for k, n in v["counts"].items() if k.startswith("PROBLEM")]
for e, x in json.loads((d / "crash.json").read_text())["result"].items():
    bad += [f"crash {e}: {k}={n}" for k, n in x["counts"].items() if k.startswith("PROBLEM")]
    bad += [f"crash {e}: injection {k} log disagrees with data" for k, v in x["fault_injection"].items() if not v.get("log_agrees_with_data")]
if bad:
    sys.exit("smoke test failed:\n  " + "\n  ".join(bad))
print("smoke test clean")
EOF
  log "smoke test clean"
fi

# ---- phase A: random, mutants and crash as parallel shards ----
ENGINES=(sqlite duckdb)
[ -n "$PG_ADMIN_DSN" ] && ENGINES+=(postgres)
DBS=$(ls datasets/demo/bird/databases/*.sqlite | xargs -n1 basename | sed 's/\.sqlite$//')
: > "$OUT/jobs.txt"
for e in "${ENGINES[@]}"; do
  want crash && echo "crash-$e crash --engine $e --kills 200" >> "$OUT/jobs.txt"
  want mutants && echo "mutants-$e mutants --engine $e --episodes 2" >> "$OUT/jobs.txt"
done
if want random; then
  for e in "${ENGINES[@]}"; do
    for db in $DBS; do echo "random-$e-$db random --engine $e --db $db --episodes 30 --steps 200" >> "$OUT/jobs.txt"; done
  done
fi

run_job() {
  local name=$1; shift
  local t0=$SECONDS rc=0
  "$PY" $S/stress.py "$@" "${A[@]}" --out "$OUT/shards/$name" > "$OUT/logs/$name.log" 2>&1 || rc=$?
  echo "[$(date +%H:%M:%S)] $name rc=$rc $((SECONDS - t0))s" | tee -a "$OUT/progress.log"
  return 0
}
export -f run_job
export PY S OUT
export A_STR="${A[*]}"
if [ -s "$OUT/jobs.txt" ]; then
  log "phase A start ($(wc -l < "$OUT/jobs.txt") jobs, parallel $PARALLEL)"
  # A is an array; pass it through as words (the fixture path and DSN have no spaces).
  xargs -P "$PARALLEL" -L 1 bash -c 'A=($A_STR); run_job "$@"' _ < "$OUT/jobs.txt"
  log "phase A done"
  "$PY" $S/merge.py "$OUT/shards" "$OUT/results" | tee -a "$OUT/progress.log"
  if grep -q "rc=[^0]" "$OUT/progress.log"; then log "WARNING: some jobs failed, see logs/"; fi
fi

# ---- alone: concurrency, then scale ----
if want concurrency; then
  log "concurrency start"
  "$PY" $S/stress.py concurrency "${A[@]}" --threads 1 2 4 8 16 --ops 100 --out "$OUT/results" > "$OUT/logs/concurrency.log" 2>&1
  log "concurrency done"
fi
if want scale; then
  log "scale start"
  "$PY" $S/stress.py scale "${A[@]}" --reps 5 --history 1000 --chains 10 50 200 --out "$OUT/results" > "$OUT/logs/scale.log" 2>&1
  log "scale done"
fi

# ---- report ----
B=()
[ -n "$BEFORE" ] && B=(--before "$BEFORE")
"$PY" $S/report.py "$OUT/results" "${B[@]}" > "$OUT/REPORT.md"
"$PY" $S/report.py "$OUT/results" "${B[@]}" --latex > "$OUT/summary_table.tex"
[ -f "$OUT/results/scale.json" ] && "$PY" $S/report.py "$OUT/results" --figure > "$OUT/scale_figure.tex"
log "done: $OUT"
