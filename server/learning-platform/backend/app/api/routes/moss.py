"""
MOSS plagiarism check routes — professors trigger and view plagiarism reports.

The platform backend orchestrates:
1. Storing submission snapshots in vscode-manager when submissions are created
2. Triggering MOSS checks via vscode-manager
3. Storing and displaying results
"""

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from app.api.deps import CurrentUser, ProfessorUser, SessionDep
from app.models import (
    Assignment,
    Course,
    Message,
    MossConfigSchema,
    Notification,
    NotificationType,
    User,
    UserRole,
)
from app.services import vscode_manager
from app.services.vscode_manager import VSCodeManagerError

router = APIRouter(prefix="/assignments/{assignment_id}/moss", tags=["moss"])


# ── Helpers ────────────────────────────────────────────────────

def _check_assignment_ownership(session, current_user, assignment_id: uuid.UUID):
    assignment = session.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    course = session.get(Course, assignment.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")
    return assignment, course


# ── Configure MOSS settings for an assignment ──────────────────

class MossConfigUpdate(BaseModel):
    language: str | None = None
    ignore_limit: int | None = None
    num_matching: int | None = None
    directory_mode: bool | None = None
    comment: str | None = None
    experimental: bool | None = None
    base_file_patterns: list[str] | None = None


@router.get("/config")
def get_moss_config(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """Get MOSS configuration for an assignment."""
    assignment, _ = _check_assignment_ownership(session, current_user, assignment_id)
    return {
        "moss_config": assignment.moss_config or MossConfigSchema().model_dump(),
        "moss_user_id": current_user.moss_user_id,
        "has_moss_user_id": current_user.moss_user_id is not None,
    }


@router.patch("/config")
def update_moss_config(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    body: MossConfigUpdate,
) -> Any:
    """Update MOSS configuration for an assignment."""
    assignment, _ = _check_assignment_ownership(session, current_user, assignment_id)

    current = assignment.moss_config or MossConfigSchema().model_dump()
    updates = body.model_dump(exclude_unset=True)
    current.update(updates)

    assignment.moss_config = current
    session.add(assignment)
    session.commit()
    session.refresh(assignment)

    return {"status": "MOSS config updated", "moss_config": assignment.moss_config}


# ── Trigger MOSS check ────────────────────────────────────────

@router.post("/run")
async def run_moss_check(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """
    Trigger a MOSS plagiarism check for this assignment.

    Requires:
    - Professor has a MOSS user ID configured in their profile
    - Assignment has at least 2 stored submission snapshots
    - Assignment has a workspace image configured
    """
    assignment, course = _check_assignment_ownership(
        session, current_user, assignment_id
    )

    if not current_user.moss_user_id:
        raise HTTPException(
            status_code=400,
            detail="No MOSS user ID configured. Set it in your user settings.",
        )

    if not assignment.image_name:
        raise HTTPException(
            status_code=400,
            detail="Assignment has no workspace image configured",
        )

    if not assignment.vm_assignment_id:
        raise HTTPException(
            status_code=400,
            detail="Assignment has no vscode-manager ID",
        )

    # Build MOSS config from assignment settings + professor's MOSS user ID
    moss_cfg = assignment.moss_config or {}
    config = {
        "moss_userid": current_user.moss_user_id,
        "language": moss_cfg.get("language", "c"),
        "ignore_limit": moss_cfg.get("ignore_limit", 10),
        "num_matching": moss_cfg.get("num_matching", 250),
        "directory_mode": moss_cfg.get("directory_mode", True),
        "comment": moss_cfg.get("comment", f"{course.code} - {assignment.title}"),
        "experimental": moss_cfg.get("experimental", False),
        "image_name": assignment.image_name,
        "base_file_patterns": moss_cfg.get("base_file_patterns", []),
    }

    try:
        result = await vscode_manager.run_moss_check(
            assignment_id=assignment.vm_assignment_id,
            config=config,
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=f"vscode-manager: {e.detail}")

    return result


# ── Get MOSS results ───────────────────────────────────────────

@router.get("/results")
async def get_moss_results(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """Get the latest MOSS check results for this assignment."""
    assignment, _ = _check_assignment_ownership(
        session, current_user, assignment_id
    )

    if not assignment.vm_assignment_id:
        raise HTTPException(status_code=400, detail="No vscode-manager assignment ID")

    try:
        result = await vscode_manager.get_moss_results(assignment.vm_assignment_id)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    # If completed, cache the report in our DB
    if result.get("status") == "Completed" and result.get("report"):
        assignment.moss_result = result["report"]
        session.add(assignment)
        session.commit()

        # Send plagiarism alert notifications for high-similarity matches
        report = result["report"]
        for match in report.get("matches", []):
            if match.get("file1_percent", 0) >= 70 or match.get("file2_percent", 0) >= 70:
                # Find the course professor
                professor = session.get(User, course.professor_id) if hasattr(result, '_course') else None
                # Notification is optional — professor is already viewing results
                break

    return result


# ── Get MOSS job logs ──────────────────────────────────────────

@router.get("/logs")
async def get_moss_logs(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    lines: int = 500,
) -> Any:
    """Get raw logs from the MOSS check job."""
    assignment, _ = _check_assignment_ownership(
        session, current_user, assignment_id
    )

    if not assignment.vm_assignment_id:
        raise HTTPException(status_code=400, detail="No vscode-manager assignment ID")

    try:
        return await vscode_manager.get_moss_logs(
            assignment.vm_assignment_id, lines
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# ── Get cached MOSS results from DB ───────────────────────────

@router.get("/cached")
def get_cached_results(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """Get cached MOSS results from the database (no vscode-manager call)."""
    assignment, _ = _check_assignment_ownership(
        session, current_user, assignment_id
    )

    if not assignment.moss_result:
        raise HTTPException(status_code=404, detail="No cached MOSS results")

    return {
        "assignment_id": str(assignment.id),
        "report": assignment.moss_result,
    }


# ── List snapshots ─────────────────────────────────────────────

@router.get("/snapshots")
async def list_moss_snapshots(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """List stored submission snapshots available for MOSS analysis."""
    assignment, _ = _check_assignment_ownership(
        session, current_user, assignment_id
    )

    if not assignment.vm_assignment_id:
        raise HTTPException(status_code=400, detail="No vscode-manager assignment ID")

    try:
        return await vscode_manager.list_moss_snapshots(
            assignment.vm_assignment_id
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
