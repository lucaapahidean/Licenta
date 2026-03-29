import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app.api.deps import ProfessorUser, SessionDep
from app.models import (
    Course, Enrollment, EnrollmentPublic, EnrollmentWithStudent,
    EnrollStudents, Message, User, UserRole,
)

router = APIRouter(prefix="/courses/{course_id}/enrollments", tags=["enrollments"])


def _enrollment_with_student(enrollment: Enrollment, student: User) -> EnrollmentWithStudent:
    """Build the enriched enrollment response from an Enrollment + its Student."""
    return EnrollmentWithStudent(
        id=enrollment.id,
        student_id=enrollment.student_id,
        course_id=enrollment.course_id,
        enrolled_at=enrollment.enrolled_at,
        student_email=student.email,
        student_name=student.full_name,
    )


@router.get("/", response_model=list[EnrollmentWithStudent])
def list_enrollments(session: SessionDep, current_user: ProfessorUser, course_id: uuid.UUID) -> Any:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")

    enrollments = session.exec(select(Enrollment).where(Enrollment.course_id == course_id)).all()

    result = []
    for e in enrollments:
        student = session.get(User, e.student_id)
        if student:
            result.append(_enrollment_with_student(e, student))
    return result


@router.post("/", response_model=list[EnrollmentWithStudent])
def enroll_students(*, session: SessionDep, current_user: ProfessorUser, course_id: uuid.UUID, body: EnrollStudents) -> Any:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")

    created = []
    for sid in body.student_ids:
        student = session.get(User, sid)
        if not student or student.role != UserRole.STUDENT:
            continue
        existing = session.exec(select(Enrollment).where(
            Enrollment.student_id == sid, Enrollment.course_id == course_id
        )).first()
        if existing:
            continue
        e = Enrollment(student_id=sid, course_id=course_id)
        session.add(e)
        created.append((e, student))

    session.commit()

    result = []
    for e, student in created:
        session.refresh(e)
        result.append(_enrollment_with_student(e, student))
    return result


@router.delete("/{student_id}")
def unenroll_student(session: SessionDep, current_user: ProfessorUser, course_id: uuid.UUID, student_id: uuid.UUID) -> Message:
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")

    enrollment = session.exec(select(Enrollment).where(
        Enrollment.student_id == student_id, Enrollment.course_id == course_id
    )).first()
    if not enrollment:
        raise HTTPException(status_code=404, detail="Enrollment not found")
    session.delete(enrollment)
    session.commit()
    return Message(message="Student unenrolled successfully")
