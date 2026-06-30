"""
Workspace routes — proxies ALL image and instance operations to vscode-manager.

Covers every ws-* and inst-* command from client.py.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, UploadFile, File, Form

from app.api.deps import AdminUser, CurrentUser, ProfessorUser, SessionDep
from app.core import seb
from app.models import Message, UserRole
from app.services import vscode_manager
from app.services.vscode_manager import VSCodeManagerError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/workspaces", tags=["workspaces"])


# ── Images (ws-*) ─────────────────────────────────────────────

@router.get("/images")
async def list_images(current_user: ProfessorUser) -> Any:
    """ws-list: List all workspace images in the registry."""
    try:
        return await vscode_manager.list_images()
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.post("/images/build")
async def build_image(
    current_user: ProfessorUser,
    workspace: UploadFile = File(...),
    name: str = Form(...),
) -> Any:
    """ws-build: Build a devcontainer image from uploaded workspace .tar.gz."""
    content = await workspace.read()
    try:
        return await vscode_manager.build_image(content, name)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/images/{image_name}")
async def get_image_info(current_user: ProfessorUser, image_name: str) -> Any:
    """ws-info: Get details about a workspace image."""
    try:
        return await vscode_manager.get_image_info(image_name)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.delete("/images/{image_name}")
async def delete_image(current_user: ProfessorUser, image_name: str) -> Any:
    """ws-delete: Delete a workspace image from the registry."""
    try:
        return await vscode_manager.delete_image(image_name)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# ── Build Jobs ─────────────────────────────────────────────────

@router.get("/builds")
async def list_builds(current_user: ProfessorUser) -> Any:
    """List all devcontainer build jobs with their current status."""
    try:
        return await vscode_manager.list_builds()
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/builds/{job_name}/logs")
async def get_build_logs(
    current_user: ProfessorUser, job_name: str, lines: int = 100
) -> Any:
    """Get logs from a build job's pod."""
    try:
        return await vscode_manager.get_build_logs(job_name, lines)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# ── Instances (inst-*) ─────────────────────────────────────────

