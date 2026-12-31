"""All settings come from environment variables. No secret has a default value."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_FDE_TALENT_HUNT_KEY") or "").strip()
# The Talent Hunt key works only through the Alumnx server. Leave this empty for a normal Google key.
GEMINI_BASE_URL = (os.getenv("GEMINI_BASE_URL") or "").strip() or None
ALUMNX_MCP_URL = os.getenv("ALUMNX_MCP_URL", "")
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")

DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{ROOT / 'local.db'}"
if DATABASE_URL.startswith(("postgres://", "postgresql://")):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL.split("://", 1)[1]

# One low-cost model for every step. AGENT_MODEL can be changed on its own if the evals show a need.
AGENT_MODEL = os.getenv("AGENT_MODEL", "gemini-3.1-flash-lite")
LITE_MODEL = os.getenv("LITE_MODEL", "gemini-3.1-flash-lite")
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")

KB_URL = os.getenv(
    "KB_URL",
    "https://docs.google.com/document/d/12lz4L7rbOod86ouZ_ir5pd_uwySbnuw6uUKwNaZcd84/export?format=md",
)
KB_REFRESH_HOURS = float(os.getenv("KB_REFRESH_HOURS", "6"))

MESSAGES_PER_MINUTE = int(os.getenv("MESSAGES_PER_MINUTE", "10"))
DAILY_BUDGET_USD = float(os.getenv("DAILY_BUDGET_USD", "0.25"))
RETRY_SECONDS = float(os.getenv("RETRY_SECONDS", "2"))
MAX_RESUME_MB = 5
HISTORY_MESSAGES = 12
