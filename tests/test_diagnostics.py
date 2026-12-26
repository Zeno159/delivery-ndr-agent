import pytest

from app import diagnose, extract
from app.sandbox import SetupError, rejection, shipment_number


def test_shipment_prompt_and_protection(monkeypatch):
    assert shipment_number(None) is None
    monkeypatch.setattr("builtins.input", lambda prompt: " TMS123 ")
    assert shipment_number("") == "TMS123"
    for invalid in ("YOUR_AWB", "PRINTED_AWB", "DL-1172", " ", "../awb"):
        with pytest.raises(SetupError):
            shipment_number(invalid)
    assert "404" in rejection(404) and "POLL_TMS_KEY" in rejection(401)


async def test_provider_probe_guards_and_mismatch(monkeypatch, capsys):
    monkeypatch.setenv("MODEL_ENABLED", "true")
    monkeypatch.setenv("GROQ_API_KEY", "private-credential")
    monkeypatch.setenv("GEMINI_API_KEY", "private-credential")
    monkeypatch.delenv("ALLOW_GEMINI_MASKED", raising=False)
    calls = []

    async def fake(provider, payload):
        calls.append(provider)
        assert "i prefer cashless delivery" in payload
        if provider == "large":
            raise RuntimeError("private-credential")
        return extract.Extraction(
            intent="prepaid" if provider == "small" else "slot",
            language="en",
            offset=None,
            slot=None,
            ambiguous=False,
        )

    monkeypatch.setattr(extract, "call", fake)
    assert not await diagnose.run("gemini")
    assert not calls
    monkeypatch.setenv("ALLOW_GEMINI_MASKED", "true")
    assert not await diagnose.run("models")
    assert calls == ["small", "large", "gemini"]
    report = capsys.readouterr().out
    assert "private-credential" not in report
    assert "groq PASS" in report and "groq-large FAIL" in report and "gemini MISMATCH" in report


async def test_compare_does_not_switch_config(monkeypatch, capsys):
    import os

    seen = []

    async def record(url):
        seen.append(url)

    monkeypatch.setenv("DATABASE_URL", "original")
    monkeypatch.setattr(diagnose.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(diagnose, "latency", record)
    monkeypatch.setattr(diagnose, "getpass", lambda _: "postgresql://private")
    assert await diagnose.run("db-compare")
    assert seen == ["postgresql+psycopg://private"]
    assert os.environ["DATABASE_URL"] == "original"
    assert "private" not in capsys.readouterr().out


def test_gemini_failure_reasons_are_safe():
    from google.genai.errors import ClientError

    for msg, reason, expected in [
        ("bad private-key", "API_KEY_INVALID", "invalid or expired"),
        ("blocked private-key", "API_KEY_SERVICE_BLOCKED", "restrictions"),
        ("response_json_schema private-key", "", "gemini-basic"),
    ]:
        exc = ClientError(400, {"error": {"message": msg, "details": [{"reason": reason}]}})
        hint = diagnose.issue(exc)
        assert expected in hint and "private-key" not in hint
    fields = extract.gemini_schema()["properties"]
    assert fields["offset"]["maximum"] == 3 and fields["slot"]["type"] == ["string", "null"]


async def test_gemini_basic_uses_no_customer_data(monkeypatch, capsys):
    monkeypatch.setenv("MODEL_ENABLED", "true")
    monkeypatch.setenv("ALLOW_GEMINI_MASKED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")

    async def fake(payload, *, basic):
        assert basic and payload == "Reply with the word OK."
        return "private-output"

    monkeypatch.setattr(extract, "gemini_request", fake)
    assert await diagnose.run("gemini-basic")
    out = capsys.readouterr().out
    assert "PASS" in out and "private-output" not in out


async def test_creation_recovery_and_read_only_tools(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import httpx
    from cryptography.fernet import Fernet

    from app import sandbox
    from app.tms import Unavailable

    monkeypatch.setattr(sandbox, "ROOT", tmp_path)
    key = Fernet.generate_key().decode()
    (tmp_path / ".env").write_text(
        f"CREDENTIAL_KEY={key}\nDATABASE_URL=unused\nPOLL_TMS_KEY=test-dedicated\nOPS_ACCESS_TOKEN={'x' * 40}\n"
    )
    posts = []
    calls = []

    class Engine:
        async def dispose(self):
            pass

    class Client:
        tenant = "test"

        async def request(self, path, key, body):
            posts.append(key)
            if len(posts) == 1:
                raise Unavailable(reason="HTTP 500")
            return {"awb": "SYNTHETIC"}

        async def page(self, page):
            calls.append(page)
            return [
                {
                    "awb": "SYNTHETIC",
                    "customer": {"phone": "private"},
                    "reason_code": "ADDRESS_ISSUE",
                }
            ], None

    async def register(*args):
        return Client()

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        sandbox.httpx, "AsyncClient", lambda **kwargs: real_client(trust_env=False, **kwargs)
    )
    monkeypatch.setattr(sandbox, "connect", lambda url: (Engine(), None))
    monkeypatch.setattr(sandbox.TMS, "register", register)
    args = SimpleNamespace(
        check=None,
        trace=None,
        recent=False,
        open_page=None,
        request_id=None,
        reason="ADDRESS_ISSUE",
        language="en",
    )
    with pytest.raises(Unavailable):
        await sandbox.run(args)
    request_id = capsys.readouterr().out.split()[-1]
    args.open_page = 1
    await sandbox.run(args)
    listing = capsys.readouterr().out
    assert "private" not in listing and "SYNTHETIC" in listing
    assert len(posts) == 1 and calls == [1]
    args.open_page = None
    args.request_id = request_id
    await sandbox.run(args)
    assert len(posts) == 2 and posts[0] == posts[1]
