import logging
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import col, func, select

from app.api.deps import AdminUser, CurrentUser, ProfessorUser, SessionDep
from app.models import (
    Assignment,
    Course,
    CourseCreate,
    CoursePublic,
    CoursesPublic,
    CourseUpdate,
    Enrollment,
    Message,
    StudentGroupMembership,
    UserRole,
)
from app.services import vscode_manager
from app.services.vscode_manager import VSCodeManagerError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/courses", tags=["courses"])


def _student_enrolled_courses(session, student_id: uuid.UUID):
    """Subquery: course IDs the student is enrolled in via their group."""
    membership = session.exec(
        select(StudentGroupMembership).where(
            StudentGroupMembership.student_id == student_id
        )
    ).first()
    if not membership:
        return select(Enrollment.course_id).where(False)  # empty
    return select(Enrollment.course_id).where(
        Enrollment.group_id == membership.group_id
    )


@router.get("/", response_model=CoursesPublic)
def list_courses(
    session: SessionDep,
    current_user: CurrentUser,
    skip: int = 0,
    limit: int = 100,
) -> Any:
    if current_user.role == UserRole.ADMIN:
        count_q = select(func.count()).select_from(Course)
        data_q = select(Course)
    elif current_user.role == UserRole.PROFESSOR:
        count_q = (
            select(func.count())
            .select_from(Course)
            .where(Course.professor_id == current_user.id)
        )
        data_q = select(Course).where(
            Course.professor_id == current_user.id
        )
    else:
        # Student: courses where the student's group is enrolled
        enrolled = _student_enrolled_courses(session, current_user.id)
        count_q = (
            select(func.count())
            .select_from(Course)
            .where(Course.id.in_(enrolled))
        )
        data_q = select(Course).where(Course.id.in_(enrolled))

    count = session.exec(count_q).one()
    courses = session.exec(
        data_q.offset(skip)
        .limit(limit)
        .order_by(col(Course.created_at).desc())
    ).all()
    return CoursesPublic(data=courses, count=count)


@router.get("/{course_id}", response_model=CoursePublic)
def get_course(
    session: SessionDep,
    current_user: CurrentUser,
    course_id: uuid.UUID,
) -> Any:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role == UserRole.STUDENT:
        membership = session.exec(
            select(StudentGroupMembership).where(
                StudentGroupMembership.student_id == current_user.id
            )
        ).first()
        if not membership:
            raise HTTPException(
                status_code=403, detail="Not enrolled in this course"
            )
        enrolled = session.exec(
            select(Enrollment).where(
                Enrollment.group_id == membership.group_id,
                Enrollment.course_id == course_id,
            )
        ).first()
        if not enrolled:
            raise HTTPException(
                status_code=403, detail="Not enrolled in this course"
            )
    elif (
        current_user.role == UserRole.PROFESSOR
        and course.professor_id != current_user.id
    ):
        raise HTTPException(status_code=403, detail="Not your course")
    return course


@router.post("/", response_model=CoursePublic)
def create_course(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    course_in: CourseCreate,
) -> Any:
    course = Course.model_validate(
        course_in, update={"professor_id": current_user.id}
    )
    session.add(course)
    session.commit()
    session.refresh(course)
    return course


@router.patch("/{course_id}", response_model=CoursePublic)
def update_course(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    course_id: uuid.UUID,
    course_in: CourseUpdate,
) -> Any:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if (
        current_user.role != UserRole.ADMIN
        and course.professor_id != current_user.id
    ):
        raise HTTPException(status_code=403, detail="Not your course")
    course.sqlmodel_update(course_in.model_dump(exclude_unset=True))
    session.add(course)
    session.commit()
    session.refresh(course)
    return course


@router.delete("/{course_id}")
async def delete_course(
    session: SessionDep,
    current_user: AdminUser,
    course_id: uuid.UUID,
) -> Message:
    """Delete a course. Admin-only. Cascades to assignments (via SQL) and
    stops any running workspace instances tied to those assignments."""
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")

    # Stop and remove every running workspace tied to an assignment in this
    # course. Failures here are logged but don't block the deletion — the
    # operator can clean up orphans from the Workspaces page.
    assignments = session.exec(
        select(Assignment).where(Assignment.course_id == course_id)
    ).all()
    stopped = 0
    for a in assignments:
        if not a.vm_assignment_id:
            continue
        try:
            instances = await vscode_manager.list_instances(
                assignment_id=a.vm_assignment_id
            )
        except VSCodeManagerError as e:
            logger.warning(
                "Failed to list instances for assignment %s: %s", a.id, e.detail
            )
            continue
        for inst in instances or []:
            instance_id = inst.get("instance_id")
            if not instance_id:
                continue
            try:
                await vscode_manager.delete_instance(instance_id)
                stopped += 1
            except VSCodeManagerError as e:
                logger.warning(
                    "Failed to delete instance %s: %s", instance_id, e.detail
                )

    session.delete(course)
    session.commit()
    suffix = f" Stopped {stopped} running workspace(s)." if stopped else ""
    return Message(message=f"Course deleted successfully.{suffix}")
