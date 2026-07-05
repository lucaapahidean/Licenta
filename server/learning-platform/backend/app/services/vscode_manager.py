"""
VS Code Manager HTTP Client

Wraps every vscode-manager REST endpoint. The platform backend calls these
instead of touching Kubernetes directly.

The vscode-manager routes live under /api/* (matching client.py's DEFAULT_API_URL).
The base_url includes /api so all path strings here match client.py exactly.
"""

import logging
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None


def init_client() -> httpx.AsyncClient:
    """Create the shared httpx client. Called once at startup."""
    global _client
    base = settings.VSCODE_MANAGER_URL.rstrip("/")
    _client = httpx.AsyncClient(
        base_url=base,
        timeout=httpx.Timeout(connect=10.0, read=120.0, write=60.0, pool=10.0),
        # Internal cluster traffic over a private ClusterIP (no public TLS).
        verify=False,  # nosec B501
    )
    logger.info(f"VS Code Manager client initialized: {base}")
    return _client


async def close_client() -> None:
    global _client
    if _client:
        await _client.aclose()
        _client = None


def get_client() -> httpx.AsyncClient:
    if _client is None:
        raise RuntimeError("VS Code Manager client not initialized")
    return _client


class VSCodeManagerError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"vscode-manager error {status_code}: {detail}")


def _check_response(resp: httpx.Response) -> dict | list | str:
    if resp.status_code >= 400:
        try:
            body = resp.json()
            detail = body.get("detail", resp.text)
        except Exception:
            detail = resp.text
        raise VSCodeManagerError(resp.status_code, detail)
    try:
        return resp.json()
    except Exception:
        return resp.text


# ═══════════════════════════════════════════════════════════════
#  Workspace Images  (ws-*)
# ═══════════════════════════════════════════════════════════════

async def build_image(workspace_tar: bytes, image_name: str) -> dict:
    """POST /images/build — Build a devcontainer image."""
    client = get_client()
    resp = await client.post(
        "/images/build",
        files={"workspace": ("workspace.tar.gz", workspace_tar, "application/gzip")},
        data={"image_name": image_name},
    )
    return _check_response(resp)


async def list_images() -> list[dict]:
    """GET /images — List all workspace images."""
    client = get_client()
    resp = await client.get("/images")
    return _check_response(resp)


async def get_image_info(image_name: str) -> dict:
    """GET /images/{name} — Get image details."""
    client = get_client()
    resp = await client.get(f"/images/{image_name}")
    return _check_response(resp)


async def delete_image(image_name: str) -> dict:
    """DELETE /images/{name} — Delete a workspace image."""
    client = get_client()
    resp = await client.delete(f"/images/{image_name}")
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  Build Jobs  (build tracking)
# ═══════════════════════════════════════════════════════════════

async def list_builds() -> list[dict]:
    """GET /builds — List all devcontainer build jobs with status."""
    client = get_client()
    resp = await client.get("/builds")
    return _check_response(resp)


async def get_build_logs(job_name: str, lines: int = 100) -> dict:
    """GET /builds/{job_name}/logs — Get build job logs."""
    client = get_client()
    resp = await client.get(f"/builds/{job_name}/logs", params={"lines": lines})
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  Instances  (inst-*)
# ═══════════════════════════════════════════════════════════════

async def create_instance(
    user_id: str, image_name: str, storage_size: str = "2Gi",
    assignment_id: str | None = None,
    internet_allowed: bool = True,
    shared_dir: bool = True,
    ai_tutor: bool = False,
    course_scope: str | None = None,
) -> dict:
    """POST /instances — Launch a VS Code Server instance.

    `ai_tutor` installs + configures the `ai-learning` tutor extension in the
    pod at launch; `course_scope` (the vm_assignment_id slug) scopes its
    course-material RAG queries to this assignment.
    """
    client = get_client()
    data = {
        "user_id": user_id,
        "image_name": image_name,
        "storage_size": storage_size,
        "internet_allowed": "true" if internet_allowed else "false",
        "shared_dir": "true" if shared_dir else "false",
        "ai_tutor": "true" if ai_tutor else "false",
    }
    if assignment_id:
        data["assignment_id"] = assignment_id
    if course_scope:
        data["course_scope"] = course_scope
    resp = await client.post("/instances", data=data)
    return _check_response(resp)


