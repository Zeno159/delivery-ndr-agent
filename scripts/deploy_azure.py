"""Deploy one Docker revision to the signed-in Azure student subscription from Windows."""

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

GROUP = "rg-dellivery-ndr-hackathon"
APP = "dellivery-ndr"
IMAGE = "rescue"
ARM = "https://management.azure.com"
VERSION = "2024-03-01"
FLAGS = {
    "AUTH_MODE": "token",
    "MODEL_ENABLED": "true",
    "ALLOW_GEMINI_MASKED": "false",
    "EVAL_ENABLED": "true",
    "LOCAL_WORKER": "true",
    "DESK_DEMO": "true",
    "COOKIE_SECURE": "true",
    "TIMER_PROFILE": "demo",
}
ROOT = Path(__file__).resolve().parents[1]
_SENSITIVE_VALUES = []


def safe_text(value):
    text = str(value)
    for secret in sorted(_SENSITIVE_VALUES, key=len, reverse=True):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text[:2000]


def arm_error(result):
    try:
        payload = result.json()
    except ValueError:
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        error = {}
    parts = [f"HTTP {result.status_code}"]
    code = error.get("code")
    message = error.get("message")
    if code:
        parts.append(safe_text(code))
    if message:
        parts.append(safe_text(message))
    details = error.get("details")
    if isinstance(details, list):
        for detail in details[:3]:
            if isinstance(detail, dict):
                detail_code = detail.get("code")
                detail_message = detail.get("message")
                text = ": ".join(safe_text(v) for v in (detail_code, detail_message) if v)
                if text:
                    parts.append(text)
    return "Azure rejected deployment: " + " — ".join(parts)


def release_check(origin):
    path = Path(__file__).resolve().with_name("check_release.py")
    spec = importlib.util.spec_from_file_location("delivery_ndr_check_release", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load release checks from {path.name}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with httpx.Client(base_url=origin, timeout=120) as site:
        module.check_site(site)


def verify_release(origin):
    for attempt in range(3):
        try:
            release_check(origin)
            return
        except httpx.TransportError:
            if attempt == 2:
                raise
            time.sleep(5)


def command(args, capture=False):
    return subprocess.run(
        args, check=True, text=True, stdout=subprocess.PIPE if capture else None
    ).stdout


def az(*args, output="none"):
    return command(
        [shutil.which("az"), *args, "--only-show-errors", "-o", output], capture=output != "none"
    )


def settings():
    values = dotenv_values(ROOT / ".env")
    keys = (
        "DATABASE_URL",
        "CREDENTIAL_KEY",
        "OPS_ACCESS_TOKEN",
        "POLL_TMS_KEY",
        "GROQ_API_KEY",
        "JOB_SECRET",
    )
    data = {k: values.get(k) for k in keys}
    _SENSITIVE_VALUES.extend(v for v in data.values() if v)
    if (
        not all(data.values())
        or min(len(data[key]) for key in ("OPS_ACCESS_TOKEN", "JOB_SECRET")) < 32
    ):
        raise ValueError(
            "Set the six Azure release values in .env; OPS_ACCESS_TOKEN and JOB_SECRET "
            "must each be at least 32 characters."
        )
    Fernet(data["CREDENTIAL_KEY"])
    db = make_url(data["DATABASE_URL"])
    if (
        db.drivername != "postgresql+psycopg"
        or not db.host
        or not db.host.endswith(".pooler.supabase.com")
        or db.port != 5432
        or not db.username
        or not db.username.startswith("postgres.")
        or db.query.get("sslmode") not in ("require", "verify-ca", "verify-full")
    ):
        raise ValueError("Use the verified Mumbai session pooler URL with TLS in the root .env.")
    return data


def ensure_resource_group(location):
    exists = az("group", "exists", "--name", GROUP, output="tsv").strip().lower()
    if exists == "true":
        current = az("group", "show", "--name", GROUP, "--query", "location", output="tsv").strip()
        print(
            f"Using existing resource group {GROUP} (metadata location: {current}); "
            f"deploying resources to {location}.",
            flush=True,
        )
        return
    if exists != "false":
        raise RuntimeError(f"Unexpected response checking resource group {GROUP}.")
    az("group", "create", "-n", GROUP, "-l", location)


def ensure_registry(name, location):
    existing = json.loads(az("acr", "list", "-g", GROUP, "--query", "[].name", output="json"))
    if name not in existing:
        az(
            "acr",
            "create",
            "-g",
            GROUP,
            "-n",
            name,
            "--sku",
            "Basic",
            "-l",
            location,
            "--role-assignment-mode",
            "rbac",
        )
    else:
        print(f"Using existing registry {name}.", flush=True)
    az("acr", "config", "authentication-as-arm", "update", "-r", name, "--status", "Enabled")
    return json.loads(az("acr", "show", "-g", GROUP, "-n", name, output="json"))


def ensure_identity(name, location):
    existing = json.loads(az("identity", "list", "-g", GROUP, "--query", "[].name", output="json"))
    if name in existing:
        print(f"Using existing image-pull identity {name}.", flush=True)
        return json.loads(az("identity", "show", "-g", GROUP, "-n", name, output="json"))
    return json.loads(
        az("identity", "create", "-g", GROUP, "-n", name, "-l", location, output="json")
    )


def image_context(destination):
    root = ROOT
    files = [Path(p) for p in ("Dockerfile", "alembic.ini", "pyproject.toml")]
    files.extend([Path(".dockerignore")] if (root / ".dockerignore").is_file() else [])
    required = files + [
        Path(p)
        for p in (
            "web/index.html",
            "web/package.json",
            "web/package-lock.json",
            "migrations/script.py.mako",
        )
    ]
    missing = [path.as_posix() for path in required if not (root / path).is_file()]
    if missing:
        raise ValueError("Image build is missing required files: " + ", ".join(missing))
    for folder in ("app", "migrations", "web"):
        source = root / folder
        if not source.is_dir():
            raise ValueError(f"Image build is missing required directory: {folder}")
        files.extend(
            path.relative_to(root)
            for path in source.rglob("*")
            if path.is_file()
            and not path.name.startswith(".env")
            and not set(path.parts) & {".git", "node_modules", "__pycache__", "dist"}
            and path.suffix != ".pyc"
        )
    digest = hashlib.sha256()
    for path in sorted(files):
        dest = destination / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / path, dest)
        digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(dest.read_bytes()).digest())
    return digest.hexdigest()[:16]


