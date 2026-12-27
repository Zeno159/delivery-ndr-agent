# Dellivery NDR Rescue

A React, FastAPI and PostgreSQL application for handling failed deliveries. Each customer sees the proposed change in their language and confirms it before the transport management system (TMS) is updated. A durable outbox checks for an existing effect after timeouts and restarts.

**Hackathon pilot · 27 December 2026.** The public Azure deployment is live in East Asia. The React page, liveness/readiness endpoints, desk session protection, scheduler authorization, and both evaluator routes passed the read-only release checks. The deployed app also loaded in an incognito window. The synthetic booking check has not been run against this deployment. See [the discovery note](docs/discovery.md) for pilot targets, risks and scope.

**Live app:** https://dellivery-ndr.purpleflower-743f726a.eastasia.azurecontainerapps.io

## Feature status and test access

- **Ready for demo:** isolated practice desk and customer chat; English, Hindi, Tamil and Hinglish flows; operator queue, feedback and health views; explicit confirmation before a TMS write; durable outbox and reconciliation; evaluator HTTP routes.
- **Verified for this deployment:** public HTTPS page in incognito, `/health/live`, `/health/ready`, desk session required, scheduler endpoint rejects unauthenticated calls, and both evaluator routes return the expected validation response to empty/invalid input.
- **Not verified on this deployment:** a synthetic live TMS booking, production traffic, real delivery lift, and sustained-load performance. The replay figures below are local simulated-TMS development evidence, not live Azure benchmark results.
- **Demo login:** none. Judges can use the isolated practice desk without an account.
- **Sandbox operator login:** enter the locally configured `OPS_ACCESS_TOKEN` from your private `.env` on **Sandbox sign-in**. Do not publish or share this shared pilot token; it grants operator access to the configured sandbox tenant.
- See [architecture and trade-offs](ARCHITECTURE.md) and the [deployment guide](docs/release.md).

## AI usage log

| Date | Use | Human verification |
|---|---|---|
| 2026-12-27 | GitHub Copilot assisted with deployment/authentication review, Azure deployment hardening, focused tests and documentation updates. | The owner ran the Azure deployment and read-only release checks, then confirmed the app worked in an incognito browser. |
| Runtime | Groq performs bounded structured extraction for unresolved customer messages; optional Gemini fallback is separately gated. | Schema and business rules are checked locally. Models cannot write customer replies, authorize bookings or override consent; a customer must confirm a proposal before a TMS mutation. |

