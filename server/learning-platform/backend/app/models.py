import uuid
from datetime import datetime, timezone
from enum import Enum

from pydantic import EmailStr
from sqlalchemy import Column, DateTime, Text, JSON, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── Enums ──────────────────────────────────────────────────────

class UserRole(str, Enum):
    ADMIN = "admin"
    PROFESSOR = "professor"
    STUDENT = "student"


class AssignmentStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CLOSED = "closed"
    ARCHIVED = "archived"


class SubmissionStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class NotificationType(str, Enum):
    NEW_ASSIGNMENT = "new_assignment"
    DEADLINE_APPROACHING = "deadline_approaching"
    RESULTS_AVAILABLE = "results_available"
    PLAGIARISM_ALERT = "plagiarism_alert"
    SYSTEM = "system"


# ═══════════════════════════════════════════════════════════════
#  User
# ═══════════════════════════════════════════════════════════════

class UserBase(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = True
    is_superuser: bool = False
    full_name: str | None = Field(default=None, max_length=255)
    role: UserRole = Field(default=UserRole.STUDENT)


class UserCreate(UserBase):
    password: str = Field(min_length=8, max_length=128)


class UserRegister(SQLModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)


class UserUpdate(UserBase):
    email: EmailStr | None = Field(default=None, max_length=255)  # type: ignore
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserUpdateMe(SQLModel):
    full_name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = Field(default=None, max_length=255)


class UpdatePassword(SQLModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str
    created_at: datetime | None = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    taught_courses: list["Course"] = Relationship(back_populates="professor")
    enrollments: list["Enrollment"] = Relationship(back_populates="student")
    submissions: list["Submission"] = Relationship(back_populates="student")
    notifications: list["Notification"] = Relationship(
        back_populates="user", cascade_delete=True
    )


class UserPublic(UserBase):
    id: uuid.UUID
    created_at: datetime | None = None


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


# ═══════════════════════════════════════════════════════════════
#  Course
# ═══════════════════════════════════════════════════════════════

class CourseBase(SQLModel):
    name: str = Field(max_length=255)
    code: str = Field(max_length=50)
    description: str | None = Field(default=None, sa_column=Column(Text))
    academic_year: str = Field(max_length=20)
    semester: int = Field(default=1, ge=1, le=2)


class CourseCreate(CourseBase):
    pass


class CourseUpdate(SQLModel):
    name: str | None = Field(default=None, max_length=255)
    code: str | None = Field(default=None, max_length=50)
    description: str | None = None
    academic_year: str | None = Field(default=None, max_length=20)
    semester: int | None = Field(default=None, ge=1, le=2)


class Course(CourseBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    professor_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    created_at: datetime | None = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    professor: User = Relationship(back_populates="taught_courses")
    enrollments: list["Enrollment"] = Relationship(
        back_populates="course", cascade_delete=True
    )
    assignments: list["Assignment"] = Relationship(
        back_populates="course", cascade_delete=True
    )


class CoursePublic(CourseBase):
    id: uuid.UUID
    professor_id: uuid.UUID
    created_at: datetime | None = None


class CoursesPublic(SQLModel):
    data: list[CoursePublic]
    count: int


# ═══════════════════════════════════════════════════════════════
#  Enrollment (Student ↔ Course)
# ═══════════════════════════════════════════════════════════════

class Enrollment(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("student_id", "course_id", name="uq_enrollment"),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    student_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    course_id: uuid.UUID = Field(foreign_key="course.id", nullable=False, ondelete="CASCADE")
    enrolled_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    student: User = Relationship(back_populates="enrollments")
    course: Course = Relationship(back_populates="enrollments")


class EnrollmentPublic(SQLModel):
    id: uuid.UUID
    student_id: uuid.UUID
    course_id: uuid.UUID
    enrolled_at: datetime


class EnrollmentWithStudent(EnrollmentPublic):
    """Enriched enrollment response that includes student name and email."""
    student_email: str
    student_name: str | None = None


class EnrollStudents(SQLModel):
    student_ids: list[uuid.UUID]


# ═══════════════════════════════════════════════════════════════
#  Assignment
# ═══════════════════════════════════════════════════════════════

class AssignmentBase(SQLModel):
    title: str = Field(max_length=255)
    description: str | None = Field(default=None, sa_column=Column(Text))
    max_points: int = Field(default=100, ge=0)


class AssignmentCreate(AssignmentBase):
    course_id: uuid.UUID
    image_name: str | None = None  # vscode-manager image name
    deadline: datetime | None = None


class AssignmentUpdate(SQLModel):
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    deadline: datetime | None = None
    max_points: int | None = Field(default=None, ge=0)
    image_name: str | None = None


class Assignment(AssignmentBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    course_id: uuid.UUID = Field(foreign_key="course.id", nullable=False, ondelete="CASCADE")
    image_name: str | None = Field(default=None, max_length=200)
    status: AssignmentStatus = Field(default=AssignmentStatus.DRAFT)
    deadline: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    # Stores the pipeline.json summary after eval upload
    pipeline_config: dict | None = Field(default=None, sa_column=Column(JSON))
    evaluation_uploaded: bool = Field(default=False)
    # The assignment_id string used in vscode-manager (slug)
    vm_assignment_id: str | None = Field(default=None, max_length=200)
    created_at: datetime = Field(default_factory=utcnow, sa_type=DateTime(timezone=True))
    published_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    course: Course = Relationship(back_populates="assignments")
    submissions: list["Submission"] = Relationship(back_populates="assignment")


class AssignmentPublic(AssignmentBase):
    id: uuid.UUID
    course_id: uuid.UUID
    image_name: str | None
    status: AssignmentStatus
    deadline: datetime | None
    evaluation_uploaded: bool
    created_at: datetime
    published_at: datetime | None


class AssignmentsPublic(SQLModel):
    data: list[AssignmentPublic]
    count: int


# ═══════════════════════════════════════════════════════════════
#  Submission
# ═══════════════════════════════════════════════════════════════

class Submission(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    # The submission_id returned by vscode-manager (e.g. "sub-alice-8b163b9b")
    vm_submission_id: str = Field(unique=True, max_length=200)
    assignment_id: uuid.UUID = Field(foreign_key="assignment.id", nullable=False)
    student_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    instance_id: str | None = Field(default=None, max_length=200)
    status: SubmissionStatus = Field(default=SubmissionStatus.PENDING)
    earned_points: float | None = None
    total_points: float | None = None
    percentage: float | None = None
    report: dict | None = Field(default=None, sa_column=Column(JSON))
    is_late: bool = Field(default=False)
    submitted_at: datetime = Field(default_factory=utcnow, sa_type=DateTime(timezone=True))
    evaluated_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    student: User = Relationship(back_populates="submissions")
    assignment: Assignment = Relationship(back_populates="submissions")


class SubmissionPublic(SQLModel):
    id: uuid.UUID
    vm_submission_id: str
    assignment_id: uuid.UUID
    student_id: uuid.UUID
    status: SubmissionStatus
    earned_points: float | None
    total_points: float | None
    percentage: float | None
    is_late: bool
    submitted_at: datetime
    evaluated_at: datetime | None


class SubmissionDetail(SubmissionPublic):
    report: dict | None = None


class SubmissionsPublic(SQLModel):
    data: list[SubmissionPublic]
    count: int


# ═══════════════════════════════════════════════════════════════
#  Notification
# ═══════════════════════════════════════════════════════════════

class Notification(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    type: NotificationType
    title: str = Field(max_length=255)
    message: str = Field(sa_column=Column(Text))
    is_read: bool = Field(default=False)
    related_url: str | None = None
    created_at: datetime = Field(default_factory=utcnow, sa_type=DateTime(timezone=True))
    user: User = Relationship(back_populates="notifications")


class NotificationPublic(SQLModel):
    id: uuid.UUID
    type: NotificationType
    title: str
    message: str
    is_read: bool
    related_url: str | None
    created_at: datetime


class NotificationsPublic(SQLModel):
    data: list[NotificationPublic]
    count: int
    unread_count: int


# ═══════════════════════════════════════════════════════════════
#  Auth models (kept from template)
# ═══════════════════════════════════════════════════════════════

class Message(SQLModel):
    message: str


class Token(SQLModel):
    access_token: str
    token_type: str = "bearer"


class TokenPayload(SQLModel):
    sub: str | None = None


class NewPassword(SQLModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)
