# Agent Control Plane

A single-user dashboard for coordinating work across bots. Submit a job, review
it, reserve shared resources and track unread outcomes. The demo runs entirely
on your machine with Python and SQLite. Bots are logical owners. By default you supply outcomes manually. An optional simulator settles
jobs on the next dispatch.

## Run locally

Use Python 3.10+ with SQLite support and a modern browser. Node.js 20+ is
needed only for JavaScript checks. There are no packages to install.

```sh
git clone https://github.com/xzktx003/agent-control-plane.git
cd agent-control-plane
python3 -m control_plane --config examples/config.json
```

Open <http://127.0.0.1:8765/> using the exact host shown. Stop with Ctrl+C.
The first start creates an empty database. Restarting preserves the queue.

Try this example with a fresh database.

1. Submit a planner job called **Draft** on **cpu** with two slots at priority 5.
2. Submit a builder job called **Inspect** on **review** at priority 0.
3. Approve both and click **Dispatch**. Inspect receives slot-b first. Draft
   stays queued because it needs both slots.
4. Complete Inspect, then dispatch again. Draft now holds both slots. Fail
   Draft to see a historical incident. Marking outcomes read changes the bot
   badge while retaining job history.

## Configuration

Copy `examples/config.json` to `config.json` to customize it. Set `database`
to `state/local.sqlite3` in the root copy. Both the JSON path value and an
optional `ACP_DATABASE` override resolve relative to the configuration file
unless absolute. Use a fresh dedicated database when changing the topology.

| Field | Meaning |
| --- | --- |
| port | Loopback HTTP port, 1–65535 |
| database | Local SQLite file, created with parent directories |
| bots | Nonempty list of unique allowed bot names |
| queues | Queue names mapped to ordered lists of unique logical slots |

Sharing a slot name across queues makes the slot mutually exclusive across
those queues. The example shares slot-b. For an ephemeral run use
`ACP_DATABASE=:memory: python3 -m control_plane`.

## Architecture and integration

- `control_plane/__main__.py` serves the dashboard and JSON API on loopback.
  The browser refreshes after actions or on **Refresh**.
- `control_plane/scheduler.py` stores jobs and leases. Approval moves a pending
  job to queued. Rejection cancels it. Queued jobs can pause and resume.
  Queued and paused jobs can be cancelled. Dispatch scans lower priorities
  first (0 is highest), breaking ties by submission ID. Jobs that cannot fit
  are skipped, so large jobs can starve. A write transaction reserves all
  requested slots together. Running jobs release slots on complete or fail.
- `control_plane/bot_flow.py` builds a consistent snapshot of counts, approvals,
  active jobs and unread completion IDs per bot. A monotonically increasing
  read watermark follows completion order, even when older jobs finish last.
- `control_plane/static/` renders titles as text and groups duplicate warning
  flags by job. The demo generates failure history. The incident helper also
  accepts optional alerts and quarantine markers from integrations.

Read `GET /api/state` to obtain bots, jobs, queues and leases. Send JSON to
`POST /api/action` with Content-Type `application/json` (8192 bytes maximum).
For example, start with this request on an empty database.

```sh
curl -H 'Content-Type: application/json' -d '{"action":"submit","bot":"builder","title":"Inspect","queue":"review"}' http://127.0.0.1:8765/api/action
```

| Action | Additional fields | JSON result |
| --- | --- | --- |
| submit | bot, title (1–160 characters), queue, optional slots (default 1) and priority (default 5, range 0–9) | job ID |
| approve, reject, pause, resume, cancel, complete, fail | job_id, version from the latest snapshot | null |
| tick | none | newly dispatched IDs |
| read | bot, through_id from that bot's unread list | null |

Each job lists valid actions. Refresh on HTTP 409 before deciding whether to
retry. Submission creates a new job on each call. After a connection error,
check state first.

## Reproduce a 100-agent run

```sh
python3 -m examples.fleet
python3 -m control_plane --simulate
```

The first command submits and approves one job per synthetic bot. Two queues
share ten logical slots. Every tenth bot is configured to fail. Expect 90
completed, 10 failed, 100 unread outcomes and zero remaining leases after 12
ticks. This exercises 100 logical owners in one process. It measures neither
parallel worker throughput nor model performance.

The second command starts a separate empty dashboard. It always uses memory
and ignores the database path. Submit and approve a job, then click Dispatch
twice. The first click reserves capacity and the next confirms completion.
Stop the process to discard all simulator state. Omit `--simulate` to return
to the persistent manual dashboard.

## Adapter and reconciliation contract

`control_plane/runtime.py` supplies synchronous Python protocols. To embed the
scheduler, pass an open connection from `connect`, validated queues and adapter
instances to `Runtime(db, queues, probe, executor)`. See
[the complete example](examples/fleet.py). Use one controller per database and
one stable backend name per execution system. Keep adapter selection in trusted
Python code. HTTP requests cannot choose a plugin or provide commands.

1. `runtime.tick()` first calls `reconcile()` on existing assignments owned by
   this backend. Call `reconcile()` directly to poll without starting new work.
2. `probe.sample(slots)` receives distinct configured slot names. Return a fresh
   mapping. Only literal True makes a slot eligible. Missing, false and unknown
   entries block allocation. A probe exception propagates before new reservations.
   Earlier reconciliation commits still stand.
3. A single SQLite transaction records leases, running status and backend
   ownership. `executor.start(assignment)` runs after commit. The immutable
   assignment includes job ID, version, bot, title, queue and sorted slots.
   Treat titles as untrusted text. Use a database-specific namespace plus job
   ID and version as an idempotency key. Tick returns newly reserved IDs,
   including reservations whose launch could not be confirmed.
