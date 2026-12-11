# v12 changes

## Panel (python)
* `awg.dump()` is shared: one `awg show dump` process per 1.5 s for ALL callers (UI polls, portal
  status, stats loop, geo loop). Live add/remove invalidates it, so the UI is never stale.
* `/api/system`, `/api/server/overview`: CPU % is read without blocking a worker thread (was a
  200 ms sleep per call, on a pool of 8 threads).
* `/api/server/processes`: 410 ms -> ~5 ms. No sleep, Process objects reused, cmdline read only
  for the returned rows, 4 s cache.
* `/api/server/bandwidth` + `/api/admin/qos`: `qos.sh status` (bash + ~15 forks) cached 5 s.
* Stats accounting: one SELECT + one executemany per tick instead of 2 queries per peer; default
  interval 4 s -> 10 s (quota enforcement is still checked every 30 s).
* SQLite: WAL + synchronous=NORMAL, busy_timeout, temp_store=MEMORY.
* UI polls every 10 s (was 5 s). Still paused while the tab is hidden.
* systemd: `--no-access-log --log-level warning`, `Nice=10`, `CPUWeight=50`.

## Ops scripts (all optional, none runs unless you run it / enable it)
* `diag.sh`, `guard.sh`, `dns.sh`, `upgrade-awg2.sh` (see README).

## Client config
* Optional AmneziaWG 2.0 fields (`AWG_S3`, `AWG_S4`, `AWG_I1..I5`, H1..H4 as ranges). When they are
  not set the generated config is byte-for-byte identical to v11.

## Tests
* `tests/test_v12_perf.py` (new) + the two existing suites: all pass.
