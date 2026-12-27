# Architecture

## System overview

```mermaid
flowchart LR
    Browser[Customer / operator browser]
    UI[React + Vite static frontend]
    API[FastAPI application + in-process worker]
    DB[(PostgreSQL)]
    TMS[Sandbox TMS API]
    LLM[Groq structured extraction]
    Gemini[Optional Gemini fallback]

    Browser -->|same-origin HTTPS| UI
    UI -->|desk and evaluator HTTP routes| API
    API <--> DB
    API -->|bounded shipment reads and validated writes| TMS
    API -. minimized unresolved text .-> LLM
    API -. optional masked fallback .-> Gemini
    API -->|background recovery loop| DB
    API -->|retry/reconcile due writes| TMS
```

The Docker image builds the Vite frontend and serves it from the FastAPI application, so UI and API share one origin. Azure Container Apps hosts the image; PostgreSQL is the durable system of record, and the TMS is the external source of shipment state and destination for confirmed delivery changes. The recovery loop runs in the service process when `LOCAL_WORKER=true`.

## Conversation and write flow

1. The server imports an eligible NDR into a tenant-scoped shipment and case. Importing a report does not itself contact the customer.
2. A customer message is interpreted using deterministic rules and, when enabled, structured model extraction. Provider input is minimized/masked; output is parsed and checked against local schemas, action allowlists and business rules.
3. The app presents a proposal. Only explicit customer confirmation can create a durable outbox intent; the model cannot generate the customer-facing reply or directly authorize a mutation.
4. The dispatcher claims an intent with a short lease, checks current shipment/event/consent/ownership state, records the idempotency key and baseline, then makes the TMS request outside the database transaction.
5. On ambiguous response or process failure, the dispatcher reads TMS state and timeline to reconcile the existing intent. Contradictory or unverifiable outcomes go to operator review rather than creating a replacement write.

## Data model

| Table | Purpose |
|---|---|
| `tenants` | Tenant identity fingerprint, encrypted TMS credential, pause and poll/cooldown state. |
| `reservations` | Per-tenant request-budget reservations for upstream calls. |
| `shipments` | Tenant-scoped AWB, keyed recipient identity, current event and eligibility checkpoint. Demo fixture state is encrypted. |
| `ndr_cases` | One workflow case per shipment event: status, proposal/revision, owner, language, conversation state and timers. |
| `messages` | Encrypted customer, agent and operator messages with turn, idempotency and model-route metadata. |
| `suppressions` | Tenant/recipient opt-out state used to block further outbound work. |
| `outbox` | Durable, idempotent TMS write intent, body, attempt count, lease, baseline and reconciliation evidence. |
| `timeline` | Append-only operational audit steps associated with case and write revision. |
| `feedback` | Encrypted customer comment and bounded rating/classification metadata. |

Foreign keys bind cases, messages, feedback, writes and audit records to their parent records. Unique constraints prevent duplicate shipment events, case revisions and client message IDs. SQLAlchemy parameterization is used for data access; the browser has no database credentials or direct database role. Sensitive payloads use the application Fernet vault, while recipient and tenant lookups use keyed digests.

## Access and trust boundaries

- Public customer/evaluator routes and operator desk routes are same-origin HTTPS. The internal scheduled-job route requires `JOB_SECRET`.
- The hackathon Azure pilot uses a shared `OPS_ACCESS_TOKEN` for the sandbox operator desk. This is a deliberately simple pilot credential, not production identity management. Practice/demo tenants are isolated and do not need operator login.
- Optional `AUTH_MODE=entra` validates a signed Entra ID token and enforces `Desk.Reader`, `Desk.Operator` and `Desk.Admin` role claims. Configure the platform identity provider before enabling this mode.
- The model is an untrusted parser, not an authority. It cannot select an unapproved action, waive confirmation, bypass suppression, or execute a TMS write.
- The TMS adapter restricts the upstream origin and validates inputs before mutations. The UI never receives the TMS or model API keys.

## Trade-offs and current limits

- **One image / one origin:** simplifies deployment and avoids CORS/session complexity; UI and API scale and release together.
- **PostgreSQL-backed outbox:** adds schema and reconciliation work, but makes retries recoverable and avoids losing a confirmed intent during process restarts.
- **One Azure replica for the pilot:** limits cost and avoids multiplying the in-process scheduler, but it is not highly available and deployments can interrupt requests. Move scheduled work to a dedicated worker/managed scheduler before scaling replicas.
- **Shared pilot token:** easy for a time-limited demo, but has no per-person revocation or strong individual attribution. Use Entra or another identity provider with individual roles for production.
- **Structured model assistance:** improves interpretation for unresolved language, but adds provider latency, cost and data-processing considerations. Local checks remain authoritative; disabling model flags keeps deterministic rules available.
- **No centralized Azure logs in this pilot:** reduces setup, but limits diagnosis of failed revisions. Configure a supported Log Analytics destination before operating beyond the demo.
- Replay results use synthetic/local fixtures and are not estimates of live delivery lift, production model accuracy, or sustained Azure performance.
