"""
Submission routes — covers sub-create, sub-status, sub-result, sub-logs, sub-list.

Key flow: platform receives the student's assignment UUID + instance_id,
looks up the vm_assignment_id (the slug the vscode-manager knows), and proxies.
"""

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Form
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, ProfessorUser, SessionDep
from app.models import (
    Assignment,
    AssignmentGroup,
    AssignmentStatus,
    Course,
    Enrollment,
    Message,
    Notification,
    NotificationType,
    StudentGroupMembership,
    Submission,
    SubmissionDetail,
    SubmissionPublic,
    SubmissionsPublic,
    SubmissionStatus,
    User,
    UserRole,
)
from app.services import vscode_manager
from app.services.vscode_manager import VSCodeManagerError

router = APIRouter(prefix="/submissions", tags=["submissions"])


# ── Helpers ────────────────────────────────────────────────────

def _student_group_id(session, student_id: uuid.UUID) -> uuid.UUID | None:
    membership = session.exec(
        select(StudentGroupMembership).where(
            StudentGroupMembership.student_id == student_id
        )
    ).first()
    return membership.group_id if membership else None


def _check_student_enrolled(session, student_id: uuid.UUID, course_id: uuid.UUID) -> None:
    """Raise 403 if the student's group is not enrolled in the course."""
    group_id = _student_group_id(session, student_id)
    if group_id is None:
        raise HTTPException(status_code=403, detail="Not in any group")
    enrolled = session.exec(
        select(Enrollment).where(
            Enrollment.group_id == group_id,
            Enrollment.course_id == course_id,
        )
    ).first()
    if not enrolled:
        raise HTTPException(status_code=403, detail="Not enrolled in this course")


def _check_student_assignment_visible(
    session, student_id: uuid.UUID, assignment: Assignment
) -> None:
    """Raise 403 if the assignment is not visible to the student's group."""
    group_id = _student_group_id(session, student_id)
    if group_id is None:
        raise HTTPException(status_code=403, detail="Not in any group")
    visible = session.exec(
        select(AssignmentGroup).where(
            AssignmentGroup.assignment_id == assignment.id,
            AssignmentGroup.group_id == group_id,
        )
    ).first()
    if not visible:
        raise HTTPException(
            status_code=403,
            detail="Assignment not available for your group",
        )


def _check_submission_access(session, current_user, sub: Submission) -> None:
    if current_user.role == UserRole.STUDENT and sub.student_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your submission")
    elif current_user.role == UserRole.PROFESSOR:
        a = session.get(Assignment, sub.assignment_id)
        if a:
            c = session.get(Course, a.course_id)
            if c and c.professor_id != current_user.id:
                raise HTTPException(status_code=403, detail="Not your course")


def _sanitize_report_for_student(report: dict | None) -> dict | None:
    """Strip sensitive details from evaluation reports for students.

    Students see:
    - test-suite: which tests passed/failed by name, but NOT expected/actual
      output, diff, or error messages that reveal test data.
    - lint: pass/fail only, NOT the output (which reveals exact line numbers).
    - custom: pass/fail only, NOT the output (which may reveal tool details).
    - build: pass/fail only, NOT compiler stderr (which is fine to hide).
    """
    if report is None:
        return None

    sanitized = {**report}
    if "stages" not in sanitized:
        return sanitized

    clean_stages = []
    for stage in sanitized["stages"]:
        stage_copy = {**stage}
        result = stage_copy.get("result")
        if not result:
            clean_stages.append(stage_copy)
            continue

        stage_type = stage_copy.get("type")

        if stage_type == "test-suite":
            result_copy = {**result}
            if "test_results" in result_copy:
                clean_tests = []
                for t in result_copy["test_results"]:
                    clean_t = {
                        "test": t.get("test"),
                        "passed": t.get("passed"),
                        "execution_time": t.get("execution_time"),
                    }
                    # Only include non-revealing errors (e.g. "Time limit exceeded")
                    if not t.get("passed") and t.get("error"):
                        clean_t["error"] = t["error"]
                    clean_tests.append(clean_t)
                result_copy["test_results"] = clean_tests
            stage_copy["result"] = result_copy

        elif stage_type in ("lint", "custom"):
            # Strip output — only keep pass/fail
            stage_copy["result"] = {
                "passed": result.get("passed"),
                "execution_time": result.get("execution_time"),
            }

        elif stage_type == "build":
            # Strip compiler stderr — keep pass/fail
            stage_copy["result"] = {
                "passed": result.get("passed"),
                "execution_time": result.get("execution_time"),
            }

        clean_stages.append(stage_copy)

    sanitized["stages"] = clean_stages
    return sanitized


