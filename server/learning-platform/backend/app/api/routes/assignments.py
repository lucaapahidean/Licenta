import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, ProfessorUser, SessionDep
from app.models import (
    Assignment, AssignmentCreate, AssignmentPublic, AssignmentsPublic,
    AssignmentStatus, AssignmentUpdate, Course, Enrollment, Message,
    Notification, NotificationType, UserRole,
)

router = APIRouter(prefix="/assignments", tags=["assignments"])


def _check_course_ownership(session, current_user, course_id):
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")
    return course


@router.get("/", response_model=AssignmentsPublic)
def list_assignments(
    session: SessionDep, current_user: CurrentUser,
    course_id: uuid.UUID | None = None, skip: int = 0, limit: int = 100,
) -> Any:
    base = select(Assignment)
    cnt = select(func.count()).select_from(Assignment)

    if course_id:
        base = base.where(Assignment.course_id == course_id)
        cnt = cnt.where(Assignment.course_id == course_id)

    if current_user.role == UserRole.STUDENT:
        enrolled = select(Enrollment.course_id).where(Enrollment.student_id == current_user.id)
        visible = [AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED]
        base = base.where(Assignment.course_id.in_(enrolled), Assignment.status.in_(visible))
        cnt = cnt.where(Assignment.course_id.in_(enrolled), Assignment.status.in_(visible))
    elif current_user.role == UserRole.PROFESSOR:
        owned = select(Course.id).where(Course.professor_id == current_user.id)
        base = base.where(Assignment.course_id.in_(owned))
        cnt = cnt.where(Assignment.course_id.in_(owned))

    count = session.exec(cnt).one()
    data = session.exec(base.offset(skip).limit(limit).order_by(col(Assignment.created_at).desc())).all()
    return AssignmentsPublic(data=data, count=count)


@router.get("/{assignment_id}", response_model=AssignmentPublic)
def get_assignment(session: SessionDep, current_user: CurrentUser, assignment_id: uuid.UUID) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if current_user.role == UserRole.STUDENT:
        e = session.exec(select(Enrollment).where(
            Enrollment.student_id == current_user.id, Enrollment.course_id == a.course_id
        )).first()
        if not e:
            raise HTTPException(status_code=403, detail="Not enrolled")
        if a.status not in (AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED):
            raise HTTPException(status_code=403, detail="Assignment not available")
    elif current_user.role == UserRole.PROFESSOR:
        course = session.get(Course, a.course_id)
        if course and course.professor_id != current_user.id:
            raise HTTPException(status_code=403, detail="Not your course")
    return a


@router.post("/", response_model=AssignmentPublic)
def create_assignment(*, session: SessionDep, current_user: ProfessorUser, body: AssignmentCreate) -> Any:
    _check_course_ownership(session, current_user, body.course_id)
    # Generate a slug for vscode-manager's assignment_id
    slug = f"assign-{uuid.uuid4().hex[:8]}"
    assignment = Assignment.model_validate(body, update={"vm_assignment_id": slug})
    session.add(assignment)
    session.commit()
    session.refresh(assignment)
    return assignment


@router.patch("/{assignment_id}", response_model=AssignmentPublic)
def update_assignment(*, session: SessionDep, current_user: ProfessorUser, assignment_id: uuid.UUID, body: AssignmentUpdate) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    a.sqlmodel_update(body.model_dump(exclude_unset=True))
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


@router.post("/{assignment_id}/publish", response_model=AssignmentPublic)
def publish_assignment(session: SessionDep, current_user: ProfessorUser, assignment_id: uuid.UUID) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if a.status != AssignmentStatus.DRAFT:
        raise HTTPException(status_code=400, detail="Only drafts can be published")
    course = _check_course_ownership(session, current_user, a.course_id)

    a.status = AssignmentStatus.PUBLISHED
    a.published_at = datetime.now(timezone.utc)
    session.add(a)

    # Notify enrolled students (FR-044)
    enrollments = session.exec(select(Enrollment).where(Enrollment.course_id == a.course_id)).all()
    for e in enrollments:
        n = Notification(
            user_id=e.student_id,
            type=NotificationType.NEW_ASSIGNMENT,
            title=f"New Assignment: {a.title}",
            message=f"A new assignment '{a.title}' has been published in {course.name}.",
            related_url=f"/assignments/{a.id}",
        )
        session.add(n)

    session.commit()
    session.refresh(a)
    return a


@router.post("/{assignment_id}/close", response_model=AssignmentPublic)
def close_assignment(session: SessionDep, current_user: ProfessorUser, assignment_id: uuid.UUID) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if a.status != AssignmentStatus.PUBLISHED:
        raise HTTPException(status_code=400, detail="Only published assignments can be closed")
    _check_course_ownership(session, current_user, a.course_id)
    a.status = AssignmentStatus.CLOSED
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


@router.delete("/{assignment_id}")
def delete_assignment(session: SessionDep, current_user: ProfessorUser, assignment_id: uuid.UUID) -> Message:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if a.status not in (AssignmentStatus.DRAFT, AssignmentStatus.ARCHIVED):
        raise HTTPException(status_code=400, detail="Can only delete draft or archived assignments")
    _check_course_ownership(session, current_user, a.course_id)
    session.delete(a)
    session.commit()
    return Message(message="Assignment deleted successfully")
