from typing import Optional
import uuid
from datetime import datetime, timezone
from enum import Enum

from pydantic import EmailStr
from sqlalchemy import Column, DateTime, LargeBinary, Text, JSON, UniqueConstraint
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
    moss_user_id: int | None = None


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
    moss_user_id: int | None = None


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
    submissions: list["Submission"] = Relationship(back_populates="student")
    notifications: list["Notification"] = Relationship(
        back_populates="user", cascade_delete=True
    )
    # A student belongs to at most one group (enforced by unique constraint
    # on StudentGroupMembership.student_id)
    group_membership: Optional["StudentGroupMembership"] = Relationship(
        back_populates="student",
        sa_relationship_kwargs={"uselist": False},
    )


class UserPublic(UserBase):
    id: uuid.UUID
    created_at: datetime | None = None


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


# ═══════════════════════════════════════════════════════════════
#  Student Group
# ═══════════════════════════════════════════════════════════════

class StudentGroupBase(SQLModel):
    name: str = Field(max_length=255)


class StudentGroupCreate(StudentGroupBase):
    pass


class StudentGroupUpdate(SQLModel):
    name: str | None = Field(default=None, max_length=255)


class StudentGroup(StudentGroupBase, table=True):
    __tablename__ = "student_group"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    memberships: list["StudentGroupMembership"] = Relationship(
        back_populates="group", cascade_delete=True
    )
    enrollments: list["Enrollment"] = Relationship(
        back_populates="group", cascade_delete=True
    )
    assignment_groups: list["AssignmentGroup"] = Relationship(
        back_populates="group", cascade_delete=True
    )


class StudentGroupPublic(StudentGroupBase):
    id: uuid.UUID
    created_at: datetime
    member_count: int = 0


class StudentGroupDetail(StudentGroupBase):
    id: uuid.UUID
    created_at: datetime
    members: list[UserPublic] = []


class StudentGroupsPublic(SQLModel):
    data: list[StudentGroupPublic]
    count: int


class AddGroupMembers(SQLModel):
    student_ids: list[uuid.UUID]


# ═══════════════════════════════════════════════════════════════
#  Student Group Membership (student ↔ group, one group per student)
# ═══════════════════════════════════════════════════════════════