def manifest(location, env_id, identity, registry, tag, values):
    aliases = {key: key.lower().replace("_", "-") for key in values}
    return {
        "location": location,
        "identity": {"type": "UserAssigned", "userAssignedIdentities": {identity: {}}},
        "properties": {
            "environmentId": env_id,
            "configuration": {
                "activeRevisionsMode": "Single",
                "ingress": {
                    "external": True,
                    "targetPort": 8000,
                    "allowInsecure": False,
                    "transport": "auto",
                    "traffic": [{"latestRevision": True, "weight": 100}],
                },
                "registries": [{"server": registry, "identity": identity}],
                "secrets": [{"name": aliases[k], "value": v} for k, v in values.items()],
            },
            "template": {
                "containers": [
                    {
                        "name": "rescue",
                        "image": f"{registry}/{IMAGE}:{tag}",
                        "resources": {"cpu": 0.5, "memory": "1Gi"},
                        "env": [{"name": k, "secretRef": v} for k, v in aliases.items()]
                        + [{"name": k, "value": v} for k, v in FLAGS.items()],
                        "probes": [
                            {
                                "type": "Readiness",
                                "httpGet": {"port": 8000, "path": "/health/ready"},
                                "periodSeconds": 10,
                                "timeoutSeconds": 5,
                            }
                        ],
                    }
                ],
                "scale": {"minReplicas": 1, "maxReplicas": 1},
            },
        },
    }


