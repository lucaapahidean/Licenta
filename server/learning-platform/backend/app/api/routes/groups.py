import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import col, func, select

from app.api.deps import AdminUser, CurrentUser, ProfessorUser, SessionDep
from app.models import (
    AddGroupMembers,
    Message,
    StudentGroup,
    StudentGroupCreate,
    StudentGroupDetail,
    StudentGroupMembership,
    StudentGroupPublic,
    StudentGroupsPublic,
    StudentGroupUpdate,
    User,
    UserPublic,
    UserRole,
)

router = APIRouter(prefix="/groups", tags=["groups"])


# ── Helpers ────────────────────────────────────────────────────

def _build_group_public(session, group: StudentGroup) -> StudentGroupPublic:
    count = session.exec(
        select(func.count())
        .select_from(StudentGroupMembership)
        .where(StudentGroupMembership.group_id == group.id)
    ).one()
    return StudentGroupPublic(
        id=group.id,
        name=group.name,
        created_at=group.created_at,
        member_count=count,
    )


def _build_group_detail(session, group: StudentGroup) -> StudentGroupDetail:
    memberships = session.exec(
        select(StudentGroupMembership).where(
            StudentGroupMembership.group_id == group.id
        )
    ).all()
    members = []
    for m in memberships:
        student = session.get(User, m.student_id)
        if student:
            members.append(UserPublic.model_validate(student))
    return StudentGroupDetail(
        id=group.id,
        name=group.name,
        created_at=group.created_at,
        members=members,
    )


# ── List groups (admin + professor can view) ───────────────────

@router.get("/", response_model=StudentGroupsPublic)
def list_groups(
    session: SessionDep,
    current_user: CurrentUser,
    skip: int = 0,
    limit: int = 100,
) -> Any:
    """List all student groups. Accessible by admins and professors."""
    if current_user.role not in (UserRole.ADMIN, UserRole.PROFESSOR):
        raise HTTPException(status_code=403, detail="Not enough privileges")

    count = session.exec(
        select(func.count()).select_from(StudentGroup)
    ).one()
    groups = session.exec(
        select(StudentGroup)
        .offset(skip)
        .limit(limit)
        .order_by(col(StudentGroup.name).asc())
    ).all()
    data = [_build_group_public(session, g) for g in groups]
    return StudentGroupsPublic(data=data, count=count)


# ── Get group detail ───────────────────────────────────────────

@router.get("/{group_id}", response_model=StudentGroupDetail)
def get_group(
    session: SessionDep, current_user: CurrentUser, group_id: uuid.UUID
) -> Any:
    """Get group details with member list. Accessible by admins and professors."""
    if current_user.role not in (UserRole.ADMIN, UserRole.PROFESSOR):
        raise HTTPException(status_code=403, detail="Not enough privileges")

    group = session.get(StudentGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    return _build_group_detail(session, group)


# ── Create group (admin only) ─────────────────────────────────

@router.post("/", response_model=StudentGroupPublic)
def create_group(
    *, session: SessionDep, current_user: AdminUser, body: StudentGroupCreate
) -> Any:
    """Create a new student group. Admin only."""
    group = StudentGroup.model_validate(body)
    session.add(group)
    session.commit()
    session.refresh(group)
    return _build_group_public(session, group)


# ── Update group (admin only) ─────────────────────────────────

@router.patch("/{group_id}", response_model=StudentGroupPublic)
def update_group(
    *,
    session: SessionDep,
    current_user: AdminUser,
    group_id: uuid.UUID,
    body: StudentGroupUpdate,
) -> Any:
    """Update a student group. Admin only."""
    group = session.get(StudentGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    group.sqlmodel_update(body.model_dump(exclude_unset=True))
    session.add(group)
    session.commit()
    session.refresh(group)
    return _build_group_public(session, group)


# ── Delete group (admin only) ─────────────────────────────────

@router.delete("/{group_id}")
def delete_group(
    session: SessionDep, current_user: AdminUser, group_id: uuid.UUID
) -> Message:
    """Delete a student group. Admin only."""
    group = session.get(StudentGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    session.delete(group)
    session.commit()
    return Message(message="Group deleted successfully")


# ── Add members (admin only) ──────────────────────────────────

@router.post("/{group_id}/members", response_model=StudentGroupDetail)
def add_members(
    *,
    session: SessionDep,
    current_user: AdminUser,
    group_id: uuid.UUID,
    body: AddGroupMembers,
) -> Any:
    """Add students to a group. A student can only be in one group at a time;
    adding them here removes them from any previous group. Admin only."""
    group = session.get(StudentGroup, group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    for sid in body.student_ids:
        student = session.get(User, sid)
        if not student or student.role != UserRole.STUDENT:
            continue

        # Remove from current group if any
        existing = session.exec(
            select(StudentGroupMembership).where(
                StudentGroupMembership.student_id == sid
            )
        ).first()
        if existing:
            if existing.group_id == group_id:
                continue  # already in this group
            session.delete(existing)
            # Emit the DELETE before the INSERT below. Otherwise SQLAlchemy's
            # unit of work orders the new membership's INSERT ahead of this
            # DELETE and the `uq_student_one_group` unique constraint on
            # student_id is violated when moving a student between groups.
            session.flush()

        membership = StudentGroupMembership(
            student_id=sid, group_id=group_id
        )
        session.add(membership)

    session.commit()
    return _build_group_detail(session, group)


# ── Remove a member (admin only) ──────────────────────────────

@router.delete("/{group_id}/members/{student_id}")
def remove_member(
    session: SessionDep,
    current_user: AdminUser,
    group_id: uuid.UUID,
    student_id: uuid.UUID,
) -> Message:
    """Remove a student from a group. Admin only."""
    membership = session.exec(
        select(StudentGroupMembership).where(
            StudentGroupMembership.student_id == student_id,
            StudentGroupMembership.group_id == group_id,
        )
    ).first()
    if not membership:
        raise HTTPException(status_code=404, detail="Membership not found")
    session.delete(membership)
    session.commit()
    return Message(message="Student removed from group")
