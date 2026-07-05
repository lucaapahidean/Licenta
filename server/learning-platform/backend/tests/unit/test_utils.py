"""Unit tests for app.utils — password-reset tokens and e-mail builders.

Pure logic: token round-trips use the app secret, and the e-mail builders only
render the committed Jinja templates (no SMTP is contacted).
"""

from app.utils import (
    generate_new_account_email,
    generate_password_reset_token,
    generate_reset_password_email,
    generate_test_email,
    verify_password_reset_token,
)


def test_password_reset_token_round_trip() -> None:
    email = "student@example.com"
    token = generate_password_reset_token(email=email)
    assert verify_password_reset_token(token) == email


def test_verify_password_reset_token_rejects_garbage() -> None:
    assert verify_password_reset_token("not-a-valid-token") is None


def test_generate_test_email_renders_subject_and_body() -> None:
    data = generate_test_email("to@example.com")
    assert data.subject
    assert data.html_content


def test_generate_reset_password_email_embeds_token() -> None:
    data = generate_reset_password_email(
        email_to="to@example.com", email="user@example.com", token="tok-abc-123"
    )
    assert "tok-abc-123" in data.html_content
    assert "user@example.com" in data.subject


def test_generate_new_account_email_embeds_username() -> None:
    data = generate_new_account_email(
        email_to="to@example.com", username="new-user", password="pw"
    )
    assert "new-user" in data.subject
    assert data.html_content
