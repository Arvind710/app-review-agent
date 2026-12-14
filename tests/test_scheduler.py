import pytest
import yaml
import os
from unittest.mock import patch
from app_review_insights.publish.mcp_http_client import McpHttpClient, McpHttpDocsClient, McpHttpGmailClient
from requests.exceptions import RequestException

def test_github_actions_workflow_valid():
    """Verify the GitHub Actions workflow YAML is valid and configured correctly."""
    workflow_path = os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "weekly-run.yml")
    assert os.path.exists(workflow_path)

    with open(workflow_path, "r") as f:
        content = yaml.safe_load(f)

    assert content["name"] == "Weekly App Review Pulse"
    assert "schedule" in content["on"]
    assert "workflow_dispatch" in content["on"]

    cron_expr = content["on"]["schedule"][0]["cron"]
    # Mondays, hourly from 06:17 to 11:17 UTC: retries in case GitHub drops a scheduled run
    assert cron_expr == "17 6-11 * * 1", f"Expected hourly Monday-morning cron, got {cron_expr}"
    steps = content["jobs"]["run-pipeline"]["steps"]
    names = [st.get("name", "") for st in steps]
    check = names.index("Is this week's pulse still to deliver?")
    for st in steps[check + 1:]:
        if st.get("name") in ("Run pipeline", "Start MCP server (localhost only)", "Commit snapshot"):
            assert st.get("if") == "steps.check.outputs.todo == 'true'", st["name"]

    steps = content["jobs"]["run-pipeline"]["steps"]

    # Dependencies come from uv.lock. An unpinned install pulled MCP SDK 2.x and
    # broke every weekly run from 2026-07 to 2026-12.
    install = next(step for step in steps if step.get("name") == "Install dependencies")
    assert "--frozen" in install["run"]

    # Secrets are injected as step env, never written to disk
    run_step = next(step for step in steps if step.get("name") == "Run pipeline")
    assert run_step["env"]["GROQ_API_KEY"] == "${{ secrets.GROQ_API_KEY }}"
    assert run_step["env"]["MCP_API_KEY"] == "${{ secrets.MCP_API_KEY }}"

    # The MCP server runs on the runner itself, reachable only over localhost
    assert run_step["env"]["DOCS_MCP_ENDPOINT"].startswith("http://127.0.0.1")
    mcp_step = next(step for step in steps if step.get("name") == "Start MCP server (localhost only)")
    assert mcp_step["env"]["GOOGLE_TOKEN_JSON"] == "${{ secrets.GOOGLE_TOKEN_JSON }}"
    assert "ALLOWED_DOCUMENT_IDS" in mcp_step["env"] and "ALLOWED_RECIPIENT_EMAILS" in mcp_step["env"]

def test_docs_client_calls_insert_tool():
    """McpHttpDocsClient.append_doc invokes the docs insert tool with the right args."""
    docs_client = McpHttpDocsClient("https://mock-mcp-server.com", api_key="test-key")

    with patch.object(McpHttpClient, "_call_tool", return_value="doc_123\n") as mock_call:
        result = docs_client.append_doc("doc_123", "Test Content")

    assert result == "doc_123"
    tool_name, arguments = mock_call.call_args[0]
    assert tool_name == "google_docs_insert_top"
    assert arguments == {"document_id": "doc_123", "content": "Test Content", "format": "markdown"}

def test_gmail_client_draft_tool_and_errors():
    """McpHttpGmailClient.create_draft uses the draft tool (never send) and
    propagates connection errors."""
    gmail_client = McpHttpGmailClient("https://mock-mcp-server.com", api_key="test-key")

    with patch.object(McpHttpClient, "_call_tool", return_value="draft_9\n") as mock_call:
        draft_id = gmail_client.create_draft("Subject", "Body", "test@example.com")

    assert draft_id == "draft_9"
    tool_name, arguments = mock_call.call_args[0]
    assert tool_name == "gmail_draft_email"
    assert arguments["to"] == ["test@example.com"]

    with patch.object(McpHttpClient, "_call_tool", side_effect=RequestException("Connection refused")):
        with pytest.raises(RequestException):
            gmail_client.create_draft("Subject", "Body", "test@example.com")
