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
| `GROQ_API_KEY` | Groq LLM API access |
| `MCP_API_KEY` | Bearer token for the Google Workspace MCP server |
| `DOCS_MCP_ENDPOINT` | URL of the MCP server (Docs tools) |
| `GMAIL_MCP_ENDPOINT` | URL of the MCP server (Gmail tools) |
| `RECIPIENT_EMAIL` | Delivery address for weekly pulse emails |
| `GOOGLE_DOC_ID` | Target Google Doc for pulse reports |

**Never commit `.env` or any file containing real credentials.**

## Architecture Security Notes

- The MCP server authenticates requests via Bearer token (`Authorization` header).
- Google OAuth credentials are stored on the MCP server host only — they are never present in this repository.
- The CI/CD pipeline injects secrets via GitHub Secrets at runtime.
- PII scrubbing is applied to review content before storage and summarization.
