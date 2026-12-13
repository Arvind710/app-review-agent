"""Quick MCP server connectivity test — no pipeline, no Groq tokens."""
import asyncio
import logging
import os
import sys

from mcp.client.streamable_http import streamablehttp_client
from mcp.client.session import ClientSession
from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()

ENDPOINT = os.environ.get("DOCS_MCP_ENDPOINT")
if not ENDPOINT:
    print("❌ Set DOCS_MCP_ENDPOINT in .env")
    sys.exit(1)

if not ENDPOINT.endswith("/mcp"):
    ENDPOINT += "/mcp"

API_KEY = os.environ.get("MCP_API_KEY")

async def test_connection():
    logger.info(f"Connecting to {ENDPOINT} ...")

    headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else None
    async with streamablehttp_client(ENDPOINT, headers=headers) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            logger.info("✅ Session initialized successfully!")

            # List available tools
            tools = await session.list_tools()
            logger.info(f"✅ Found {len(tools.tools)} tools:")
            for tool in tools.tools:
                logger.info(f"   - {tool.name}: {tool.description[:60] if tool.description else 'No description'}...")

            return True

if __name__ == "__main__":
    try:
        result = asyncio.run(test_connection())
        if result:
            print("\n🎉 MCP server connection successful!")
    except Exception as e:
        print(f"\n❌ Connection failed: {e}")
