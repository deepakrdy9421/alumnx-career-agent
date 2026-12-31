"""Asks the real agent 31 questions and checks the answers against facts in the knowledge base.
26 have an answer in the document. 5 do not, and the agent must say so instead of guessing.
Run from the project folder:  python evals/run.py"""
import asyncio
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from app import agent  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.kb import kb  # noqa: E402
from app.llm import Meter  # noqa: E402

SAYS_UNKNOWN = r"don.t have|do not have|doesn.t (mention|say|list|include|cover)|does not (mention|say|list|include|cover)|no information|not (mentioned|listed|available|covered)|couldn.t find|could not find|can.t (confirm|find)|cannot (confirm|find)|not in "


async def main():
    Base.metadata.create_all(engine)
    await kb.refresh()
    rows, cost = [], 0.0
    for item in json.loads((HERE / "questions.json").read_text("utf-8")):
        meter = Meter()
        try:
            text = (await agent.run(item["q"], [], None, [], meter)).text.replace("’", "'")
        except Exception as e:
            text = f"ERROR {type(e).__name__}"
        patterns = [SAYS_UNKNOWN] if item.get("unknown") else item["all"]
        ok = not text.startswith("ERROR") and all(re.search(p, text, re.I) for p in patterns)
        spent = sum(c["cost_usd"] for c in meter.calls)
        cost += spent
        rows.append({"question": item["q"], "passed": ok, "answer": text, "cost_usd": spent})
        print("PASS" if ok else "FAIL", item["q"], "" if ok else f"\n     {text}")
        await asyncio.sleep(4)  # stay inside free-tier rate limits
    (HERE / "results.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), "utf-8")
    print(f"\n{sum(r['passed'] for r in rows)} of {len(rows)} passed. Total cost ${cost:.4f}. Answers saved in evals/results.json.")
    print("The checks look for key facts only, so read the answers too.")


asyncio.run(main())
