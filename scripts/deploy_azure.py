"""Deploy one Docker revision to the signed-in Azure student subscription from Windows."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    "MODEL_ENABLED": "true",
    "ALLOW_GEMINI_MASKED": "false",
    "EVAL_ENABLED": "true",
    "LOCAL_WORKER": "true",
    "DESK_DEMO": "true",
    "COOKIE_SECURE": "true",
    "TIMER_PROFILE": "demo",
}


def command(args, capture=False):
    return subprocess.run(
        args, check=True, text=True, stdout=subprocess.PIPE if capture else None
    ).stdout


def az(*args, output="none"):
    return command(
        [shutil.which("az"), *args, "--only-show-errors", "-o", output], capture=output != "none"
    )


def settings():
    values = dotenv_values(".env")
    keys = (
        "DATABASE_URL",
        "CREDENTIAL_KEY",
        "OPS_ACCESS_TOKEN",
        "POLL_TMS_KEY",
        "GROQ_API_KEY",
        "JOB_SECRET",
    )
    data = {k: values.get(k) for k in keys}
    if not all(data.values()) or min(len(data[k]) for k in ("OPS_ACCESS_TOKEN", "JOB_SECRET")) < 32:
        raise ValueError("Complete the six release secrets in the repository .env.")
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


def image_context(destination):
    # Assemble only the files the Dockerfile consumes, including the current release fixes.
    root = Path.cwd()
    files = [
        Path(p)
        for p in (
            "Dockerfile",
            ".dockerignore",
            "alembic.ini",
            "pyproject.toml",
            "web/index.html",
            "web/package.json",
            "web/package-lock.json",
            "web/tsconfig.json",
            "migrations/script.py.mako",
        )
    ]
    for folder, pattern in (("app", "*.py"), ("migrations", "*.py"), ("web/src", "*")):
        files.extend(
            p for p in Path(folder).rglob(pattern) if p.is_file() and not p.name.startswith(".")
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
    az("group", "create", "-n", GROUP, "-l", location)
    az(
        "acr",
        "create",
        "-g",
        GROUP,
        "-n",
        registry,
        "--sku",
        "Basic",
        "-l",
        location,
        "--role-assignment-mode",
        "rbac",
    )
    az("acr", "config", "authentication-as-arm", "update", "-r", registry, "--status", "Enabled")
    acr = json.loads(az("acr", "show", "-g", GROUP, "-n", registry, output="json"))
    identity = json.loads(
        az("identity", "create", "-g", GROUP, "-n", "ndr-image-pull", "-l", location, output="json")
    )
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
    with httpx.Client(headers={"Authorization": "Bearer " + token}, timeout=60) as client:
        url = ARM + resource
        params = {"api-version": VERSION}
        result = client.put(
            url,
            params=params,
            json=manifest(location, env_id, identity["id"], acr["loginServer"], tag, values),
        )
        if result.is_error:
            raise RuntimeError(
                "Azure rejected deployment: "
                + str(result.status_code)
                + " "
                + result.json().get("error", {}).get("code", "")
            )
        for _ in range(90):
            res = client.get(url, params=params)
            if res.status_code == 200:
                props = res.json()["properties"]
                if props["provisioningState"] in ("Failed", "Canceled"):
                    raise RuntimeError("Inspect revision events in Azure Container Apps.")
                if (
                    props["provisioningState"] == "Succeeded"
                    and props.get("latestReadyRevisionName")
                    and props.get("latestReadyRevisionName") == props.get("latestRevisionName")
                ):
                    origin = "https://" + props["configuration"]["ingress"]["fqdn"]
                    print("Ready revision:", props["latestReadyRevisionName"], origin, flush=True)
                    from check_release import check_site

                    with httpx.Client(base_url=origin, timeout=120) as site:
                        check_site(site)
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
    args = parser.parse_args()
    try:
        if not re.fullmatch("[a-z0-9]+", args.location):
            raise ValueError("Use the Azure region identifier.")
        deploy(args.location, args.local_build)
    except (ValueError, RuntimeError) as exc:
        # Configuration parsing errors can include input. Only show controlled instructions.
        if type(exc) is RuntimeError or (
            type(exc) is ValueError
            and str(exc).startswith(("Complete ", "Use the ", "Install ", "Select "))
        ):
            print(str(exc))
        else:
            print("Configuration invalid. Check .env privately.")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - avoid printing secrets in SDK or CLI exceptions
        print("Deployment incomplete:", type(exc).__name__)
        sys.exit(1)
