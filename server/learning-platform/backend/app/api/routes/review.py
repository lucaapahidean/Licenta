"""
Professor review routes.

Once an assignment is closed, a professor can browse the students it was
visible to, inspect each student's submission history, and spin up a
short-lived review pod restored from any stored submission (or the on-close
workspace capture). Review pods are labelled ``app=vscode-review`` in the
cluster so they are never affected by the student-workspace teardown.
"""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Form, HTTPException
from sqlmodel import col, func, select

from app.api.deps import ProfessorUser, SessionDep
from app.models import (
    Assignment,
    AssignmentGroup,
    AssignmentStatus,
    Course,
    StudentGroupMembership,
    Submission,
    SubmissionStatus,
    User,
    UserRole,
)
from app.services import vscode_manager
from app.services.vscode_manager import VSCodeManagerError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/review", tags=["review"])


# ── Helpers ────────────────────────────────────────────────────

def _user_slug(email: str) -> str:
    return email.split("@")[0].lower().replace(".", "-")


def _owned_assignment(session, current_user, assignment_id: uuid.UUID) -> Assignment:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    course = session.get(Course, a.course_id)
    if (
        current_user.role != UserRole.ADMIN
        and (not course or course.professor_id != current_user.id)
    ):
        raise HTTPException(status_code=403, detail="Not your course")
    return a


# ── Students with the assignment visible ───────────────────────

@router.get("/assignments/{assignment_id}/students")
def list_review_students(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """List students the assignment is visible to, with submission counts and
    best score, for the professor to browse before reviewing."""
    a = _owned_assignment(session, current_user, assignment_id)

    group_ids = session.exec(
        select(AssignmentGroup.group_id).where(
            AssignmentGroup.assignment_id == a.id
        )
    ).all()
    if not group_ids:
        return []

    rows = session.exec(
        select(User)
        .join(StudentGroupMembership, StudentGroupMembership.student_id == User.id)
        .where(StudentGroupMembership.group_id.in_(group_ids))
    ).all()

    results = []
    seen: set[uuid.UUID] = set()
    for user in rows:
        if user.id in seen:
            continue
        seen.add(user.id)

        subs = session.exec(
            select(Submission).where(
                Submission.assignment_id == a.id,
                Submission.student_id == user.id,
            )
        ).all()
        best = None
        for s in subs:
            if s.percentage is not None and (best is None or s.percentage > best):
                best = s.percentage

        results.append({
            "student_id": str(user.id),
            "student_name": user.full_name or "",
            "student_email": user.email,
            "submission_count": len(subs),
            "best_percentage": best,
        })

    results.sort(key=lambda r: (r["student_name"] or r["student_email"]).lower())
    return results


# ── A student's submissions for the assignment ─────────────────

@router.get("/assignments/{assignment_id}/students/{student_id}/submissions")
async def list_student_submissions(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
) -> Any:
    """A student's submission history for this assignment, plus whether an
    on-close workspace capture is available to review."""
    a = _owned_assignment(session, current_user, assignment_id)

    student = session.get(User, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")

    subs = session.exec(
        select(Submission)
        .where(
            Submission.assignment_id == a.id,
            Submission.student_id == student_id,
        )
        .order_by(col(Submission.submitted_at).desc())
    ).all()

    submissions = [
        {
            "id": str(s.id),
            "vm_submission_id": s.vm_submission_id,
            "status": s.status,
            "earned_points": s.earned_points,
            "total_points": s.total_points,
            "percentage": s.percentage,
            "is_late": s.is_late,
            "submitted_at": s.submitted_at.isoformat(),
        }
        for s in subs
    ]

    # Does an on-close capture exist for this student?
    onclose = False
    if a.vm_assignment_id:
        try:
            status = await vscode_manager.get_capture_status(
                a.vm_assignment_id, _user_slug(student.email)
            )
            onclose = bool(status.get("onclose"))
        except VSCodeManagerError:
            onclose = False

    return {"submissions": submissions, "onclose": onclose}


# ── Launch a review pod ────────────────────────────────────────

@router.post("/assignments/{assignment_id}/students/{student_id}/launch")
async def launch_review_pod(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
    submission_id: str = Form(...),
) -> Any:
    """Launch a review pod restored from a stored submission.

    `submission_id` is a Submission UUID, or the literal "onclose" for the
    on-close workspace capture. Only allowed once the assignment is closed.
    """
    a = _owned_assignment(session, current_user, assignment_id)

    if a.status != AssignmentStatus.CLOSED:
        raise HTTPException(
            status_code=400,
            detail="Review pods can only be launched for closed assignments.",
        )
    if not a.image_name:
        raise HTTPException(
            status_code=400, detail="Assignment has no workspace image configured."
        )
    if not a.vm_assignment_id:
        raise HTTPException(
            status_code=400, detail="Assignment not linked to vscode-manager."
        )

    student = session.get(User, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")

    # Resolve which stored source to restore.
    if submission_id == "onclose":
        vm_submission_id = "onclose"
    else:
        try:
            sub = session.get(Submission, uuid.UUID(submission_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid submission id")
        if not sub or sub.assignment_id != a.id or sub.student_id != student_id:
            raise HTTPException(
                status_code=404, detail="Submission not found for this student"
            )
        vm_submission_id = sub.vm_submission_id

    try:
        return await vscode_manager.create_review_instance(
            reviewer_id=_user_slug(current_user.email),
            student_id=_user_slug(student.email),
            assignment_id=a.vm_assignment_id,
            image_name=a.image_name,
            submission_id=vm_submission_id,
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
