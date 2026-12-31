"""Small database helpers shared by the other modules."""
from datetime import timedelta

from sqlalchemy import func, select

from .db import Session, Usage, now
from .llm import Meter


def save_usage(meter: Meter, conversation_id: str | None = None, message_id: str | None = None) -> None:
    if not meter.calls:
        return
    with Session() as s:
        s.add_all(Usage(conversation_id=conversation_id, message_id=message_id, **c) for c in meter.calls)
        s.commit()


def spent_last_24h() -> float:
    with Session() as s:
        return s.scalar(select(func.sum(Usage.cost_usd)).where(Usage.created_at > now() - timedelta(days=1))) or 0.0


def usage_summary(rows: list[Usage]) -> dict:
    stages: dict[str, dict] = {}
    for r in rows:
        st = stages.setdefault(r.stage, {"stage": r.stage, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        st["input_tokens"] += r.input_tokens
        st["output_tokens"] += r.output_tokens
        st["cost_usd"] += r.cost_usd
    vals = list(stages.values())
    return {
        "input_tokens": sum(v["input_tokens"] for v in vals),
        "output_tokens": sum(v["output_tokens"] for v in vals),
        "cost_usd": sum(v["cost_usd"] for v in vals),
        "stages": vals,
    }
