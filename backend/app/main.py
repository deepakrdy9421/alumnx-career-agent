"""Web API. Also serves the built React app, so the whole product is one link."""
import asyncio
import hashlib
import logging
import secrets
import time
from contextlib import asynccontextmanager

from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from . import agent, analytics, config, resume
from .db import Base, Conversation, Message, Session, Usage, Visitor, engine, now
from .evaluator import evaluate
from .kb import kb
from .llm import LLMUnavailable, Meter
from .store import save_usage, spent_last_24h, usage_summary

logging.basicConfig(level=logging.INFO)
for noisy in ("httpx", "httpx2", "httpcore", "mcp"):  # these log full URLs, and the MCP link is a secret
    logging.getLogger(noisy).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    task = asyncio.create_task(kb.keep_fresh())
    yield
    task.cancel()


app = FastAPI(title="Alumnx AI Career Agent", lifespan=lifespan)


@app.middleware("http")
async def security_headers(request, call_next):
    res = await call_next(request)
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["X-Frame-Options"] = "DENY"
    res.headers["Referrer-Policy"] = "no-referrer"
    return res


# ---------- visitors ----------
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def current_visitor(authorization: str = Header("")) -> Visitor:
    token = authorization.removeprefix("Bearer ").strip()
    with Session() as s:
        v = s.scalar(select(Visitor).where(Visitor.token_hash == _hash(token))) if token else None
    if not v:
        raise HTTPException(401, "Please reload the page.")
    return v


def own_conversation(conversation_id: str, v: Visitor = Depends(current_visitor)) -> Conversation:
    with Session() as s:
        c = s.get(Conversation, conversation_id)
    if not c or c.visitor_id != v.id:
        raise HTTPException(404, "Chat not found.")
    return c


@app.post("/api/visitor")
def create_visitor():
    token = secrets.token_urlsafe(32)
    with Session() as s:
        s.add(Visitor(token_hash=_hash(token)))
        s.commit()
    return {"token": token}


@app.get("/api/me")
def me(v: Visitor = Depends(current_visitor)):
    p = v.resume_profile
    return {"resume": {"headline": p["headline"], "skills": p["skills"]} if p else None}


@app.delete("/api/resume")
def delete_resume(v: Visitor = Depends(current_visitor)):
    with Session() as s:
        s.get(Visitor, v.id).resume_profile = None
        s.commit()
    return {"ok": True}


# ---------- conversations ----------
def message_json(m: Message, usage: dict | None = None) -> dict:
    return {"id": m.id, "role": m.role, "text": m.text, "jobs": m.jobs or [], "sources": m.sources or [],
            "feedback": m.feedback, "created_at": m.created_at.isoformat() + "Z", "usage": usage}


@app.get("/api/conversations")
def list_conversations(v: Visitor = Depends(current_visitor)):
    with Session() as s:
        rows = s.scalars(select(Conversation).where(Conversation.visitor_id == v.id).order_by(Conversation.updated_at.desc()).limit(100))
        return [{"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat() + "Z"} for c in rows]


@app.post("/api/conversations")
def create_conversation(v: Visitor = Depends(current_visitor)):
    with Session() as s:
        c = Conversation(visitor_id=v.id)
        s.add(c)
        s.commit()
        return {"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat() + "Z"}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(c: Conversation = Depends(own_conversation)):
    with Session() as s:
        msgs = s.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.created_at)).all()
        rows = s.scalars(select(Usage).where(Usage.conversation_id == c.id)).all()
    return {"id": c.id, "title": c.title, "usage": usage_summary(rows),
            "messages": [message_json(m, usage_summary([r for r in rows if r.message_id == m.id]) if m.role == "agent" else None) for m in msgs]}


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(c: Conversation = Depends(own_conversation)):
    with Session() as s:
        s.execute(delete(Message).where(Message.conversation_id == c.id))
        s.execute(delete(Conversation).where(Conversation.id == c.id))
        s.commit()
    return {"ok": True}


# ---------- chat ----------
class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


_recent: dict[str, list[float]] = {}


def check_limits(v: Visitor) -> None:
    t = time.time()
    if len(_recent) > 5000:
        _recent.clear()
    recent = [x for x in _recent.get(v.id, []) if t - x < 60]
    if len(recent) >= config.MESSAGES_PER_MINUTE:
        raise HTTPException(429, "You are sending messages very fast. Please wait a minute.")
    _recent[v.id] = recent + [t]
    if spent_last_24h() >= config.DAILY_BUDGET_USD:
        raise HTTPException(503, "The assistant has reached its limit for today. Please come back tomorrow.")


async def answer(c: Conversation, v: Visitor, shown: str, prompt: str, profile: dict | None, meter: Meter, tasks: BackgroundTasks) -> dict:
    started = time.time()
    with Session() as s:
        past = s.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.created_at.desc()).limit(config.HISTORY_MESSAGES)).all()[::-1]
        earlier = s.scalars(select(Conversation.title).where(
            Conversation.visitor_id == v.id, Conversation.id != c.id, Conversation.title != "New chat",
        ).order_by(Conversation.updated_at.desc()).limit(5)).all()
        user_msg = Message(conversation_id=c.id, role="user", text=shown)
        s.add(user_msg)
        row = s.get(Conversation, c.id)
        if row.title == "New chat":
            row.title = shown[:60]
        row.updated_at = now()
        s.commit()
    history = [{"role": m.role, "text": m.text + ("\n(Jobs shown: " + "; ".join(j["title"] for j in m.jobs) + ")" if m.jobs else "")} for m in past]
    failed = False
    try:
        reply = await agent.run(prompt, history, profile, list(earlier), meter)
    except LLMUnavailable as e:
        logging.warning("Agent failed: %s", e)
        failed = True
        reply = agent.Reply("Sorry, I can't answer right now because the AI service is not responding. Please try again in a minute.")
    with Session() as s:
        m = Message(conversation_id=c.id, role="agent", text=reply.text, sources=reply.sources,
                    latency_ms=int((time.time() - started) * 1000),
                    jobs=[{k: j.get(k) for k in ("title", "link", "company", "location", "experience", "fit", "reason", "gap")} for j in reply.jobs])
        s.add(m)
        s.commit()
    save_usage(meter, c.id, m.id)
    if not failed:
        tasks.add_task(evaluate, m.id, c.id, history, shown, reply.text)
    with Session() as s:
        rows = s.scalars(select(Usage).where(Usage.conversation_id == c.id)).all()
        title = s.get(Conversation, c.id).title
    return {"user": message_json(user_msg), "agent": message_json(m, usage_summary([r for r in rows if r.message_id == m.id])),
            "usage": usage_summary(rows), "title": title}


