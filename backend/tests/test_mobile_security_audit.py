"""Static security regression verification for Track C (mobile_app E3-12 through E3-22)."""

from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MOBILE_DIR = REPO_ROOT / "mobile_app"


def test_mobile_no_hardcoded_credentials_or_beta_autologin():
    dart_files = list((MOBILE_DIR / "lib").rglob("*.dart"))
    assert len(dart_files) >= 5
    for path in dart_files:
        text = path.read_text(encoding="utf-8")
        assert "loginAsBetaUser" not in text, f"loginAsBetaUser found in {path}"
        assert "Password123!" not in text, f"Password123! found in {path}"
        assert "john.doe@example.com" not in text, f"john.doe@example.com found in {path}"


def test_mobile_https_release_guard_and_secure_storage():
    pubspec = (MOBILE_DIR / "pubspec.yaml").read_text(encoding="utf-8")
    assert "flutter_secure_storage:" in pubspec

    api_service = (MOBILE_DIR / "lib" / "services" / "api_service.dart").read_text(encoding="utf-8")
    assert "String.fromEnvironment('API_BASE_URL')" in api_service
    assert "kReleaseMode" in api_service
    assert "Uri.encodeComponent" in api_service
    assert "idempotency_key" in api_service
    assert "${res.body}" not in api_service

    models = (MOBILE_DIR / "lib" / "models" / "models.dart").read_text(encoding="utf-8")
    assert "json['status'] ?? 'PENDING'" in models
    assert "json['payment_status'] ?? 'UNPAID'" in models

    net_img = (MOBILE_DIR / "lib" / "widgets" / "app_network_image.dart").read_text(encoding="utf-8")
    assert "scheme == 'http' || scheme == 'https'" in net_img


def test_android_release_hardening_and_web_maplibre_local():
    manifest = (MOBILE_DIR / "android" / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'android:usesCleartextTraffic="true"' not in manifest
    assert 'android:allowBackup="false"' in manifest
    assert 'android:networkSecurityConfig="@xml/network_security_config"' in manifest

    release_nsc = (MOBILE_DIR / "android" / "app" / "src" / "main" / "res" / "xml" / "network_security_config.xml").read_text(encoding="utf-8")
    assert 'cleartextTrafficPermitted="false"' in release_nsc

    gradle = (MOBILE_DIR / "android" / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    assert "com.example.plane_travel_app" not in gradle
    assert 'applicationId = "com.plane.travel"' in gradle
    assert 'signingConfigs.getByName("debug")' not in gradle
    assert "isMinifyEnabled = true" in gradle
    assert "isShrinkResources = true" in gradle

    main_activity = MOBILE_DIR / "android" / "app" / "src" / "main" / "kotlin" / "com" / "plane" / "travel" / "MainActivity.kt"
    assert main_activity.is_file()
    old_activity = MOBILE_DIR / "android" / "app" / "src" / "main" / "kotlin" / "com" / "example" / "plane_travel_app" / "MainActivity.kt"
    assert not old_activity.exists()

    web_index = (MOBILE_DIR / "web" / "index.html").read_text(encoding="utf-8")
    assert "unpkg.com" not in web_index
    assert "vendor/maplibre/maplibre-gl.js" in web_index
    assert (MOBILE_DIR / "web" / "vendor" / "maplibre" / "maplibre-gl.js").is_file()
    assert (MOBILE_DIR / "web" / "vendor" / "maplibre" / "maplibre-gl.css").is_file()
