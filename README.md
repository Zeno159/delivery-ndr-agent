# Dellivery NDR Rescue

A React, FastAPI and PostgreSQL application for handling failed deliveries. Each customer sees the proposed change in their language and confirms it before the transport management system (TMS) is updated. A durable outbox checks for an existing effect after timeouts and restarts.

**Phase 5C · 25 December 2026.** Customer chat, operator desk and evaluator routes are ready for local review. Public deployment is pending. See [the discovery note](docs/discovery.md) for pilot targets, risks and scope.

## Replay evidence

The local API handled all 300 pilot conversations against PostgreSQL 16.2 with a simulated TMS. The strict outcome checks passed on **285/300 (95%)**. All 15 discrepancies concern opt-out acknowledgement. The pilot labels expect one reply after STOP. The client explicitly requires silence. The agent returns an empty message list, persists suppression and synchronizes the opt-out. Applying that single policy change gives 300/300.

| Language | Strict checks | Client STOP policy |
|---|---:|---:|
| English | 87/94 | 94/94 |
| Hinglish | 85/88 | 88/88 |
| Hindi | 67/69 | 69/69 |
| Tamil | 46/49 | 49/49 |

| NDR reason | Strict checks |
|---|---:|
| Unreachable | 92/101 |
| Address | 64/70 |
| Later delivery | 47/47 |
| Refusal | 45/45 |
| Cash unavailable | 34/37 |

The replay checks action, structured fields, confirmation, write count, final language and selected message behaviours. All 21 silent cases posted one reminder and reached review. No duplicate effects or premature mutations were observed. The 279 responding records contain 129 distinct scripts. Weighting each distinct script equally gives 98.45% strict accuracy among responding scripts.

**Interpretation.** This is an in-sample development replay. We inspected examples and fixed parser failures after an initial 255/300 strict run. The harness anchors relative dates to Monday, 21 December 2026 IST, uses a serviceable test PIN response after local validation, simulates elapsed time, and disables provider calls. It cannot estimate hidden-test accuracy, provider accuracy, cost per live rescue, real delivery lift or real TMS availability.

A separate live sandbox check used a synthetic Tamil conversation through the local hooks. The customer changed tomorrow morning to afternoon, then confirmed twice. A fresh shipment read showed one afternoon booking. No LLM was needed for that path.

## Start locally on Windows 11

