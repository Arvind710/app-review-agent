from typer.testing import CliRunner
from cli import app

runner = CliRunner()

def test_dry_run_smoke(caplog, monkeypatch):
    import logging
    caplog.set_level(logging.INFO)
    # Dummy values for the required settings so config validation passes.
    monkeypatch.setenv("GROQ_API_KEY", "test_key")
    monkeypatch.setenv("MCP_API_KEY", "test_key")
    monkeypatch.setenv("RECIPIENT_EMAIL", "test@example.com")
    
    result = runner.invoke(app, ["run", "--dry-run"])
    assert result.exit_code == 0
    assert "Pipeline execution completed." in caplog.text
