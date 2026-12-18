import asyncio
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def main() -> None:
    url = os.getenv("FBBP_MCP_HTTP_URL", "http://127.0.0.1:8000/mcp")
    include_answer = os.getenv("FBBP_PROBE_INCLUDE_ANSWER", "false").lower() in {"1", "true", "yes", "on"}
    query = os.getenv("FBBP_PROBE_QUERY", "BRCA1 protein interaction")
    print(f"url={url}", flush=True)
    async with streamablehttp_client(
        url,
        timeout=float(os.getenv("FBBP_MCP_CONNECT_TIMEOUT_SECONDS", "30")),
        sse_read_timeout=float(os.getenv("FBBP_MCP_READ_TIMEOUT_SECONDS", "600")),
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"initialized={init.serverInfo.name} {init.serverInfo.version}", flush=True)
            tools = await session.list_tools()
            names = [tool.name for tool in tools.tools]
            print(f"tools={names}", flush=True)
            result = await session.call_tool(
                "search_knowledge",
                {
                "query": query,
                "top_k": 2,
                "include_answer": include_answer,
                "include_evidence": True,
            },
            )
            print(f"result_is_error={result.isError}", flush=True)
            print(result.content, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
