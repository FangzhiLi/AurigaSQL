# Write-path stress tests

These scripts stress AurigaSQL's agent writes on SQLite, DuckDB and Postgres, using the six bundled
BIRD databases (46 tables, from 3 rows up to financial.trans with 1,056,320). They cover three parts:

- **execution**: preview and apply,
- **snapshot**: the before and after rows each write stores,
- **recovery**: revert, its cascade and blocked rules, and restarting from the write log.

They are not part of the unit test run.

## 1. Build the fixtures

```bash
PY=backend/.venv-runtime/bin/python
$PY tools/stress_writes/load_bird.py --out /tmp/stress \
    --pg-admin-dsn postgresql://postgres:PASSWORD@127.0.0.1:5432/postgres   # optional: no DSN, no Postgres
```

This step copies the SQLite files. It also loads the same tables, with their primary keys, into DuckDB
files and into the Postgres template databases `stress_<db>_orig`. Each column's type comes from the
values it actually stores. Every test then runs on a fresh copy of these: a file copy, or `CREATE
DATABASE … TEMPLATE`.

## 2. Run

```bash
A="--fixtures /tmp/stress --pg-admin-dsn postgresql://postgres:PASSWORD@127.0.0.1:5432/postgres"
PYTHONPATH= $PY tools/stress_writes/stress.py random  $A --episodes 4 --steps 80
PYTHONPATH= $PY tools/stress_writes/stress.py mutants $A --db superhero --db formula_1 --episodes 1
PYTHONPATH= $PY tools/stress_writes/stress.py concurrency $A --threads 1 2 4 8
PYTHONPATH= $PY tools/stress_writes/stress.py crash   $A --kills 50
PYTHONPATH= $PY tools/stress_writes/stress.py scale   $A          # run alone: it measures latency
$PY tools/stress_writes/report.py /tmp/stress/results > REPORT.md
```

To run a subset, pass `--engine` or `--db` (both can be repeated). Results go to `<fixtures>/results/<mode>.json`.

### The full run (the paper's configuration)

```bash
PY=backend/.venv-runtime/bin/python PG_ADMIN_DSN=postgresql://postgres:PASSWORD@127.0.0.1:5432/postgres \
    tools/stress_writes/run_full.sh
```

It builds the fixtures if needed, runs a short smoke test that must come out clean, then random (30 episodes
× 200 steps per engine and database), mutants and crash (200 kills per engine) as parallel shards, then
concurrency (1–16 threads) and scale alone. `merge.py` combines the shards. The run directory holds
`env.txt` (commit, CPU, governor, versions), the logs, `results/`, `REPORT.md`, `summary_table.tex` and
`scale_figure.tex`. `ONLY=crash` runs one mode; `BEFORE=<older run>/results` adds a before/after crash row.

### Paper output

```bash
$PY tools/stress_writes/report.py <run>/results --before <older run>/results --latex > summary_table.tex
$PY tools/stress_writes/report.py <run>/results --figure > scale_figure.tex   # needs \usepackage{pgfplots}
```

## What each mode checks

| mode | what it does | what passing means |
|---|---|---|
| `random` | Random sequences on a few tables of a fresh database: updates (literals, `x + 1`, `x * 1.5`, `x \|\| '…'`, NULLs, quotes, unicode, 1e300), primary-key moves, deletes and multi-row inserts. Each sequence also previews and discards, reverts random writes, and probes statements that must be refused. In half the episodes, rows are also changed outside AurigaSQL, including between a preview and its apply. | The independent model (`model.py`) agrees with the system at every step: every preview, stored change, revert cascade and plan status (`ok`/`cascade`/`blocked`), and every row. Episodes without outside changes end by reverting everything, and each table must then hash to its original. |
| `mutants` | Patches six known bugs into AurigaSQL and reruns `random`. | Each bug is reported. This shows the checks can catch real mistakes. |
| `concurrency` | Up to 8 threads share one `WriteService`, as the API does. Each previews, applies and reverts on 60 hot rows. | Only expected outcomes occur: applied, stale preview refused, or already reverted by another thread's cascade. Reverting everything afterwards restores the original table. |
| `crash` | A child process writes and reverts in a tight loop and is `kill -9`ed at random. The parent then reloads the log, as a restart does, and reverts everything it lists as applied. The mode also injects a log-save failure right after a commit. | The log loads and recovery restores the original. Recoveries that do not are counted as incidents (see below). |
| `scale` | Latency of preview, apply, plan revert and execute revert for k = 1 to 5000 rows, on tables of 35 to 1,056,320 rows. Also apply latency as the log grows to 1000 writes, and revert of cascade chains up to 200 writes. | Numbers only; there is no pass or fail. |

## Known gap these tests expose

`WriteService.apply` and `execute_revert` commit to the database first and save the log afterwards (see
the `Risk:` comments in `backend/data/writes/service.py`). A process killed between the two steps, or a
failed save, leaves the data and the log disagreeing:

- **Apply**: the rows changed, but after a restart the record is `discarded`, so the change can no
  longer be reverted.
- **Revert**: the rows are restored, but the record still says `applied`, and reverting it again is
  `blocked`.
