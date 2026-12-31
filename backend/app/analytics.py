"""Numbers for the dashboard."""
from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import select

from .db import Conversation, Message, Session, Usage, now
from .evaluator import SENTIMENTS
from .resume import remove_contacts

IST = timedelta(hours=5, minutes=30)


def dashboard(days: int) -> dict:
    since = now() - timedelta(days=days)
    with Session() as s:
        msgs = s.scalars(select(Message).where(Message.created_at > since).order_by(Message.created_at)).all()
        usage = s.scalars(select(Usage).where(Usage.created_at > since)).all()
        convs = {c.id: c for c in s.scalars(select(Conversation).where(Conversation.updated_at > since))}
    replies = [m for m in msgs if m.role == "agent"]
    human = Counter(m.feedback for m in replies if m.feedback)
    # The AI estimate only fills the gap: replies the user did not rate.
    ai = Counter(m.ai_sentiment for m in replies if not m.feedback and m.ai_sentiment)
    topics = Counter(m.ai_topic for m in replies if m.ai_topic)

    unanswered, last_question = [], {}
    for m in msgs:
        if m.role == "user":
            last_question[m.conversation_id] = m.text
        elif m.ai_answered is False:
            unanswered.append({"question": remove_contacts(last_question.get(m.conversation_id, ""))[:200], "topic": m.ai_topic, "at": m.created_at.isoformat() + "Z"})

    stages: dict[str, dict] = {}
    per_day: dict[str, dict] = {}
    today = (now() + IST).date()
    for i in range(min(days, 30) - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        per_day[d] = {"day": d, "cost_usd": 0.0, "questions": 0}
    by_conv: dict[str, dict] = defaultdict(lambda: {"tokens": 0, "cost_usd": 0.0})
    for u in usage:
        st = stages.setdefault(u.stage, {"stage": u.stage, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0})
        st["input_tokens"] += u.input_tokens
        st["output_tokens"] += u.output_tokens
        st["cost_usd"] += u.cost_usd
        st["calls"] += 1
        d = (u.created_at + IST).date().isoformat()
        if d in per_day:
            per_day[d]["cost_usd"] += u.cost_usd
        if u.conversation_id:
            by_conv[u.conversation_id]["tokens"] += u.input_tokens + u.output_tokens
            by_conv[u.conversation_id]["cost_usd"] += u.cost_usd
    for m in replies:
        d = (m.created_at + IST).date().isoformat()
        if d in per_day:
            per_day[d]["questions"] += 1

    grouped = defaultdict(list)
    for m in replies:
        grouped[m.conversation_id].append(m)
    conversations = []
    for cid, ms in grouped.items():
        fb = Counter(m.feedback for m in ms if m.feedback)
        est = Counter(m.ai_sentiment for m in ms if not m.feedback and m.ai_sentiment)
        conversations.append({
            "id": cid[:6], "title": remove_contacts(convs[cid].title) if cid in convs else "Chat", "questions": len(ms),
            "last_at": ms[-1].created_at.isoformat() + "Z", **by_conv[cid],
            "human": {k: fb[k] for k in SENTIMENTS if fb[k]}, "ai": {k: est[k] for k in SENTIMENTS if est[k]},
        })
    conversations.sort(key=lambda c: c["last_at"], reverse=True)

    cost = sum(u.cost_usd for u in usage)
    chat_cost = sum(u.cost_usd for u in usage if u.conversation_id)
    times = sorted(m.latency_ms for m in replies if m.latency_ms)
    judged = [m for m in replies if m.ai_answered is not None]
    return {
        "totals": {
            "conversations": len(grouped), "questions": len(replies),
            "input_tokens": sum(u.input_tokens for u in usage), "output_tokens": sum(u.output_tokens for u in usage),
            "cost_usd": cost, "cost_per_question": chat_cost / len(replies) if replies else None,
            "cost_per_conversation": chat_cost / len(grouped) if grouped else None,
            "satisfaction": human["Happy"] / sum(human.values()) if human else None, "rated": sum(human.values()),
            "answered_rate": sum(m.ai_answered for m in judged) / len(judged) if judged else None,
            "median_seconds": times[len(times) // 2] / 1000 if times else None,
        },
        "human_feedback": {k: human[k] for k in SENTIMENTS}, "ai_sentiment": {k: ai[k] for k in SENTIMENTS},
        "topics": [{"topic": t, "count": n} for t, n in topics.most_common()],
        "stages": sorted(stages.values(), key=lambda x: -x["cost_usd"]),
        "per_day": list(per_day.values()), "unanswered": unanswered[::-1][:15], "chats": conversations[:50],
    }
