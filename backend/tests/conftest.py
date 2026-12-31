import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
import fakes  # noqa: E402


def _serve(app) -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return port


GEMINI, PORTAL = _serve(fakes.gemini), _serve(fakes.portal.streamable_http_app())
os.environ.update(
    GEMINI_API_KEY="test", RETRY_SECONDS="0", GEMINI_BASE_URL=f"http://127.0.0.1:{GEMINI}", KB_URL=f"http://127.0.0.1:{GEMINI}/kb",
    ALUMNX_MCP_URL=f"http://127.0.0.1:{PORTAL}/mcp", DASHBOARD_PASSWORD="test-pass", MESSAGES_PER_MINUTE="1000",
    DATABASE_URL=f"sqlite:///{tempfile.mkdtemp()}/test.db", NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
