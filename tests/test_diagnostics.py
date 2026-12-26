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
