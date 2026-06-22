"""
Safe Exam Browser (SEB) integration helpers.

This module implements the *exam-system* side of SEB integration for an
assignment that a professor has locked down:

  * Verify that an incoming HTTP request really comes from a correctly
    configured SEB client, by checking the ``X-SafeExamBrowser-ConfigKeyHash``
    (Config Key) and ``X-SafeExamBrowser-RequestHash`` (Browser Exam Key)
    headers against the keys the professor pasted from the SEB Config Tool.
  * Generate an unencrypted ``.seb`` configuration file that launches SEB with
    the correct Start URL (this assignment), a URL filter that keeps the
    student inside the exam, and the quit URL — so professors can hand it out
    and load it into the SEB Config Tool to read back the Config/Browser Exam
    keys.

The hashing scheme follows the SEB specification: for every request SEB sends a
header containing ``SHA256( <absolute request URL without fragment> + <key
hash> )``. We reconstruct the same absolute URL the browser requested and
compare.

Only the manual key-paste workflow (as used by Moodle/ILIAS) is implemented;
encrypted ``.seb`` files (RNCryptor password / X.509) are intentionally out of
scope — the platform already serves configs over authenticated HTTPS.
"""

from __future__ import annotations

import base64
import glob
import gzip
import hashlib
import logging
import os
import plistlib
import re
import ssl
from urllib.parse import urlparse

from fastapi import HTTPException, Request

from app.core.config import settings

logger = logging.getLogger(__name__)

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", re.DOTALL
)

# Header SEB adds for the Config Key (platform-independent, stable across SEB
# versions) and for the Browser Exam Key (per SEB build/platform).
CONFIG_KEY_HEADER = "X-SafeExamBrowser-ConfigKeyHash"
BROWSER_EXAM_KEY_HEADER = "X-SafeExamBrowser-RequestHash"


def is_seb_user_agent(user_agent: str | None) -> bool:
    """Classic (weak) SEB check: the user agent contains the string "SEB".

    Easy to spoof, so it is only used as a fallback when the professor has not
    configured any Config/Browser Exam keys yet.
    """
    return bool(user_agent) and "SEB" in user_agent


def absolute_request_url(request: Request) -> str:
    """Reconstruct the absolute URL the browser requested (no fragment).

    The backend sits behind an nginx ingress, so honour the forwarded
    proto/host headers to match what SEB actually hashed.
    """
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
    )
    url = f"{proto}://{host}{request.url.path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"
    return url


def _hash_for_url(url: str, key: str) -> str:
    """SHA256 of (absolute URL without fragment) concatenated with the key."""
    url = url.split("#", 1)[0]
    return hashlib.sha256((url + key).encode("utf-8")).hexdigest()


def _browser_exam_keys(raw: str | None) -> list[str]:
    """Split the newline/whitespace separated Browser Exam Key blob."""
    if not raw:
        return []
    return [k.strip() for k in raw.replace(",", "\n").splitlines() if k.strip()]


def verify_seb_request(
    request: Request,
    *,
    config_key: str | None,
    browser_exam_keys: str | None,
) -> tuple[bool, str]:
    """Return ``(ok, reason)`` for whether the request comes from valid SEB.

    If a Config Key and/or Browser Exam Key(s) are configured, the matching
    header must validate. If neither is configured, fall back to the weak
    user-agent check so the lockdown still works (with a warning) before the
    professor has pasted any keys.
    """
    has_keys = bool(config_key) or bool(_browser_exam_keys(browser_exam_keys))
    if not has_keys:
        if is_seb_user_agent(request.headers.get("user-agent")):
            return True, "user-agent"
        return False, "not-seb"

    url = absolute_request_url(request)

    if config_key:
        received = request.headers.get(CONFIG_KEY_HEADER)
        if received and received.lower() == _hash_for_url(url, config_key).lower():
            return True, "config-key"

    received_bek = request.headers.get(BROWSER_EXAM_KEY_HEADER)
    if received_bek:
        for bek in _browser_exam_keys(browser_exam_keys):
            if received_bek.lower() == _hash_for_url(url, bek).lower():
                return True, "browser-exam-key"

    return False, "key-mismatch"


def enforce_seb(request: Request, assignment) -> None:
    """Raise 403 unless the request satisfies the assignment's SEB lockdown.

    No-op when the assignment does not require SEB.
    """
    if not getattr(assignment, "seb_required", False):
        return
    ok, _reason = verify_seb_request(
        request,
        config_key=getattr(assignment, "seb_config_key", None),
        browser_exam_keys=getattr(assignment, "seb_browser_exam_keys", None),
    )
    if not ok:
        raise HTTPException(
            status_code=403,
            detail=(
                "This assignment must be opened with Safe Exam Browser. "
                "Download the SEB configuration for this assignment and start "
                "it from there."
            ),
        )


# ── .seb configuration file generation ─────────────────────────────

def _platform_base_url() -> str:
    """Origin (scheme://host) the student-facing SPA is served from."""
    return settings.FRONTEND_HOST.rstrip("/")


