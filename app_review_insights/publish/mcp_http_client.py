import json
import logging
import asyncio

from mcp.client.streamable_http import streamablehttp_client
from mcp.client.session import ClientSession

logger = logging.getLogger(__name__)

class McpHttpClient:
    def __init__(self, endpoint: str, api_key: str):
        # Streamable HTTP connects to the /mcp route
        self.endpoint = endpoint.rstrip('/')
        self.api_key = api_key
        if not self.endpoint.endswith('/mcp'):
            self.endpoint = f"{self.endpoint}/mcp"
            
    async def _call_tool_async(self, tool_name: str, arguments: dict) -> str:
        logger.debug(f"Connecting to Streamable HTTP endpoint: {self.endpoint}")
        try:
            headers = {"Authorization": f"Bearer {self.api_key}"}
            async with streamablehttp_client(self.endpoint, headers=headers) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    
                    logger.debug(f"Calling tool {tool_name} via Streamable HTTP...")
                    result = await session.call_tool(tool_name, arguments)
                    
                    if hasattr(result, 'isError') and result.isError:
                        raise RuntimeError(f"MCP Tool Error: {result}")
                        
                    # Extract the first TextContent block from the result
                    if hasattr(result, 'content') and result.content and len(result.content) > 0:
                        first_content = result.content[0]
                        if hasattr(first_content, 'text'):
                            return first_content.text
                        elif isinstance(first_content, dict) and 'text' in first_content:
                            return first_content['text']
                        return str(first_content)
                    return ""
        except Exception as e:
            logger.error(f"Failed to connect or call tool on MCP server at {self.endpoint}: {e}")
            raise

    def _call_tool(self, tool_name: str, arguments: dict) -> str:
        """Synchronous wrapper around the async SSE client."""
        return asyncio.run(self._call_tool_async(tool_name, arguments))


class McpHttpDocsClient:
    def __init__(self, endpoint: str, api_key: str):
        self.client = McpHttpClient(endpoint, api_key)

    def append_doc(self, document_id: str, content: str) -> str:
        logger.info(f"Calling MCP to insert to top of doc: {document_id}")
        result_text = self.client._call_tool("google_docs_insert_top", {"document_id": document_id, "content": content, "format": "markdown"})
        return result_text.strip()

    def replace_section(self, document_id: str, heading: str, content: str) -> str:
        logger.info(f"Calling MCP to replace section {heading!r} in doc: {document_id}")
        try:
            result_text = self.client._call_tool("google_docs_replace_section", {
                "document_id": document_id, "heading": heading, "content": content, "format": "markdown"})
        except Exception as e:
            if "Section not found" in str(e):
                raise LookupError(str(e)) from e
            raise
        if "Section not found" in result_text:
            raise LookupError(result_text)
        return result_text.strip()


def draft_id_of(reply: str) -> str:
    """The draft id from the server's reply, which is JSON like
    {"draft_id": "r-123", "message": "..."}; a plain id is returned as is."""
    text = (reply or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict) and data.get("draft_id"):
        return str(data["draft_id"])
    return text


class McpHttpGmailClient:
    def __init__(self, endpoint: str, api_key: str):
        self.client = McpHttpClient(endpoint, api_key)

    def create_draft(self, subject: str, body: str, to: str) -> str:
        logger.info(f"Calling MCP to create Gmail draft to {to}")
        # The MCP expects `to` to be a list of strings
        result_text = self.client._call_tool("gmail_draft_email", {"subject": subject, "body": body, "to": [to]})
        return draft_id_of(result_text)

    def update_draft(self, draft_id: str, subject: str, body: str, to: str) -> None:
        """Refresh this week's draft. If the MCP server has no update tool,
        fall back to creating a fresh draft (draft-only either way — C-10)."""
        draft_id = draft_id_of(draft_id)  # ids saved before the fix are the server's whole reply
        logger.info(f"Calling MCP to update Gmail draft {draft_id}")
        try:
            self.client._call_tool(
                "gmail_update_draft",
                {"draft_id": draft_id, "subject": subject, "body": body, "to": [to]},
            )
        except Exception as e:
            logger.warning(f"gmail_update_draft unavailable ({e}); creating a new draft instead.")
            self.create_draft(subject, body, to)