@app.post("/api/conversations/{conversation_id}/messages")
async def send_message(body: NewMessage, tasks: BackgroundTasks, c: Conversation = Depends(own_conversation), v: Visitor = Depends(current_visitor)):
    text = body.text.replace("\x00", "").strip()  # Postgres rejects NUL characters
    if not text:
        raise HTTPException(422, "Please type a message.")
    check_limits(v)
    return await answer(c, v, text, text, v.resume_profile, Meter(), tasks)


@app.post("/api/conversations/{conversation_id}/resume")
async def upload_resume(file: UploadFile, tasks: BackgroundTasks, c: Conversation = Depends(own_conversation), v: Visitor = Depends(current_visitor)):
    data = await file.read(config.MAX_RESUME_MB * 1_000_000 + 1)
    if len(data) > config.MAX_RESUME_MB * 1_000_000:
        raise HTTPException(413, f"Please upload a file smaller than {config.MAX_RESUME_MB} MB.")
    check_limits(v)
    meter = Meter()
    try:
        text = await asyncio.to_thread(resume.extract_text, data)
        profile = await resume.build_profile(text, meter)
    except resume.ResumeError as e:
        save_usage(meter, c.id)
        raise HTTPException(422, str(e))
    except LLMUnavailable:
        save_usage(meter, c.id)
        raise HTTPException(503, "I can't read resumes right now because the AI service is not responding. Please try again in a minute.")
    with Session() as s:
        s.get(Visitor, v.id).resume_profile = profile
        s.commit()
    kind = "PDF" if data.startswith(b"%PDF") else "Word"
    return await answer(c, v, f"Resume uploaded ({kind})", "I have just uploaded my resume. Which jobs on the portal suit me?", profile, meter, tasks)


class Feedback(BaseModel):
    value: Literal["Happy", "Neutral", "Not happy"] | None


@app.post("/api/messages/{message_id}/feedback")
def give_feedback(message_id: str, body: Feedback, v: Visitor = Depends(current_visitor)):
    with Session() as s:
        m = s.get(Message, message_id)
        c = s.get(Conversation, m.conversation_id) if m else None
        if not m or m.role != "agent" or c.visitor_id != v.id:
            raise HTTPException(404, "Message not found.")
        m.feedback = body.value
        s.commit()
    return {"ok": True}


# ---------- dashboard ----------
_failed_logins: list[float] = []


@app.get("/api/analytics")
def get_analytics(days: int = 7, x_dashboard_password: str = Header("")):
    if not config.DASHBOARD_PASSWORD:
        raise HTTPException(503, "Set DASHBOARD_PASSWORD on the server to open the dashboard.")
    t = time.time()
    _failed_logins[:] = [x for x in _failed_logins if t - x < 60]
    if len(_failed_logins) >= 20:
        raise HTTPException(429, "Too many wrong passwords. Please wait a minute.")
    if not secrets.compare_digest(x_dashboard_password.encode(), config.DASHBOARD_PASSWORD.encode()):
        _failed_logins.append(t)
        raise HTTPException(401, "Wrong password.")
    return analytics.dashboard(max(1, min(days, 90)))


@app.get("/api/health")
def health():
    return {"ok": True, "knowledge_base_sections": len(kb.chunks), "meaning_search": kb.vectors is not None,
            "gemini_key_set": bool(config.GEMINI_API_KEY), "jobs_link_set": bool(config.ALUMNX_MCP_URL),
            "chats_saved_permanently": engine.dialect.name == "postgresql"}


# ---------- web app ----------
DIST = config.ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def web_app(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        return FileResponse(DIST / "index.html")
