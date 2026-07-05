"""Integration tests for the /courses/{course_id}/enrollments API.

Enrollments link a student group to a course. Only an admin may enroll or
unenroll; the owning professor and admins may view.
"""

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from app.models import UserRole
from tests.utils.user import create_random_user_with_role
from tests.utils.utils import random_lower_string

COURSES_URL = f"{settings.API_V1_STR}/courses/"
GROUPS_URL = f"{settings.API_V1_STR}/groups/"


def enrollments_url(course_id: str) -> str:
    return f"{COURSES_URL}{course_id}/enrollments/"


def make_course(client: TestClient, headers: dict[str, str]) -> dict:
    response = client.post(
        COURSES_URL,
        headers=headers,
        json={
            "name": f"Course {random_lower_string()[:8]}",
            "code": random_lower_string()[:6].upper(),
            "academic_year": "2024-2025",
            "semester": 1,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def make_group(client: TestClient, admin_headers: dict[str, str]) -> dict:
    response = client.post(
        GROUPS_URL,
        headers=admin_headers,
        json={"name": f"Group {random_lower_string()[:8]}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_enroll_and_list_groups(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    course = client.post(
        COURSES_URL,
        headers=professor.headers,
        json={
            "name": "Enroll Course",
            "code": "ENR1",
            "academic_year": "2024-2025",
            "semester": 1,
        },
    ).json()
    group = make_group(client, superuser_token_headers)

    # Admin enrolls the group.
    enroll = client.post(
        enrollments_url(course["id"]),
        headers=superuser_token_headers,
        json={"group_ids": [group["id"]]},
    )
    assert enroll.status_code == 200
    body = enroll.json()
    assert len(body) == 1
    assert body[0]["group_id"] == group["id"]
    assert body[0]["group_name"] == group["name"]

    # The owning professor can list the enrollment.
    listed = client.get(enrollments_url(course["id"]), headers=professor.headers)
    assert listed.status_code == 200
    assert {e["group_id"] for e in listed.json()} == {group["id"]}


def test_enroll_is_idempotent(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    course = make_course(client, superuser_token_headers)
    group = make_group(client, superuser_token_headers)
    payload = {"group_ids": [group["id"]]}

    first = client.post(
        enrollments_url(course["id"]), headers=superuser_token_headers, json=payload
    )
    assert first.status_code == 200
    # Enrolling the same group again creates nothing new.
    second = client.post(
        enrollments_url(course["id"]), headers=superuser_token_headers, json=payload
    )
    assert second.status_code == 200
    assert second.json() == []


def test_enroll_forbidden_for_professor(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    course = client.post(
        COURSES_URL,
        headers=professor.headers,
        json={
            "name": "Prof Course",
            "code": "PRF1",
            "academic_year": "2024-2025",
            "semester": 1,
        },
    ).json()
    # Enrolling is admin-only.
    response = client.post(
        enrollments_url(course["id"]),
        headers=professor.headers,
        json={"group_ids": [str(uuid.uuid4())]},
    )
    assert response.status_code == 403


def test_enroll_course_not_found(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.post(
        enrollments_url(str(uuid.uuid4())),
        headers=superuser_token_headers,
        json={"group_ids": []},
    )
    assert response.status_code == 404


def test_list_forbidden_for_non_owning_professor(
    client: TestClient, db: Session
) -> None:
    owner = create_random_user_with_role(client=client, db=db, role=UserRole.PROFESSOR)
    other = create_random_user_with_role(client=client, db=db, role=UserRole.PROFESSOR)
    course = client.post(
        COURSES_URL,
        headers=owner.headers,
        json={
            "name": "Owned",
            "code": "OWN1",
            "academic_year": "2024-2025",
            "semester": 1,
        },
    ).json()
    response = client.get(enrollments_url(course["id"]), headers=other.headers)
    assert response.status_code == 403


def test_unenroll_group(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    course = make_course(client, superuser_token_headers)
    group = make_group(client, superuser_token_headers)
    client.post(
        enrollments_url(course["id"]),
        headers=superuser_token_headers,
        json={"group_ids": [group["id"]]},
    )

    removed = client.delete(
        f"{enrollments_url(course['id'])}{group['id']}",
        headers=superuser_token_headers,
    )
    assert removed.status_code == 200

    listed = client.get(enrollments_url(course["id"]), headers=superuser_token_headers)
    assert listed.json() == []


def test_unenroll_not_found(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    course = make_course(client, superuser_token_headers)
    response = client.delete(
        f"{enrollments_url(course['id'])}{uuid.uuid4()}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 404
