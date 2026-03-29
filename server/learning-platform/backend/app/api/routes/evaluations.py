"""
Evaluation bundle management — professors upload test suites for assignments.

The bundle is forwarded directly to vscode-manager, which stores it on its
evaluations PVC. We only track whether the upload succeeded in our DB.
"""

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile, File

from app.api.deps import ProfessorUser, SessionDep
from app.models import Assignment, Course, Message, UserRole
from app.services import vscode_manager
from app.services.vscode_manager import VSCodeManagerError

router = APIRouter(prefix="/assignments/{assignment_id}/evaluation", tags=["evaluations"])


@router.post("/")
async def upload_evaluation(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    bundle: UploadFile = File(..., description="tar.gz of the evaluation directory"),
) -> Any:
    """
    Upload an evaluation bundle for an assignment.

    The bundle must contain pipeline.json and optionally tests/ and scripts/.
    It is forwarded to vscode-manager which stores it on its evaluations PVC.

    The assignment's max_points is automatically updated to match the
    pipeline's total_points, keeping a single source of truth.
    """
    assignment = session.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    course = session.get(Course, assignment.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")

    if not assignment.vm_assignment_id:
        raise HTTPException(status_code=400, detail="Assignment has no vscode-manager ID")
    if not assignment.image_name:
        raise HTTPException(status_code=400, detail="Assignment has no workspace image configured")

    bundle_bytes = await bundle.read()

    try:
        result = await vscode_manager.upload_evaluation(
            assignment_id=assignment.vm_assignment_id,
            evaluation_tar=bundle_bytes,
            image_name=assignment.image_name,
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=f"vscode-manager: {e.detail}")

    # Mark in our DB that the evaluation is ready
    assignment.evaluation_uploaded = True
    assignment.pipeline_config = {
        "stages": result.get("stages"),
        "total_points": result.get("total_points"),
    }

    # Sync max_points from the pipeline so there's a single source of truth
    pipeline_total = result.get("total_points")
    if pipeline_total is not None:
        assignment.max_points = pipeline_total

    session.add(assignment)
    session.commit()
    session.refresh(assignment)

    return {
        "status": "Evaluation bundle uploaded",
        "assignment_id": str(assignment.id),
        "vm_assignment_id": assignment.vm_assignment_id,
        "stages": result.get("stages"),
        "total_points": result.get("total_points"),
    }


@router.get("/")
async def get_evaluation_info(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """Get evaluation metadata for an assignment."""
    assignment = session.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if not assignment.vm_assignment_id:
        raise HTTPException(status_code=400, detail="No vscode-manager assignment ID")

    try:
        return await vscode_manager.get_evaluation_info(assignment.vm_assignment_id)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.delete("/")
async def delete_evaluation(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Message:
    """Delete the evaluation bundle for an assignment."""
    assignment = session.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    course = session.get(Course, assignment.course_id)
    if course and current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")

    if assignment.vm_assignment_id:
        try:
            await vscode_manager.delete_evaluation(assignment.vm_assignment_id)
        except VSCodeManagerError:
            pass  # Already deleted or not found — that's fine

    assignment.evaluation_uploaded = False
    assignment.pipeline_config = None
    session.add(assignment)
    session.commit()
    return Message(message="Evaluation bundle deleted")
