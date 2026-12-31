"""One place for every Gemini call, so tokens and cost are always recorded."""
import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from google import genai
from google.genai import errors, types

from . import config

log = logging.getLogger("llm")

# USD per 1M tokens (input, output), standard paid tier.
# Source: https://ai.google.dev/gemini-api/docs/pricing, checked 30 Dec 2026.
PRICES = {
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3.6-flash": (1.50, 7.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-embedding-001": (0.15, 0.0),
    "gemini-embedding-2": (0.20, 0.0),
}
# Introductory price that ends on 31 Dec 2026.
PROMO_END = date(2026, 12, 31)
PROMO_PRICES = {"gemini-3.8-flash": (0.75, 3.75), "gemini-3.6-flash": (0.75, 3.75)}


def cost_usd(model: str, tokens_in: int, tokens_out: int, on: date | None = None) -> float:
    on = on or datetime.now(timezone.utc).date()
    table = PROMO_PRICES if on <= PROMO_END and model in PROMO_PRICES else PRICES
    if model not in table:
        log.warning("No price for %s; add it to PRICES. Using the most expensive known price.", model)
        price_in, price_out = max(PRICES.values())
    else:
        price_in, price_out = table[model]
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


@dataclass
class Meter:
    """Collects the usage of every model call made for one message."""
    calls: list[dict] = field(default_factory=list)

    def add(self, stage: str, model: str, tokens_in: int, tokens_out: int) -> None:
        self.calls.append({
            "stage": stage, "model": model, "input_tokens": tokens_in,
            "output_tokens": tokens_out, "cost_usd": cost_usd(model, tokens_in, tokens_out),
        })


class LLMUnavailable(Exception):
    pass


_client: genai.Client | None = None


def client() -> genai.Client:
    global _client
    if not config.GEMINI_API_KEY:
        raise LLMUnavailable("GEMINI_API_KEY is not set")
    if _client is None:
        _client = genai.Client(
            api_key=config.GEMINI_API_KEY,
            http_options=types.HttpOptions(base_url=config.GEMINI_BASE_URL, timeout=45_000),
        )
    return _client


async def generate(stage: str, contents, cfg: types.GenerateContentConfig, meter: Meter, model: str):
    """Call Gemini. If it is busy or over quota, wait and try twice more with the lite model."""
    models = [model, config.LITE_MODEL, config.LITE_MODEL]
    last: Exception | None = None
    for attempt, name in enumerate(models):
        if attempt:
            await asyncio.sleep(config.RETRY_SECONDS * 3 ** (attempt - 1))  # 2s, then 6s
        try:
            res = await client().aio.models.generate_content(model=name, contents=contents, config=cfg)
        except errors.APIError as e:
            last = e
            log.warning("%s failed on %s with status %s", stage, name, e.code)
            if e.code in (429, 500, 502, 503, 504):
                continue
            break
        except LLMUnavailable:
            raise
        except Exception as e:  # network errors and timeouts
            last = e
            log.warning("%s failed on %s: %s", stage, name, type(e).__name__)
            continue
        u = res.usage_metadata
        if u:
            # Thinking tokens are billed as output tokens.
            meter.add(stage, name, (u.prompt_token_count or 0) + (u.tool_use_prompt_token_count or 0),
                      (u.candidates_token_count or 0) + (u.thoughts_token_count or 0))
        return res
    raise LLMUnavailable(f"{stage} failed") from last


async def generate_json(stage: str, prompt: str, schema: dict, meter: Meter, system: str) -> dict:
    """Ask the lite model for JSON that matches a schema."""
    res = await generate(stage, prompt, types.GenerateContentConfig(
        system_instruction=system, temperature=0,
        response_mime_type="application/json", response_json_schema=schema,
    ), meter, config.LITE_MODEL)
    try:
        return json.loads(res.text or "")
    except ValueError as e:
        raise LLMUnavailable(f"{stage} returned invalid JSON") from e


async def embed(texts: list[str], task: str, meter: Meter, stage: str) -> list[list[float]]:
    out: list[list[float]] = []
    try:
        for i in range(0, len(texts), 50):
            batch = texts[i:i + 50]
            res = await client().aio.models.embed_content(
                model=config.EMBED_MODEL, contents=batch,
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=768))
            out += [e.values for e in res.embeddings]
            u = getattr(res, "usage_metadata", None)
            # Some embedding responses carry no token count; about 4 characters make one token.
            tokens = getattr(u, "prompt_token_count", None) or sum(len(t) for t in batch) // 4
            meter.add(stage, config.EMBED_MODEL, tokens, 0)
    except LLMUnavailable:
        raise
    except Exception as e:
        raise LLMUnavailable("embedding failed") from e
    if len(out) != len(texts):
        raise LLMUnavailable("embedding count mismatch")
    return out