async def list_instances(
    user_id: str | None = None,
    assignment_id: str | None = None,
) -> list[dict]:
    """GET /instances — List running instances."""
    client = get_client()
    params = {}
    if user_id:
        params["user_id"] = user_id
    if assignment_id:
        params["assignment_id"] = assignment_id
    resp = await client.get("/instances", params=params)
    return _check_response(resp)


async def get_instance_status(instance_id: str) -> dict:
    """GET /instances/{id} — Get instance status."""
    client = get_client()
    resp = await client.get(f"/instances/{instance_id}")
    return _check_response(resp)


async def get_instance_logs(instance_id: str, lines: int = 50) -> dict:
    """GET /instances/{id}/logs — Get instance pod logs."""
    client = get_client()
    resp = await client.get(
        f"/instances/{instance_id}/logs", params={"lines": lines}
    )
    return _check_response(resp)


async def delete_instance(instance_id: str) -> dict:
    """DELETE /instances/{id} — Stop and delete an instance."""
    client = get_client()
    resp = await client.delete(f"/instances/{instance_id}")
    return _check_response(resp)


async def delete_shared_storage(user_id: str) -> dict:
    """DELETE /shared/{user_id} — Delete shared storage PVC."""
    client = get_client()
    resp = await client.delete(f"/shared/{user_id}")
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  Assignment close teardown & professor review pods
# ═══════════════════════════════════════════════════════════════

async def close_teardown(assignment_id: str) -> dict:
    """POST /assignments/{id}/close-teardown — capture + delete student pods."""
    client = get_client()
    resp = await client.post(f"/assignments/{assignment_id}/close-teardown")
    return _check_response(resp)


async def capture_close_instance(
    instance_id: str, assignment_id: str, user_id: str
) -> dict:
    """POST /instances/{id}/capture-close — snapshot one student workspace to
    its on-close capture, then delete it (per-student equivalent of the close
    teardown, used when a student finishes a SEB exam)."""
    client = get_client()
    resp = await client.post(
        f"/instances/{instance_id}/capture-close",
        data={"assignment_id": assignment_id, "user_id": user_id},
    )
    return _check_response(resp)


async def get_capture_status(assignment_id: str, student_id: str) -> dict:
    """GET /captures/{assignment_id}/{student_id} — on-close capture exists?"""
    client = get_client()
    resp = await client.get(f"/captures/{assignment_id}/{student_id}")
    return _check_response(resp)


async def create_review_instance(
    reviewer_id: str,
    student_id: str,
    assignment_id: str,
    image_name: str,
    submission_id: str,
    mounted_ref: str = "",
    storage_size: str = "2Gi",
) -> dict:
    """POST /review-instances — launch a professor review pod from a stored
    submission (submission_id is the vm submission id, or "onclose")."""
    client = get_client()
    resp = await client.post(
        "/review-instances",
        data={
            "reviewer_id": reviewer_id,
            "student_id": student_id,
            "assignment_id": assignment_id,
            "image_name": image_name,
            "submission_id": submission_id,
            "mounted_ref": mounted_ref,
            "storage_size": storage_size,
        },
    )
    return _check_response(resp)


async def list_review_instances(
    reviewer_id: str | None = None,
    assignment_id: str | None = None,
) -> list[dict]:
    """GET /review-instances — list review pods filtered by reviewer/assignment."""
    client = get_client()
    params: dict[str, str] = {}
    if reviewer_id:
        params["reviewer_id"] = reviewer_id
    if assignment_id:
        params["assignment_id"] = assignment_id
    resp = await client.get("/review-instances", params=params)
    return _check_response(resp)


async def swap_review_instance(
    instance_id: str,
    assignment_id: str,
    student_id: str,
    submission_id: str,
    mounted_ref: str = "",
) -> dict:
    """POST /review-instances/{id}/swap — swap the submission shown in place."""
    client = get_client()
    resp = await client.post(
        f"/review-instances/{instance_id}/swap",
        data={
            "assignment_id": assignment_id,
            "student_id": student_id,
            "submission_id": submission_id,
            "mounted_ref": mounted_ref,
        },
    )
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  Evaluations  (eval-*)
# ═══════════════════════════════════════════════════════════════

async def upload_evaluation(
    assignment_id: str, evaluation_tar: bytes, image_name: str
) -> dict:
    """POST /evaluations/{id} — Upload evaluation bundle."""
    client = get_client()
    resp = await client.post(
        f"/evaluations/{assignment_id}",
        files={"bundle": ("evaluation.tar.gz", evaluation_tar, "application/gzip")},
        data={"image_name": image_name},
    )
    return _check_response(resp)


