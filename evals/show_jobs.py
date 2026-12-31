"""Prints what the jobs portal really sends, and how the app reads it. Never prints your private link.
Run from the project folder:  python evals/show_jobs.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from mcp import Client  # noqa: E402

from app import config, jobs  # noqa: E402


async def main():
    async with Client(config.ALUMNX_MCP_URL, read_timeout_seconds=30) as c:
        for tool, args in [("search_jobs_by_keyword", {"keyword": "python", "topN": 2}),
                           ("search_jobs_by_resume", {"resumeText": "Fresher. Skills: Java, Python, SQL, React, RAG", "topN": 2})]:
            res = await c.call_tool(tool, args)
            print(f"\n===== {tool}: what the portal sends =====")
            print("\n".join(getattr(x, "text", "") for x in res.content)[:1800].replace(config.ALUMNX_MCP_URL, "[private link]"))
            print("----- how the app reads it -----")
            for j in jobs.parse_result(res):
                print({k: v[:80] for k, v in j.items()})


try:
    asyncio.run(main())
except Exception as e:
    print("Could not reach the portal:", type(e).__name__)
