# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in this project, please report it responsibly:

1. **Do NOT open a public GitHub issue.**
2. Open a private report via **Security → Report a vulnerability** on this repository, with:
   - A description of the vulnerability
   - Steps to reproduce
   - Potential impact

I will acknowledge receipt within 48 hours and work to resolve the issue promptly.

## Secrets Management

This project uses environment variables (via `.env`) for all sensitive configuration:

| Secret | Purpose |
|--------|---------|
| `ANTHROPIC_API_KEY` | Claude API access (or `ant auth login` locally) |
| `GROQ_API_KEY` | Only with `llm_provider: groq` |
| `MCP_API_KEY` | Bearer token for the Google Workspace MCP server |
| `DOCS_MCP_ENDPOINT` | URL of the MCP server (Docs tools) |
| `GMAIL_MCP_ENDPOINT` | URL of the MCP server (Gmail tools) |
| `RECIPIENT_EMAIL` | Delivery address for weekly pulse emails |
| `GOOGLE_DOC_ID` | Target Google Doc for pulse reports |

**Never commit `.env` or any file containing real credentials.**

## Architecture Security Notes

- The MCP server authenticates requests via Bearer token (`Authorization` header).
- In the weekly GitHub Action the MCP server runs on the runner for that job only and listens on localhost; it is never reachable from the internet. Its Google OAuth token comes from a GitHub secret and is never in this repository.
- The server's Google scopes are `drive.file` (only Docs the app created) and `gmail.compose` (drafts), with allowlists for the one pulse Doc and the one recipient. It has no send-email tool.
- The working database (with delivery records) is never committed; the public `data/dashboard_snapshot.db` drops delivery records, the recipient and the Doc ID, and the snapshot script refuses to write if any email address remains.
- PII scrubbing is applied to review content before storage and summarization.
