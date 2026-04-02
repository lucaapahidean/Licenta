import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import func, select

from app.api.deps import AdminUser, CurrentUser, SessionDep
from app.models import (
    Course,
    Enrollment,
    EnrollGroups,
    EnrollmentWithGroup,
    Message,
    StudentGroup,
    StudentGroupMembership,
    UserRole,
)

router = APIRouter(
    prefix="/courses/{course_id}/enrollments", tags=["enrollments"]
)


def _enrollment_with_group(
    session, enrollment: Enrollment, group: StudentGroup
) -> EnrollmentWithGroup:
    member_count = session.exec(
        select(func.count())
        .select_from(StudentGroupMembership)
        .where(StudentGroupMembership.group_id == group.id)
    ).one()
    return EnrollmentWithGroup(
        id=enrollment.id,
        group_id=enrollment.group_id,
        course_id=enrollment.course_id,
        enrolled_at=enrollment.enrolled_at,
        group_name=group.name,
        member_count=member_count,
    )


def _check_course_access(session, current_user, course_id: uuid.UUID) -> Course:
    """Admins and the owning professor may view enrollments."""
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role == UserRole.ADMIN:
        return course
    if (
        current_user.role == UserRole.PROFESSOR
        and course.professor_id == current_user.id
    ):
        return course
    raise HTTPException(status_code=403, detail="Not enough privileges")


# ── List enrolled groups (admin + owning professor) ────────────

@router.get("/", response_model=list[EnrollmentWithGroup])
def list_enrollments(
    session: SessionDep, current_user: CurrentUser, course_id: uuid.UUID
) -> Any:
    _check_course_access(session, current_user, course_id)

    enrollments = session.exec(
        select(Enrollment).where(Enrollment.course_id == course_id)
    ).all()

    result = []
    for e in enrollments:
        group = session.get(StudentGroup, e.group_id)
        if group:
            result.append(_enrollment_with_group(session, e, group))
    return result


# ── Enroll groups (admin only) ─────────────────────────────────

@router.post("/", response_model=list[EnrollmentWithGroup])
def enroll_groups(
    *,
    session: SessionDep,
    current_user: AdminUser,
    course_id: uuid.UUID,
    body: EnrollGroups,
) -> Any:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")

    created = []
    for gid in body.group_ids:
        group = session.get(StudentGroup, gid)
        if not group:
            continue
        existing = session.exec(
            select(Enrollment).where(
                Enrollment.group_id == gid,
                Enrollment.course_id == course_id,
            )
        ).first()
        if existing:
            continue
        e = Enrollment(group_id=gid, course_id=course_id)
        session.add(e)
        created.append((e, group))

    session.commit()

    result = []
    for e, group in created:
        session.refresh(e)
        result.append(_enrollment_with_group(session, e, group))
    return result


# ── Unenroll a group (admin only) ─────────────────────────────

@router.delete("/{group_id}")
def unenroll_group(
    session: SessionDep,
    current_user: AdminUser,
    course_id: uuid.UUID,
    group_id: uuid.UUID,
) -> Message:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")

    enrollment = session.exec(
        select(Enrollment).where(
            Enrollment.group_id == group_id,
            Enrollment.course_id == course_id,
        )
    ).first()
    if not enrollment:
        raise HTTPException(status_code=404, detail="Enrollment not found")
    session.delete(enrollment)
    session.commit()
    return Message(message="Group unenrolled successfully")
