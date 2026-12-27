import httpx
from cryptography.fernet import Fernet

from scripts import deploy_azure


def test_release_settings_are_root_relative_and_skip_legacy_token(tmp_path, monkeypatch):
    root = tmp_path / "repository"
    other = tmp_path / "elsewhere"
    root.mkdir()
    other.mkdir()
    tenant = "12345678-1234-1234-1234-123456789abc"
    client = "abcdefab-1234-1234-1234-123456789abc"
    (root / ".env").write_text(
        "\n".join(
            [
                "DATABASE_URL=postgresql+psycopg://postgres.project:pw@db.ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require",
                f"CREDENTIAL_KEY={Fernet.generate_key().decode()}",
                "POLL_TMS_KEY=sandbox-key",
                "GROQ_API_KEY=provider-key",
                f"JOB_SECRET={'j' * 40}",
                f"ENTRA_TENANT_ID={tenant}",
                f"ENTRA_CLIENT_ID={client}",
                "OPS_ACCESS_TOKEN=legacy-shared-token",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(deploy_azure, "ROOT", root)
    monkeypatch.setattr(deploy_azure, "_SENSITIVE_VALUES", [])
    monkeypatch.chdir(other)

    values = deploy_azure.settings()

    assert values["ENTRA_TENANT_ID"] == tenant
    assert values["ENTRA_CLIENT_ID"] == client
    assert "OPS_ACCESS_TOKEN" not in values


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
