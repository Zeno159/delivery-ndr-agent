"""Read-only HTTP release checks. --booking exercises one fresh synthetic sandbox NDR."""

import argparse
from datetime import datetime, timedelta
from getpass import getpass
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

TMS = "https://d2fx6o52qv8n2b.cloudfront.net/v1/"


def require(ok, label):
    if not ok:
        raise RuntimeError(label)
    print("PASS", label)


def check_site(client):
    page = client.get("/")
    require(page.status_code == 200 and '<div id="root"' in page.text, "React entry page")
    for path in ("/health/live", "/health/ready"):
        result = client.get(path)
        require(result.status_code == 200 and result.json() == {"ok": True}, path)
    require(
        client.get("/api/desk", headers={"X-Desk": "1"}).status_code == 401, "desk requires session"
    )
    require(client.post("/internal/jobs/run-due").status_code == 403, "scheduler requires bearer")
    require(
        client.post("/api/eval/conversations", json={}).status_code == 422, "start hook enabled"
    )
    require(
        client.post("/api/eval/conversations/invalid/messages", json={}).status_code == 422,
        "message hook enabled",
    )


def booking(client, tms):
    key = getpass("Dedicated synthetic sandbox tenant key (hidden): ").strip()
    if not key:
        raise ValueError("missing key")
    tms.headers["Authorization"] = "Bearer " + key
    created = tms.post(
        "sandbox/ndr",
        headers={"Idempotency-Key": uuid4().hex},
        json={
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "en",
            "customer_name": "Synthetic Demo",
        },
    )
    created.raise_for_status()
    awb = created.json()["awb"]
    print("Synthetic AWB for private reconciliation:", awb)
    path = "/api/eval/conversations"
    start = client.post(path, json={"awb": awb, "tms_api_key": key})
    start.raise_for_status()
    require(bool(start.json()["messages"][0]["text"]), "opening delivered")
    endpoint = path + "/" + start.json()["conversation_id"] + "/messages"
    day = datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=1)
    if day.weekday() == 6:
        day += timedelta(days=1)
    for message in (f"{day} morning", f"{day} afternoon"):
        response = client.post(endpoint, json={"text": message})
        response.raise_for_status()
        require(bool(response.json()["messages"]), "proposal reply")

    def courier():
        response = tms.get("shipments/" + awb)
        response.raise_for_status()
        return response.json()

    def effects(row):
        return sum(event["event"] == "REATTEMPT_SCHEDULED" for event in row["timeline"])

    require(effects(courier()) == 0, "zero reattempts before confirmation")
    for _ in range(2):
        result = client.post(endpoint, json={"text": "yes"})
        result.raise_for_status()
        require(isinstance(result.json()["messages"], list), "confirmation hook completed")
    row = courier()
    require(
        effects(row) == 1
        and row.get("status") == "REATTEMPT_SCHEDULED"
        and row.get("next_attempt") == {"date": day.isoformat(), "slot": "afternoon"},
        "exactly one corrected afternoon reattempt",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--booking", action="store_true")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.path.strip("/")
        or url.query
        or url.fragment
    ):
        parser.error("Use the HTTPS origin of your own deployment.")
    try:
        with httpx.Client(base_url=args.url, timeout=120, follow_redirects=False) as site:
            check_site(site)
            if args.booking:
                with httpx.Client(base_url=TMS, timeout=20, follow_redirects=False) as sandbox:
                    booking(site, sandbox)
    except (httpx.HTTPError, KeyError, ValueError, IndexError, RuntimeError) as exc:
        print(
            "Check incomplete:",
            type(exc).__name__,
            getattr(getattr(exc, "response", None), "status_code", ""),
        )
        if args.booking:
            print("Inspect the existing synthetic shipment before starting another run.")
        raise SystemExit(1) from None
