import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, ProfessorUser, SessionDep
from app.core import seb
from app.services import adk_agents, vscode_manager
from app.services.adk_agents import ADKAgentsError
from app.services.vscode_manager import VSCodeManagerError
from app.models import (
    Assignment,
    AssignmentCompletion,
    AssignmentCreate,
    AssignmentGroup,
    AssignmentGroupPublic,
    AssignmentPublic,
    AssignmentsPublic,
    AssignmentStatus,
    AssignmentUpdate,
    Course,
    Enrollment,
    Message,
    Notification,
    NotificationType,
    PublishAssignmentBody,
    SebConfigPublic,
    StudentGroup,
    StudentGroupMembership,
    UserRole,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assignments", tags=["assignments"])


# ── Helpers ────────────────────────────────────────────────────

def _check_course_ownership(session, current_user, course_id):
    course = session.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    if current_user.role != UserRole.ADMIN and course.professor_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your course")
    return course


def _student_group_id(session, student_id: uuid.UUID) -> uuid.UUID | None:
    """Return the group_id for a student, or None."""
    membership = session.exec(
        select(StudentGroupMembership).where(
            StudentGroupMembership.student_id == student_id
        )
    ).first()
    return membership.group_id if membership else None


def _student_visible_assignment_ids(session, student_id: uuid.UUID):
    """Subquery: assignment IDs visible to a student via their group."""
    group_id = _student_group_id(session, student_id)
    if group_id is None:
        return []
    return select(AssignmentGroup.assignment_id).where(
        AssignmentGroup.group_id == group_id
    )


def _has_finished(session, assignment_id: uuid.UUID, student_id: uuid.UUID) -> bool:
    """True when the student has finished (locked out of) this assignment."""
    return session.exec(
        select(AssignmentCompletion).where(
            AssignmentCompletion.assignment_id == assignment_id,
            AssignmentCompletion.student_id == student_id,
        )
    ).first() is not None


def _assert_can_view(session, current_user, a: Assignment) -> None:
    """Raise 403/404 unless the user may view this assignment (same rules as
    GET /assignments/{id})."""
    if current_user.role == UserRole.STUDENT:
        group_id = _student_group_id(session, current_user.id)
        if group_id is None:
            raise HTTPException(status_code=403, detail="Not in any group")
        enrolled = session.exec(
            select(Enrollment).where(
                Enrollment.group_id == group_id,
                Enrollment.course_id == a.course_id,
            )
        ).first()
        if not enrolled:
            raise HTTPException(status_code=403, detail="Not enrolled")
        if a.status not in (AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED):
            raise HTTPException(status_code=403, detail="Assignment not available")
        visible = session.exec(
            select(AssignmentGroup).where(
                AssignmentGroup.assignment_id == a.id,
                AssignmentGroup.group_id == group_id,
            )
        ).first()
        if not visible:
            raise HTTPException(
                status_code=403,
                detail="Assignment not available for your group",
            )
    elif current_user.role == UserRole.PROFESSOR:
        course = session.get(Course, a.course_id)
        if course and course.professor_id != current_user.id:
            raise HTTPException(status_code=403, detail="Not your course")


# ── List assignments ──────────────────────────────────────────

@router.get("/", response_model=AssignmentsPublic)
def list_assignments(
    session: SessionDep,
    current_user: CurrentUser,
    course_id: uuid.UUID | None = None,
    skip: int = 0,
    limit: int = 100,
) -> Any:
    base = select(Assignment)
    cnt = select(func.count()).select_from(Assignment)

    if course_id:
        base = base.where(Assignment.course_id == course_id)
        cnt = cnt.where(Assignment.course_id == course_id)

    if current_user.role == UserRole.STUDENT:
        group_id = _student_group_id(session, current_user.id)
        if group_id is None:
            return AssignmentsPublic(data=[], count=0)

        # Courses the student's group is enrolled in
        enrolled = select(Enrollment.course_id).where(
            Enrollment.group_id == group_id
        )
        # Assignments where the student's group has been granted visibility
        visible = select(AssignmentGroup.assignment_id).where(
            AssignmentGroup.group_id == group_id
        )
        allowed_statuses = [AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED]

        base = base.where(
            Assignment.course_id.in_(enrolled),
            Assignment.status.in_(allowed_statuses),
            Assignment.id.in_(visible),
        )
        cnt = cnt.where(
            Assignment.course_id.in_(enrolled),
            Assignment.status.in_(allowed_statuses),
            Assignment.id.in_(visible),
        )
    elif current_user.role == UserRole.PROFESSOR:
        owned = select(Course.id).where(
            Course.professor_id == current_user.id
        )
        base = base.where(Assignment.course_id.in_(owned))
        cnt = cnt.where(Assignment.course_id.in_(owned))

    count = session.exec(cnt).one()
    data = session.exec(
        base.offset(skip)
        .limit(limit)
        .order_by(col(Assignment.created_at).desc())
    ).all()
    return AssignmentsPublic(data=data, count=count)


# ── Get single assignment ─────────────────────────────────────

@router.get("/{assignment_id}", response_model=AssignmentPublic)
def get_assignment(
    session: SessionDep,
    current_user: CurrentUser,
    assignment_id: uuid.UUID,
) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")

    if current_user.role == UserRole.STUDENT:
        group_id = _student_group_id(session, current_user.id)
        if group_id is None:
            raise HTTPException(status_code=403, detail="Not in any group")
        # Check enrollment
        enrolled = session.exec(
            select(Enrollment).where(
                Enrollment.group_id == group_id,
                Enrollment.course_id == a.course_id,
            )
        ).first()
        if not enrolled:
            raise HTTPException(status_code=403, detail="Not enrolled")
        if a.status not in (AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED):
            raise HTTPException(status_code=403, detail="Assignment not available")
        # Check group visibility
        visible = session.exec(
            select(AssignmentGroup).where(
                AssignmentGroup.assignment_id == a.id,
                AssignmentGroup.group_id == group_id,
            )
        ).first()
        if not visible:
            raise HTTPException(
                status_code=403,
                detail="Assignment not available for your group",
            )
        # Surface the student's own lock-out state so the UI can show the
        # "finished" panel instead of the workspace / SEB gate.
        result = AssignmentPublic.model_validate(a)
        result.finished_by_me = _has_finished(session, a.id, current_user.id)
        return result
    elif current_user.role == UserRole.PROFESSOR:
        course = session.get(Course, a.course_id)
        if course and course.professor_id != current_user.id:
            raise HTTPException(status_code=403, detail="Not your course")

    return a


# ── Get assignment visible groups ─────────────────────────────

@router.get(
    "/{assignment_id}/groups", response_model=list[AssignmentGroupPublic]
)
def get_assignment_groups(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """List which groups have visibility for this assignment."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)

    ags = session.exec(
        select(AssignmentGroup).where(
            AssignmentGroup.assignment_id == assignment_id
        )
    ).all()
    result = []
    for ag in ags:
        group = session.get(StudentGroup, ag.group_id)
        if group:
            result.append(
                AssignmentGroupPublic(
                    group_id=group.id, group_name=group.name
                )
            )
    return result


# ── Safe Exam Browser config ──────────────────────────────────

@router.get("/{assignment_id}/seb-config", response_model=SebConfigPublic)
def get_seb_config(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """Professor-only: read back this assignment's SEB keys for editing."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    return SebConfigPublic(
        seb_required=a.seb_required,
        seb_config_key=a.seb_config_key,
        seb_browser_exam_keys=a.seb_browser_exam_keys,
        seb_config_uploaded=a.seb_config_file is not None,
    )


@router.get("/{assignment_id}/seb-file")
def download_seb_file(
    session: SessionDep,
    current_user: CurrentUser,
    assignment_id: uuid.UUID,
    starter: bool = False,
) -> Any:
    """Download a .seb config to launch SEB for this assignment.

    Default: the file students use to launch — the professor's uploaded SEB
    Config Tool file when present (so its Config Key matches the pasted key),
    otherwise the generated starter. ``?starter=true`` always returns the
    freshly generated starter the professor loads into the SEB Config Tool.
    """
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _assert_can_view(session, current_user, a)

    if not starter and a.seb_config_file:
        data = a.seb_config_file
    else:
        data = seb.generate_seb_file(a)
    filename = f"assignment-{a.id}.seb"
    return Response(
        content=data,
        media_type="application/seb",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.post("/{assignment_id}/seb-file", response_model=Message)
async def upload_seb_file(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    file: UploadFile = File(...),
) -> Any:
    """Professor uploads the .seb saved by the SEB Config Tool. Students then
    download this exact file to launch, so its Config Key matches the key the
    professor pasted into the assignment."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large")
    a.seb_config_file = content
    session.add(a)
    session.commit()
    return Message(message="SEB config uploaded")


# ── AI tutor course materials (per-assignment PDF RAG corpus) ──

@router.post("/{assignment_id}/course-materials", response_model=Message)
async def upload_course_materials(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    file: UploadFile = File(...),
) -> Any:
    """Professor uploads a course-material archive (.zip/.tar.gz of PDFs, or a
    single .pdf) for this assignment. It is forwarded to the ADK agents service,
    which (re)builds the assignment-scoped RAG index the AI tutor's feedback
    agent cites. Replaces any previously uploaded corpus for this assignment."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    if not a.vm_assignment_id:
        raise HTTPException(
            status_code=400, detail="Assignment not linked to vscode-manager"
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(content) > 200 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Archive too large (max 200MB)")

    try:
        stats = await adk_agents.ingest_course(
            a.vm_assignment_id, content, file.filename or "course.zip"
        )
    except ADKAgentsError as e:
        raise HTTPException(status_code=e.status_code, detail=f"adk-agents: {e.detail}")

    a.course_materials_uploaded = True
    session.add(a)
    session.commit()
    files = stats.get("files", stats.get("uploaded_pdfs", 0))
    chunks = stats.get("chunks", 0)
    return Message(
        message=f"Course materials indexed: {files} PDF(s), {chunks} chunk(s)."
    )


@router.get("/{assignment_id}/course-materials")
async def course_materials_status(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    """Professor-only: current AI-tutor RAG index stats for this assignment."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    if not a.vm_assignment_id:
        return {"uploaded": a.course_materials_uploaded, "count": 0}
    try:
        status = await adk_agents.ingest_status(a.vm_assignment_id)
    except ADKAgentsError:
        status = {"count": 0}
    return {"uploaded": a.course_materials_uploaded, **status}


# ── Finish assignment (student exam lock-out) ─────────────────

@router.post("/{assignment_id}/finish", response_model=Message)
async def finish_assignment(
    session: SessionDep,
    current_user: CurrentUser,
    assignment_id: uuid.UUID,
    instance_id: str | None = Form(None),
) -> Any:
    """Mark this assignment as finished for the current student, locking them
    out of re-entering it (no new workspace can be launched). Idempotent.

    If the student still has a running workspace, it is captured (on-close
    snapshot) and torn down here, so the professor can review a finished
    student's work exactly like a normal close — same flow whether or not SEB
    is enabled.
    """
    if current_user.role != UserRole.STUDENT:
        raise HTTPException(
            status_code=403, detail="Only students can finish an assignment"
        )
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _assert_can_view(session, current_user, a)

    if not _has_finished(session, assignment_id, current_user.id):
        session.add(
            AssignmentCompletion(
                assignment_id=assignment_id, student_id=current_user.id
            )
        )
        session.commit()

    # Snapshot + delete the student's own workspace (verifying ownership first),
    # producing the same on-close capture the close teardown would.
    if instance_id and a.vm_assignment_id:
        user_slug = current_user.email.split("@")[0].lower().replace(".", "-")
        try:
            status = await vscode_manager.get_instance_status(instance_id)
            if status.get("user_id", "").startswith(user_slug):
                await vscode_manager.capture_close_instance(
                    instance_id, a.vm_assignment_id, user_slug
                )
        except VSCodeManagerError as e:
            logger.warning(
                f"Finish capture for assignment {a.id} failed: {e.detail}"
            )

    return Message(message="Assignment finished")


# ── Create assignment ─────────────────────────────────────────

@router.post("/", response_model=AssignmentPublic)
def create_assignment(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    body: AssignmentCreate,
) -> Any:
    _check_course_ownership(session, current_user, body.course_id)
    slug = f"assign-{uuid.uuid4().hex[:8]}"
    assignment = Assignment.model_validate(
        body, update={"vm_assignment_id": slug}
    )
    session.add(assignment)
    session.commit()
    session.refresh(assignment)
    return assignment


# ── Update assignment ─────────────────────────────────────────

@router.patch("/{assignment_id}", response_model=AssignmentPublic)
def update_assignment(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    body: AssignmentUpdate,
) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    a.sqlmodel_update(body.model_dump(exclude_unset=True))

    # SEB keys and the uploaded exam config must go together: a pasted key with
    # no uploaded file means students download the starter (whose Config Key
    # won't match); an uploaded file with no key silently falls back to the weak
    # user-agent check. Require both, or neither (neither = UA fallback).
    if a.seb_required:
        has_key = bool(a.seb_config_key or a.seb_browser_exam_keys)
        has_file = a.seb_config_file is not None
        if has_key and not has_file:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Upload the .seb file you saved in the SEB Config Tool — a "
                    "Config/Browser Exam Key is set but no exam config is uploaded."
                ),
            )
        if has_file and not has_key:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Paste the Config Key (and/or Browser Exam Key) for the "
                    "uploaded exam config."
                ),
            )

    session.add(a)
    session.commit()
    session.refresh(a)
    return a


# ── Publish assignment (with group selection) ─────────────────

@router.post("/{assignment_id}/publish", response_model=AssignmentPublic)
def publish_assignment(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    body: PublishAssignmentBody,
) -> Any:
    """Publish an assignment, making it visible only to the specified groups.
    The groups must be enrolled in the assignment's course."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if a.status != AssignmentStatus.DRAFT:
        raise HTTPException(
            status_code=400, detail="Only drafts can be published"
        )
    course = _check_course_ownership(session, current_user, a.course_id)

    if not body.group_ids:
        raise HTTPException(
            status_code=400,
            detail="At least one group must be selected for publishing",
        )

    # Validate all groups are enrolled in this course
    enrolled_group_ids = set(
        session.exec(
            select(Enrollment.group_id).where(
                Enrollment.course_id == a.course_id
            )
        ).all()
    )
    for gid in body.group_ids:
        if gid not in enrolled_group_ids:
            raise HTTPException(
                status_code=400,
                detail=f"Group {gid} is not enrolled in this course",
            )

    a.status = AssignmentStatus.PUBLISHED
    a.published_at = datetime.now(timezone.utc)
    session.add(a)

    # Create visibility entries
    for gid in body.group_ids:
        ag = AssignmentGroup(assignment_id=a.id, group_id=gid)
        session.add(ag)

    # Notify students in the selected groups
    for gid in body.group_ids:
        memberships = session.exec(
            select(StudentGroupMembership).where(
                StudentGroupMembership.group_id == gid
            )
        ).all()
        for m in memberships:
            n = Notification(
                user_id=m.student_id,
                type=NotificationType.NEW_ASSIGNMENT,
                title=f"New Assignment: {a.title}",
                message=(
                    f"A new assignment '{a.title}' has been published "
                    f"in {course.name}."
                ),
                related_url=f"/assignments/{a.id}",
            )
            session.add(n)

    session.commit()
    session.refresh(a)
    return a


# ── Close assignment ──────────────────────────────────────────

@router.post("/{assignment_id}/close", response_model=AssignmentPublic)
async def close_assignment(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Any:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if a.status != AssignmentStatus.PUBLISHED:
        raise HTTPException(
            status_code=400,
            detail="Only published assignments can be closed",
        )
    _check_course_ownership(session, current_user, a.course_id)
    a.status = AssignmentStatus.CLOSED
    session.add(a)
    session.commit()
    session.refresh(a)

    # Tear down any live student workspaces for this assignment: vscode-manager
    # captures each pod's current /workspace to MinIO (so in-progress work is
    # reviewable) and then deletes the Deployment/Service/Ingress, so saved
    # workspace links stop working and students can no longer connect or write.
    if a.vm_assignment_id:
        try:
            await vscode_manager.close_teardown(a.vm_assignment_id)
        except VSCodeManagerError as e:
            logger.warning(
                f"Workspace teardown for assignment {a.id} failed: {e.detail}"
            )

    return a


# ── Preview evaluation (professor testing a draft) ─────────────

@router.post("/{assignment_id}/preview-eval")
async def preview_eval(
    *,
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    instance_id: str = Form(...),
) -> Any:
    """Run the evaluation pipeline against the professor's preview workspace.

    A throwaway test of the evaluation bundle (no submission record, no MinIO
    archive, no MOSS snapshot) so the professor can verify the pipeline grades
    a correct solution as expected before publishing.
    """
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    if not a.evaluation_uploaded:
        raise HTTPException(
            status_code=400,
            detail="No evaluation bundle configured for this assignment",
        )
    if not a.vm_assignment_id:
        raise HTTPException(
            status_code=400, detail="Assignment not linked to vscode-manager"
        )

    try:
        result = await vscode_manager.create_submission(
            assignment_id=a.vm_assignment_id,
            instance_id=instance_id,
            preview=True,
        )
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=f"vscode-manager: {e.detail}")

    return {
        "vm_submission_id": result["submission_id"],
        "status": result.get("status", "Pending"),
    }


@router.get("/{assignment_id}/preview-eval/{vm_submission_id}")
async def preview_eval_result(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
    vm_submission_id: str,
) -> Any:
    """Fetch the result/report of a preview evaluation run."""
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    _check_course_ownership(session, current_user, a.course_id)
    try:
        return await vscode_manager.get_submission_result(vm_submission_id)
    except VSCodeManagerError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


# ── Delete assignment ─────────────────────────────────────────

@router.delete("/{assignment_id}")
def delete_assignment(
    session: SessionDep,
    current_user: ProfessorUser,
    assignment_id: uuid.UUID,
) -> Message:
    a = session.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="Assignment not found")
    if a.status not in (AssignmentStatus.DRAFT, AssignmentStatus.ARCHIVED):
        raise HTTPException(
            status_code=400,
            detail="Can only delete draft or archived assignments",
        )
    _check_course_ownership(session, current_user, a.course_id)
    session.delete(a)
    session.commit()
    return Message(message="Assignment deleted successfully")
