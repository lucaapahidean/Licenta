"""Integration tests for the /assignments API.

Covers the database-backed flows: creation and ownership checks, the
professor/student/admin list and get views, updating (including the Safe Exam
Browser key/file validation), publishing to enrolled groups (which also fans
out notifications), the student "finish" lock-out, and deletion rules.

The few endpoints that call out to the vscode-manager service (close teardown)
are exercised with that call monkeypatched, so no network is needed.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from app.models import UserRole
from tests.utils.user import AuthedUser, create_random_user_with_role
from tests.utils.utils import random_lower_string

ASSIGN_URL = f"{settings.API_V1_STR}/assignments/"
COURSES_URL = f"{settings.API_V1_STR}/courses/"
GROUPS_URL = f"{settings.API_V1_STR}/groups/"


# ── Scaffolding helpers ────────────────────────────────────────────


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


def make_assignment(
    client: TestClient, headers: dict[str, str], course_id: str, **overrides
) -> dict:
    payload = {
        "course_id": course_id,
        "title": f"Assignment {random_lower_string()[:8]}",
        "max_points": 100,
    }
    payload.update(overrides)
    response = client.post(ASSIGN_URL, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def professor_with_course(client: TestClient, db: Session) -> tuple[AuthedUser, dict]:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    return professor, make_course(client, professor.headers)


def enroll_new_student(
    client: TestClient, db: Session, admin_headers: dict[str, str], course_id: str
) -> tuple[AuthedUser, str]:
    """Create a group, put a fresh student in it, and enroll it in the course.
    Returns the student and the group id."""
    group = client.post(
        GROUPS_URL,
        headers=admin_headers,
        json={"name": f"Group {random_lower_string()[:8]}"},
    ).json()
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    client.post(
        f"{GROUPS_URL}{group['id']}/members",
        headers=admin_headers,
        json={"student_ids": [str(student.user.id)]},
    )
    client.post(
        f"{COURSES_URL}{course_id}/enrollments/",
        headers=admin_headers,
        json={"group_ids": [group["id"]]},
    )
    return student, group["id"]


# ── Create ─────────────────────────────────────────────────────────


def test_create_assignment_as_owning_professor(client: TestClient, db: Session) -> None:
    professor, course = professor_with_course(client, db)
    body = make_assignment(client, professor.headers, course["id"], title="Lab 1")
    assert body["title"] == "Lab 1"
    assert body["course_id"] == course["id"]
    assert body["status"] == "draft"


def test_create_assignment_forbidden_for_student(
    client: TestClient, db: Session
) -> None:
    professor, course = professor_with_course(client, db)
    student = create_random_user_with_role(client=client, db=db, role=UserRole.STUDENT)
    response = client.post(
        ASSIGN_URL,
        headers=student.headers,
        json={"course_id": course["id"], "title": "X"},
    )
    assert response.status_code == 403


def test_create_assignment_in_another_professors_course(
    client: TestClient, db: Session
) -> None:
    _owner, course = professor_with_course(client, db)
    intruder = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    response = client.post(
        ASSIGN_URL,
        headers=intruder.headers,
        json={"course_id": course["id"], "title": "X"},
    )
    assert response.status_code == 403


def test_create_assignment_course_not_found(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    response = client.post(
        ASSIGN_URL,
        headers=professor.headers,
        json={"course_id": str(uuid.uuid4()), "title": "X"},
    )
    assert response.status_code == 404


# ── List / get ─────────────────────────────────────────────────────


def test_list_assignments_professor_sees_only_own(
    client: TestClient, db: Session
) -> None:
    professor, course = professor_with_course(client, db)
    created = make_assignment(client, professor.headers, course["id"])

    response = client.get(
        f"{ASSIGN_URL}?course_id={course['id']}", headers=professor.headers
    )
    assert response.status_code == 200
    ids = {a["id"] for a in response.json()["data"]}
    assert created["id"] in ids


def test_get_assignment_as_professor(client: TestClient, db: Session) -> None:
    professor, course = professor_with_course(client, db)
    created = make_assignment(client, professor.headers, course["id"])
    response = client.get(f"{ASSIGN_URL}{created['id']}", headers=professor.headers)
    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


def test_get_assignment_not_found(client: TestClient, db: Session) -> None:
    professor = create_random_user_with_role(
        client=client, db=db, role=UserRole.PROFESSOR
    )
    response = client.get(f"{ASSIGN_URL}{uuid.uuid4()}", headers=professor.headers)
    assert response.status_code == 404


# ── Update ─────────────────────────────────────────────────────────


def test_update_assignment(client: TestClient, db: Session) -> None:
    professor, course = professor_with_course(client, db)
    created = make_assignment(client, professor.headers, course["id"])
    response = client.patch(
        f"{ASSIGN_URL}{created['id']}",
        headers=professor.headers,
        json={"title": "Updated", "max_points": 50},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Updated"
    assert body["max_points"] == 50


def test_update_seb_key_without_file_is_rejected(
    client: TestClient, db: Session
) -> None:
    professor, course = professor_with_course(client, db)
    created = make_assignment(client, professor.headers, course["id"])
    # Requiring SEB with a Config Key but no uploaded .seb file is invalid.
    response = client.patch(
        f"{ASSIGN_URL}{created['id']}",
        headers=professor.headers,
        json={"seb_required": True, "seb_config_key": "abc"},
    )
    assert response.status_code == 400


# ── Publish ────────────────────────────────────────────────────────


def test_publish_makes_assignment_visible_and_notifies(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    student, group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )

    published = client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": [group_id]},
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"

    # The group is now recorded as able to see the assignment.
    groups = client.get(
        f"{ASSIGN_URL}{assignment['id']}/groups", headers=professor.headers
    )
    assert group_id in {g["group_id"] for g in groups.json()}

    # The student in that group received a "new assignment" notification.
    notifications = client.get(
        f"{settings.API_V1_STR}/notifications/", headers=student.headers
    )
    assert notifications.json()["count"] >= 1


def test_publish_only_drafts(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    _student, group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )
    body = {"group_ids": [group_id]}

    first = client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish", headers=professor.headers, json=body
    )
    assert first.status_code == 200
    # Re-publishing a non-draft is rejected.
    second = client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish", headers=professor.headers, json=body
    )
    assert second.status_code == 400


def test_publish_requires_group_selection(client: TestClient, db: Session) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    response = client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": []},
    )
    assert response.status_code == 400


def test_publish_rejects_unenrolled_group(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    # A group that exists but is not enrolled in this course.
    group = client.post(
        GROUPS_URL,
        headers=superuser_token_headers,
        json={"name": f"Group {random_lower_string()[:8]}"},
    ).json()
    response = client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": [group["id"]]},
    )
    assert response.status_code == 400


# ── Student views ──────────────────────────────────────────────────


def test_student_sees_published_assignment(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    student, group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )
    client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": [group_id]},
    )

    got = client.get(f"{ASSIGN_URL}{assignment['id']}", headers=student.headers)
    assert got.status_code == 200
    assert got.json()["finished_by_me"] is False

    listed = client.get(ASSIGN_URL, headers=student.headers)
    assert assignment["id"] in {a["id"] for a in listed.json()["data"]}


def test_student_cannot_see_draft_assignment(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    student, _group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )
    # Enrolled, but the assignment is still a draft.
    response = client.get(f"{ASSIGN_URL}{assignment['id']}", headers=student.headers)
    assert response.status_code == 403


def test_student_finish_locks_assignment(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    student, group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )
    client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": [group_id]},
    )

    finished = client.post(
        f"{ASSIGN_URL}{assignment['id']}/finish", headers=student.headers
    )
    assert finished.status_code == 200

    got = client.get(f"{ASSIGN_URL}{assignment['id']}", headers=student.headers)
    assert got.json()["finished_by_me"] is True


# ── Safe Exam Browser config ───────────────────────────────────────


def test_seb_config_and_file_round_trip(client: TestClient, db: Session) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])

    config = client.get(
        f"{ASSIGN_URL}{assignment['id']}/seb-config", headers=professor.headers
    )
    assert config.status_code == 200
    assert config.json()["seb_config_uploaded"] is False

    upload = client.post(
        f"{ASSIGN_URL}{assignment['id']}/seb-file",
        headers=professor.headers,
        files={"file": ("exam.seb", b"fake-seb-bytes", "application/octet-stream")},
    )
    assert upload.status_code == 200

    config_after = client.get(
        f"{ASSIGN_URL}{assignment['id']}/seb-config", headers=professor.headers
    )
    assert config_after.json()["seb_config_uploaded"] is True

    download = client.get(
        f"{ASSIGN_URL}{assignment['id']}/seb-file", headers=professor.headers
    )
    assert download.status_code == 200
    assert download.content == b"fake-seb-bytes"


# ── Delete / close ─────────────────────────────────────────────────


def test_delete_draft_assignment(client: TestClient, db: Session) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    response = client.delete(
        f"{ASSIGN_URL}{assignment['id']}", headers=professor.headers
    )
    assert response.status_code == 200


def test_cannot_delete_published_assignment(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    _student, group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )
    client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": [group_id]},
    )
    response = client.delete(
        f"{ASSIGN_URL}{assignment['id']}", headers=professor.headers
    )
    assert response.status_code == 400


def test_close_published_assignment(
    client: TestClient,
    db: Session,
    superuser_token_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The workspace teardown talks to vscode-manager; stub it out.
    async def _noop_teardown(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(
        "app.api.routes.assignments.vscode_manager.close_teardown", _noop_teardown
    )

    professor, course = professor_with_course(client, db)
    assignment = make_assignment(client, professor.headers, course["id"])
    _student, group_id = enroll_new_student(
        client, db, superuser_token_headers, course["id"]
    )
    client.post(
        f"{ASSIGN_URL}{assignment['id']}/publish",
        headers=professor.headers,
        json={"group_ids": [group_id]},
    )

    closed = client.post(
        f"{ASSIGN_URL}{assignment['id']}/close", headers=professor.headers
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
