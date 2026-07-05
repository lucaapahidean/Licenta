"""Integration tests for the /groups API.

Student groups are admin-managed; these tests cover the role gate (only admins
may mutate groups) and the "a student belongs to at most one group" rule that
``add_members`` enforces.
"""

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from app.models import UserRole
from tests.utils.user import create_random_user_with_role
from tests.utils.utils import random_lower_string

GROUPS_URL = f"{settings.API_V1_STR}/groups/"


def create_group(client: TestClient, headers: dict[str, str]) -> dict:
    response = client.post(
        GROUPS_URL,
        headers=headers,
        json={"name": f"Group {random_lower_string()[:8]}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_group_as_admin(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    group = create_group(client, superuser_token_headers)
    assert "id" in group
    assert group["member_count"] == 0


def test_create_group_forbidden_for_professor(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    response = client.post(GROUPS_URL, headers=professor.headers, json={"name": "Nope"})
    assert response.status_code == 403


def test_list_groups_forbidden_for_student(client: TestClient, db: Session) -> None:
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    response = client.get(GROUPS_URL, headers=student.headers)
    assert response.status_code == 403


def test_list_groups_as_admin_includes_created_group(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    group = create_group(client, superuser_token_headers)
    response = client.get(GROUPS_URL, headers=superuser_token_headers)
    assert response.status_code == 200
    ids = {g["id"] for g in response.json()["data"]}
    assert group["id"] in ids


def test_add_members_and_read_detail(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    group = create_group(client, superuser_token_headers)
    student_a = create_random_user_with_role(
        client=client, db=db, role=UserRole.STUDENT
    )
    student_b = create_random_user_with_role(
        client=client, db=db, role=UserRole.STUDENT
    )

    response = client.post(
        f"{GROUPS_URL}{group['id']}/members",
        headers=superuser_token_headers,
        json={"student_ids": [str(student_a.user.id), str(student_b.user.id)]},
    )
    assert response.status_code == 200
    member_ids = {m["id"] for m in response.json()["members"]}
    assert str(student_a.user.id) in member_ids
    assert str(student_b.user.id) in member_ids

    detail = client.get(f"{GROUPS_URL}{group['id']}", headers=superuser_token_headers)
    assert detail.status_code == 200
    assert len(detail.json()["members"]) == 2


def test_add_members_ignores_non_students(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    group = create_group(client, superuser_token_headers)
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )

    response = client.post(
        f"{GROUPS_URL}{group['id']}/members",
        headers=superuser_token_headers,
        json={"student_ids": [str(professor.user.id)]},
    )
    assert response.status_code == 200
    # Professors are silently skipped, so the group stays empty.
    assert response.json()["members"] == []


def test_moving_student_leaves_previous_group(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    first = create_group(client, superuser_token_headers)
    second = create_group(client, superuser_token_headers)
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)

    client.post(
        f"{GROUPS_URL}{first['id']}/members",
        headers=superuser_token_headers,
        json={"student_ids": [str(student.user.id)]},
    )
    client.post(
        f"{GROUPS_URL}{second['id']}/members",
        headers=superuser_token_headers,
        json={"student_ids": [str(student.user.id)]},
    )

    first_detail = client.get(
        f"{GROUPS_URL}{first['id']}", headers=superuser_token_headers
    ).json()
    second_detail = client.get(
        f"{GROUPS_URL}{second['id']}", headers=superuser_token_headers
    ).json()

    # The student must have moved, not been duplicated across both groups.
    assert first_detail["members"] == []
    assert len(second_detail["members"]) == 1


def test_remove_member(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    group = create_group(client, superuser_token_headers)
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    client.post(
        f"{GROUPS_URL}{group['id']}/members",
        headers=superuser_token_headers,
        json={"student_ids": [str(student.user.id)]},
    )

    response = client.delete(
        f"{GROUPS_URL}{group['id']}/members/{student.user.id}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200

    detail = client.get(
        f"{GROUPS_URL}{group['id']}", headers=superuser_token_headers
    ).json()
    assert detail["members"] == []


def test_get_group_not_found(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(
        f"{GROUPS_URL}{uuid.uuid4()}", headers=superuser_token_headers
    )
    assert response.status_code == 404