def deploy(location, local_build):
    values = settings()
    if not shutil.which("az"):
        raise ValueError("Install Azure CLI, reopen PowerShell, and run az login.")
    account = json.loads(az("account", "show", output="json"))
    sub = account["id"]
    print("Azure subscription:", account["name"], "Region:", location, flush=True)
    if (
        "student" not in account["name"].lower()
        and input("Confirm this is your credit-backed subscription. Type DEPLOY: ") != "DEPLOY"
    ):
        raise ValueError("Select the student subscription using az account set.")
    registry = "ndr" + hashlib.sha256(sub.encode()).hexdigest()[:15]
    for provider in (
        "Microsoft.App",
        "Microsoft.ContainerRegistry",
        "Microsoft.ManagedIdentity",
        "Microsoft.OperationalInsights",
    ):
        az("provider", "register", "--namespace", provider, "--wait")
    az("extension", "add", "-n", "containerapp", "--upgrade")
    ensure_resource_group(location)
    acr = ensure_registry(registry, location)
    identity = ensure_identity("ndr-image-pull", location)
    grants = json.loads(az("role", "assignment", "list", "--scope", acr["id"], output="json"))
    if not any(
        g["principalId"] == identity["principalId"] and g["roleDefinitionName"] == "AcrPull"
        for g in grants
    ):
        az(
            "role",
            "assignment",
            "create",
            "--assignee-object-id",
            identity["principalId"],
            "--assignee-principal-type",
            "ServicePrincipal",
            "--role",
            "AcrPull",
            "--scope",
            acr["id"],
        )
        print("Waiting 20 seconds for AcrPull role assignment propagation.", flush=True)
        time.sleep(20)
    with tempfile.TemporaryDirectory() as temp:
        context = Path(temp)
        tag = image_context(context)
        if local_build:
            az("acr", "login", "-n", registry)
            name = f"{acr['loginServer']}/{IMAGE}:{tag}"
            command(["docker", "build", "--platform", "linux/amd64", "-t", name, temp])
            command(["docker", "push", name])
        else:
            az("acr", "build", "-r", registry, "-t", f"{IMAGE}:{tag}", temp)
    env_id = az(
        "containerapp",
        "env",
        "create",
        "-n",
        "ndr-environment",
        "-g",
        GROUP,
        "-l",
        location,
        "--logs-destination",
        "none",
        "--query",
        "id",
        output="tsv",
    ).strip()
    resource = (
        f"/subscriptions/{sub}/resourceGroups/{GROUP}/providers/Microsoft.App/containerApps/{APP}"
    )
    token = az(
        "account",
        "get-access-token",
        "--resource",
        ARM + "/",
        "--query",
        "accessToken",
        output="tsv",
    ).strip()
    _SENSITIVE_VALUES.append(token)
    with httpx.Client(headers={"Authorization": "Bearer " + token}, timeout=60) as client:
        url = ARM + resource
        params = {"api-version": VERSION}
        result = client.put(
            url,
            params=params,
            json=manifest(location, env_id, identity["id"], acr["loginServer"], tag, values),
        )
        if result.is_error:
            raise RuntimeError(arm_error(result))
        for _ in range(90):
            res = client.get(url, params=params)
            if res.is_error:
                raise RuntimeError(arm_error(res))
            if res.status_code != 200:
                raise RuntimeError(f"Azure deployment polling returned HTTP {res.status_code}.")
            props = res.json()["properties"]
            if props["provisioningState"] in ("Failed", "Canceled"):
                raise RuntimeError(
                    "Azure provisioning failed: "
                    + safe_text(
                        f"state={props.get('provisioningState')} "
                        f"revision={props.get('latestRevisionName')}. "
                        "Inspect revision events in Azure Container Apps."
                    )
                )
            if (
                props["provisioningState"] == "Succeeded"
                and props.get("latestReadyRevisionName")
                and props.get("latestReadyRevisionName") == props.get("latestRevisionName")
            ):
                origin = "https://" + props["configuration"]["ingress"]["fqdn"]
                print("Ready revision:", props["latestReadyRevisionName"], origin, flush=True)
                try:
                    verify_release(origin)
                except Exception as exc:
                    raise RuntimeError(
                        "Azure revision is ready, but release verification failed: "
                        + safe_text(f"{type(exc).__name__}: {exc}")
                    ) from exc
                return
            time.sleep(10)
        raise RuntimeError(
            "Azure is still provisioning. Inspect revision events before redeploying."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--location", default="centralindia")
    parser.add_argument(
        "--local-build", action="store_true", help="Use Docker Desktop if ACR Tasks are restricted."
    )
    parser.add_argument(
        "--debug", action="store_true", help="Print a redacted traceback on failure."
    )
    args = parser.parse_args()
    try:
        if not re.fullmatch("[a-z0-9]+", args.location):
            raise ValueError("Use the Azure region identifier.")
        deploy(args.location, args.local_build)
    except Exception as exc:  # noqa: BLE001 - report controlled diagnostics for CLI and HTTP failures
        print(f"Deployment incomplete: {safe_text(f'{type(exc).__name__}: {exc}')}")
        if args.debug:
            print(safe_text(traceback.format_exc()))
        sys.exit(1)
