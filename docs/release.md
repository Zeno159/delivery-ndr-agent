# Deploy with Azure for Students

The release target is one Azure Container Apps consumption replica in Central India, a Basic private Azure Container Registry, and the migrated Supabase PostgreSQL database. Both the running replica and registry can consume student credit. The Windows launcher uses the selected Azure CLI subscription. Use a subscription owner or a deployer who can create resources and grant AcrPull on the new registry. Azure education subscriptions can restrict locations and ACR Tasks.

1. Stop the Windows backend and old scheduler. Keep the local frontend closed during verification. Azure runs recovery at startup.
2. Confirm the repository-root `.env` has DATABASE_URL, CREDENTIAL_KEY, POLL_TMS_KEY, GROQ_API_KEY and JOB_SECRET, plus the Entra tenant and app client GUIDs. Use the verified Mumbai session pooler URI on port 5432 with the postgresql+psycopg scheme and sslmode=require, the same credential encryption key that migrated the data, and the dedicated ops sandbox tenant. JOB_SECRET needs at least 32 characters. The launcher resolves `.env` and image files relative to its own location, so it can be run from another working directory. It uploads the five runtime secrets and two Entra IDs through the ARM API (not the legacy OPS_ACCESS_TOKEN) and includes all app, migration and web assets required by the Dockerfile. Failure output includes bounded, redacted Azure diagnostics; `--debug` adds a redacted traceback.
3. Install Azure CLI if needed with `winget install --exact --id Microsoft.AzureCLI`, then reopen PowerShell. Run the commands below. Choose the student subscription shown by az login.
4. The launcher creates the resource group rg-dellivery-ndr-hackathon, a private registry, a managed identity with AcrPull, and the app dellivery-ndr. It allows a short propagation delay after creating the registry role assignment, builds the Dockerfile, exposes HTTPS, sets min and max replicas to one, waits for the new revision, and runs seven HTTP checks. Keep LOCAL_WORKER=true and use the in-process timed job on Azure.
5. Configure Microsoft Entra sign-in before granting access. In Entra ID, create a single-tenant app registration and define app roles with values `Desk.Reader`, `Desk.Operator`, and `Desk.Admin`. Assign users or groups to those roles in the enterprise application. In the Container App's **Authentication** settings, add Microsoft as the identity provider using that registration, configure the tenant-specific v2.0 issuer and client secret, enable its token store so the app receives `X-MS-TOKEN-AAD-ID-TOKEN`, and set the callback URL to `https://<app-fqdn>/.auth/login/aad/callback`. Allow unauthenticated requests at the platform layer so the isolated demo and evaluator endpoints remain available; the app validates the signature, tenant, audience and expiry of the platform-provided Entra ID token and denies real desk access without an assigned role. The UI's Microsoft sign-in uses the platform `/.auth/login/aad` endpoint.
6. Copy the printed HTTPS origin. Open it in a private window. Use the isolated practice desk first, then sign into the sandbox with an assigned Entra account. `Desk.Reader` can view, `Desk.Operator` can open shipments and manage cases, and `Desk.Admin` can also pause messaging and retry writes. Open the conversation timeline, perform takeover, and verify the customer receives the operator introduction. Use the hosted synthetic booking test below before submission.

```powershell
git fetch origin
git switch release-hackathon
$python = ".\.venv\Scripts\python.exe"
az login
az account show --query "{name:name,id:id}" --output table
& $python scripts/deploy_azure.py
```

If Azure reports RequestDisallowedByPolicy, choose an allowed student region with `--location REGION`. If ACR Tasks are explicitly unavailable, start Docker Desktop in Linux container mode and rerun with `--local-build` to push the same image to the registry. For an authorization failure, check the subscription and resource-group role assignment permissions first. For image pull failure, inspect the revision system events and verify the managed identity's AcrPull grant. The runtime uses HTTPS-only cookies, Groq extraction, isolated practice tenants and the exact two judge routes.

**Rollback.** Suspend the worker and keep the Mumbai database. In the pilot use a compatible prior image revision after reviewing pending writes. In Azure Cost Management check the dedicated group's usage. After judging, remove the dedicated resource group when you have confirmed the project can be shut down. Keep the submission link running during judging.

## Render Free fallback

Use the release branch Blueprint to build the Dockerfile and serve the API and React from one HTTPS origin. Select the free Singapore instance. Keep the Windows backend and any previous scheduler stopped during cutover. Render runs the Alembic upgrade before starting the API.

