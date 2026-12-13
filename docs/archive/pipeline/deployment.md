# Deployment Guide

This project is configured to run automatically using GitHub Actions. The pipeline executes on a scheduled basis, fetches new app reviews, processes them, generating insights, and commits the updated state back to the repository.

## GitHub Actions Workflow

The automated deployment and execution are managed by the `.github/workflows/weekly-run.yml` workflow file. 

### Triggers
- **Scheduled**: The pipeline runs automatically every Monday at 06:00 UTC (`cron: '0 6 * * 1'`).
- **Manual**: You can trigger the workflow manually at any time using the `workflow_dispatch` event from the GitHub Actions tab.

### Execution Steps
1. **Environment Setup**: Checks out the code and sets up a Python 3.11 environment on `ubuntu-latest`.
2. **Dependencies**: Installs the project requirements defined in `pyproject.toml` (`pip install -e .`).
3. **Environment Variables**: Dynamically creates a `.env` file containing the `GROQ_API_KEY` from GitHub Secrets.
4. **Pipeline Execution**: Runs the main application command (`python cli.py run`).
5. **State Management**: The pipeline updates a local SQLite database (`app_review_insights.db`) to keep track of processed reviews. The workflow automatically commits any changes to this database and pushes them back to the repository so the state is maintained for the next run.
6. **Artifact Upload**: Any Markdown files (`*.md`) generated during the run (like weekly pulse reports) are uploaded as GitHub workflow artifacts with a retention period of 90 days.

## Prerequisites & Configuration

To ensure the GitHub Action runs successfully, you must configure the following in your GitHub repository:

### 1. GitHub Secrets
Navigate to **Settings > Secrets and variables > Actions** in your repository and add the following repository secret:
- `GROQ_API_KEY`: Your API key for Groq to access the LLM models (e.g., `llama-3.3-70b-versatile`).

### 2. Repository Permissions
Since the workflow commits the updated database (`app_review_insights.db`) back to the repository, ensure that GitHub Actions has **Read and write permissions**.
- Go to **Settings > Actions > General > Workflow permissions**.
- Select **Read and write permissions**.
- Ensure that "Allow GitHub Actions to create and approve pull requests" is also checked if you plan to extend this in the future, although basic write permissions are sufficient for direct commits.

### 3. MCP Server Dependency
The pipeline connects to an external Google Workspace MCP Server to perform actions like appending to Google Docs or sending emails. The endpoints for these are configured in `config.yaml` (e.g., `docs_mcp_endpoint`, `gmail_mcp_endpoint`). 
- Make sure the MCP server (currently deployed on Railway) is up and running when the GitHub Action executes.

## Accessing Outputs
After a successful run, you can view the generated reports:
1. Go to the **Actions** tab in your GitHub repository.
2. Click on the latest successful `Weekly App Review Pipeline` run.
3. Scroll down to the **Artifacts** section to download the `weekly-note-<run_id>` containing the Markdown reports.