async def get_evaluation_info(assignment_id: str) -> dict:
    """GET /evaluations/{id} — Get evaluation metadata."""
    client = get_client()
    resp = await client.get(f"/evaluations/{assignment_id}")
    return _check_response(resp)


async def list_evaluations() -> list[dict]:
    """GET /evaluations — List all evaluation bundles."""
    client = get_client()
    resp = await client.get("/evaluations")
    return _check_response(resp)


async def delete_evaluation(assignment_id: str) -> dict:
    """DELETE /evaluations/{id} — Delete evaluation bundle."""
    client = get_client()
    resp = await client.delete(f"/evaluations/{assignment_id}")
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  Submissions  (sub-*)
# ═══════════════════════════════════════════════════════════════

async def create_submission(
    assignment_id: str, instance_id: str, preview: bool = False
) -> dict:
    """POST /submissions — Submit code from instance for evaluation.

    `preview=True` runs a throwaway evaluation (no MinIO archive / MOSS
    snapshot) for a professor testing the pipeline from a draft.
    """
    client = get_client()
    resp = await client.post(
        "/submissions",
        data={
            "assignment_id": assignment_id,
            "instance_id": instance_id,
            "preview": "true" if preview else "false",
        },
    )
    return _check_response(resp)


async def get_submission_status(submission_id: str) -> dict:
    """GET /submissions/{id}/status — Quick status check."""
    client = get_client()
    resp = await client.get(f"/submissions/{submission_id}/status")
    return _check_response(resp)


async def get_submission_result(submission_id: str) -> dict:
    """GET /submissions/{id} — Full evaluation report."""
    client = get_client()
    resp = await client.get(f"/submissions/{submission_id}")
    return _check_response(resp)


async def get_submission_logs(submission_id: str, lines: int = 200) -> dict:
    """GET /submissions/{id}/logs — Raw evaluation job logs."""
    client = get_client()
    resp = await client.get(
        f"/submissions/{submission_id}/logs", params={"lines": lines}
    )
    return _check_response(resp)


async def list_submissions(
    user_id: str | None = None, assignment_id: str | None = None
) -> list[dict]:
    """GET /submissions — List submissions."""
    client = get_client()
    params: dict[str, str] = {}
    if user_id:
        params["user_id"] = user_id
    if assignment_id:
        params["assignment_id"] = assignment_id
    resp = await client.get("/submissions", params=params)
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  MOSS Plagiarism Check
# ═══════════════════════════════════════════════════════════════

async def store_submission_snapshot(
    submission_id: str,
    assignment_id: str,
    user_id: str,
    source_b64: str,
) -> dict:
    """POST /snapshots/{submission_id} — Store a submission source snapshot."""
    client = get_client()
    resp = await client.post(
        f"/snapshots/{submission_id}",
        data={
            "assignment_id": assignment_id,
            "user_id": user_id,
            "source_b64": source_b64,
        },
    )
    return _check_response(resp)


async def list_moss_snapshots(assignment_id: str) -> list:
    """GET /snapshots/{assignment_id} — List stored snapshots."""
    client = get_client()
    resp = await client.get(f"/snapshots/{assignment_id}")
    return _check_response(resp)


async def run_moss_check(assignment_id: str, config: dict) -> dict:
    """POST /moss/{assignment_id} — Run MOSS plagiarism check."""
    client = get_client()
    resp = await client.post(
        f"/moss/{assignment_id}",
        json=config,
    )
    return _check_response(resp)


async def get_moss_results(assignment_id: str) -> dict:
    """GET /moss/{assignment_id} — Get MOSS check results."""
    client = get_client()
    resp = await client.get(f"/moss/{assignment_id}")
    return _check_response(resp)


async def get_moss_logs(assignment_id: str, lines: int = 500) -> dict:
    """GET /moss/{assignment_id}/logs — Get MOSS job logs."""
    client = get_client()
    resp = await client.get(
        f"/moss/{assignment_id}/logs", params={"lines": lines}
    )
    return _check_response(resp)


# ═══════════════════════════════════════════════════════════════
#  Health Check
# ═══════════════════════════════════════════════════════════════

async def health_check() -> dict:
    """Check if the vscode-manager is reachable."""
    client = get_client()
    try:
        resp = await client.get("/health")
        return _check_response(resp)
    except Exception as e:
        return {"status": "unreachable", "error": str(e)}