4. `executor.observe(assignment)` must give repeatable results. Return
   `completed` or `failed` only after termination. Both settle the version,
   release leases and create one unread event atomically. `running` holds
   leases. An exception, missing result or any other response marks the job
   uncertain and retains capacity. A start exception also leaves ownership
   uncertain. The controller never retries a launch blindly.

The existing endpoints and manual job actions remain available. Managed jobs
have no manual completion actions and reject those requests with 409.
`GET /api/state` adds job backend and observation fields and a `fleet` summary.
Active bots have queued, paused or running jobs. Pending bots need approval.
A bot may count in both groups. Slot capacity counts shared names once.
The uncertain list contains job IDs needing investigation.

Opening an existing database adds an empty executions table. Existing jobs
remain manual. After an interrupted launch, reopen with the same durable
adapter and reconcile against its authoritative records. The in-memory
simulator cannot restore lost observations. If a backend never establishes a
terminal outcome, capacity remains reserved indefinitely. There is no automatic
expiry, forced release, distributed fencing or repair of corrupted records.
Keep manual and external deployments on separate databases.

## Coordinate workers and confirm capacity

Run `python3 -m examples.coordination` for a deterministic in-memory example
that combines the [tick loop](control_plane/ticks.py), [inventory](control_plane/devices.py)
and [local handoffs](control_plane/handoffs.py). No sleep or network is needed.

| Tick | Observation | Leases | Unread worker receipts | Unread job outcomes |
| --- | --- | ---: | ---: | ---: |
| 1 | Device busy | 0 | 0 | 0 |
| 2 | Device idle twice, writer replies twice with the same result | 1 | 1 | 0 |
| 3 | Executor confirms termination and reviewer replies | 0 | 2 | 1 |

### Scheduling

`TickLoop().run(runtime.tick)` waits for a call to `wake()`. Pass
`interval=5` to the constructor for an additional tick after five seconds
without a wake. Calls before a tick coalesce. Waking during a tick schedules
another pass. `stop()` ends the loop after any current callback returns and
discards pending work. The loop is single-use after stop. Exceptions propagate
to the caller, which owns retry policy.

For background use, create the SQLite connection and runtime **inside** the
thread that calls `run`. Other threads can call `wake` and `stop`. Join the
thread before shutdown and close the connection in its owning thread. Keep
one dispatcher per database. Wakes live in memory, so wake once on startup
to discover persisted work. The HTTP demo still dispatches only on request.

### Device observations

Map each slot to a distinct `Device(host, name)` and pass
`ConfirmedProbe(topology, inventory)` to `Runtime`. An `Inventory.poll`
implementation supplies a mapping of devices to immutable readings. Both
polls must report online, not busy and exactly zero processes. Missing readings,
unmapped slots, malformed flags and repeated or decreasing sequence numbers
block that slot. Poll exceptions abort new allocation. SQLite leases remain
the final local allocation check.

Sequence numbers are nonnegative integers tracked per device within one
probe instance. The two polls run back to back. Real adapters must enforce
sample age, minimum time separation and hardware-specific checks, including
after restarts. A sequence number alone cannot prove freshness or prevent
another scheduler from taking a device.

### Local conversations

A conversation is the pair (job owner, channel). Multiple workers can take
assignments concurrently in one channel and a bot can have multiple channels.
Use one SQLite connection per calling thread. The Python interface is local.

- `LocalHandoffs(db).send(key, job_id, channel, worker)` records a running
  job assignment. Choose a unique request key across the database. Retrying
  with identical fields returns the same key, including after job completion.
- `finish(key, worker, outcome)` returns a durable receipt ID for `completed`
  or `failed`. Identical retries return that ID. Conflicting fields, workers
  or outcomes raise `Conflict`. Late receipts are allowed. They never change
  the job state or release leases.
- `mark_read(bot, channel, receipt_id)` acknowledges one worker receipt.
  The existing HTTP read action continues to cover job completions only.

Opening a database adds handoffs and receipts tables. The state snapshot and
`GET /api/state` expose `channels` (assignments and unread receipt IDs) and
`fleet.worker_unread`. Keep labels and keys free of sensitive data. The
`Handoffs` protocol covers submission and completion. A remote adapter would
need authenticated worker identity, durable delivery, reconciliation and a
retention policy. Local deduplication cannot guarantee exactly-once external
execution.

## Tests

Run from the repository root. The Python suite uses isolated databases and an
ephemeral loopback port. The Node suite exercises incident aggregation.

```sh
python3 -m unittest discover -s tests -v
node --check control_plane/static/app.mjs
node --test tests/*.test.mjs
```

## Public scope and safety

The supplied adapters simulate logical resources. The manual dashboard assumes
all configured slots are healthy. No remote launcher, hardware discovery,
or live agent messaging is included. The HTTP demo starts no background loop. External adapters
must provide bounded calls, durable execution records, resource isolation,
authorization and operational monitoring. Do not expose the demo HTTP server
as a production worker controller.

Use on a trusted single-user machine. Any local client can read and change
state. Host and browser Origin checks provide limited protection. There is
no authentication, TLS, rate limiting or tenant isolation. Avoid tunnels,
reverse proxies and shared hosts. The server is single-threaded and returns
all history. Keep titles free of secrets. Use a private state directory,
keep custom databases and configuration outside Git, and back up the database
while the server is stopped.

Released under the [MIT License](LICENSE).
