"""Unit tests for the Safe Exam Browser (SEB) integration helpers.

The SEB logic is security-sensitive (it decides whether a request is allowed
to reach a locked-down exam), so it is worth pinning down with focused tests.
Everything here is pure: requests are fabricated from minimal ASGI scopes and
assignments are lightweight stand-ins, so no database or network is involved.
"""

import gzip
import hashlib
import plistlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import seb
from app.core.config import settings
from app.core.seb import (
    BROWSER_EXAM_KEY_HEADER,
    CONFIG_KEY_HEADER,
    _browser_exam_keys,
    _hash_for_url,
    build_seb_settings,
    enforce_seb,
    generate_seb_file,
    is_seb_user_agent,
    verify_seb_request,
)


def make_request(
    path: str,
    *,
    host: str = "platform.k8s.local",
    scheme: str = "https",
    query: str = "",
    headers: dict[str, str] | None = None,
) -> Request:
    """Build a minimal Starlette Request for the SEB header checks."""
    hdrs = {"host": host}
    if headers:
        hdrs.update(headers)
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in hdrs.items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "headers": raw_headers,
        "scheme": scheme,
        "server": (host, 443 if scheme == "https" else 80),
    }
    return Request(scope)


def seb_header(url: str, key: str) -> str:
    """Reproduce the SEB hash independently of the implementation, per spec:
    SHA256( absolute-request-URL-without-fragment + key )."""
    return hashlib.sha256((url + key).encode("utf-8")).hexdigest()


# ── is_seb_user_agent ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "user_agent, expected",
    [
        ("Mozilla/5.0 SEB/3.5", True),
        ("SEB", True),
        ("Mozilla/5.0 (Windows NT 10.0)", False),
        ("", False),
        (None, False),
    ],
)
def test_is_seb_user_agent(user_agent: str | None, expected: bool) -> None:
    assert is_seb_user_agent(user_agent) is expected


# ── _browser_exam_keys ─────────────────────────────────────────────


def test_browser_exam_keys_splits_on_newlines_commas_and_whitespace() -> None:
    raw = "  key1 \n key2 , key3\nkey4  "
    assert _browser_exam_keys(raw) == ["key1", "key2", "key3", "key4"]


def test_browser_exam_keys_empty_input() -> None:
    assert _browser_exam_keys(None) == []
    assert _browser_exam_keys("") == []
    assert _browser_exam_keys("   \n  ") == []


# ── _hash_for_url ──────────────────────────────────────────────────


def test_hash_for_url_matches_spec_and_strips_fragment() -> None:
    url = "https://platform.k8s.local/assignments/1"
    key = "config-key-abc"
    expected = hashlib.sha256((url + key).encode()).hexdigest()
    assert _hash_for_url(url, key) == expected
    # A fragment must not change the hash.
    assert _hash_for_url(url + "#section", key) == expected


# ── verify_seb_request ─────────────────────────────────────────────


def test_verify_falls_back_to_user_agent_when_no_keys_configured() -> None:
    request = make_request("/assignments/1", headers={"user-agent": "Mozilla SEB/3.6"})
    ok, reason = verify_seb_request(request, config_key=None, browser_exam_keys=None)
    assert ok is True
    assert reason == "user-agent"


def test_verify_rejects_non_seb_when_no_keys_configured() -> None:
    request = make_request("/assignments/1", headers={"user-agent": "Mozilla/5.0"})
    ok, reason = verify_seb_request(request, config_key=None, browser_exam_keys=None)
    assert ok is False
    assert reason == "not-seb"


def test_verify_accepts_matching_config_key() -> None:
    path = "/assignments/42"
    url = f"https://platform.k8s.local{path}"
    config_key = "the-config-key"
    request = make_request(
        path, headers={CONFIG_KEY_HEADER: seb_header(url, config_key)}
    )
    ok, reason = verify_seb_request(
        request, config_key=config_key, browser_exam_keys=None
    )
    assert ok is True
    assert reason == "config-key"


def test_verify_rejects_wrong_config_key_hash() -> None:
    request = make_request("/assignments/42", headers={CONFIG_KEY_HEADER: "deadbeef"})
    ok, reason = verify_seb_request(
        request, config_key="the-config-key", browser_exam_keys=None
    )
    assert ok is False
    assert reason == "key-mismatch"


def test_verify_accepts_matching_browser_exam_key() -> None:
    path = "/assignments/7"
    url = f"https://platform.k8s.local{path}"
    keys = "bek-one\nbek-two"
    request = make_request(
        path, headers={BROWSER_EXAM_KEY_HEADER: seb_header(url, "bek-two")}
    )
    ok, reason = verify_seb_request(request, config_key=None, browser_exam_keys=keys)
    assert ok is True
    assert reason == "browser-exam-key"


# ── enforce_seb ────────────────────────────────────────────────────


def test_enforce_seb_is_noop_when_not_required() -> None:
    assignment = SimpleNamespace(seb_required=False)
    # Must not raise even though the request is clearly not from SEB.
    enforce_seb(make_request("/assignments/1"), assignment)


def test_enforce_seb_raises_403_for_invalid_request() -> None:
    assignment = SimpleNamespace(
        seb_required=True,
        seb_config_key="cfg",
        seb_browser_exam_keys=None,
    )
    request = make_request("/assignments/1", headers={CONFIG_KEY_HEADER: "not-a-match"})
    with pytest.raises(HTTPException) as exc_info:
        enforce_seb(request, assignment)
    assert exc_info.value.status_code == 403


# ── build_seb_settings / generate_seb_file ─────────────────────────


def test_build_seb_settings_start_and_quit_urls() -> None:
    assignment = SimpleNamespace(id="abc-123")
    cfg = build_seb_settings(assignment)
    base = settings.FRONTEND_HOST.rstrip("/")

    assert cfg["startURL"] == f"{base}/assignments/abc-123"
    assert cfg["quitURL"] == f"{base}/seb-quit"
    # Start and quit URLs must differ, otherwise SEB quits on launch.
    assert cfg["startURL"] != cfg["quitURL"]
    # Lockdown invariants the exam relies on.
    assert cfg["sebConfigPurpose"] == 0
    assert cfg["sendBrowserExamKey"] is True
    assert cfg["URLFilterEnable"] is True
    assert cfg["allowQuit"] is False


def test_build_seb_settings_url_filter_allows_platform_host() -> None:
    assignment = SimpleNamespace(id="abc-123")
    cfg = build_seb_settings(assignment)
    expressions = [rule["expression"] for rule in cfg["URLFilterRules"]]
    # The platform host and the workspace host must both be allow-listed.
    assert any("/*" in expr for expr in expressions)
    assert any(settings.VSCODE_EXTERNAL_DOMAIN in expr for expr in expressions)


def test_generate_seb_file_round_trips_to_the_settings_plist() -> None:
    assignment = SimpleNamespace(id="round-trip")
    raw = generate_seb_file(assignment)

    # Per the SEB spec the plain format is gzip( "plnd" + gzip( plist-XML ) ).
    prefixed = gzip.decompress(raw)
    assert prefixed.startswith(b"plnd")
    plist_xml = gzip.decompress(prefixed[len(b"plnd") :])
    parsed = plistlib.loads(plist_xml)

    assert parsed == build_seb_settings(assignment)


def test_seb_header_constants_match_spec() -> None:
    # These header names are part of the SEB wire protocol and must be stable.
    assert seb.CONFIG_KEY_HEADER == "X-SafeExamBrowser-ConfigKeyHash"
    assert seb.BROWSER_EXAM_KEY_HEADER == "X-SafeExamBrowser-RequestHash"
