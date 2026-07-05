"""Integration tests for the /notifications API.

Notifications are created by the system (e.g. when an assignment is published),
so the tests seed them directly through the database session and then exercise
the read endpoints as the owning user.
"""

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from app.models import Notification, NotificationType, User, UserRole
from tests.utils.user import create_random_user_with_role

NOTIFICATIONS_URL = f"{settings.API_V1_STR}/notifications/"


def seed_notification(
    db: Session, user: User, *, is_read: bool = False
) -> Notification:
    notification = Notification(
        user_id=user.id,
        type=NotificationType.SYSTEM,
        title="Test notification",
        message="A seeded notification.",
        is_read=is_read,
    )
    db.add(notification)
    db.commit()
    db.refresh(notification)
    return notification


def test_list_notifications_and_unread_count(client: TestClient, db: Session) -> None:
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    seed_notification(db, student.user, is_read=False)
    seed_notification(db, student.user, is_read=False)
    seed_notification(db, student.user, is_read=True)

    response = client.get(NOTIFICATIONS_URL, headers=student.headers)
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    assert body["unread_count"] == 2

    unread_only = client.get(
        f"{NOTIFICATIONS_URL}?unread_only=true", headers=student.headers
    )
    assert unread_only.json()["count"] == 2


def test_mark_notification_as_read(client: TestClient, db: Session) -> None:
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    notification = seed_notification(db, student.user)

    response = client.post(
        f"{NOTIFICATIONS_URL}{notification.id}/read", headers=student.headers
    )
    assert response.status_code == 200

    listed = client.get(
        f"{NOTIFICATIONS_URL}?unread_only=true", headers=student.headers
    )
    assert listed.json()["unread_count"] == 0


def test_cannot_mark_another_users_notification(
    client: TestClient, db: Session
) -> None:
    owner = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    other = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    notification = seed_notification(db, owner.user)

    response = client.post(
        f"{NOTIFICATIONS_URL}{notification.id}/read", headers=other.headers
    )
    assert response.status_code == 403


def test_mark_notification_not_found(client: TestClient, db: Session) -> None:
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    response = client.post(
        f"{NOTIFICATIONS_URL}{uuid.uuid4()}/read", headers=student.headers
    )
    assert response.status_code == 404


def test_mark_all_notifications_read(client: TestClient, db: Session) -> None:
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    seed_notification(db, student.user, is_read=False)
    seed_notification(db, student.user, is_read=False)

    response = client.post(f"{NOTIFICATIONS_URL}read-all", headers=student.headers)
    assert response.status_code == 200
    assert "2" in response.json()["message"]

    listed = client.get(NOTIFICATIONS_URL, headers=student.headers)
    assert listed.json()["unread_count"] == 0
