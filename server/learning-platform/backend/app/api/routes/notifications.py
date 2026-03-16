import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, SessionDep
from app.models import Message, Notification, NotificationPublic, NotificationsPublic

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("/", response_model=NotificationsPublic)
def list_notifications(
    session: SessionDep, current_user: CurrentUser,
    unread_only: bool = False, skip: int = 0, limit: int = 50,
) -> Any:
    base = select(Notification).where(Notification.user_id == current_user.id)
    cnt = select(func.count()).select_from(Notification).where(Notification.user_id == current_user.id)

    if unread_only:
        base = base.where(Notification.is_read == False)  # noqa: E712
        cnt = cnt.where(Notification.is_read == False)  # noqa: E712

    count = session.exec(cnt).one()
    unread_count = session.exec(
        select(func.count()).select_from(Notification).where(
            Notification.user_id == current_user.id,
            Notification.is_read == False,  # noqa: E712
        )
    ).one()
    data = session.exec(base.offset(skip).limit(limit).order_by(col(Notification.created_at).desc())).all()
    return NotificationsPublic(data=data, count=count, unread_count=unread_count)


@router.post("/{notification_id}/read")
def mark_as_read(session: SessionDep, current_user: CurrentUser, notification_id: uuid.UUID) -> Message:
    n = session.get(Notification, notification_id)
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found")
    if n.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your notification")
    n.is_read = True
    session.add(n)
    session.commit()
    return Message(message="Marked as read")


@router.post("/read-all")
def mark_all_read(session: SessionDep, current_user: CurrentUser) -> Message:
    unread = session.exec(select(Notification).where(
        Notification.user_id == current_user.id, Notification.is_read == False  # noqa: E712
    )).all()
    for n in unread:
        n.is_read = True
        session.add(n)
    session.commit()
    return Message(message=f"{len(unread)} notifications marked as read")
