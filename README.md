# Agent Control Plane

A single-user dashboard for coordinating work across bots. Submit a job, review
it, reserve shared resources and track unread outcomes. The demo runs entirely
on your machine with Python and SQLite. Bots are logical owners. You supply the
outcomes manually.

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

## Tests

Run from the repository root. The Python suite uses isolated databases and an
ephemeral loopback port. The Node suite exercises incident aggregation.

```sh
python3 -m unittest discover -s tests -v
node --check control_plane/static/app.mjs
node --test tests/*.test.mjs
```

## Public scope and safety

This reference implementation has no remote launcher, hardware discovery,
live agent messaging, background dispatch or automatic recovery. The demo
tick treats every configured logical slot as healthy. For custom integration,
call `dispatch_tick(db, queues, idle)` with a fresh slot-to-boolean mapping.
Only literal true is eligible. A lease records allocation, and carries no
proof of process liveness. Confirm actual process termination before releasing
real resources. Design separate reconciliation and authorization before
connecting external workers.

Use on a trusted single-user machine. Any local client can read and change
state. Host and browser Origin checks provide limited protection. There is
no authentication, TLS, rate limiting or tenant isolation. Avoid tunnels,
reverse proxies and shared hosts. The server is single-threaded and returns
all history. Keep titles free of secrets. Use a private state directory,
keep custom databases and configuration outside Git, and back up the database
while the server is stopped.

Released under the [MIT License](LICENSE).
