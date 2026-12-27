import json

import httpx
from cryptography.fernet import Fernet

from scripts import deploy_azure


def test_release_settings_are_root_relative_and_require_ops_token(tmp_path, monkeypatch):
    root = tmp_path / "repository"
    other = tmp_path / "elsewhere"
    root.mkdir()
    other.mkdir()
    (root / ".env").write_text(
        "\n".join(
            [
                "DATABASE_URL=postgresql+psycopg://postgres.project:pw@db.ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require",
                f"CREDENTIAL_KEY={Fernet.generate_key().decode()}",
                f"OPS_ACCESS_TOKEN={'o' * 40}",
                "POLL_TMS_KEY=sandbox-key",
                "GROQ_API_KEY=provider-key",
                f"JOB_SECRET={'j' * 40}",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(deploy_azure, "ROOT", root)
    monkeypatch.setattr(deploy_azure, "_SENSITIVE_VALUES", [])
    monkeypatch.chdir(other)

    values = deploy_azure.settings()

    assert len(values["OPS_ACCESS_TOKEN"]) == 40
    assert "ENTRA_TENANT_ID" not in values
    assert "ENTRA_CLIENT_ID" not in values


def test_release_settings_reject_short_ops_token(tmp_path, monkeypatch):
    root = tmp_path / "repository"
    root.mkdir()
    (root / ".env").write_text(
        "\n".join(
            [
                "DATABASE_URL=postgresql+psycopg://postgres.project:pw@db.ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require",
                f"CREDENTIAL_KEY={Fernet.generate_key().decode()}",
                "OPS_ACCESS_TOKEN=too-short",
                "POLL_TMS_KEY=sandbox-key",
                "GROQ_API_KEY=provider-key",
                f"JOB_SECRET={'j' * 40}",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(deploy_azure, "ROOT", root)
    monkeypatch.setattr(deploy_azure, "_SENSITIVE_VALUES", [])

    try:
        deploy_azure.settings()
    except ValueError as error:
        assert "32 characters" in str(error)
    else:
        raise AssertionError("Expected short operator token to be rejected")


def test_azure_manifest_uses_token_login_and_stores_operator_token():
    values = {
        "DATABASE_URL": "database-url",
        "CREDENTIAL_KEY": "credential-key",
        "OPS_ACCESS_TOKEN": "private-ops-token",
        "POLL_TMS_KEY": "poll-key",
        "GROQ_API_KEY": "model-key",
        "JOB_SECRET": "job-secret",
    }

    result = deploy_azure.manifest(
        "centralindia",
        "/subscriptions/test/resourceGroups/test/providers/Microsoft.App/managedEnvironments/test",
        "/subscriptions/test/resourceGroups/test/providers/Microsoft.ManagedIdentity/userAssignedIdentities/test",
        "registry.azurecr.io",
        "tag",
        values,
    )
    configuration = result["properties"]["configuration"]
    container = result["properties"]["template"]["containers"][0]

    assert {"name": "ops-access-token", "value": "private-ops-token"} in configuration["secrets"]
    assert {"name": "AUTH_MODE", "value": "token"} in container["env"]
    assert {"name": "ENTRA_TENANT_ID", "value": "tenant-id"} not in container["env"]


def test_existing_resource_group_is_reused_for_selected_resource_region(monkeypatch):
    calls = []

    def fake_az(*args, output="none"):
        calls.append((args, output))
        return "true" if args[:2] == ("group", "exists") else "centralindia"

    monkeypatch.setattr(deploy_azure, "az", fake_az)

    deploy_azure.ensure_resource_group("westindia")

    assert calls == [
        (("group", "exists", "--name", deploy_azure.GROUP), "tsv"),
        (
            ("group", "show", "--name", deploy_azure.GROUP, "--query", "location"),
            "tsv",
        ),
    ]


def test_existing_registry_and_identity_are_reused(monkeypatch):
    calls = []
    registry = {
        "loginServer": "ndr.azurecr.io",
        "id": "/subscriptions/test/registries/ndr",
    }
    identity = {"principalId": "principal-id"}

    def fake_az(*args, output="none"):
        calls.append((args, output))
        if args[:2] == ("acr", "list") or args[:2] == ("identity", "list"):
            return '["ndr"]' if args[0] == "acr" else '["ndr-image-pull"]'
        if args[:2] == ("acr", "show"):
            return json.dumps(registry)
        if args[:2] == ("identity", "show"):
            return json.dumps(identity)
        return ""

    monkeypatch.setattr(deploy_azure, "az", fake_az)

    assert deploy_azure.ensure_registry("ndr", "indiasouthcentral") == registry
    assert deploy_azure.ensure_identity("ndr-image-pull", "indiasouthcentral") == identity
    assert not any(args[:2] in (("acr", "create"), ("identity", "create")) for args, _ in calls)


def test_arm_diagnostics_are_bounded_and_redact_secrets(monkeypatch):
    monkeypatch.setattr(deploy_azure, "_SENSITIVE_VALUES", ["private-value"])
    response = httpx.Response(
        403,
        json={
            "error": {
                "code": "AuthorizationFailed",
                "message": "Request denied for private-value.",
                "details": [{"code": "PolicyDenied", "message": "Scope unavailable."}],
            }
        },
    )

    message = deploy_azure.arm_error(response)

    assert "HTTP 403" in message
    assert "AuthorizationFailed" in message
    assert "Scope unavailable" in message
    assert "private-value" not in message


def test_image_context_includes_all_docker_source_trees(tmp_path):
    deploy_azure.image_context(tmp_path)

    assert (tmp_path / "Dockerfile").is_file()
    assert (tmp_path / "app" / "desk.py").is_file()
    assert (tmp_path / "migrations" / "versions" / "d2ed99a12ddd_feedback.py").is_file()
    assert (tmp_path / "web" / "src" / "main.tsx").is_file()
    assert not (tmp_path / "web" / "node_modules").exists()
    assert not (tmp_path / "web" / "dist").exists()


def test_release_check_retries_transient_network_failures(monkeypatch):
    attempts = []

    def check(_origin):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectError("temporary failure")

    monkeypatch.setattr(deploy_azure, "release_check", check)
    monkeypatch.setattr(deploy_azure.time, "sleep", lambda _seconds: None)

    deploy_azure.verify_release("https://example.test")

    assert len(attempts) == 2