async def _sync_submission_status(session, sub: Submission) -> Submission:
    """Poll vscode-manager for the result and persist in DB."""
    try:
        vm_result = await vscode_manager.get_submission_result(sub.vm_submission_id)
    except VSCodeManagerError:
        return sub

    vm_status = vm_result.get("status", "Pending")

    if vm_status == "Completed":
        sub.status = SubmissionStatus.COMPLETED
        sub.evaluated_at = datetime.now(timezone.utc)
        report = vm_result.get("report")
        if report:
            sub.report = report
            sub.earned_points = report.get("earned_points")
            sub.total_points = report.get("total_points")
            sub.percentage = report.get("percentage")
        notification = Notification(
            user_id=sub.student_id,
            type=NotificationType.RESULTS_AVAILABLE,
            title="Evaluation Complete",
            message=f"Your submission scored {sub.earned_points}/{sub.total_points}.",
            related_url=f"/assignments/{sub.assignment_id}",
        )
        session.add(notification)
    elif vm_status == "Failed":
        sub.status = SubmissionStatus.FAILED
        sub.evaluated_at = datetime.now(timezone.utc)
        sub.report = vm_result.get("report")
    elif vm_status == "Running":
        sub.status = SubmissionStatus.RUNNING

    session.add(sub)
    session.commit()
    session.refresh(sub)
    return sub


# ── Create submission ─────────────────────────────────────────

@router.post("/", response_model=SubmissionPublic)
async def create_submission(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    assignment_id: uuid.UUID = Form(...),
    instance_id: str = Form(...),
) -> Any:
    assignment = session.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if assignment.status != AssignmentStatus.PUBLISHED:
        raise HTTPException(
            status_code=400, detail="Assignment is not accepting submissions"
        )
    if not assignment.evaluation_uploaded:
        raise HTTPException(
            status_code=400,
            detail="No evaluation bundle configured for this assignment",
        )
    if not assignment.vm_assignment_id:
        raise HTTPException(
            status_code=400, detail="Assignment not linked to vscode-manager"
        )

    # Enrollment + visibility check for students
    if current_user.role == UserRole.STUDENT:
        _check_student_enrolled(session, current_user.id, assignment.course_id)
        _check_student_assignment_visible(session, current_user.id, assignment)

    is_late = bool(
        assignment.deadline
        and datetime.now(timezone.utc) > assignment.deadline
    )

    try:
        vm_result = await vscode_manager.create_submission(
            assignment_id=assignment.vm_assignment_id,
            instance_id=instance_id,
        )
    except VSCodeManagerError as e:
        raise HTTPException(
            status_code=e.status_code,
            detail=f"vscode-manager: {e.detail}",
        )

    submission = Submission(
        vm_submission_id=vm_result["submission_id"],
        assignment_id=assignment.id,
        student_id=current_user.id,
        instance_id=instance_id,
        status=SubmissionStatus.PENDING,
        is_late=is_late,
        total_points=assignment.max_points,
    )
    session.add(submission)
    session.commit()
    session.refresh(submission)
    return submission


# ── List submissions ──────────────────────────────────────────

@router.get("/", response_model=SubmissionsPublic)
async def list_submissions(
    session: SessionDep,
    current_user: CurrentUser,
    assignment_id: uuid.UUID | None = None,
    skip: int = 0,
    limit: int = 100,
) -> Any:
    base = select(Submission)
    cnt = select(func.count()).select_from(Submission)

    if assignment_id:
        base = base.where(Submission.assignment_id == assignment_id)
        cnt = cnt.where(Submission.assignment_id == assignment_id)

    if current_user.role == UserRole.STUDENT:
        base = base.where(Submission.student_id == current_user.id)
        cnt = cnt.where(Submission.student_id == current_user.id)
    elif current_user.role == UserRole.PROFESSOR:
        owned = select(Course.id).where(
            Course.professor_id == current_user.id
        )
        owned_assign = select(Assignment.id).where(
            Assignment.course_id.in_(owned)
        )
        base = base.where(Submission.assignment_id.in_(owned_assign))
        cnt = cnt.where(Submission.assignment_id.in_(owned_assign))

    count = session.exec(cnt).one()
    data = session.exec(
        base.offset(skip)
        .limit(limit)
        .order_by(col(Submission.submitted_at).desc())
    ).all()

    for sub in data:
        if sub.status in (SubmissionStatus.PENDING, SubmissionStatus.RUNNING):
            await _sync_submission_status(session, sub)

    return SubmissionsPublic(data=data, count=count)


