import pytest
from pydantic import ValidationError
from app_review_insights.config import Settings

# Common kwargs for all required fields so tests are DRY
_BASE = dict(app_id="test", groq_api_key="test", recipient_email="test@test.com", mcp_api_key="test")

def test_config_validation(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("MCP_API_KEY", raising=False)
    # Should fail if app_id is missing
    with pytest.raises(ValidationError, match="app_id"):
        Settings(_env_file=None, groq_api_key="test", recipient_email="test@test.com", mcp_api_key="test")
        
    # Groq needs its key; Claude (the default) finds credentials itself
    with pytest.raises(ValidationError, match="groq_api_key"):
        Settings(_env_file=None, app_id="test", recipient_email="test@test.com", mcp_api_key="test",
                 llm_provider="groq")
    assert Settings(_env_file=None, app_id="test", recipient_email="test@test.com",
                    mcp_api_key="test").llm_provider == "anthropic"
        
    # Should fail if recipient_email is missing
    with pytest.raises(ValidationError, match="recipient_email"):
        Settings(_env_file=None, app_id="test", groq_api_key="test", mcp_api_key="test")

    # Should fail if mcp_api_key is missing
    with pytest.raises(ValidationError, match="mcp_api_key"):
        Settings(_env_file=None, app_id="test", groq_api_key="test", recipient_email="test@test.com")

def test_config_ranges(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("MCP_API_KEY", raising=False)
    # Window weeks clamped 8-12
    with pytest.raises(ValidationError, match="window_weeks"):
        Settings(_env_file=None, **_BASE, window_weeks=7)
    
    with pytest.raises(ValidationError, match="window_weeks"):
        Settings(_env_file=None, **_BASE, window_weeks=13)
        
    # Should work
    settings = Settings(_env_file=None, **_BASE, window_weeks=10)
    assert settings.window_weeks == 10

