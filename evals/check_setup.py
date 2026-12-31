"""Checks the real services one by one. It never prints your key or your private link.
Run from the project folder:  python evals/check_setup.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))
from mcp import Client  # noqa: E402

from app import config, jobs  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.kb import kb  # noqa: E402
from app.llm import Meter, generate_json  # noqa: E402


async def step(name, run):
    try:
        print(f"OK    {name}: {await run()}")
        return True
    except Exception as e:
        reason = f"HTTP {e.code}" if hasattr(e, "code") else type(e).__name__
        if isinstance(e, jobs.JobsUnavailable) or "GEMINI_API_KEY" in str(e):
            reason = str(e)
        print(f"FAIL  {name}: {reason}")
        return False


async def gemini():
    out = await generate_json("evaluation", "Say yes", {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}, Meter(), "Set ok to true.")
    return f"{config.LITE_MODEL} replied {out}"


async def agent_model():
    from google.genai import types
    from app.llm import client
    await client().aio.models.generate_content(model=config.AGENT_MODEL, contents="Hi", config=types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(thinking_level="LOW")))
    return f"{config.AGENT_MODEL} replied"


async def knowledge():
    await kb.refresh()
    if kb.vectors is None:
        raise RuntimeError("embeddings failed")
    hits = await kb.search("What is the fee for the Accelerator?", Meter(), 1)
    return f"{len(kb.chunks)} sections, best match for a fee question: {hits[0]['title']}"


async def portal_tools():
    if not config.ALUMNX_MCP_URL:
        raise jobs.JobsUnavailable("ALUMNX_MCP_URL is not set")
    async with Client(config.ALUMNX_MCP_URL, read_timeout_seconds=30) as c:
        tools = (await c.list_tools()).tools
    return "; ".join(f"{t.name}({', '.join(t.input_schema.get('properties', {}))})" for t in tools)


async def keyword():
    found = await jobs.search_keyword("python")
    return f"{len(found)} jobs, for example: {found[0]['title']} {found[0]['link']}" if found else "0 jobs. If the portal does show Python jobs, the result format needs a look."


async def by_resume():
    skills = ["Java", "Spring Boot", "Python", "SQL", "React"]
    found = await jobs.call_tool([("search_jobs_by_resume", "Software developer, fresher. Skills: " + ", ".join(skills), skills)])
    return f"{len(found)} jobs"


async def main():
    Base.metadata.create_all(engine)
    results = [await step(n, f) for n, f in [
        ("Gemini lite model", gemini), ("Gemini agent model", agent_model), ("Knowledge base", knowledge),
        ("Jobs portal tools", portal_tools), ("Keyword search", keyword), ("Resume search", by_resume)]]
    print("\nEverything is ready." if all(results) else "\nFix the FAIL lines, then run this again.")


asyncio.run(main())
