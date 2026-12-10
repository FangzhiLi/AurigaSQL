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
| `races` | An outside connection edits a row while a revert of a write on that row is running. The timing window is calibrated to the measured revert time. | No lost edit and no partially applied revert. |
| `unapproved` | Writes DDL and DML, writes files (`ATTACH`, `VACUUM INTO`, `COPY TO`, `EXPORT DATABASE`, `lo_import`, …), and sends multi-statement strings. Each statement goes through the agent's read-only tools and through the final-SQL path of a writable session. | No change to rows, schema, sequences, large objects, or files next to the database. |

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

Each `--out` file records the arguments (without the DSN), the platform, and the engine versions.
It also contains every per-run number, including error and conflict counts, error samples, the
outcome breakdown of the race trials, and the statements of any unapproved write that succeeded.
If a part crashes, the traceback is saved under `fatal`.

## Reading the results

- Writes to one data source are serialized by design, so 16 clients on one source reach about the
  same throughput as one client. Their waiting time shows up in the preview latency. The
  independent-source run shows how throughput scales across sources.
- All three engines run the same seeded sequence, so the correctness denominators are identical.
  Use another `--seed` for a different sequence.
- In `races`, a revert that is refused (the outside edit landed first) is a correct outcome. The
  failures are a lost edit or a partially applied revert.