Do not send `.env` values, access tokens, or real customer records to AI tools. Provider enablement and data minimization are documented under [Conversation and model configuration](#conversation-and-model-configuration).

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
5. Explore **Outcomes** and **Health**. The queue and selected thread refresh every five seconds while visible. The chat view refreshes its shipment list every 20 seconds. Actions trigger a refresh. The last-hour denominator is shipments first eligible in the past hour. Median resolution runs from failure to first valid confirmation. Provider status reports configuration and cooldown only. A closed TMS circuit is not a connectivity probe. Delivery outcomes require later courier events.

For a repeatable UI check, run `npm --prefix web run smoke` from a second terminal while the local server is running in demo mode. It launches Edge on Windows or Chrome elsewhere. Set CHROME_PATH to override. The check covers 360, 768 and 1440 pixel widths, confirmation after correction, manual operation, pause, Tamil and STOP.

### Connect the local UI to the organizer sandbox

Use a dedicated test tenant and invented details. The browser talks to FastAPI. Only FastAPI and the local setup command need the TMS key. Keep the root .env private. Never use a judge credential, a VITE_ variable or a Supabase browser key for this flow.

1. Stop FastAPI. In your existing root .env, keep DATABASE_URL, MIGRATION_DATABASE_URL, CREDENTIAL_KEY and JOB_SECRET unchanged. For local HTTP use COOKIE_SECURE=false, DESK_DEMO=true and MODEL_ENABLED=false. Enable LOCAL_WORKER=true if an external scheduler is not running. Leave POLL_TMS_KEY empty on first use or keep your dedicated test key. Keep your existing OPS_ACCESS_TOKEN.
2. From the project root run the commands below. Skip npm ci if dependencies are installed. The new migration adds feedback. Expect d2ed99a12ddd (head), nine application tables plus alembic_version. No database reset is needed.

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -m alembic upgrade head
& $python -m alembic current
npm.cmd --prefix web ci
npm.cmd --prefix web run build
& $python -m app.sandbox
& $python -m app
```

3. The setup command saves a new tenant key in .env if missing, generates a missing operator token and prints one synthetic AWB. Each run without --check requests **another shipment**. If creation times out, check the open reports on that tenant before repeating. If the app was running when .env changed, restart it.
4. Verify [/health/ready](http://127.0.0.1:8000/health/ready). Open [the desk](http://127.0.0.1:8000/) → **Sandbox sign-in**. Paste only the value of OPS_ACCESS_TOKEN → **Sign in**. Paste the printed AWB into **Sandbox AWB** → **Open shipment**. The DL- numbers are isolated practice records. New reports in the feed wait for an eligibility check and explicit opening.
5. Choose **Customer chat**. Select a proposed morning slot, send **afternoon** and read back the corrected date and slot. Confirm once. In **Queue**, compare **Timeline** (what the app did) with **Delivery** (the courier's current status and events). A pending write can still be reconciled. Do not submit another booking to force it through.
6. In another PowerShell window at the project root run the first command below, then paste the actual shipment number at the AWB prompt. Expect REATTEMPT_SCHEDULED, one reattempt event and an afternoon slot after acceptance. The second command runs only isolated practice cases in a fresh browser.

```powershell
& .\.venv\Scripts\python.exe -m app.sandbox --check
npm.cmd --prefix web run smoke
```

For another synthetic case, run `python -m app.sandbox --reason ADDRESS_ISSUE --language ta` or use COD_NOT_READY or CUSTOMER_REFUSED in the activated virtual environment. The serviceability response controls which PINs work in the sandbox. To exercise the form without external calls, use DL-1172 in a fresh practice session, **Correct address**, 12 Lake Road, Park, Bengaluru, 560001, then **Check address** and confirm.

### Troubleshoot and review

- Try **switch language to tamil** on DL-1172 and switch back with the language selector. Try **prepaid** on DL-1185 and **return** on DL-1159. Review the proposal before confirming. A return never earns a rescue. Only a timed-out practice chat may automatically reopen. An explicit handoff or sandbox review stays with support. DL-1102 demonstrates the waiting message and a support alias when a session takes over.
- After a confirmed change, choose **No, thanks** and leave a rating and optional comment. STOP immediately suppresses outbound replies. Feedback and a request for human review of reactivation stay available in the interface. Restart requests cannot silently remove suppression.
- **Outcomes** shows eligible shipments by failure time and accepted rescues over 1, 6 or 24 hours. The funnel and reason breakdown cover the full desk. **Feedback** expands a star rating on demand. Feedback is encrypted, one per case. After two minutes, a worker processes up to 12 eligible records from one tenant per wake. Sentiment and potential issue categories are estimates. Confirm defects by reviewing the conversation.
- FEEDBACK_BATCH_LLM defaults to false. Local rules require no provider. With MODEL_ENABLED=true, FEEDBACK_BATCH_LLM=true and GROQ_API_KEY configured, a sandbox batch of at least two can send only indices, stars and fixed topic codes to Groq. Single reviews, practice data and provider failures use local analysis. Enabling MODEL_ENABLED also enables the configured extraction routes.
- If the first message does not appear, check the readiness endpoint, build the UI before starting FastAPI, confirm DESK_DEMO=true and retry with a fresh browser session. In Edge DevTools → Network, inspect the messages POST and the case GET. Compare their total duration to Server-Timing (app processing including database and TMS waits). A slow database connection can affect both. Report timings and status codes only.
- The API uses 200 for successful reads and actions, 201 for feedback and 202 for a restart request. /index.html redirects to / with 308. The desk rejects unexpected API redirects. Missing browser routes show an HTML 404 with a return link. API failures stay JSON. Refresh on a 409 stale version, correct invalid input on 422, and respect Retry-After on throttling or unavailability. After a timeout or 5xx, check the timeline before trying again.

### When a shipment update appears stuck

Use the same tenant and database as the original request. In PowerShell, paste the actual sandbox tracking number when prompted. Run these checks before retrying any action.

```powershell
$python = ".\.venv\Scripts\python.exe"
$awb = Read-Host "Sandbox AWB"
& $python -m app.sandbox --trace $awb
& $python -m app.sandbox --check $awb
& $python -m app.diagnose db
```

The trace uses a read-only database transaction. It reports IST timestamps, workflow state, operator and suppression flags, steps, model routes and write evidence for the configured tenant. It never decrypts chat text. The second command reads the TMS, consuming request quota. Keep all results private and remove sensitive details before sharing.

| What you observe | How to respond |
| --- | --- |
| A matching TMS date and slot with one reattempt event | Leave the booking in place. If the local state still differs, inspect the timeline and reconcile the existing intent. |
| Pending or sent without a verified receipt | Check the worker, cooldown and next attempt. Keep the original key. Avoid another confirmation or creating a replacement shipment. |
| Review, a stale event or contradictory evidence | Take over in the queue. Verify the courier history and use an approved reply. Protected write history still prevents a bot reset. |
| Customer asks for an address change after confirming a slot | The desk flags the request for human review. The existing booking remains protected. No automatic second write occurs. |

Browser confirmations on authenticated sandbox shipments save the pending notice with the outbox entry and trigger a background dispatch. The client checks for an update while pending. Terminal results and their follow-up messages commit together, subject to ownership, pause, suppression and current-event checks. In-flight delivery updates can still take time. The evaluator hooks keep synchronous dispatch. Keep LOCAL_WORKER=true for local recovery unless another scheduler is active.

A past conversation already in review stays in review after upgrading. Open **Queue → Timeline** and **Delivery** to investigate. Existing chat history is never rewritten. The customer selector offers English, Hindi and Tamil. Typed Hinglish and automatic detection remain supported.

### When synthetic NDR creation times out

An interrupted POST can succeed remotely. Do not immediately repeat creation. Look for the expected time and reason in the latest 20 imported reports and the live open feed. The feed can have multiple pages.

```powershell
& $python -m app.sandbox --recent
& $python -m app.sandbox --open-page 1
```

Follow the next page number printed by the command if needed. Open the existing AWB if found. The importer can lag. For future creation attempts, save the printed request ID. Only after checking the feed, use the same --request-id, --reason, --language, tenant and encryption key for a retry. Earlier versions generated an unrecoverable random ID. A lost ID cannot be reconstructed from this command.

### Deployment

- The Dockerfile builds the static UI and serves it from the same origin. Build with `docker build -t ndr-rescue .`. Configure one replica, target port 8000, HTTPS ingress and COOKIE_SECURE=true. The container runs Alembic on startup. Use /health/ready to verify the database. The application needs a reachable database URL inside the container.
- Provide DATABASE_URL, CREDENTIAL_KEY, JOB_SECRET and other server settings through the host's secret manager. Set LOCAL_WORKER=true for an always-running instance or configure the scheduled job below. Never bake .env into an image. Keep keys out of the web project. Confirm scheduler wakes, TLS, response latency and the live test hooks before submitting.
- DESK_DEMO=false requires login. Anonymous demo capacity is capped at 250 practice tenants with cleanup after 25 hours. Limit traffic at ingress. The Azure hackathon launcher uses the shared `OPS_ACCESS_TOKEN` from `.env` for sandbox operator access; keep it private and rotate it if exposed. Judges can use the isolated demo without that token. For production, set `AUTH_MODE=entra`, configure Container Apps Microsoft Entra authentication and assign `Desk.Reader`, `Desk.Operator` and `Desk.Admin` app roles. The server verifies the provider-signed ID token and checks its object ID and role claims.

## Optional independent sandbox check through the evaluator hooks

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

1. app/db.py defines nine application tables, an encrypted vault and the bounded connection pool. migrations/versions creates the schema and enables row-level security for server-owned tables. The server uses the table owner role. No browser database role is needed.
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

## Verify the providers independently on Windows

Use invented data and keys for projects with an appropriate quota and billing setting. Use the repository root .env, never web/.env. The application already includes the Groq and Google Gen AI clients. Populate GROQ_API_KEY and GEMINI_API_KEY privately. Set MODEL_ENABLED=true and ALLOW_GEMINI_MASKED=true for this synthetic check. Leave FEEDBACK_BATCH_LLM=false so feedback makes no provider calls. Use the model IDs in .env.example or leave the model settings absent to use defaults.

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -m app.diagnose db
& $python -m app.diagnose models
```

The DB command measures initial connection time separately from ten simple queries on the same connection. This estimates the cost of each database round trip without scanning any shipment records. A high warm median warrants comparing backend and database regions before adding more indexes. Polling now imports a page in batches under one lock. The database and schema stay unchanged.

The models command makes up to three direct inference calls, one per configured route, using only “I prefer cashless delivery”. No shipment, database or chat history is involved. It bypasses routing to check each provider independently. Target groq, groq-large or gemini instead of models to check a single route. Each attempt has a four-second runtime budget.

| Result | Interpretation |
| --- | --- |
| PASS | The provider returned a valid extraction with the expected prepaid intent. This is one example only. |
| MISMATCH | The schema passed but the extracted meaning differed. |
| SKIPPED | Check the flags and keys. |
| FAIL | Check the safe diagnostic, model availability, network or quota. A timeout may include SDK startup. |

Restart FastAPI after editing .env. For an end-to-end test run `python -m app.sandbox --reason CUSTOMER_NOT_REACHABLE` once in your activated virtual environment. Sign into the sandbox desk, open the new AWB and choose **Customer chat**. Send **I prefer cashless delivery**. Under **Queue → Conversation**, check the route next to the reply. **Groq small** is the primary route. Ambiguity can escalate to **Groq large**. Unavailability can send the masked message to **Gemini**. A chain ending in **Menu fallback** means no usable extraction was accepted. **Rules** means the app used local logic.

For a control test, type **prepaid**. This produces a deterministic proposal for confirmation. Leave it unconfirmed to avoid a write. The app renders reviewed wording on all paths. New greetings introduce Tara on a separate line. Stored messages remain unchanged. Practice shipments never call providers. Return MODEL_ENABLED and ALLOW_GEMINI_MASKED to false and restart to disable external extraction.

### Isolate Gemini HTTP 400

With the two model flags enabled for synthetic tests, run these separately.

```powershell
& $python -m app.diagnose gemini-basic
& $python -m app.diagnose gemini
```

The first probe uses a fixed plain-text request with the configured model and key. The second requests a structured extraction. Both can consume provider quota. A basic failure suggests checking model access, key status, restrictions and project settings before blaming the schema. If only extraction fails, investigate structured output and SDK compatibility. Diagnostics provide fixed hints without printing raw provider errors. If necessary, disable ALLOW_GEMINI_MASKED and restart to keep Groq and local rules available. Do not paste credentials in issues, chat or terminal screenshots.

### Compare database regions without losing the original test

Keep the existing project for the verified AWB. A fresh Supabase project creates an empty database. Copy the new session pooler URL on port 5432, including the project-specific username, hostname, encoded password and TLS setting. Use the postgresql+psycopg scheme. Back up the original connection settings privately. To measure a new project without moving the app, run `& $python -m app.diagnose db-compare` and paste the full alternate connection URL at the hidden prompt. It accepts the postgresql or postgresql+psycopg scheme and does not edit .env or write to the new project.

For a clean isolated test after comparing, stop the app and workers. Change DATABASE_URL and clear any old MIGRATION_DATABASE_URL or set it to the new project's migration URL. Leave TEST_DATABASE_URL pointing to local ndr_test. Preserve CREDENTIAL_KEY. Clear POLL_TMS_KEY for a new isolated sandbox tenant. Run Alembic upgrade head and the sandbox helper, then restart. Do not reuse an existing tenant against an empty outbox. Preserving existing history requires a separate data migration and reconciliation before the new worker starts.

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

Check live provider responses with the local diagnostics and verify hosting credentials separately. Confirm the sandbox's amendment and cutoff rules before enabling those options. Add production monitoring and cost telemetry. Operator replies currently use fixed templates. Editable copy, guided manual proposals and streaming updates remain follow-up work. Actual delivery and RTO comparisons require downstream events and a manual holdout.
