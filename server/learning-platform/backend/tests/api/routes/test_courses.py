"""Integration tests for the /courses API.

These exercise the full request path — routing, JWT auth, role-based access
control, and the SQLModel persistence layer — against a real database, so they
double as a check that migrations and the ORM mappings line up.
"""

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from app.models import UserRole
from tests.utils.user import create_random_user_with_role
from tests.utils.utils import random_lower_string

COURSES_URL = f"{settings.API_V1_STR}/courses/"


def random_course_payload() -> dict[str, object]:
    return {
        "name": f"Course {random_lower_string()[:8]}",
        "code": random_lower_string()[:8].upper(),
        "description": "An integration-test course.",
        "academic_year": "2024-2025",
        "semester": 1,
    }


def test_create_course_as_professor(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    payload = random_course_payload()

    response = client.post(COURSES_URL, headers=professor.headers, json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == payload["name"]
    assert body["code"] == payload["code"]
    assert body["professor_id"] == str(professor.user.id)
    assert "id" in body


def test_create_course_forbidden_for_student(client: TestClient, db: Session) -> None:
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    response = client.post(
        COURSES_URL, headers=student.headers, json=random_course_payload()
    )
    assert response.status_code == 403


def test_create_course_requires_authentication(client: TestClient) -> None:
    response = client.post(COURSES_URL, json=random_course_payload())
    assert response.status_code == 401


def test_get_course_as_owning_professor(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    created = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()

    response = client.get(f"{COURSES_URL}{created['id']}", headers=professor.headers)
    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


def test_professor_cannot_read_another_professors_course(
    client: TestClient, db: Session
) -> None:
    owner = create_random_user_with_role(client=client, db=db, role=UserRole.PROFESSOR)
    other = create_random_user_with_role(client=client, db=db, role=UserRole.PROFESSOR)
    created = client.post(
        COURSES_URL, headers=owner.headers, json=random_course_payload()
    ).json()

    response = client.get(f"{COURSES_URL}{created['id']}", headers=other.headers)
    assert response.status_code == 403


def test_get_course_not_found(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    response = client.get(f"{COURSES_URL}{uuid.uuid4()}", headers=professor.headers)
    assert response.status_code == 404


def test_list_courses_only_returns_own_for_professor(
    client: TestClient, db: Session
) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    created = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()

    response = client.get(COURSES_URL, headers=professor.headers)
    assert response.status_code == 200
    body = response.json()

    returned_ids = {course["id"] for course in body["data"]}
    assert created["id"] in returned_ids
    # A professor must only ever see courses they own.
    assert all(
        course["professor_id"] == str(professor.user.id) for course in body["data"]
    )


def test_update_course_as_owner(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    created = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()

    response = client.patch(
        f"{COURSES_URL}{created['id']}",
        headers=professor.headers,
        json={"name": "Renamed Course"},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Renamed Course"


def test_admin_can_delete_course(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    created = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()

    response = client.delete(
        f"{COURSES_URL}{created['id']}", headers=superuser_token_headers
    )
    assert response.status_code == 200
    assert "deleted" in response.json()["message"].lower()

    # The course is really gone.
    follow_up = client.get(
        f"{COURSES_URL}{created['id']}", headers=superuser_token_headers
    )
    assert follow_up.status_code == 404


def _enroll_student_in_course(
    client: TestClient, db: Session, admin_headers: dict[str, str], course_id: str
) -> "object":
    """Create a group with one student and enroll it in the course."""
    group = client.post(
        f"{settings.API_V1_STR}/groups/",
        headers=admin_headers,
        json={"name": f"Group {random_lower_string()[:8]}"},
    ).json()
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    client.post(
        f"{settings.API_V1_STR}/groups/{group['id']}/members",
        headers=admin_headers,
        json={"student_ids": [str(student.user.id)]},
    )
    client.post(
        f"{COURSES_URL}{course_id}/enrollments/",
        headers=admin_headers,
        json={"group_ids": [group["id"]]},
    )
    return student


def test_admin_lists_all_courses(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    created = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()
    response = client.get(COURSES_URL, headers=superuser_token_headers)
    assert response.status_code == 200
    assert created["id"] in {c["id"] for c in response.json()["data"]}


def test_enrolled_student_can_view_course(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    course = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()
    student = _enroll_student_in_course(
        client, db, superuser_token_headers, course["id"]
    )

    got = client.get(f"{COURSES_URL}{course['id']}", headers=student.headers)
    assert got.status_code == 200
    listed = client.get(COURSES_URL, headers=student.headers)
    assert course["id"] in {c["id"] for c in listed.json()["data"]}


def test_unenrolled_student_cannot_view_course(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    course = client.post(
        COURSES_URL, headers=professor.headers, json=random_course_payload()
    ).json()
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    response = client.get(f"{COURSES_URL}{course['id']}", headers=student.headers)
    assert response.status_code == 403


def test_update_course_not_found(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    response = client.patch(
        f"{COURSES_URL}{uuid.uuid4()}", headers=professor.headers, json={"name": "X"}
    )
    assert response.status_code == 404


def test_update_course_forbidden_for_non_owner(client: TestClient, db: Session) -> None:
    owner = create_random_user_with_role(client=client, db=db, role=UserRole.PROFESSOR)
    other = create_random_user_with_role(client=client, db=db, role=UserRole.PROFESSOR)
    created = client.post(
        COURSES_URL, headers=owner.headers, json=random_course_payload()
    ).json()
    response = client.patch(
        f"{COURSES_URL}{created['id']}", headers=other.headers, json={"name": "X"}
    )
    assert response.status_code == 403