**Render setup.** Open the [deployment form](https://render.com/deploy?repo=https://github.com/Zeno159/delivery-ndr-agent/tree/release-hackathon). Verify the selected branch and free plan. Fill the five private inputs directly in Render. Use the Mumbai session pooler DATABASE_URL from the verified file, the original CREDENTIAL_KEY for the copied database, the sandbox OPS_ACCESS_TOKEN (32 or more characters), its matching POLL_TMS_KEY and GROQ_API_KEY. Keep the generated JOB_SECRET private. The Blueprint enables HTTPS-only cookies, the practice desk, both evaluation endpoints and English, Hindi, Tamil and Hinglish interpretation. Access the real sandbox desk using the ops token in the app.

**Access model.** Each visitor gets an isolated synthetic practice tenant. Azure sandbox operator sessions use the Entra object ID as the stable actor and check current `Desk.Reader`, `Desk.Operator`, or `Desk.Admin` role claims on every request. The server also checks tenant, case owner and case version for manual controls. The legacy `OPS_ACCESS_TOKEN` login remains available for local and non-Azure pilot deployments, but the Azure launcher neither requires nor uploads that shared token. The evaluator supplies its own tenant key on start and keeps the returned conversation ID private.

**Fallbacks.** Explicit confirmation and allowlisted writes run in code. The small Groq route handles extraction and the larger route handles ambiguous results. Provider failure falls back to templates. TMS uncertainty leaves a durable outbox entry, followed by a state check and bounded recovery. Review is an operator queue. Confirm the courier effect before counting a rescue.

## Scheduler for Render Free quiet periods

Render Free sleeps after idle time. LOCAL_WORKER=true processes reminders and deferred writes while the service is awake. For scheduled recovery on the free host, enable Supabase Cron and pg_net on the Mumbai project. Add two secrets using the Vault dashboard: ndr_origin (the exact HTTPS service origin without a trailing slash) and ndr_job_secret (the generated Render JOB_SECRET). Set LOCAL_WORKER=false in Render and redeploy. Configure this single job in the Mumbai SQL editor:

```sql
select cron.schedule('ndr-run-due', '* * * * *', $job$
  select net.http_post(
    url := (select decrypted_secret from vault.decrypted_secrets where name = 'ndr_origin') || '/internal/jobs/run-due',
    headers := jsonb_build_object('Authorization','Bearer ' || (select decrypted_secret from vault.decrypted_secrets where name = 'ndr_job_secret')),
    body := '{}'::jsonb, timeout_milliseconds := 90000
  );
$job$);
```

Verify a completed HTTP 200 with processed/polled fields from the job in pg_net. Cron's successful SQL execution means the HTTP call was queued. The demo clock permits one reminder at 10 minutes and handoff at 15 minutes from the start of silence, subject to quiet hours, STOP and takeover. Use one eligible unanswered synthetic case to check the timeline. Pause the job when the pilot is over. See [Render Free](https://render.com/docs/free) and [Supabase scheduled HTTP requests](https://supabase.com/docs/guides/functions/schedule-functions).

## Check the live link

From the branch checkout, run these in PowerShell. Enter your public HTTPS origin when prompted.

```powershell
$python = ".\.venv\Scripts\python.exe"
$site = Read-Host "Your deployed HTTPS origin"
& $python scripts/check_release.py $site
```

This checks the public page, readiness, denied operator and scheduler access, and both evaluator routes. Then open the site in a private window, test the practice chat, sign into the sandbox desk, claim a case and verify its owner and timeline.

For the synthetic booking test, prepare one dedicated sandbox test tenant. The following command creates one synthetic NDR in that tenant, sends a correction before confirmation, repeats confirmation and verifies one afternoon reattempt in the TMS. Enter its key at the hidden prompt and use only your deployed origin.

```powershell
& $python scripts/check_release.py $site --booking
```

On an ambiguous response, inspect the printed synthetic AWB in the same tenant before trying another booking. Submit the public app origin and public GitHub URL. Report observed hosted timings separately from local replay accuracy and the database benchmark. Report cost and downstream delivery only when measured.

## Incident

Pause outbound in the sandbox desk and hand the affected case to an operator. For a service-wide incident stop the scheduler and suspend the service. Keep the Mumbai database and idempotency history together. Redeploy the last working compatible commit against that database, inspect outstanding writes, and run the HTTP checks before resuming the scheduler.