def build_seb_settings(assignment) -> dict:
    """Build the SEB settings dictionary (plist) for an assignment.

    Sets the Start URL to this assignment, locks the browser into kiosk mode,
    restricts the URL filter to the platform + workspace hosts, and wires the
    quit URL. The professor loads the resulting ``.seb`` into the SEB Config
    Tool to read back the Config Key / Browser Exam Key.
    """
    base = _platform_base_url()
    start_url = f"{base}/assignments/{assignment.id}"
    # The platform manages the quit URL itself: a dedicated exit page that SEB
    # only ever reaches when the exam ends (the student finishes, or the
    # professor closes the assignment and the app redirects here). SEB quits as
    # soon as it loads this URL, unlocking the device. It must differ from the
    # Start URL, otherwise SEB would quit immediately on launch.
    quit_url = f"{base}/seb-quit"

    host = urlparse(base).hostname or ""
    vscode_host = settings.VSCODE_EXTERNAL_DOMAIN

    def allow(expression: str) -> dict:
        return {"action": 1, "active": True, "expression": expression, "regex": False}

    # Keep the student inside this exam: allow the platform host (the SPA needs
    # its JS/CSS/API) and the workspace host, deny everything else.
    url_filter_rules = [
        allow(f"{host}/*"),
        allow(f"{vscode_host}/*"),
    ]

    return {
        # 0 = "starting an exam" (not "configuring a client").
        "sebConfigPurpose": 0,
        "startURL": start_url,
        "quitURL": quit_url,
        # Quit straight away when the quit URL is reached (no confirm prompt).
        "quitURLConfirm": False,
        # Send Browser & Config keys in HTTP headers so the platform can verify.
        "sendBrowserExamKey": True,
        "examSessionClearCookiesOnEnd": True,
        # Kiosk / lockdown.
        "allowQuit": True,
        "allowPreferencesWindow": False,
        "allowReconfiguration": False,
        "allowBrowsingBackForward": False,
        "browserViewMode": 0,
        "showTaskBar": True,
        "showReloadButton": True,
        "browserWindowAllowReload": True,
        "newBrowserWindowByLinkPolicy": 0,
        "newBrowserWindowByScriptPolicy": 0,
        "enableJavaScript": True,
        "enablePlugIns": False,
        "allowWlan": False,
        "allowAudioCapture": False,
        "allowVideoCapture": False,
        "allowDownUploads": True,
        # URL filtering keeps the exam from navigating elsewhere.
        "URLFilterEnable": True,
        "URLFilterEnableContentFilter": False,
        "urlFilterTrustedContent": False,
        "URLFilterRules": url_filter_rules,
        # Trust the platform's (self-signed) TLS certs so SEB — which won't let
        # the student click through a certificate warning — can load the exam.
        "embeddedCertificates": _embedded_certificates(),
    }


def _iter_cert_paths(spec: str):
    """Yield certificate file paths from a comma-separated list of files and/or
    directories (directories are scanned for *.crt / *.pem / *.cer)."""
    for part in (p.strip() for p in spec.split(",")):
        if not part:
            continue
        if os.path.isdir(part):
            for ext in ("*.crt", "*.pem", "*.cer"):
                yield from sorted(glob.glob(os.path.join(part, ext)))
        elif os.path.isfile(part):
            yield part


def _certs_der_from_file(path: str) -> list[bytes]:
    """Return the DER bytes of every certificate in a PEM or DER file."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        logger.warning("SEB: cannot read certificate %s: %s", path, exc)
        return []
    text = raw.decode("utf-8", errors="ignore")
    if "-----BEGIN CERTIFICATE-----" in text:
        ders: list[bytes] = []
        for block in _PEM_BLOCK_RE.findall(text):
            try:
                ders.append(ssl.PEM_cert_to_DER_cert(block))
            except Exception as exc:  # noqa: BLE001
                logger.warning("SEB: bad PEM certificate in %s: %s", path, exc)
        return ders
    return [raw]  # already DER


def _embedded_certificates() -> list[dict]:
    """Build the ``embeddedCertificates`` array from the configured cert files.

    Each certificate the platform serves TLS with (and/or its signing CA) is
    embedded so SEB trusts the HTTPS endpoints. Empty when unconfigured.
    """
    spec = settings.SEB_EMBEDDED_CERT_FILE
    if not spec:
        return []
    cert_type = settings.SEB_EMBEDDED_CERT_TYPE
    entries: list[dict] = []
    seen: set[bytes] = set()
    for path in _iter_cert_paths(spec):
        name = os.path.splitext(os.path.basename(path))[0]
        for der in _certs_der_from_file(path):
            if der in seen:
                continue
            seen.add(der)
            entries.append({
                "type": cert_type,
                "name": name,
                "certificateDataBase64": base64.b64encode(der).decode("ascii"),
            })
    return entries


def generate_seb_file(assignment) -> bytes:
    """Return the bytes of an unencrypted ``.seb`` config file.

    Per the SEB spec the plain format is: gzip( "plnd" + gzip( plist-XML ) ).
    """
    settings_dict = build_seb_settings(assignment)
    plist_xml = plistlib.dumps(settings_dict, fmt=plistlib.FMT_XML)
    inner = gzip.compress(plist_xml)
    prefixed = b"plnd" + inner
    return gzip.compress(prefixed)
