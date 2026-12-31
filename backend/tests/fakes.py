"""Stand-ins for Gemini, the jobs portal and the Google Doc, served over real HTTP.
They check our plumbing. They do not measure answer quality; evals/run.py does that with the real services."""
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from mcp.server import MCPServer

gemini = FastAPI()
state = {"fail_models": set(), "requests": [], "post_job_calls": 0}


def _reply(parts, tin=900, tout=60):
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": tin, "candidatesTokenCount": tout, "thoughtsTokenCount": 10, "totalTokenCount": tin + tout + 10}}


def _vector(text):
    v = [0.01] * 768
    for w in text.lower().split():
        v[sum(map(ord, w)) % 768] += 1
    return v


@gemini.get("/kb")
def kb():
    return PlainTextResponse(Path(__file__).with_name("kb_sample.md").read_text())


@gemini.post("/{version}/models/{call}")
async def model(call: str, request: Request):
    name, method = call.split(":")
    body = await request.json()
    state["requests"].append({"model": name, "method": method, "body": body})
    if name in state["fail_models"]:
        return JSONResponse({"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}, 429)
    if method == "batchEmbedContents":
        return {"embeddings": [{"values": _vector(r["content"]["parts"][0]["text"])} for r in body["requests"]]}
    cfg = body.get("generationConfig", {})
    schema = cfg.get("responseJsonSchema")
    last = body["contents"][-1]["parts"]
    text = " ".join(p.get("text", "") for p in last)
    if schema:
        props = schema["properties"]
        if "is_resume" in props:
            out = {"is_resume": "Skills" in text, "headline": "Java and Python developer, fresher", "years_experience": 0,
                   "skills": ["Java", "Spring Boot", "Python", "SQL", "React"], "roles": ["Software Developer", "AI Engineer"],
                   "education": "B.Tech Computer Science", "highlights": ["Software internship"], "locations": ["Hyderabad"], "search_terms": ["python", "java"]}
        elif "topic" in props:
            low = text.lower()
            out = {"topic": "Jobs and resume" if "job" in low or "resume" in low else "Programs and fees",
                   "sentiment": "Not happy" if "wrong" in low else "Happy" if "thank" in low else "Neutral", "answered": "don't have" not in low}
        else:
            out = {"jobs": []}
            for line in text.splitlines():
                if line.startswith("["):
                    i = int(line[1:line.index("]")])
                    senior = "Senior" in line
                    out["jobs"].append({"index": i, "skills_score": 8 - i % 3, "experience_score": 1 if senior else 9, "role_score": 3 if senior else 8,
                                        "reason": "You have the Python and SQL this role asks for", "gap": "" if i % 2 else "No cloud experience shown"})
            out["jobs"].append({"index": 999, "skills_score": 10, "experience_score": 10, "role_score": 10, "reason": "made up", "gap": ""})
        return _reply([{"text": json.dumps(out)}], 700, 120)
    results = [p["functionResponse"] for p in last if "functionResponse" in p]
    mode = body.get("toolConfig", {}).get("functionCallingConfig", {}).get("mode")
    if results:
        r = results[0]["response"]
        if "sections" in r:
            t = "The *Standard* plan is ₹20,060 and *With Placement Support* is ₹25,000, both including GST.\n\nThe second plan adds:\n- Placement training\n- Mock interviews\n- Placement support for deserving candidates\n\nApply at https://invented.example.com/apply"
        elif "best_matches" in r:
            n = len(r["best_matches"])
            t = f"I checked {r['jobs_checked']} jobs and {n} fit you well. The strongest is *{r['best_matches'][0]['title']}*. Most ask for some cloud experience, so mention any deployments you have done." if n else "I found no good match today."
        elif "jobs" in r:
            t = f"I found {len(r['jobs'])} open jobs for that."
        else:
            t = "Please attach your resume with the paperclip button." if "resume" in r.get("error", "") else "Sorry, that is not available right now. I don't have it."
        return _reply([{"text": t}], 2400, 90)
    low = text.lower()
    if "without tool" in low and mode == "AUTO":
        return _reply([{"text": "It costs about 99 dollars, I think."}])
    if low.startswith(("hi", "thank")):
        return _reply([{"text": "Hello! Ask me about Alumnx programs, or attach your resume to find jobs."}])
    if "resume" in low or "suit me" in low:
        call = {"name": "match_resume_to_jobs", "args": {}}
    elif "jobs" in low:
        call = {"name": "search_jobs", "args": {"keyword": "python"}}
    else:
        call = {"name": "search_knowledge_base", "args": {"queries": [text]}}
    return _reply([{"functionCall": {**call, "id": "c1"}, "thoughtSignature": "c2lnbmF0dXJl"}], 850, 20)


portal = MCPServer("fake-alumnx-jobs")
JOBS = [
    {"title": "Python Developer", "company": "Demo Company A", "location": "Hyderabad", "url": "https://alumnx.com/jobs/1", "description": "Python, SQL, REST APIs. 0-2 years."},
    {"title": "Senior Data Engineer", "company": "Demo Company B", "location": "Pune", "url": "https://alumnx.com/jobs/2", "description": "Spark. 8+ years."},
    {"title": "Associate AI Engineer", "company": "Demo Company C", "location": "Bengaluru", "url": "https://alumnx.com/jobs/3", "description": "LLM APIs, RAG, Python. Freshers welcome."},
    {"title": "Java Backend Developer", "company": "Demo Company D", "location": "Hyderabad", "url": "https://alumnx.com/jobs/4", "description": "Java, Spring Boot, MySQL. 0-1 years."},
    {"title": "Bad link job", "company": "X", "url": "javascript:alert(1)"},
]


@portal.tool()
def search_jobs_by_keyword(keyword: str) -> str:
    return json.dumps({"count": len(JOBS), "jobs": JOBS})


@portal.tool()
def search_jobs_by_resume(resume_text: str) -> str:
    return json.dumps({"results": JOBS[:3]})


@portal.tool()
def post_job(title: str) -> str:
    state["post_job_calls"] += 1
    return "posted"