Use Python 3.12, Node.js 24 and PostgreSQL 16. The example uses Docker Desktop for the database only. Run from the directory containing pyproject.toml in PowerShell. The local compose password is for loopback development only.

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e ".[dev]"
docker compose up -d --wait db
docker compose exec -T db createdb -U ndr ndr_test
& $python -m app.init_env
npm --prefix web ci
npm --prefix web run build
& $python -m alembic upgrade head
& $python -m pytest -q
& $python -m app
```

Create ndr_test only once. The tests truncate the local ndr_test tables on every test. Use a separate test database. The environment initializer refuses to overwrite an existing .env. It generates a random encryption key and job secret. Preserve the same encryption key across deployments and restarts. If you use an existing PostgreSQL installation, skip Docker, create the two databases and update the URLs in .env before migration.

On Linux use python3.12 and .venv/bin/python. The FastAPI factory can also run with the following command.

```sh
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --no-access-log
```

Open http://127.0.0.1:8000/health/ready to check the connection and schema. Open [the desk](http://127.0.0.1:8000/) after building the UI and starting FastAPI. Enable EVAL_ENABLED=true in .env and restart for local hook tests. Keep this flag off on other deployments until the judging environment is isolated.

## Review the browser experience

1. Open the desk at `/` or `/ops`. Each new browser gets 12 synthetic shipments, four example receipts and a simulated TMS. Use made-up data only. The counters describe that practice session. No cloud keys, provider calls or real bookings are involved.
2. Choose DL-1047. Open **Customer chat**, enter **afternoon** to replace morning, check the updated read-back, then confirm. Inspect **Timeline** in the queue. Expect one accepted change and a rescue rate of 5/12 (42%). This example starts with a fictional customer request already awaiting confirmation.
3. On DL-1102 choose **Take over**. Try a localized approved reply. A claim withdraws outstanding proposals. **Unassign** leaves open questions with the human queue. **Resume bot** explicitly starts a fresh question. A protected write cannot be reset through these controls. A second authenticated operator can explicitly transfer a claim. Closing records a reason.
4. Try changing languages, asking for help or sending STOP. Practice PINs are 560001, 400001, 110001 and 600001. The sandbox checks actual serviceability. Practice sessions expire after 24 hours. A fresh browser profile starts a new exercise.
5. Explore **Outcomes** and **Health**. The app refreshes every five seconds while visible, plus after actions. The last-hour denominator is shipments first eligible in the past hour. Median resolution runs from failure to first valid confirmation. Provider status reports configuration and cooldown only. A closed TMS circuit is not a connectivity probe. Delivery outcomes require later courier events.

For a repeatable UI check, run `npm --prefix web run smoke` from a second terminal while the local server is running in demo mode. It launches Edge on Windows or Chrome elsewhere. Set CHROME_PATH to override. The check covers 360, 768 and 1440 pixel widths, confirmation after correction, manual operation, pause, Tamil and STOP.

### Optional sandbox and deployment

- Configure a dedicated synthetic sandbox key in POLL_TMS_KEY and a random OPS_ACCESS_TOKEN of at least 32 characters. The initializer generates the latter on a new install. Click **Demo desk** to sign in with the operator token, then open the desired AWB. This mode can submit real sandbox mutations. Never reuse a judge credential. Customer chat is a role-play view inside the same authorized session. Keep access limited to trusted testers.
- The Dockerfile builds the static UI and serves it from the same origin. Build with `docker build -t ndr-rescue .`. Configure one replica, target port 8000, HTTPS ingress and COOKIE_SECURE=true. The container runs Alembic on startup. Use /health/ready to verify the database. The application needs a reachable database URL inside the container.
- Provide DATABASE_URL, CREDENTIAL_KEY, JOB_SECRET and other server settings through the host's secret manager. Set LOCAL_WORKER=true for an always-running instance or configure the scheduled job below. Never bake .env into an image. Keep keys out of the web project. Confirm scheduler wakes, TLS, response latency and the live test hooks before submitting.
- DESK_DEMO=false requires login. Anonymous demo capacity is capped at 250 practice tenants with cleanup after 25 hours. Limit traffic at ingress. The shared sandbox login is for the prototype. Production needs individual identities, roles and separate customer authentication.

## Run one real sandbox booking

The automated tests use a local PostgreSQL database and a fake TMS. They need no model, cloud or sandbox credentials. For a separate, optional live check, use a disposable tenant from the [organizer sandbox](https://d2fx6o52qv8n2b.cloudfront.net/). The following PowerShell commands create one tenant and exercise the two HTTP handlers in process. The TMS calls go over the network. The test creates one synthetic NDR and schedules it. It never selects an existing customer from the feed.

```powershell
$tenant = Invoke-RestMethod -Method Post -Uri 'https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants' -ContentType 'application/json' -Body '{"name":"NDR isolated test"}'
$env:SMOKE_TMS_KEY = $tenant.api_key
& $python -m app.smoke
Remove-Item Env:SMOKE_TMS_KEY
Remove-Variable tenant
```

Each smoke run starts a fresh test case. If the result is pending, check the existing outbox before running again. Never commit tenant keys, .env, customer transcripts, payloads, API responses or raw pilot files.

## Evaluator contract

- POST /api/eval/conversations accepts {"awb":"<awb>","tms_api_key":"<key>"} and returns {"conversation_id":"<id>","messages":[{"text":"<opening>"}]}.
- POST /api/eval/conversations/{id}/messages accepts {"text":"<message>"} and returns {"messages":[{"text":"<reply>"}]} after synchronous dispatch or a truthful pending result.
- Use a valid date in YYYY-MM-DD format followed by morning, afternoon or evening. Try a correction before a separate yes. Tomorrow and today are supported as relative dates in IST. A direct STOP returns an empty messages array and suppresses the recipient locally even if opt-out synchronization fails.
- Treat conversation IDs as sensitive capabilities. The evaluator supplies the tenant key on start only. Never add it to a URL, trace or client bundle.

## Read the implementation in this order

1. app/db.py defines eight tables, an encrypted vault and the bounded connection pool. migrations/versions creates the schema and enables row-level security for server-owned tables. The server uses the table owner role. No browser database role is needed.
2. app/tms.py handles the fixed sandbox host, per-key rolling budget, jitter, Retry-After and a per-key breaker. Reads can retry. Writes only retry through app/outbox.py.
3. app/workflow.py imports a page atomically with its checkpoint. It revalidates an AWB for outreach and saves the confirmed proposal and intended effect in the same transaction. Tenant identity is a keyed fingerprint of the supplied API key. Credential and address payloads are encrypted. Rotating a tenant API key needs an explicit identity migration.
4. app/outbox.py acquires a 90-second lease with SKIP LOCKED. It checks the shipment before sending, stamps sent before POST, and reuses the key and identical body after a failed attempt. If a verified receipt is lost, check matching action fields plus the prior timeline and one new expected event. Contradictory evidence goes to review. A matching slot with no saved baseline cannot establish a rescue.
5. app/main.py provides the gated hooks, synchronous turn handling and protected worker trigger. The adapter supports all five write types. app/chat.py stores encrypted messages and structured facts. app/agent.py interprets the turn. app/copybook.py owns the customer-facing templates. The current owner and conversation version are checked again after any network wait.

6. app/desk.py handles cookie scope, controls and metrics. app/demo.py keeps sample state in its own encrypted shipment field. web/src/api.ts defines the UI contract. web/src/main.tsx renders both views.

## Background work and Supabase

Use postgresql+psycopg:// URLs. For a fresh Supabase project, use its direct connection or session pooler on 5432 and TLS. Keep migration and runtime credentials in server secrets. Run Alembic once before starting a compatible release. Use the same database owner for this milestone. The app never calls PostgREST.

At startup the service checks due work once. LOCAL_WORKER=true runs another scan every 30 seconds while the process lives. For hosted scheduling, set it false and call POST /internal/jobs/run-due every 30 seconds from a trusted scheduler with Authorization set to Bearer followed by JOB_SECRET. The job runner processes up to ten due writes per wake with a 25-second budget. Expired leases can be reclaimed. POLL_TMS_KEY optionally imports one open NDR page per wake for a designated demo tenant. At the last page it restarts the scan. No imported history automatically triggers outreach.

Use the following local query to inspect recovery without dumping credentials or payloads.

```sql
SELECT w.action, w.state, w.tries, w.evidence, t.step, t.at
FROM outbox AS w
JOIN timeline AS t ON t."case" = w."case" AND t.revision = w.revision
ORDER BY t.id DESC LIMIT 25;
```

## Evidence and boundaries • 24 December 2026 IST

- Python 3.12 and PostgreSQL 16.2 on Linux. Migration up, schema comparison, downgrade and upgrade checked on a disposable database. Uvicorn live and ready probes returned HTTP 200.
- The local hooks changed a fresh sandbox shipment from morning to afternoon before confirmation. Two yes messages produced one scheduled afternoon event and one recorded dispatch. The smoke command repeats this scenario.
- In a separate test the sender process exited after a real sandbox HTTP 200 and before persisting its receipt. We advanced the lease expiry in the test database. A new process reconciled using GET requests only. The timeline contained one scheduled re-attempt and the outbox showed one dispatch.
- Fault tests cover dropped responses for all five actions, duplicate confirmations, overlapping workers, STOP, stale data, rate limits, transient failures and inaccessible hooks. The five sandbox mutation shapes were also inspected directly on synthetic fixtures.
- The system depends on stable upstream keys and truthful reads. A stale read can still require the server's idempotency protection. An unresolved state must stay pending or go to review. Handled reads can repeat. The tests establish the observed effect counts for these scenarios.

## Conversation and model configuration

- Start with an English, Hinglish, Hindi or Tamil preference. A customer can type a language name to pin their choice. A date and slot can arrive separately. An unsupported change after acceptance goes to desk review. A verified brand can allow at most two amendments on supported actions while the same NDR remains open.
- For address correction, send a house number, street, landmark and six-digit PIN. The existing city is retained unless a corrected city is supplied. The application rechecks PIN serviceability before dispatch. A failed lookup goes to review. Same-day slots require a verified brand cutoff.
- An explicit STOP blocks outbound conversation across shipments for that recipient within this tenant. START requests review. The message history is encrypted at rest. The model receives only a restricted delivery vocabulary, a language hint and up to two masked context entries. Address, phone, credential and shipment values stay on the server.
- Keep MODEL_ENABLED=false for deterministic tests. For an approved private environment set GROQ_API_KEY and MODEL_ENABLED=true. Optional GEMINI_API_KEY fallback also requires ALLOW_GEMINI_MASKED=true and permission to process the minimized input. Default model IDs are openai/gpt-oss-20b, openai/gpt-oss-120b and gemini-3.5-flash-lite. Override via GROQ_MODEL, GROQ_LARGE_MODEL and GEMINI_MODEL. Check actual quota, retention and access before enabling. Never put secret values in Git, frontend variables or issue comments.
- Only unresolved eligible turns use the providers. Each turn permits at most two attempts within eight seconds. Provider responses must pass a strict extraction schema. No provider can emit customer replies, authorize mutations or override consent. With no usable provider, the chat offers numbered options.
- Set TIMER_PROFILE=demo for a 10-minute reminder and 15-minute total handoff, or pilot for 30 and 60 minutes. The runner checks for replies, ownership, pause and suppression before posting. Only silent in-thread reminders are stored. No external channel is contacted. Set OUTBOUND_PAUSED=true and restart to suspend new outbound work. Existing writes still need reconciliation.
- BRAND_CONFIG optionally points to a private JSON file. A missing brand in a configured file has no permitted business actions unless a wildcard entry supplies them. Example configuration follows.

```json
{
  "Demo": {
    "actions": ["reattempt", "address", "payment-mode", "rto"],
    "languages": ["en", "hi", "hinglish", "ta"],
    "tone": "formal",
    "amendable": [],
    "same_day_verified": false
  }
}
```

### Reproduce the development replay

After the local setup, provide the organizer ZIP outside the repository. Use only the disposable local ndr_test database. The test fixture resets its contents. The scripts and the encrypted transcripts are private. Only aggregate results belong in the repository.

```powershell
$env:PILOT_PACK = "C:\private\dellivery_pack_v1.zip"
& $python -m pytest -q -s tests/replay.py
```

### Remaining work

Verify real provider responses and hosting credentials separately. Confirm the sandbox's amendment and cutoff rules before enabling those options. Add production monitoring and cost telemetry. Operator replies currently use fixed templates. Editable copy, guided manual proposals and streaming updates remain follow-up work. Actual delivery and RTO comparisons require downstream events and a manual holdout.