@router.post("/instances")
async def create_instance(
    request: Request,
    session: SessionDep,
    current_user: CurrentUser,
    image_name: str = Form(...),
    storage_size: str = Form("2Gi"),
    assignment_id: str | None = Form(None),
) -> Any:
    """inst-create: Launch a new VS Code Server instance for the current user."""
    user_slug = current_user.email.split("@")[0].lower().replace(".", "-")

    # Resolve platform assignment UUID → vm_assignment_id (the slug
    # that vscode-manager uses to key snapshots on its PVC)
    vm_assignment_id = None
    internet_allowed = True
    shared_dir_allowed = True
    ai_tutor_enabled = False
    if assignment_id:
        from app.models import Assignment, AssignmentCompletion, AssignmentStatus
        from sqlmodel import select
        import uuid as _uuid
        try:
            assignment = session.get(Assignment, _uuid.UUID(assignment_id))
            if assignment:
                # Students may only launch a workspace while the assignment is
                # open. Once closed, pods are torn down and must stay gone.
                # Professors are allowed to launch any time (e.g. to preview a
                # draft assignment before publishing).
                if (
                    current_user.role == UserRole.STUDENT
                    and assignment.status != AssignmentStatus.PUBLISHED
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="This assignment is not open for workspaces.",
                    )
                # A student who finished the exam is locked out: no new
                # workspace, even though they may stop/relaunch freely *before*
                # finishing.
                if current_user.role == UserRole.STUDENT:
                    finished = session.exec(
                        select(AssignmentCompletion).where(
                            AssignmentCompletion.assignment_id == assignment.id,
                            AssignmentCompletion.student_id == current_user.id,
                        )
                    ).first()
                    if finished:
                        raise HTTPException(
                            status_code=403,
                            detail="You have finished this assignment.",
                        )
                # SEB-locked assignments may only be started from within Safe
                # Exam Browser. Professors previewing a draft are exempt.
                if current_user.role == UserRole.STUDENT:
                    seb.enforce_seb(request, assignment)
                vm_assignment_id = assignment.vm_assignment_id
                internet_allowed = assignment.internet_allowed
                shared_dir_allowed = assignment.shared_dir_allowed
                ai_tutor_enabled = assignment.ai_tutor_enabled
        except (ValueError, AttributeError):
            pass  # invalid UUID or no vm_assignment_id — skip restore

    try:
        return await vscode_manager.create_instance(
            user_id=user_slug,
            image_name=image_name,
            storage_size=storage_size,
            assignment_id=vm_assignment_id,
            internet_allowed=internet_allowed,
            shared_dir=shared_dir_allowed,
            ai_tutor=ai_tutor_enabled,
            course_scope=vm_assignment_id,
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/instances")
async def list_instances(
    request: Request,
    session: SessionDep,
    current_user: CurrentUser,
    assignment_id: str | None = None,
) -> Any:
    """inst-list: List running instances (students see own, others see all).

    Optionally filter by assignment_id (platform UUID) so a learner can ask
    "do I already have a workspace for THIS assignment?" without confusing it
    with an instance launched from a different assignment.
    """
    vm_assignment_id: str | None = None
    if assignment_id:
        from app.models import Assignment
        import uuid as _uuid
        try:
            assignment = session.get(Assignment, _uuid.UUID(assignment_id))
            if assignment and assignment.vm_assignment_id:
                # A SEB-locked workspace (and thus its URL/token) must not be
                # discoverable outside Safe Exam Browser. Professors are exempt.
                if current_user.role == UserRole.STUDENT:
                    seb.enforce_seb(request, assignment)
                vm_assignment_id = assignment.vm_assignment_id
            else:
                # Unknown / unmapped assignment: return empty rather than leak
                # other workspaces.
                return []
        except (ValueError, AttributeError):
            return []

    try:
        if current_user.role == UserRole.STUDENT:
            user_slug = current_user.email.split("@")[0].lower().replace(".", "-")
            return await vscode_manager.list_instances(
                user_id=user_slug, assignment_id=vm_assignment_id
            )
        return await vscode_manager.list_instances(assignment_id=vm_assignment_id)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/instances/{instance_id}")
async def get_instance_status(current_user: CurrentUser, instance_id: str) -> Any:
    """inst-status: Get detailed status of an instance."""
    try:
        result = await vscode_manager.get_instance_status(instance_id)
        if current_user.role == UserRole.STUDENT:
            user_slug = current_user.email.split("@")[0].lower().replace(".", "-")
            if not result.get("user_id", "").startswith(user_slug):
                raise HTTPException(status_code=403, detail="Not your instance")
        return result
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/instances/{instance_id}/logs")
async def get_instance_logs(
    current_user: CurrentUser, instance_id: str, lines: int = 50
) -> Any:
    """inst-logs: Get instance pod logs."""
    try:
        if current_user.role == UserRole.STUDENT:
            status = await vscode_manager.get_instance_status(instance_id)
            user_slug = current_user.email.split("@")[0].lower().replace(".", "-")
            if not status.get("user_id", "").startswith(user_slug):
                raise HTTPException(status_code=403, detail="Not your instance")
        return await vscode_manager.get_instance_logs(instance_id, lines)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.delete("/instances/{instance_id}")
async def delete_instance(current_user: CurrentUser, instance_id: str) -> Any:
    """inst-delete: Stop and delete an instance."""
    try:
        if current_user.role == UserRole.STUDENT:
            status = await vscode_manager.get_instance_status(instance_id)
            user_slug = current_user.email.split("@")[0].lower().replace(".", "-")
            if not status.get("user_id", "").startswith(user_slug):
                raise HTTPException(status_code=403, detail="Not your instance")
        return await vscode_manager.delete_instance(instance_id)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.delete("/shared/{user_id}")
async def delete_shared_storage(current_user: AdminUser, user_id: str) -> Any:
    """inst-delete-shared: Delete shared storage PVC for a user (admin only)."""
    try:
        return await vscode_manager.delete_shared_storage(user_id)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# ── Health ─────────────────────────────────────────────────────

@router.get("/health")
async def vscode_manager_health(current_user: ProfessorUser) -> Any:
    """Check if the vscode-manager service is reachable."""
    return await vscode_manager.health_check()