# ── Get submission detail ─────────────────────────────────────

@router.get("/{submission_id}", response_model=SubmissionDetail)
async def get_submission(
    session: SessionDep,
    current_user: CurrentUser,
    submission_id: uuid.UUID,
) -> Any:
    sub = session.get(Submission, submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    _check_submission_access(session, current_user, sub)
    if sub.status in (SubmissionStatus.PENDING, SubmissionStatus.RUNNING):
        sub = await _sync_submission_status(session, sub)

    # Sanitize report for students — strip expected/actual output details
    if current_user.role == UserRole.STUDENT:
        detail = SubmissionDetail.model_validate(sub)
        detail.report = _sanitize_report_for_student(detail.report)
        return detail

    return sub


# ── Get submission status ─────────────────────────────────────

@router.get("/{submission_id}/status")
async def get_submission_status(
    session: SessionDep,
    current_user: CurrentUser,
    submission_id: uuid.UUID,
) -> dict:
    sub = session.get(Submission, submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    _check_submission_access(session, current_user, sub)
    if sub.status in (SubmissionStatus.PENDING, SubmissionStatus.RUNNING):
        sub = await _sync_submission_status(session, sub)

    result: dict[str, Any] = {
        "submission_id": str(sub.id),
        "vm_submission_id": sub.vm_submission_id,
        "status": sub.status,
    }
    if sub.status == SubmissionStatus.COMPLETED:
        result["earned_points"] = sub.earned_points
        result["total_points"] = sub.total_points
        result["percentage"] = sub.percentage
    return result


# ── Refresh submission ────────────────────────────────────────

@router.post("/{submission_id}/refresh", response_model=SubmissionPublic)
async def refresh_submission(
    session: SessionDep,
    current_user: CurrentUser,
    submission_id: uuid.UUID,
) -> Any:
    sub = session.get(Submission, submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    _check_submission_access(session, current_user, sub)
    sub = await _sync_submission_status(session, sub)
    return sub


# ── Get submission logs ───────────────────────────────────────

@router.get("/{submission_id}/logs")
async def get_submission_logs(
    current_user: ProfessorUser,
    submission_id: uuid.UUID,
    session: SessionDep,
    lines: int = 200,
) -> Any:
    sub = session.get(Submission, submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    try:
        return await vscode_manager.get_submission_logs(
            sub.vm_submission_id, lines
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# ── List submissions with student info (professor view) ───────

@router.get("/detailed/", response_model=list[dict])
async def list_submissions_detailed(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID | None = None,
    student_name: str | None = None,
    skip: int = 0,
    limit: int = 200,
) -> Any:
    """List submissions with student name/email for professor filtering.
    Optionally filter by student name (partial match on full_name or email).
    """
    base = select(Submission, User).join(
        User, Submission.student_id == User.id
    )

    if assignment_id:
        base = base.where(Submission.assignment_id == assignment_id)

    if current_user.role == UserRole.PROFESSOR:
        owned = select(Course.id).where(
            Course.professor_id == current_user.id
        )
        owned_assign = select(Assignment.id).where(
            Assignment.course_id.in_(owned)
        )
        base = base.where(Submission.assignment_id.in_(owned_assign))

    if student_name:
        pattern = f"%{student_name}%"
        base = base.where(
            (User.full_name.ilike(pattern)) | (User.email.ilike(pattern))
        )

    rows = session.exec(
        base.offset(skip)
        .limit(limit)
        .order_by(col(Submission.submitted_at).desc())
    ).all()

    results = []
    for sub, student in rows:
        if sub.status in (SubmissionStatus.PENDING, SubmissionStatus.RUNNING):
            sub = await _sync_submission_status(session, sub)

        results.append({
            "id": str(sub.id),
            "vm_submission_id": sub.vm_submission_id,
            "assignment_id": str(sub.assignment_id),
            "student_id": str(sub.student_id),
            "student_name": student.full_name or "",
            "student_email": student.email,
            "status": sub.status,
            "earned_points": sub.earned_points,
            "total_points": sub.total_points,
            "percentage": sub.percentage,
            "is_late": sub.is_late,
            "submitted_at": sub.submitted_at.isoformat(),
            "evaluated_at": sub.evaluated_at.isoformat() if sub.evaluated_at else None,
            "report": sub.report,
        })

    return results
