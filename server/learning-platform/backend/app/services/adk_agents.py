"""ADK Agents HTTP Client.

Thin wrapper over the in-cluster `adk-agents` service (the planner/provocateur/
feedback ADK server + course-material ingest). The platform backend uses it to
forward a professor's per-assignment course archive for indexing; student
workspace pods talk to the service directly (their extension is configured with
its URL), so only the ingest routes are needed here.

Mirrors `app/services/vscode_manager.py` (shared httpx client, lifespan-managed).
"""

import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None


def init_client() -> httpx.AsyncClient:
    """Create the shared httpx client. Called once at startup."""
    global _client
    base = settings.ADK_AGENTS_URL.rstrip("/")
    _client = httpx.AsyncClient(
        base_url=base,
        # Ingestion embeds every PDF page via OpenAI — allow a long read timeout.
        timeout=httpx.Timeout(connect=10.0, read=300.0, write=120.0, pool=10.0),
        # Internal cluster traffic over a private ClusterIP (no public TLS).
        verify=False,  # nosec B501
    )
    logger.info(f"ADK Agents client initialized: {base}")
    return _client


async def close_client() -> None:
    global _client
    if _client:
        await _client.aclose()
        _client = None


def get_client() -> httpx.AsyncClient:
    if _client is None:
        raise RuntimeError("ADK Agents client not initialized")
    return _client


class ADKAgentsError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"adk-agents error {status_code}: {detail}")


def _check_response(resp: httpx.Response) -> dict | list | str:
    if resp.status_code >= 400:
        try:
            body = resp.json()
            detail = body.get("detail", resp.text)
        except Exception:
            detail = resp.text
        raise ADKAgentsError(resp.status_code, detail)
    try:
        return resp.json()
    except Exception:
        return resp.text


async def ingest_course(
    scope: str, archive: bytes, filename: str
) -> dict:
    """POST /ingest/{scope} — upload a course archive and (re)build its index.

    `scope` is the assignment's vm_assignment_id slug. `archive` is a .zip/.tar.gz
    of PDFs (or a single .pdf). Returns ingestion stats (files/chunks).
    """
    client = get_client()
    resp = await client.post(
        f"/ingest/{scope}",
        files={"file": (filename or "course.zip", archive, "application/octet-stream")},
    )
    return _check_response(resp)


async def ingest_status(scope: str) -> dict:
    """GET /ingest/{scope}/status — current index stats for an assignment."""
    client = get_client()
    resp = await client.get(f"/ingest/{scope}/status")
    return _check_response(resp)


async def health_check() -> dict:
    """Check if the adk-agents service is reachable."""
    client = get_client()
    try:
        resp = await client.get("/list-apps")
        return {"status": "ok", "apps": _check_response(resp)}
    except Exception as e:
        return {"status": "unreachable", "error": str(e)}