class StudentGroupMembership(SQLModel, table=True):
    __tablename__ = "student_group_membership"
    __table_args__ = (
        UniqueConstraint("student_id", name="uq_student_one_group"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    student_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    group_id: uuid.UUID = Field(
        foreign_key="student_group.id", nullable=False, ondelete="CASCADE"
    )
    joined_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    student: User = Relationship(back_populates="group_membership")
    group: StudentGroup = Relationship(back_populates="memberships")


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
#  Enrollment (Group ↔ Course)
# ═══════════════════════════════════════════════════════════════

class Enrollment(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("group_id", "course_id", name="uq_enrollment"),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    group_id: uuid.UUID = Field(foreign_key="student_group.id", nullable=False)
    course_id: uuid.UUID = Field(
        foreign_key="course.id", nullable=False, ondelete="CASCADE"
    )
    enrolled_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    group: StudentGroup = Relationship(back_populates="enrollments")
    course: Course = Relationship(back_populates="enrollments")


class EnrollmentPublic(SQLModel):
    id: uuid.UUID
    group_id: uuid.UUID
    course_id: uuid.UUID
    enrolled_at: datetime


class EnrollmentWithGroup(EnrollmentPublic):
    """Enriched enrollment response that includes group name and member count."""
    group_name: str
    member_count: int = 0


class EnrollGroups(SQLModel):
    group_ids: list[uuid.UUID]


# ═══════════════════════════════════════════════════════════════
#  MOSS Configuration Schema
# ═══════════════════════════════════════════════════════════════

class MossConfigSchema(SQLModel):
    """Default MOSS configuration values."""
    language: str = "c"
    ignore_limit: int = 10
    num_matching: int = 250
    directory_mode: bool = True
    comment: str = ""
    experimental: bool = False
    base_file_patterns: list[str] = []


# ═══════════════════════════════════════════════════════════════
#  Assignment
# ═══════════════════════════════════════════════════════════════

class AssignmentBase(SQLModel):
    title: str = Field(max_length=255)
    description: str | None = Field(default=None, sa_column=Column(Text))
    max_points: int = Field(default=100, ge=0)
    # When False, student workspace pods launched for this assignment have
    # their internet (external) egress blocked — they can only reach
    # in-cluster services. Defaults to True (unrestricted), matching the
    # platform's previous behaviour.
    internet_allowed: bool = Field(default=True)
    # When False, student workspace pods for this assignment do NOT mount the
    # per-user shared directory (the scratch space shared across a student's
    # pods/assignments). Defaults to True, matching prior behaviour.
    shared_dir_allowed: bool = Field(default=True)
    # When True, this assignment is locked down behind Safe Exam Browser (SEB):
    # students may only enter/start it from within SEB, the platform refuses to
    # launch a workspace for requests that don't carry valid SEB keys, and the
    # in-app navigation is hidden so they cannot reach other assignments while
    # the exam is running. Defaults to False (no SEB requirement).
    seb_required: bool = Field(default=False)
    # When True, student workspace pods for this assignment get the `ai-learning`
    # Socratic tutor extension installed and configured at launch (pointed at the
    # in-cluster ADK agents service). Defaults to False — opt-in per assignment.
    ai_tutor_enabled: bool = Field(default=False)


class AssignmentCreate(AssignmentBase):
    course_id: uuid.UUID
    image_name: str | None = None
    deadline: datetime | None = None


class AssignmentUpdate(SQLModel):
    title: str | None = Field(default=None, max_length=255)
    description: str | None = None
    deadline: datetime | None = None
    max_points: int | None = Field(default=None, ge=0)
    image_name: str | None = None
    internet_allowed: bool | None = None
    shared_dir_allowed: bool | None = None
    seb_required: bool | None = None
    ai_tutor_enabled: bool | None = None
    # Safe Exam Browser keys (professor-only). The Config Key and Browser Exam
    # Key(s) are copy-pasted from the SEB Config Tool and used to verify the
    # X-SafeExamBrowser-* request headers. Browser Exam Keys are newline-
    # separated (one per SEB build/platform the professor supports).
    seb_config_key: str | None = None
    seb_browser_exam_keys: str | None = None


class Assignment(AssignmentBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    course_id: uuid.UUID = Field(
        foreign_key="course.id", nullable=False, ondelete="CASCADE"
    )
    image_name: str | None = Field(default=None, max_length=200)
    # SEB keys are kept on the table (and exposed only to the owning professor
    # via a dedicated endpoint) so they never leak to students in the public
    # assignment payload.
    seb_config_key: str | None = Field(default=None, max_length=200)
    seb_browser_exam_keys: str | None = Field(default=None, sa_column=Column(Text))
    # The exam .seb config file the professor saved in the SEB Config Tool and
    # uploaded back. Served to students for launch so their file's Config Key
    # matches the key pasted above. Stored as bytes (no need to expose it).
    seb_config_file: bytes | None = Field(
        default=None, sa_column=Column(LargeBinary)
    )
    status: AssignmentStatus = Field(default=AssignmentStatus.DRAFT)
    deadline: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    pipeline_config: dict | None = Field(default=None, sa_column=Column(JSON))
    evaluation_uploaded: bool = Field(default=False)
    # Whether the professor has uploaded a course-material archive for this
    # assignment (the per-assignment PDF RAG corpus the AI tutor's feedback
    # agent cites). Set by the course-materials upload route.
    course_materials_uploaded: bool = Field(default=False)
    vm_assignment_id: str | None = Field(default=None, max_length=200)
    moss_config: dict | None = Field(default=None, sa_column=Column(JSON))
    moss_result: dict | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    published_at: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )

    course: Course = Relationship(back_populates="assignments")
    submissions: list["Submission"] = Relationship(
        back_populates="assignment", cascade_delete=True
    )
    visible_groups: list["AssignmentGroup"] = Relationship(
        back_populates="assignment", cascade_delete=True
    )


class AssignmentPublic(AssignmentBase):
    id: uuid.UUID
    course_id: uuid.UUID
    image_name: str | None
    status: AssignmentStatus
    deadline: datetime | None
    evaluation_uploaded: bool
    course_materials_uploaded: bool = False
    created_at: datetime
    published_at: datetime | None
    # True when the requesting student has finished (locked themselves out of)
    # this assignment. Always False for professors/admins and in list views.
    finished_by_me: bool = False


class AssignmentsPublic(SQLModel):
    data: list[AssignmentPublic]
    count: int


class PublishAssignmentBody(SQLModel):
    """Body for publishing an assignment — specifies which enrolled groups
    will be able to see it."""
    group_ids: list[uuid.UUID]


class SebConfigPublic(SQLModel):
    """Professor-only view of an assignment's Safe Exam Browser keys, returned
    by GET /assignments/{id}/seb-config so the settings dialog can pre-fill the
    Config Key / Browser Exam Keys / quit URL without leaking them to students."""
    seb_required: bool = False
    seb_config_key: str | None = None
    seb_browser_exam_keys: str | None = None
    # Whether the professor has uploaded the SEB Config Tool's saved .seb that
    # students download for launch.
    seb_config_uploaded: bool = False


# ═══════════════════════════════════════════════════════════════
#  Assignment ↔ Group visibility (many-to-many)
# ═══════════════════════════════════════════════════════════════

class AssignmentGroup(SQLModel, table=True):
    __tablename__ = "assignment_group"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id", "group_id", name="uq_assignment_group"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    assignment_id: uuid.UUID = Field(
        foreign_key="assignment.id", nullable=False, ondelete="CASCADE"
    )
    group_id: uuid.UUID = Field(
        foreign_key="student_group.id", nullable=False, ondelete="CASCADE"
    )
    assignment: Assignment = Relationship(back_populates="visible_groups")
    group: StudentGroup = Relationship(back_populates="assignment_groups")


class AssignmentGroupPublic(SQLModel):
    group_id: uuid.UUID
    group_name: str


# ═══════════════════════════════════════════════════════════════
#  Assignment completion (per-student exam lock-out)
# ═══════════════════════════════════════════════════════════════

class AssignmentCompletion(SQLModel, table=True):
    """Records that a student has finished an assignment and is locked out of
    re-entering it. Created when the student ends their Safe Exam Browser exam
    session via "Finish & Exit". One row per (assignment, student)."""
    __tablename__ = "assignment_completion"
    __table_args__ = (
        UniqueConstraint(
            "assignment_id", "student_id", name="uq_assignment_completion"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    assignment_id: uuid.UUID = Field(
        foreign_key="assignment.id", nullable=False, ondelete="CASCADE"
    )
    student_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    finished_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )


# ═══════════════════════════════════════════════════════════════
#  Submission
# ═══════════════════════════════════════════════════════════════

class Submission(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    vm_submission_id: str = Field(unique=True, max_length=200)
    assignment_id: uuid.UUID = Field(
        foreign_key="assignment.id", nullable=False, ondelete="CASCADE"
    )
    student_id: uuid.UUID = Field(foreign_key="user.id", nullable=False)
    instance_id: str | None = Field(default=None, max_length=200)
    status: SubmissionStatus = Field(default=SubmissionStatus.PENDING)
    earned_points: float | None = None
    total_points: float | None = None
    percentage: float | None = None
    report: dict | None = Field(default=None, sa_column=Column(JSON))
    is_late: bool = Field(default=False)
    submitted_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
    evaluated_at: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )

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
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    type: NotificationType
    title: str = Field(max_length=255)
    message: str = Field(sa_column=Column(Text))
    is_read: bool = Field(default=False)
    related_url: str | None = None
    created_at: datetime = Field(
        default_factory=utcnow, sa_type=DateTime(timezone=True)
    )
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
