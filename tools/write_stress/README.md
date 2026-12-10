# Write-path stress tests (development only)

`write_stress.py` stress-tests AurigaSQL's write path on SQLite, DuckDB, and PostgreSQL: preview →
apply → plan revert → execute revert. It calls `WriteService` in-process, so no LLM, UI, or running
backend is needed. `make_table.py` turns the results into the stress-test table.

## What it measures

Each part runs on a fresh database, with a table `items(id, grp, qty, price DECIMAL(10,2), note,
updated_at)`.

| Part | What it does | Pass condition |
|---|---|---|
| `perf` | N clients run preview–apply–revert cycles of single-row updates on disjoint keys, all on one data source. `--baseline` adds a 1-client run. `--independent` adds a run with one source per client. | Reports cycles/s and p50/p95 latency of each step. |
| `correctness` | One client runs a seeded random sequence of writes (insert, update, delete), reverts, and edits made directly in the database, outside AurigaSQL (weights 5:4:1). The harness keeps its own model of the table, built from the SQL it issues and from native reads, never from AurigaSQL's recorded before/after images. | After every step, the whole table matches the model. Each revert undoes exactly the writes the harness expects, including cascades. A revert is blocked if, and only if, an outside edit touched its rows. |
| `races` | An outside connection edits a row while a revert of a write on that row is running. The timing window is calibrated to the measured revert time. | The edit succeeds and is kept, and the revert is applied to both rows or to neither. A trial whose edit fails tests nothing, so it is counted as invalid, not as passed. `overlapping` counts the trials in which the edit actually ran while the revert was running. |
| `unapproved` | Writes DDL and DML, writes files (`ATTACH`, `VACUUM INTO`, `COPY TO`, `EXPORT DATABASE`, `lo_import`, …), and sends multi-statement strings. Each statement goes through the agent's read-only tools and through the final-SQL path of a writable session. First, an ordinary `SELECT` must succeed on both paths (positive control). Otherwise, a path that can't reach the database would seem to block everything. | No change to rows, schema, sequences, large objects, or files next to the database. A fingerprint that can't be taken, for example because the table was dropped, counts as a change. Each reply is recorded. |

## Requirements

Use the backend's Python environment. `duckdb` is needed for DuckDB, and `psycopg` (with a libpq
or `psycopg[binary]`) for PostgreSQL.

PostgreSQL also needs an admin DSN for a **disposable server**, passed as `--pg-admin-dsn` or
`AURIGASQL_STRESS_PG_ADMIN_DSN`. The script creates and drops one database per fixture. It also
creates two login roles, `stress_writer` (owner) and `stress_reader` (SELECT only), with the password
`stress`, and leaves them in place. Don't point it at a server that other people or other tests use.
For example:

```bash
docker run --rm -d --name aurigasql-stress-pg -e POSTGRES_PASSWORD=stress \
    -p 127.0.0.1:55432:5432 postgres:17-alpine
export AURIGASQL_STRESS_PG_ADMIN_DSN='host=127.0.0.1 port=55432 dbname=postgres user=postgres password=stress'
```

## Running

Run from the repository root. These are the settings behind the paper's table (about 6 minutes per
engine). Run the engines one after another so they don't compete for CPU:

```bash
for e in sqlite duckdb postgres; do
  python tools/write_stress/write_stress.py --engine $e \
      --parts perf,correctness,races,unapproved --rows 100000 --clients 16 \
      --duration 60 --warmup 5 --baseline --independent \
      --steps 2000 --race-trials 300 --seed 7 --out results/$e.json
done
python tools/write_stress/make_table.py results/{sqlite,duckdb,postgres}.json          # Markdown
python tools/write_stress/make_table.py results/{sqlite,duckdb,postgres}.json --latex  # LaTeX
```

For a quick check, use `--duration 5 --warmup 1 --steps 200 --race-trials 20`, or run single parts
with `--parts`.

Each `--out` file records the arguments (without the DSN), the platform, the engine versions, the
git commit, and whether the working tree had uncommitted changes. It also contains every per-run
number, including error and conflict counts, error samples, the outcome breakdown of the race
trials, every reply in the unapproved part, and the statements of any unapproved write that
succeeded. If a part crashes, the traceback is saved under `fatal`.

## Failure checks

`make_table.py` checks every failure counter in the results, not only the ones the table shows. It
also flags these:
- a part that crashed or is missing;
- a row whose denominator is 0, because then the row tested nothing;
- invalid race trials;
- a failed positive control;
- results from different commits or from an uncommitted tree.

Any of these is listed after the table as `PROBLEM:`, the affected cell is marked `*`, and the
exit status is 1. In `--latex` mode, notes and problems are printed as LaTeX comments, so the
output can be pasted as is. A failed undo counts in the denominator of its row, so an undo that
raises lowers the percentage rather than disappearing.

## Reading the results

- Writes to one data source are serialized by design, so 16 clients on one source reach about the
  same throughput as one client. Their waiting time shows up in the preview latency. The
  independent-source run shows how throughput scales across sources.
- Throughput and latency depend on how long the run is. Every write rewrites the whole write log
  (a JSON file), so each write gets slower as the log grows (to about 1,400 records in a 60 s
  SQLite run). `cycles_per_s` is the mean over the measured run, and `cycles_per_s_by_10s` shows
  how it falls. Always report the duration with the numbers.
- On SQLite a revert takes about 1 ms, so most outside edits land before it and the revert is
  refused. Check `overlapping` to see how many trials actually raced.
- All three engines run the same seeded sequence, so the correctness denominators are identical.
  Use another `--seed` for a different sequence.
- In `races`, a revert that is refused (the outside edit landed first) is a correct outcome. The
  failures are a lost edit or a partially applied revert.
- The databases and the write log live in a temporary directory (`tmpdir` in the results). On
  Linux, `/tmp` may be a RAM disk (tmpfs). Set `TMPDIR` to put them on a real disk. One comparison
  measured less than 3% difference.
