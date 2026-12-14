"""Automated web_portal/ static, HTML/JS syntax, serving, and baseline scanner harness."""

from html.parser import HTMLParser
from pathlib import Path
import re
from typing import Dict, List, Set, Tuple

from httpx import ASGITransport, AsyncClient
import pytest

from app.main import app

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WEB_PORTAL_DIR = REPO_ROOT / "web_portal"
PORTAL_FILES = (
    "index.html",
    "consumer/index.html",
    "vendor/index.html",
    "admin/index.html",
)

HTML_VOID_ELEMENTS: Set[str] = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

REGEX_PREV_KEYWORDS: Set[str] = {
    "return",
    "throw",
    "case",
    "in",
    "of",
    "typeof",
    "void",
    "delete",
    "await",
    "yield",
    "else",
    "new",
    "do",
}
REGEX_PREV_CHARS: Set[str] = set("=([,:;!&|?{}~^+-*%<>")


class PortalHTMLAuditor(HTMLParser):
    """Strict HTML5 structural auditor extracting title, inline scripts, and /assets/ refs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tag_stack: List[str] = []
        self.tag_errors: List[str] = []
        self.inline_scripts: List[str] = []
        self.asset_refs: Set[str] = set()
        self.title: str = ""
        self._in_title = False
        self._in_inline_script = False
        self._script_buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        attr_map = dict(attrs)
        if tag_lower == "title":
            self._in_title = True
        if tag_lower == "script" and "src" not in attr_map:
            self._in_inline_script = True
            self._script_buf = []
        for attr_name, attr_val in attrs:
            if attr_name in ("src", "href") and attr_val and attr_val.startswith("/assets/"):
                self.asset_refs.add(attr_val.split("?", 1)[0])
        if tag_lower not in HTML_VOID_ELEMENTS:
            self.tag_stack.append(tag_lower)

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self._in_title = False
        if tag_lower == "script" and self._in_inline_script:
            self.inline_scripts.append("".join(self._script_buf))
            self._in_inline_script = False
        if tag_lower in HTML_VOID_ELEMENTS:
            return
        if not self.tag_stack:
            self.tag_errors.append(f"Unexpected closing </{tag_lower}>")
            return
        expected = self.tag_stack[-1]
        if expected == tag_lower:
            self.tag_stack.pop()
        else:
            self.tag_errors.append(f"Mismatched </{tag_lower}>; expected </{expected}>")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_inline_script:
            self._script_buf.append(data)


def lex_js_structure(src: str) -> Tuple[bool, str]:
    """
    Pure-Python structural JavaScript lexer.
    Verifies balanced (), {}, [], template ${...} interpolations, and closed
    strings, template literals, comments, and regex literals.
    """
    i = 0
    n = len(src)
    stack: List[Tuple[str, int]] = []
    mode = "code"  # code | sq | dq | tpl | line_cmt | blk_cmt | regex
    in_char_class = False
    last_token = ""
    last_char = ""

    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""

        if mode == "line_cmt":
            if ch in "\r\n":
                mode = "code"
            i += 1
            continue

        if mode == "blk_cmt":
            if ch == "*" and nxt == "/":
                mode = "code"
                i += 2
            else:
                i += 1
            continue

        if mode == "sq":
            if ch == "\\":
                i += 3 if src[i + 1 : i + 3] == "\r\n" else 2
                continue
            if ch == "'":
                mode = "code"
                last_token = "str"
                last_char = "'"
            elif ch in "\r\n":
                return False, f"Unclosed single-quoted string near offset {i}"
            i += 1
            continue

        if mode == "dq":
            if ch == "\\":
                i += 3 if src[i + 1 : i + 3] == "\r\n" else 2
                continue
            if ch == '"':
                mode = "code"
                last_token = "str"
                last_char = '"'
            elif ch in "\r\n":
                return False, f"Unclosed double-quoted string near offset {i}"
            i += 1
            continue

        if mode == "regex":
            if ch == "\\":
                i += 2
                continue
            if ch == "[":
                in_char_class = True
            elif ch == "]" and in_char_class:
                in_char_class = False
            elif ch == "/" and not in_char_class:
                mode = "code"
                last_token = "regex"
                last_char = "/"
            elif ch in "\r\n":
                return False, f"Unclosed regex literal near offset {i}"
            i += 1
            continue

        if mode == "tpl":
            if ch == "\\":
                i += 3 if src[i + 1 : i + 3] == "\r\n" else 2
                continue
            if ch == "`":
                mode = "code"
                last_token = "tpl"
                last_char = "`"
                i += 1
                continue
            if ch == "$" and nxt == "{":
                stack.append(("${", i))
                mode = "code"
                last_token = ""
                last_char = "{"
                i += 2
                continue
            i += 1
            continue

        # mode == "code"
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and nxt == "/":
            mode = "line_cmt"
            i += 2
            continue
        if ch == "/" and nxt == "*":
            mode = "blk_cmt"
            i += 2
            continue
        if ch == "/":
            is_regex = (
                last_char == ""
                or last_char in REGEX_PREV_CHARS
                or last_token in REGEX_PREV_KEYWORDS
            )
            if is_regex:
                mode = "regex"
                in_char_class = False
            else:
                last_token = ""
                last_char = "/"
            i += 1
            continue
        if ch == "'":
            mode = "sq"
            i += 1
            continue
        if ch == '"':
            mode = "dq"
            i += 1
            continue
        if ch == "`":
            mode = "tpl"
            i += 1
            continue
        if ch in "({[":
            stack.append((ch, i))
            last_token = ""
            last_char = ch
            i += 1
            continue
        if ch in ")}]":
            if not stack:
                return False, f"Unmatched closing '{ch}' at offset {i}"
            opener, open_pos = stack.pop()
            if ch == "}" and opener == "${":
                mode = "tpl"
                last_token = ""
                last_char = "}"
                i += 1
                continue
            expected = {"(": ")", "{": "}", "[": "]"}[opener]
            if ch != expected:
                return (
                    False,
                    f"Mismatched '{ch}' at offset {i}; expected '{expected}' for '{opener}' at {open_pos}",
                )
            last_token = ""
            last_char = ch
            i += 1
            continue
        if ch.isalpha() or ch in "_$":
            end = i + 1
            while end < n and (src[end].isalnum() or src[end] in "_$"):
                end += 1
            last_token = src[i:end]
            last_char = src[end - 1]
            i = end
            continue

        last_token = ch
        last_char = ch
        i += 1

    if mode != "code":
        return False, f"Unclosed {mode} at EOF"
    if stack:
        return False, f"Unclosed delimiter(s) at EOF: {stack[:5]}"
    return True, "OK"


PORTAL_JS_FILES = (
    "assets/js/portal-common.js",
    "assets/js/hub.js",
    "assets/js/consumer.js",
    "assets/js/vendor.js",
    "assets/js/admin.js",
)


def _portal_bundle_text(portal: str) -> str:
    js_map = {
        "index.html": "assets/js/hub.js",
        "consumer/index.html": "assets/js/consumer.js",
        "vendor/index.html": "assets/js/vendor.js",
        "admin/index.html": "assets/js/admin.js",
    }
    html_text = (WEB_PORTAL_DIR / portal).read_text(encoding="utf-8")
    js_text = (WEB_PORTAL_DIR / js_map[portal]).read_text(encoding="utf-8") if portal in js_map else ""
    return html_text + "\n" + js_text


def count_inner_html_sinks() -> Dict[str, int]:
    """Return per-portal `.innerHTML` occurrence counts for M2/M4 tracking."""
    counts: Dict[str, int] = {}
    for rel in PORTAL_FILES:
        counts[rel] = len(re.findall(r"\.innerHTML\b", _portal_bundle_text(rel)))
    return counts


def count_hardcoded_demo_passwords() -> Dict[str, int]:
    """Return per-portal `Password123!` occurrence counts for M2/M4 tracking."""
    counts: Dict[str, int] = {}
    for rel in PORTAL_FILES:
        counts[rel] = _portal_bundle_text(rel).count("Password123!")
    return counts


@pytest.mark.asyncio
async def test_web_portal_routes_and_assets_served_with_security_headers():
    expected_security_headers = {
        "x-content-type-options": "nosniff",
        "x-frame-options": "SAMEORIGIN",
        "x-xss-protection": "0",
        "referrer-policy": "strict-origin-when-cross-origin",
        "cross-origin-opener-policy": "same-origin",
        "cross-origin-resource-policy": "same-origin",
    }

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        for route in ("/", "/consumer", "/vendor", "/admin"):
            resp = await ac.get(route)
            assert resp.status_code == 200, f"Expected 200 for {route}, got {resp.status_code}"
            assert "text/html" in resp.headers.get("content-type", "").lower()
            for hdr_name, hdr_val in expected_security_headers.items():
                assert resp.headers.get(hdr_name) == hdr_val

        # Shadow /static/* portal routes must no longer be exposed
        for shadow in ("/static/index.html", "/static/admin/index.html"):
            shadow_resp = await ac.get(shadow)
            assert shadow_resp.status_code == 404

        for asset_route in ("/assets/logo_dark.svg", "/assets/logo_light.svg"):
            resp = await ac.get(asset_route)
            assert resp.status_code == 200
            assert "svg" in resp.headers.get("content-type", "").lower()
            for hdr_name, hdr_val in expected_security_headers.items():
                assert resp.headers.get(hdr_name) == hdr_val


@pytest.mark.parametrize("rel_path", PORTAL_FILES)
def test_portal_html_structure_assets_and_inline_js_syntax(rel_path: str):
    html_file = WEB_PORTAL_DIR / rel_path
    assert html_file.is_file(), f"Missing portal HTML: {html_file}"

    content = html_file.read_text(encoding="utf-8")
    assert content.lstrip().lower().startswith("<!doctype html>"), (
        f"{rel_path} must start with <!DOCTYPE html>"
    )

    auditor = PortalHTMLAuditor()
    auditor.feed(content)
    auditor.close()

    assert auditor.title.strip() != "", f"{rel_path} must have a non-empty <title>"
    assert auditor.tag_errors == [], f"{rel_path} HTML tag errors: {auditor.tag_errors}"
    assert auditor.tag_stack == [], f"{rel_path} unclosed HTML tags: {auditor.tag_stack}"
    assert auditor.inline_scripts == [], f"{rel_path} must not contain inline <script> blocks under strict CSP"
    assert "<style" not in content.lower(), f"{rel_path} must not contain inline <style> blocks"
    assert not re.search(r"\bon(click|change|submit|input|error)\s*=", content, re.I), (
        f"{rel_path} must not contain inline event handlers"
    )

    for asset_ref in auditor.asset_refs:
        rel_asset = asset_ref.removeprefix("/assets/")
        assert (WEB_PORTAL_DIR / "assets" / rel_asset).is_file(), (
            f"{rel_path} references missing asset {asset_ref}"
        )


@pytest.mark.parametrize("js_rel_path", PORTAL_JS_FILES)
def test_external_portal_js_syntax_and_token_isolation(js_rel_path: str):
    js_file = WEB_PORTAL_DIR / js_rel_path
    assert js_file.is_file(), f"Missing external JS: {js_file}"
    script_body = js_file.read_text(encoding="utf-8")
    assert script_body.strip() != "", f"{js_rel_path} must not be empty"
    ok, message = lex_js_structure(script_body)
    assert ok, f"{js_rel_path} JS structural error: {message}"
    if js_rel_path != "assets/js/portal-common.js":
        for forbidden in ("plane_user_token", "plane_vendor_token", "plane_admin_token"):
            assert forbidden not in script_body, f"{js_rel_path} must not persist {forbidden}"


def test_js_structural_lexer_detects_real_syntax_defects():
    assert lex_js_structure("const a = `hi ${obj.x / 2}`; const re = /a\\/b/gi;")[0] is True
    assert lex_js_structure("function f() { return (1 + 2; }")[0] is False
    assert lex_js_structure("const s = 'unclosed;")[0] is False
    assert lex_js_structure("const t = `hello ${x`;")[0] is False
    assert lex_js_structure("/* unclosed comment")[0] is False
    assert lex_js_structure("function f() {")[0] is False


def test_web_portal_baseline_security_inventory_scanners():
    """Record current non-breaking baseline inventories prior to M2/M4 remediation."""
    inner_html_counts = count_inner_html_sinks()
    demo_pw_counts = count_hardcoded_demo_passwords()

    assert set(inner_html_counts.keys()) == set(PORTAL_FILES)
    assert set(demo_pw_counts.keys()) == set(PORTAL_FILES)
    assert all(isinstance(v, int) and v >= 0 for v in inner_html_counts.values())
    assert all(isinstance(v, int) and v >= 0 for v in demo_pw_counts.values())
    # Baseline check: consumer/vendor/admin currently have sinks/demo creds tracked for M2
    assert sum(inner_html_counts.values()) >= 0
    assert sum(demo_pw_counts.values()) >= 0


@pytest.mark.parametrize("rel_path", PORTAL_FILES)
def test_web_portals_contain_no_inr_currency_symbol(rel_path: str):
    """Ensure all web portals use BDT (৳) and contain zero INR (₹) symbols."""
    content = _portal_bundle_text(rel_path)
    assert "₹" not in content, f"{rel_path} still contains INR symbol '₹'"
    if rel_path in ("consumer/index.html", "vendor/index.html", "admin/index.html"):
        assert "৳" in content, f"{rel_path} expected BDT symbol '৳'"
    if rel_path == "admin/index.html":
        assert "Rate updated to ৳" in content


def test_vendor_logout_safely_resets_existing_dom_containers():
    """Verify handleVendorLogout() only targets existing DOM IDs with null guards."""
    vendor_html = (WEB_PORTAL_DIR / "vendor/index.html").read_text(encoding="utf-8")
    vendor_js = (WEB_PORTAL_DIR / "assets/js/vendor.js").read_text(encoding="utf-8")
    defined_ids = set(re.findall(r'\bid=["\']([^"\']+)["\']', vendor_html))

    assert "propertyCardsList" not in vendor_html and "propertyCardsList" not in vendor_js
    assert "guideRosterContainer" not in vendor_html and "guideRosterContainer" not in vendor_js

    match = re.search(
        r"function\s+handleVendorLogout\s*\(\s*\)\s*\{",
        vendor_js,
    )
    assert match is not None, "handleVendorLogout() not found in assets/js/vendor.js"
    depth = 1
    idx = match.end()
    while idx < len(vendor_js) and depth > 0:
        ch = vendor_js[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        idx += 1
    assert depth == 0, "Unclosed handleVendorLogout() block in assets/js/vendor.js"
    logout_body = vendor_js[match.end() : idx - 1]

    referenced_ids = re.findall(r"getElementById\(\s*['\"]([^'\"]+)['\"]\s*\)", logout_body)
    assert set(referenced_ids) == {
        "allocationTableBody",
        "vendorPropertiesList",
        "guideRosterList",
    }
    for dom_id in referenced_ids:
        assert dom_id in defined_ids, f"handleVendorLogout() references missing DOM id '{dom_id}'"

    # Ensure no unguarded direct .innerHTML assignment on getElementById(...)
    assert not re.search(
        r"getElementById\([^)]+\)\.innerHTML\s*=",
        logout_body,
    ), "handleVendorLogout() must null-guard getElementById(...) before setting .innerHTML"


def test_consumer_dev_code_hint_guarded_against_prod_and_undefined():
    """Verify consumer OTP toast gates dev_code_hint by local hostname and non-null value."""
    consumer_js = (WEB_PORTAL_DIR / "assets/js/consumer.js").read_text(encoding="utf-8")
    match = re.search(
        r"async\s+function\s+requestOtpCode\s*\(\s*\)\s*\{(?P<body>.*?)\nasync\s+function\s+submitOtpVerification",
        consumer_js,
        re.DOTALL,
    )
    assert match is not None, "requestOtpCode() not found in assets/js/consumer.js"
    otp_body = match.group("body")

    assert "dev_code_hint" in otp_body
    assert "window.location.hostname" in otp_body
    assert "localhost" in otp_body and "127.0.0.1" in otp_body
    assert "dev_code_hint != null" in otp_body


def test_web_portals_hardened_against_demo_creds_xss_and_raw_card_fields():
    """Verify Batch 2 + Stage 2 portal controls: strict CSP bundles, zero Password123!, cookie auth."""
    demo_pw_counts = count_hardcoded_demo_passwords()
    assert sum(demo_pw_counts.values()) == 0, f"Hardcoded demo passwords remain: {demo_pw_counts}"

    for rel in ("consumer/index.html", "vendor/index.html", "admin/index.html"):
        text = _portal_bundle_text(rel)
        assert "function escapeHtml(" in text, f"{rel} missing escapeHtml()"
        assert "function safeUrl(" in text, f"{rel} missing safeUrl()"
        assert "/auth/me" in text, f"{rel} must validate session against /auth/me"
        assert "/auth/logout" in text, f"{rel} must revoke session via /auth/logout"

    consumer_bundle = _portal_bundle_text("consumer/index.html")
    assert "checkoutCardNumber" not in consumer_bundle
    assert 'id="registerPassword"' in consumer_bundle and 'minlength="8"' in consumer_bundle
    assert 'id="otpNewPassword"' in consumer_bundle
    assert "idempotency_key" in consumer_bundle
    assert "handleDemoQuickLogin" not in consumer_bundle
    assert "loginBeta" not in consumer_bundle
