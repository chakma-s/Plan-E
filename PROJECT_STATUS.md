# PLAN-E — Verified Project Status Baseline

**Audit Date:** 2026-11-27  
**Workspace Root:** `C:\Users\cshan\Desktop\PLAN-E`  
**Audited Git State:** `main` (`f08a72b`, synced with `origin/main` and `production`), `feature/guide-bundling-active` (`debe2d7`, 19 commits behind `main`), uncommitted `M AGENTS.md` (`+6` lines)  
**Assessment Basis:** Direct read-only source inspection across `backend/`, `web_portal/`, `mobile_app/`, infrastructure configs, and documentation, plus executed read-only Python/SQLite/Git diagnostics (async `pytest`, Docker, and Flutter CLI execution were blocked on this Windows host as documented in Section 15).

---

## 1. Existing Application Overview

**PLAN-E** is a hyper-local Online Travel Agency (**OTA**) prototype targeting an initial production beta of **200–500 travelers** (`PROJECT_KNOWLEDGE.md:7`, `REQUIREMENTS.md:4`, `MasterMind.md:60`).

- **Localized Beta Focus vs. Legacy Seed Data:** The most recent commits (`36afcb2`, `f7531ad`) and active Python code localize the platform to **Dhaka / Greater Dhaka, Bangladesh** (Gulshan-2, Banani, Ramna, Gazipur Bhawal, Mawa Padma) using **BDT (`৳`)** currency (`backend/app/core/config.py:19`, `backend/app/seed_data.py:68-140`, `ADMIN_CRUD_GUIDE.md`). However, older Docker PostgreSQL seed data (`backend/sql/seed.sql:14-60`), `mobile_app` currency labels (`$`, `USD`), and parts of `web_portal/admin/index.html` (`₹`) still reflect earlier San Francisco / Bangalore / USD / INR data.
- **Dual-Journey Domain Architecture (`PROJECT_KNOWLEDGE.md:9-17`, `REQUIREMENTS.md:25-29`):**
  1. **Hotel Flow (Transactional / Velocity):** Rapid search, date/occupancy filtering, interactive map pins, and room-only checkout.
  2. **Resort Flow (Immersive / Sanctuary) + ADR-016 Guide Gating:** Rich imagery, villa/suite selection, and **Local Guide Bundling** (certified guides with languages, specialties, daily/hourly rates, and availability calendars). Under **ADR-016** (`PROJECT_KNOWLEDGE.md:134-147`), `main` / `production` decouples guides from Hotels/Resorts in `web_portal/consumer/index.html` as **"Coming Soon (Phase 2)"** with a VIP waitlist preview (`256f3fb`, `d4ad732`), while `feature/guide-bundling-active` (`debe2d7`) preserves active bundling. Conversely, `mobile_app/` still keeps Guide Bundling active in `ResortDetailScreen` and `CheckoutScreen`.
- **Vendor Room Allocation Model (`ADR-002`, `ADR-007`):** Replaces two-way GDS/PMS integrations with vendor-managed daily quotas (`room_allocations`) and pessimistic row-level locking (`SELECT ... FOR UPDATE` + `CHECK (booked_count <= total_allocated)`).
- **User Roles (`backend/app/models/user.py:13-18`, `backend/sql/schema.sql:13`):**
  - `CUSTOMER`: Consumer Web (`web_portal/consumer/index.html`) and Flutter Mobile (`mobile_app/`, deferred to Phase 2 per `PROJECT_KNOWLEDGE.md:441`).
  - `VENDOR`: Property Host Portal (`web_portal/vendor/index.html`).
  - `ADMIN`: Platform Operations Dashboard (`web_portal/admin/index.html`).
  - `GUIDE`: Local Guide role defined in `UserRole` enum, currently managed through `/api/v1/guides` and Admin/Vendor portals (no dedicated Guide portal or `deps.py` role dependency).
- **Git & Working Tree State:**
  - `main` and `production` point to `f08a72b`; `feature/guide-bundling-active` points to `debe2d7` (`0` unique commits, `19` behind `main`).
  - Uncommitted user change: `M AGENTS.md` adds `## Session Continuity & GUI/CLI Mode Switching` (`AGENTS.md:30-34`).
  - `backend/plane.db` (`1,851,392` bytes) is tracked directly in Git (`.gitignore` lacks `*.db` / `*.sqlite`).

---

## 2. Current Technology Stack

| Layer | Declared / Observed Technologies | Exact Files & Verified Details |
| :--- | :--- | :--- |
| **Backend** | Python `3.11.9` (Docker: `python:3.11-slim`), FastAPI (`>=0.110.0`, installed `0.162.0`), Uvicorn (`--workers 4`), Pydantic v2 (`2.14.3`), `pydantic-settings`, SQLAlchemy `2.0.36` Async, `greenlet==3.0.3`, `passlib[bcrypt]` + `bcrypt==4.0.1`, `PyJWT` (`2.15.1`), `httpx`, `email-validator` | `backend/requirements.txt`, `backend/Dockerfile`, `backend/app/main.py`, `backend/app/core/security.py` |
| **Database & Migrations** | PostgreSQL `15-alpine` (`asyncpg`) for Docker/prod; SQLite (`aiosqlite`) for default local/tests (`backend/plane.db`); Alembic (`1.20.1`) | `docker-compose.yml:8-22`, `backend/app/core/database.py`, `backend/sql/schema.sql`, `backend/alembic/` |
| **Web Portals** | Zero-build monolithic HTML5 + inline `<style>` + inline ES6 `<script>`, Tailwind CSS Play CDN (`cdn.tailwindcss.com`), Font Awesome `6.4.0` CDN, Google Fonts (`Plus Jakarta Sans`), Leaflet `1.9.4` (`unpkg.com`), CartoDB/OSM tiles, Unsplash URLs, static SVG/PNG brand assets | `web_portal/index.html`, `web_portal/consumer/index.html`, `web_portal/vendor/index.html`, `web_portal/admin/index.html`, `web_portal/assets/` |
| **Mobile App** | Flutter / Dart (`pubspec.yaml`: `>=3.0.0 <4.0.0`; `pubspec.lock`: Dart `>=3.12.0`, Flutter `>=3.44.0`), `provider` (`6.1.5+1`), `http` (`1.6.0`), `intl`, `cached_network_image`, `maplibre_gl` (`0.27.0` + `maplibre-gl@3.6.2` Web JS), `google_fonts`, `flutter_svg`, `flutter_lints` (`flutter_rating_bar` and `uuid` unused). Targets present: `android/` (`AGP 9.1.0`, `Kotlin 2.4.0`, `JVM 17`), `web/` only | `mobile_app/pubspec.yaml`, `mobile_app/pubspec.lock`, `mobile_app/android/app/build.gradle.kts`, `mobile_app/web/index.html` |
| **Infrastructure & Proxy** | Docker Compose (`db`, `api`, `web`), Nginx (`nginx:alpine`, port `80`), Bash bootstrap (`deploy.sh`), target hosting Railway (`PROJECT_KNOWLEDGE.md:469`, no Railway config files present) | `docker-compose.yml`, `backend/Dockerfile`, `nginx/nginx.conf`, `nginx/Dockerfile`, `deploy.sh`, `.env.example` |
| **Tooling, Testing & CI/CD** | `pytest 9.2.0` + `pytest-asyncio 1.4.1.post1`, `flutter_test` + `flutter_lints`. **Absent:** CI/CD (`.github/workflows/`), `ruff`/`flake8`/`mypy`, `node`/`npm`, ESLint/Playwright/Cypress, `.env` | `backend/pytest.ini`, `backend/tests/`, `mobile_app/analysis_options.yaml`, `mobile_app/test/widget_test.dart` |

---

## 3. Architecture Overview

- **Declared System Topology (`docker-compose.yml`, `nginx/nginx.conf`):**
  - `web` (`nginx:alpine`, port `80`) serves `./web_portal` static HTML/assets and reverse-proxies `/api/` and `/health` to `api:8000` with `keepalive 32` and Gzip level 6.
  - `api` (`plane_api`, port `8000`, 4 Uvicorn workers) runs FastAPI and also serves `web_portal` directly via `FileResponse` (`/`, `/consumer`, `/vendor`, `/admin`) and `StaticFiles` (`/static`, `/assets`) (`backend/app/main.py:91-130`).
  - `db` (`postgres:15-alpine`, port `5432`) initializes `schema.sql` (`01_schema.sql`) and `seed.sql` (`02_seed.sql`) on empty volume `postgres_data`.
  - `mobile_app` connects directly to FastAPI (`http://10.0.2.2:8000/api/v1` on Android, `http://127.0.0.1:8000/api/v1` on Web/other; `mobile_app/lib/services/api_service.dart:7-13`).
- **Backend Layers & API Surface (`42` OpenAPI paths / `52` HTTP operations: `46` `/api/v1/*` + `6` web/health/docs routes):**
  - **Middleware (`backend/app/main.py:64-85`):** `CORSMiddleware`, `RateLimitMiddleware` (in-memory sliding window), `add_security_headers`.
  - **Routers (`backend/app/api/v1/api.py:14-24`):** `/auth`, `/hotels`, `/resorts`, `/guides`, `/bookings`, `/vendor`, `/admin`, `/reviews`, `/compliance`.
  - **Services (`backend/app/services/`):** `AuthService`, `HotelService`, `ResortService`, `GuideService`, `BookingService`, `VendorService`, `NotificationService`, `PaymentGatewayFactory` / `MockRegionalPaymentGateway`.
  - **Models (`backend/app/models/`):** 13 SQLAlchemy tables (`users`, `vendor_profiles`, `otp_verifications`, `properties`, `room_types`, `room_allocations`, `local_guides`, `resort_guide_associations`, `guide_availabilities`, `reservations`, `room_booking_items`, `guide_booking_items`, `reviews`).
- **Web Portals Architecture (`web_portal/`):**
  - 4 standalone single-file HTML apps (`index.html`, `consumer/index.html`, `vendor/index.html`, `admin/index.html`) calling `/api/v1` via `fetch()`, storing JWTs in `localStorage`, and rendering views via template literals + `innerHTML`.
- **Mobile App Architecture (`mobile_app/lib/`):**
  - `ChangeNotifierProvider<AppState>` managing `ApiService`, theme (`ThemeMode.dark` default), dates, search results, selected property/room/guide, quote, and booking.
  - Web desktop wrapper (`main.dart:39-112`) constrains screens `>500px` wide into a `430px` simulated phone frame with a fake `9:41` status bar.
- **Docker vs. Railway Serving Drift:** `PROJECT_KNOWLEDGE.md:468-473` targets Railway (`FastAPI + Web Portal Full-Stack Service`), but `backend/Dockerfile:35` copies only `./backend` (`COPY . /app`) and relies on `docker-compose.yml:50` (`./web_portal:/web_portal:ro`), leaving `PORTAL_DIR` absent if built standalone on Railway.

---

## 4. Existing Modules and Features

Every module/feature below is assigned exactly one of the 7 status labels: `COMPLETE AND VERIFIED`, `IMPLEMENTED BUT NOT FULLY VERIFIED`, `PARTIALLY IMPLEMENTED`, `INCOMPLETE`, `BROKEN`, `BLOCKED`, or `NOT APPLICABLE`.

| Domain | Module / Feature | Status | Files, Symbols & Observed Evidence / Blockers |
| :--- | :--- | :--- | :--- |
| **Backend Core** | Python AST Syntax & OpenAPI Schema (`54` files, `42` paths / `52` ops) | `COMPLETE AND VERIFIED` | Executed `ast.parse` (`0` errors) and `app.openapi()` (`42` paths, `52` ops) in `backend/app/main.py`, `api/v1/api.py`. |
| **Backend Core** | Password Hashing & JWT Primitives | `COMPLETE AND VERIFIED` | `backend/app/core/security.py` (`get_password_hash`, `verify_password`, `create_access_token`, `decode_access_token`). Executed synchronous unit assertions (`PASS`). |
| **Backend Core** | `RegionalPolicyManager` Multi-Region Math Engine | `COMPLETE AND VERIFIED` | `backend/app/core/regional_policy.py` (`RegionalPolicyManager.get_policy`, `calculate_totals`). Executed synchronous checks (`GLOBAL`/`BDT` exclusive & `IN`/`INR` inclusive `PASS`). *(Note: `BookingService` header wiring & India GST slab accuracy are separate.)* |
| **Backend Core** | `RateLimiter` Sliding-Window Algorithm | `COMPLETE AND VERIFIED` | `backend/app/core/rate_limit.py` (`RateLimiter.is_allowed`). Executed synchronous check (`2` allowed, `3rd` blocked `PASS`). *(Middleware IP/worker gaps tracked separately.)* |
| **Backend Core** | SQLite `plane.db` 13-Table Schema Parity | `COMPLETE AND VERIFIED` | Read-only `sqlite3` vs `Base.metadata.tables` verified exact 13-table column parity in `backend/plane.db`. *(Alembic & `schema.sql` tracked separately.)* |
| **Backend Auth** | Password Auth & User Registration (`/auth/register`, `/login`, `/me`, `/vendor-profile`) | `BROKEN` | `backend/app/schemas/user.py:12,15`, `backend/app/services/auth_service.py:51,90-91`, `backend/app/api/deps.py:48-56`. Allows anonymous self-registration as `ADMIN`/`VENDOR`, empty passwords, unverified vendor self-promotion, and no JWT revocation. |
| **Backend Auth** | Passwordless OTP Auth & Recovery (`/auth/otp/send`, `/otp/verify`) | `BROKEN` | `backend/app/services/auth_service.py:168,178-245`, `backend/app/models/user.py:68-77`. Leaks `dev_code_hint=otp_code` in HTTP response, omits `purpose` and `user.is_active` checks on verify, and risks naive vs aware `datetime` `TypeError` on SQLite. |
| **Backend Discovery** | Hotels Search & Detail Pipeline (`/hotels`, `/hotels/{id}`) | `PARTIALLY IMPLEMENTED` | `backend/app/services/hotel_service.py:47-222`, `endpoints/hotels.py`. Bounding-box/city/rating/price work, but loads all hotels & allocations into Python RAM, `search_hotels` treats missing allocations as available (`103-105`) while `get_hotel_detail` treats missing as `0` (`208-211`), and `sort_by="distance"` is unimplemented (`149-155`). |
| **Backend Discovery** | Resorts Search & Detail Pipeline (`/resorts`, `/resorts/{id}`) | `PARTIALLY IMPLEMENTED` | `backend/app/services/resort_service.py:30-160`, `endpoints/resorts.py`. Loads all resorts & allocations/guides in Python RAM, skips `RoomAllocation` availability checks in `search_resorts` (`81`), and fails to guard `check_out <= check_in` (`96-100`). |
| **Backend Guides** | Local Guides CRUD & Calendar (`/guides/*`) | `BROKEN` | `backend/app/api/v1/endpoints/guides.py:72-204`, `services/guide_service.py`. `POST`/`PATCH`/`DELETE`/`availabilities` only require `get_current_user` (any `CUSTOMER` can create verified guides or edit/delete any guide); `delete_guide` fails with `IntegrityError` if bookings exist. |
| **Backend Booking** | Price Quote Engine (`POST /bookings/quote`) | `PARTIALLY IMPLEMENTED` | `backend/app/services/booking_service.py:46-164`, `schemas/booking.py:49-58`. Ignores missing `RoomAllocation` (falls back to `1.00`), ignores `RoomType.property_id` mismatch (`70-76`), ignores `X-Region-Code`/`cf-ipcountry` headers (`148`), skips guide-resort link check, and omits fee/tax `%` expected by Consumer Web. |
| **Backend Booking** | Atomic Reservation Creation (`POST /bookings`) | `BROKEN` | `backend/app/services/booking_service.py:167-415`. Never calls `PaymentGatewayFactory` (marks `CONFIRMED`/`PAID` unpaid, `351-352`), fabricates phantom `RoomAllocation(total_allocated=10)`/`GuideAvailability` rows (`237-248, 304-312`) causing concurrency `IntegrityError`, exposes global `idempotency_key` IDOR (`171-176`), unsorted lock order deadlock risk, and skips `is_active`/occupancy/guide-date checks. |
| **Backend Booking** | Reservation Retrieval & Cancellation (`/my-reservations`, `/my-trips`, `/{id}`, `/{id}/cancel`) | `PARTIALLY IMPLEMENTED` | `backend/app/services/booking_service.py:440-605`, `endpoints/bookings.py`. `get_user_reservations` has N+1 query (`592-600`); `cancel_reservation` commits `REFUNDED` before calling `process_refund` and swallows failures (`488-518`), omits cancellation window & `COMPLETED`/`REFUNDED` state guards. |
| **Backend Vendor** | Vendor Inventory CRUD & Batch Allocations (`/vendor/*`) | `IMPLEMENTED BUT NOT FULLY VERIFIED` | `backend/app/api/v1/endpoints/vendor.py`, `services/vendor_service.py`. Enforces `get_current_active_vendor` & `vendor_id` scoping; async `pytest` blocked on host. *(Edge-case bugs: no max date range limit & allows `total_allocated < booked_count` in `vendor_service.py:188-252`, `GET /vendor/properties` omits `gallery_images`/room fields, no vendor booking reconciliation endpoint.)* |
| **Backend Admin** | Admin Telemetry, Property/Room CRUD & 90-Day Auto-Seeding (`/admin/*`) | `IMPLEMENTED BUT NOT FULLY VERIFIED` | `backend/app/api/v1/endpoints/admin.py`. Enforces `get_current_active_admin`, supports publish/unpublish/hard-delete & 90-day room allocation seeding; async `pytest` blocked on host. *(Gaps: missing pagination, no user/vendor/booking admin endpoints, `ADMIN_CRUD_GUIDE.md` route drift.)* |
| **Backend Reviews** | Reviews Creation & Listing (`/reviews`) | `PARTIALLY IMPLEMENTED` | `backend/app/api/v1/endpoints/reviews.py:17-65`, `models/review.py`. `POST` only (no `GET /reviews`); no duplicate review guard; skips `guide_id` booking verification; never updates `Property.review_score`/`LocalGuide.rating`; duplicates inline `ReviewCreate`. |
| **Backend Privacy** | Compliance Policy, Export & Erasure (`/compliance/*`) | `PARTIALLY IMPLEMENTED` | `backend/app/api/v1/endpoints/compliance.py:28-126`. `/policy` reads headers, but `/export-my-data` omits `room_items`, `guide_items`, `vendor_profile`, `guide_profile`, `target_type`/`guide_id`; `/anonymize-my-account` leaves PII in `VendorProfile`, `LocalGuide`, `special_requests`, `Review.comment`, `OTPVerification` & does not revoke JWTs. |
| **Backend Integrations** | Payment Gateway (`PaymentGatewayFactory` / `MockRegionalPaymentGateway`) | `INCOMPLETE` | `backend/app/services/payment_gateway.py:41-129`. Mock implementation only (`mock_tx_*`); `create_intent`/`capture_or_confirm` are dead code; zero real PSP (SSLCommerz/bKash/Stripe/Razorpay) or webhooks. |
| **Backend Integrations** | Notification Engine (`NotificationService` / `ConsoleNotificationProvider`) | `INCOMPLETE` | `backend/app/services/notification_service.py:45-221`. `print()` to stdout only; `dispatch_vendor_alert` (`145-168`) dead code; zero SMTP/SMS/queue. |
| **Backend Middleware** | Security Headers Middleware (`add_security_headers`) | `IMPLEMENTED BUT NOT FULLY VERIFIED` | `backend/app/main.py:77-85`. Sets `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `X-XSS-Protection`; missing CSP/HSTS; HTTP runtime blocked on host. |
| **Backend Middleware** | RateLimit & CORS & Startup Lifespan | `BROKEN` | `backend/app/core/rate_limit.py:22,68-72` (per-worker dict, spoofable XFF, `cleanup()` dead code), `core/config.py:45` (CORS `"*"` + credentials in prod), `main.py:29-40` (unconditional `create_all` & 500-user demo seed in prod across 4 workers). |
| **Database / Infra** | Alembic Migrations (`0001_initial_schema.py`) & `sql/schema.sql` / `seed.sql` | `BROKEN` | `backend/alembic/versions/20260905_0001_initial_schema.py:18-26` is empty `pass`; `sql/schema.sql` lacks `otp_verifications`; ORM models lack `created_at` on booking items & `CHECK` constraints; `sql/seed.sql` has stale US/India data vs Dhaka `seed_data.py`. |
| **Web Portals** | Master Launchpad (`web_portal/index.html`) | `IMPLEMENTED BUT NOT FULLY VERIFIED` | `web_portal/index.html:1-497`. Zero-jitter theme toggle & hero query-param forwarding intact; static `"Backend Engine: Active"` pill, static hero dates, and plaintext `Password123!` cards; no browser run executed. |
| **Web Portals** | Consumer Web: Discovery, Map, Gallery/Lightbox, Quote, Voucher, GDPR | `PARTIALLY IMPLEMENTED` | `web_portal/consumer/index.html`. Core browse/map/gallery/quote/booking/print/GDPR flows wired, **but** omits dates/guests/pagination in search & detail, reads absent `platform_fee_percentage`/`tax_rate_percentage`, ignores `is_available`, uses static decorative QR SVG, `prompt()` waitlist, fake OAuth, `Password123!` auto-login, `dev_code_hint` toast, and `innerHTML` XSS sinks. |
| **Web Portals** | Vendor Portal: Auth & Logout (`handleVendorLogout`) | `BROKEN` | `web_portal/vendor/index.html:761-762,799`. Logout throws `TypeError` referencing non-existent `propertyCardsList`/`guideRosterContainer`; auto-logs in as `host@grandmetropolis.com` / `Password123!`. |
| **Web Portals** | Vendor Portal: Properties, Rooms, Allocations & Guides | `PARTIALLY IMPLEMENTED` | `web_portal/vendor/index.html:802-1757`. Property/room creation + 365-day seeding works, **but** `openAllocationModal()` uses `prompt()` for 1st property/room only, `loadAllocations()` causes N+1 requests, editing property strips `gallery_images`, editing guide wipes `associated_resort_ids`, `PATCH /vendor/rooms/{id}` & booking reconciliation missing, plus `innerHTML` XSS. |
| **Web Portals** | Admin Portal: Telemetry, Property/Room CRUD & Guide Verification | `PARTIALLY IMPLEMENTED` | `web_portal/admin/index.html`. Property/room CRUD & 90-day seeding wired, **but** auto-logs in with `Password123!`, hardcodes `"USCG-VERIFIED"` license (`1635`), mixes `₹` and `৳`, omits user/vendor/booking/audit management, ignores HTTP failures on key fetches, and has `innerHTML` XSS sinks. |
| **Mobile App** | Shell (`main.dart` 430px Web Frame), `PlanELogo`, `AppNetworkImage`, `MapDock`, `PhotoGalleryViewer`, `models.dart` | `IMPLEMENTED BUT NOT FULLY VERIFIED` | `mobile_app/lib/main.dart`, `app_logo.dart`, `app_network_image.dart`, `config/map_dock.dart`, `photo_gallery_dialog.dart`, `models/models.dart`. Clean architecture & `Decimal`-safe parsing; Flutter SDK absent on host so `flutter analyze`/`test` unrun. |
| **Mobile App** | Auth (`AuthBottomSheet`), Profile Tab & Filters | `BROKEN` | `mobile_app/lib/widgets/auth_bottom_sheet.dart:81-195`, `home_screen.dart:104`, `hotel_search_screen.dart:119`. Email/Password inputs have no controllers; Apple/Google/Email all call `loginAsBetaUser()` (`john.doe@example.com`); Profile tab is static text; Filters button is `onPressed: () {}`. |
| **Mobile App** | Theme Contrast & Light Mode (`AppTheme` + Cards/Details/Modals) | `BROKEN` | `mobile_app/lib/theme/app_theme.dart:6,48`, `hotel_card.dart`, `resort_card.dart`, `hotel_detail_screen.dart`, `resort_detail_screen.dart`, `guide_bundle_sheet.dart`, `checkout_screen.dart`, `booking_success_screen.dart`. Black text/icons on `#4A062E` burgundy buttons/badges, dark colors hardcoded breaking Light Mode, and leftover green `#065F46`/`#76D924`. |
| **Mobile App** | Search, Detail, Guide Bundling, Checkout & My Trips | `PARTIALLY IMPLEMENTED` | `mobile_app/lib/providers/app_state.dart`, `services/api_service.dart`, `screens/my_trips_screen.dart`, `checkout_screen.dart`. Hardcodes `$`/`USD`/`5%`/`8.5%`, ignores `isAvailable`, `MyTripsScreen` pops root `Navigator` on `"Start Exploring"` (`201-204`) and hardcodes `"CONFIRMED"` (`144-146`), concurrent `fetchHotels`/`fetchResorts` share `isLoading`/`errorMessage`, lacks register/OTP/cancel/reviews/GDPR, diverges from ADR-016 gating. |
| **Mobile App** | Android Release Config & iOS/Linux Native Targets | `INCOMPLETE` | `mobile_app/android/app/build.gradle.kts:18-36`, `AndroidManifest.xml:9`. Uses template `com.example.plane_travel_app`, debug release signing, `usesCleartextTraffic="true"`, plaintext `10.0.2.2`/`127.0.0.1` URLs; `ios/` and `linux/` directories do not exist. |
| **Infra & Packaging** | `backend/Dockerfile` (Railway target) & `nginx/Dockerfile` | `BROKEN` | `backend/Dockerfile:35` omits `web_portal/` (breaks Railway target); `nginx/Dockerfile:6-7` omits `consumer/`, `index.html`, `assets/`; `docker-compose.yml` lacks `web` healthcheck; no `.env`, CI/CD, or backup scripts. |
| **Verification** | Backend `pytest` Async Suite Execution (`12` tests) | `BLOCKED` | `backend/tests/` (`6` files, `12` tests collected cleanly via `--collect-only`). Execution blocked on this Windows host because sandbox restricts `socket.socketpair()` (`asyncio.ProactorEventLoop._make_self_pipe` `accept()` timeout). |
| **Verification** | Flutter (`flutter analyze`/`test`) & Docker Compose Execution | `BLOCKED` | Flutter SDK, Dart SDK, Node.js, Docker, and WSL2 are not installed on this Windows host. |
| **Scope Exclusions** | Android Studio AVD Emulator & Two-Way GDS/PMS Sync | `NOT APPLICABLE` | Android AVD explicitly prohibited (`AGENTS.md:8`); two-way GDS/PMS sync intentionally excluded in MVP (`ADR-002`). |

---

## 5. Fully Completed Features

Strictly separating **verified by execution** from **implemented pending runtime verification**:

### A. `COMPLETE AND VERIFIED` (Directly Executed on Current Codebase)
1. **Backend Python AST & OpenAPI Contract Generation:** All `54` `.py` files parse cleanly (`0` syntax errors), and `app.openapi()` generates `42` paths / `52` HTTP operations without import errors (`backend/app/main.py`, `backend/app/api/v1/api.py`).
2. **Core Cryptographic Utility (`backend/app/core/security.py`):** `bcrypt` password hashing/verification (`get_password_hash`, `verify_password`) and HS256 JWT encode/decode (`create_access_token`, `decode_access_token`) verified synchronously.
3. **`RegionalPolicyManager` Financial Math (`backend/app/core/regional_policy.py`):** `Decimal` (`ROUND_HALF_UP`) fee and exclusive/inclusive tax calculations verified synchronously (`GLOBAL`/`BDT` and `IN`/`INR`).
4. **Sliding-Window `RateLimiter` Data Structure (`backend/app/core/rate_limit.py`):** `RateLimiter.is_allowed()` request counting and `429` retry-after calculation verified synchronously.
5. **Committed SQLite `plane.db` Table Parity:** Read-only inspection confirmed all `13` SQLAlchemy ORM tables exist with exact column parity in `backend/plane.db`.

### B. `IMPLEMENTED BUT NOT FULLY VERIFIED` (Substantially Complete, Runtime Execution Blocked on Host)
1. **Backend Admin Operations CRUD (`backend/app/api/v1/endpoints/admin.py`):** Telemetry overview, property CRUD + publish/unpublish/hard-delete, room CRUD + 90-day allocation auto-seeding, and guide verification toggle (protected by `get_current_active_admin`). Pending unsandboxed `pytest` confirmation and pagination/doc cleanup.
2. **Backend Vendor Inventory CRUD & Batch Allocations (`backend/app/api/v1/endpoints/vendor.py`, `VendorService`):** `vendor_id`-scoped property/room CRUD, allocation retrieval, batch quota/multiplier updates, and guide-resort linking. Pending unsandboxed `pytest` confirmation and minor validation hardening.
3. **Backend HTTP Security Headers Middleware (`backend/app/main.py:77-85`):** Sets `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `X-XSS-Protection` (requires CSP/HSTS additions for production).
4. **Web Master Launchpad & Dual-Theme Assets (`web_portal/index.html`, `web_portal/assets/`):** Zero-jitter SVG theme toggle and hero journey/destination query forwarding (pending live browser verification and demo-card removal).
5. **Mobile Visual Core & Models (`mobile_app/lib/main.dart`, `app_logo.dart`, `app_network_image.dart`, `config/map_dock.dart`, `photo_gallery_dialog.dart`, `models/models.dart`):** 430px desktop web simulator frame, dual-opacity zero-jitter logo, web/native image pipeline split, MapDock style switcher, zoomable photo gallery, and `Decimal`-safe JSON models (pending `flutter analyze`/`test` on a Flutter-equipped host).

---

## 6. Partially Implemented Features

1. **Hotel & Resort Search/Detail Pipelines (`hotel_service.py`, `resort_service.py`):** Core filters work, but pagination/filtering runs in Python memory over all properties and 365+ daily allocations; `search_hotels` vs `get_hotel_detail` disagree on missing `RoomAllocation` rows; `search_resorts` skips `RoomAllocation` availability and `check_out <= check_in` guards; `sort_by="distance"` is a no-op.
2. **Price Quote & Reservation Cancellation (`booking_service.py`):** Quote engine ignores missing allocations, `RoomType.property_id` match, `X-Region-Code`/`cf-ipcountry` headers, and guide-resort association, and omits fee/tax percentages expected by Consumer Web. Cancellation restores room/guide counts, but commits `REFUNDED` before refund execution (swallowing errors) and lacks cancellation-window or `COMPLETED`/`REFUNDED` state guards; `get_user_reservations` has an N+1 query.
3. **Reviews (`endpoints/reviews.py`):** `POST /reviews` enforces `PROPERTY` XOR `GUIDE` and confirmed/completed stay ownership, but lacks `GET /reviews`, duplicate-review prevention, guide booking verification, and `review_score`/`rating` recalculation, and Consumer Web sends both IDs making guide reviews unreachable (`reviews.py:44-51`).
4. **GDPR / DPDP Compliance (`endpoints/compliance.py`):** Policy lookup works via headers, but `export-my-data` omits `room_items`, `guide_items`, `vendor_profile`, `guide_profile`, and `review.target_type`/`guide_id`; `anonymize-my-account` leaves PII in `VendorProfile`, `LocalGuide`, `Reservation.special_requests`, `GuideBookingItem.special_requirements`, `Review.comment`, and `OTPVerification`, and does not revoke active JWTs.
5. **Consumer Web Portal (`web_portal/consumer/index.html`):** Discovery, Leaflet map sync, gallery/lightbox, quote, booking, My Trips print voucher, reviews, and GDPR buttons are wired, **but** search/detail omit dates/guests/pagination, checkout ignores `is_available`, date formatting shifts UTC+ dates via `toISOString()`, `MyTrips` auto-logs in, and ADR-016 waitlist / OAuth / payments are stubs.
6. **Vendor & Admin Web Portals (`web_portal/vendor/index.html`, `admin/index.html`):** Core property/room CRUD works, **but** Vendor lacks real allocation modal UI (`prompt()` only), room edit UI, and booking reconciliation, loses `gallery_images` on property edit and `associated_resort_ids` on guide edit; Admin lacks user/vendor/booking/audit management and mixes `₹`/`৳`.
7. **Mobile Discovery, Checkout & My Trips (`mobile_app/lib/screens/*`, `app_state.dart`, `api_service.dart`):** Wired to `/hotels`, `/resorts`, `/bookings/quote`, `/bookings`, `/bookings/my-reservations`, **but** hardcodes `$`/`USD`/`5%`/`8.5%`, ignores `isAvailable`, lacks register/OTP/cancel/reviews/GDPR/standalone guides, shares single `isLoading`/`errorMessage` across concurrent requests, and hardcodes `"CONFIRMED"` status in `MyTripsScreen`.

---

## 7. Incomplete Features

1. **Payment Processing & Reconciliation (`payment_gateway.py`, `booking_service.py`):** Only `MockRegionalPaymentGateway` exists; `create_intent`/`capture_or_confirm` are never called; no webhook handling, payout ledger, or settlement exists.
2. **Email / SMS / Push Notifications (`notification_service.py`):** Only `ConsoleNotificationProvider` (`print()` to stdout) exists; `dispatch_vendor_alert` is dead code; no async retry queue.
3. **Database Migration History (`alembic/`):** Single revision `20260905_0001_initial_schema.py` is an empty `pass` stub.
4. **Admin & Vendor Enterprise Governance Modules (`PROJECT_KNOWLEDGE.md:24-25`, `REQUIREMENTS.md:170`):** Admin User Management, Vendor Vetting/Approvals UI, Platform Fee/Policy Editor UI, Reservations/Audit Log Viewer, and Vendor Booking Reconciliation do not exist.
5. **Mobile Profile, Filters, Native Targets & Release Build Config (`mobile_app/`):** Profile tab (`home_screen.dart:104`), Hotel Filters (`hotel_search_screen.dart:119`), `ios/` and `linux/` targets, and Android non-template App ID / release signing (`build.gradle.kts:18-36`) are incomplete/missing.
6. **Observability, Backup & CI/CD:** No structured logging, metrics, `/health` DB ping, backup/restore automation, or CI/CD workflows.

---

## 8. Broken Features

1. **Authentication & RBAC Enforcement (`auth_service.py`, `schemas/user.py`, `deps.py`, `guides.py`):**
   - `POST /api/v1/auth/register` accepts arbitrary `role` (`"ADMIN"`, `"VENDOR"`) and empty passwords.
   - `POST /api/v1/auth/vendor-profile` promotes any `CUSTOMER` to `VENDOR` without checking `VendorProfile.is_verified` in `get_current_active_vendor`.
   - `POST /api/v1/auth/otp/send` leaks `dev_code_hint` in HTTP responses; `/otp/verify` ignores `purpose` and `user.is_active` and risks naive vs aware `datetime` crashes on SQLite.
   - `POST/PATCH/DELETE /api/v1/guides*` only enforce `get_current_user`, letting any `CUSTOMER` tamper with guides and set `is_verified=True`.
2. **Atomic Reservation Checkout & Inventory Consistency (`booking_service.py`):** Unpaid bookings are marked `CONFIRMED`/`PAID`; missing `RoomAllocation`/`GuideAvailability` rows trigger phantom `INSERT`s causing `UniqueConstraint` HTTP 500s under concurrency; unsorted multi-room locks risk deadlocks; global `idempotency_key` causes cross-user IDOR.
3. **Vendor Portal Sign-Out (`web_portal/vendor/index.html:761-762`):** `handleVendorLogout()` references non-existent DOM IDs `propertyCardsList` and `guideRosterContainer`, throwing an uncaught `TypeError` and leaving host data onscreen.
4. **Mobile Auth Modal (`mobile_app/lib/widgets/auth_bottom_sheet.dart:81-195`):** Inputs have no `TextEditingController`s; Apple/Google/Email all invoke `loginAsBetaUser()` (`john.doe@example.com`) and report success even on failure.
5. **Mobile My Trips Navigation (`mobile_app/lib/screens/my_trips_screen.dart:201-204`):** `"Start Exploring"` calls `Navigator.pop(context)` inside `HomeScreen`'s `IndexedStack`, popping the root screen to a blank viewport.
6. **Mobile UI Theme & Contrast (`mobile_app/lib/theme/app_theme.dart` + screens/cards):** Black text/icons (`Colors.black`) rendered on `#4A062E` burgundy buttons/badges (unreadable), dark-theme colors hardcoded across detail/modal/checkout/success screens breaking Light Mode, and leftover green `#065F46`/`#76D924`.
7. **Production Middleware & Dockerfiles (`main.py`, `config.py`, `rate_limit.py`, `backend/Dockerfile`, `nginx/Dockerfile`):** Wildcard `*` CORS + `allow_credentials=True` in prod, unconditional demo seeding across 4 workers in `production`, spoofable per-worker `RateLimitMiddleware`, `backend/Dockerfile` missing `web_portal/`, and `nginx/Dockerfile` missing `consumer/`, `index.html`, `assets/`.

---

## 9. Placeholder Functionality

- **Payments:** `MockRegionalPaymentGateway` (`payment_gateway.py:73-129`); Consumer Web prefilled `4242 8890 1234 5678` / `12/28` / `888` card inputs and static Apple/Google/Regional tabs (`consumer/index.html:1203-1234`).
- **Notifications:** `ConsoleNotificationProvider` stdout `print()` (`notification_service.py:45-65`) with fallback `"traveler@example.com"` / `"guide-*@plan-e.example.com"` emails (`booking_service.py:384,400,504`).
- **Alembic Baseline:** `backend/alembic/versions/20260905_0001_initial_schema.py:18-26` (`pass`, `"Baseline migration placeholder"`).
- **OTP Dev Hint:** `dev_code_hint=otp_code` (`auth_service.py:168`) surfaced in UI toast (`consumer/index.html:2525`).
- **Web Portal Stubs:**
  - `web_portal/index.html:137,187-188`: static `"Backend Engine: Active"` pill and static `"Nov 10 - Nov 13, 2026"` hero dates.
  - `web_portal/consumer/index.html:2420-2423, 3641-3646, 1806-1823`: mock Apple/Google login -> `john.doe@example.com`, `prompt()`-only `handleGuideWaitlist()`, static decorative SVG rectangle voucher QR + hardcoded `"From 2:00 PM"`/`"Until 11:00 AM"`.
  - `web_portal/vendor/index.html:1703-1757`: `prompt()`-only `openAllocationModal()` updating only 1st property's 1st room for 7 days at `1.25x`.
  - `web_portal/admin/index.html:1635`: hardcoded `"USCG-VERIFIED"` license for all guides.
- **Mobile App Stubs:** `AuthBottomSheet` (`auth_bottom_sheet.dart`), Profile tab (`"Traveler Profile & Settings"`, `home_screen.dart:104`), empty Filters button (`hotel_search_screen.dart:119`), hardcoded `"CONFIRMED"` badge (`my_trips_screen.dart:144-146`), and fake `9:41` web status bar (`main.dart`).
- **Seed & Config Placeholders:** `backend/sql/seed.sql` (stale San Francisco/Bangalore data), `MAPBOX_ACCESS_TOKEN="...demo"` (`config.py:33`, unused in backend), default `SECRET_KEY` (`config.py:13`), `Password123!` hardcoded across seeds and portals.

---

## 10. Missing Integrations

1. **Real Payment Aggregator / Gateway (Critical):** No SSLCommerz, bKash, Nagad, Stripe, or Razorpay integration, webhook signature verification, or refund reconciliation.
2. **Transactional Email & SMS Providers:** No SMTP, AWS SES, SendGrid, Twilio, or Bangladesh SMS gateway; no PDF/voucher email delivery.
3. **Background Task Queue & Scheduler:** Zero Celery/RQ/ARQ/APScheduler workers for async notifications, expired `PENDING` booking release, webhook retries, or `RateLimiter` cleanup.
4. **Distributed Cache / Rate Limiter (Redis):** No Redis instance in `docker-compose.yml` or `requirements.txt` for shared rate limits, token revocation (`jti`), or search caching.
5. **Cloud Object / Media Storage & Upload Pipeline:** No S3/Cloudflare R2 presigned upload or image validation (relies on external `unsplash.com` URLs).
6. **Real OAuth / Social Login & Geocoding:** No Apple/Google OAuth token verification; `MAPBOX_ACCESS_TOKEN` is unused (maps rely on public OSM/CartoDB tiles).
7. **Real Scannable QR Code Generation:** Voucher modal uses a static SVG placeholder instead of a QR library encoding `reservation_code`.
8. **CI/CD & Automated Security/Quality Gates:** No `.github/workflows/`, `pip-audit`/Dependabot, or pre-commit hooks.
9. **Flutter Native Targets (`ios/`, `linux/`) & Secure Storage:** No iOS Xcode project, no Linux desktop runner, no `flutter_secure_storage`, no Sentry/telemetry SDK.

---

## 11. Database Issues

1. **Empty Alembic Baseline (`20260905_0001_initial_schema.py:18-26`):** `upgrade()` and `downgrade()` contain only `pass`; `alembic upgrade head` creates zero tables.
2. **`schema.sql` vs. ORM Drift:** `backend/sql/schema.sql` defines 12 tables and **omits `otp_verifications`** (`models/user.py:68-77`); `RoomBookingItem` and `GuideBookingItem` (`models/booking.py:120-158`) omit `created_at` defined in `sql/schema.sql:276,290`; SQL `CHECK` constraints (`star_rating`, `base_price_per_night`, `rate_multiplier`, `rooms_count`, `duration_days`, `chk_review_target`) and `updated_at` triggers are absent from ORM models.
3. **Seed Data Divergence:** Docker Postgres (`backend/sql/seed.sql`) boots with San Francisco / Bangalore properties & `Arjun Rao`, causing `main.py:34-40` to see `count > 0` and skip Dhaka `seed_data.py` (`Tariqul Islam`, Gulshan-2).
4. **Phantom Inventory Inserts & Concurrency Race (`booking_service.py:225-248, 293-312`):** `create_reservation` `INSERT`s `RoomAllocation(total_allocated=10)` or `GuideAvailability` when `SELECT ... FOR UPDATE` returns `None`, risking `UniqueConstraint` `IntegrityError` (HTTP 500) under concurrent Postgres requests.
5. **Deadlock & SQLite Locking Gaps:** Multi-room locks are acquired in unsorted client order (`booking_service.py:209-233`), risking PostgreSQL deadlocks; SQLite (`aiosqlite`) ignores `with_for_update()`.
6. **Vendor Quota Under-Allocation Bug (`vendor_service.py:220`):** Allows lowering `total_allocated < booked_count` without locking, triggering PostgreSQL `chk_booked_le_allocated` `IntegrityError` (500).
7. **N+1 & Unbounded Queries:** `get_user_reservations` runs 1 query per reservation (`booking_service.py:592-600`); `calculate_price_quote` queries `RoomType` in a loop (`69-77`); `HotelService`/`ResortService` load all properties and 365+ allocations into Python RAM.
8. **Missing Constraints & Tracked DB Artifact:** Missing `UniqueConstraint` on `reviews` per `(reservation_id, user_id, target_type, property_id, guide_id)`; weak 4-char `random.choices` reservation code without retry (`booking_service.py:39-43`); `backend/plane.db` (1.85 MB) is committed to Git.

---

## 12. API Issues

1. **Untyped `dict` Responses & Unused Schemas:** `PaginatedResponse` (`schemas/common.py:15-21`) is unused; `/admin/properties`, `/vendor/properties`, `/guides` mutations, and `/reviews` POST return raw `dict` / `List[dict]` instead of typed Pydantic schemas.
2. **Missing Pagination:** `/admin/properties`, `/vendor/properties`, `/guides`, `/bookings/my-reservations`, and `/vendor/allocations` return unbounded lists; `/hotels` and `/resorts` omit `total` / `total_pages` metadata.
3. **Consumer Quote & Header Mismatches:**
   - `BookingService` ignores `X-Region-Code`/`cf-ipcountry` headers (`148, 338`), causing `/compliance/policy` and `/bookings/quote` to disagree on currency and tax.
   - `PriceQuoteResponse` (`schemas/booking.py:49-58`) omits `platform_fee_percentage` and `tax_rate_percentage` expected by `consumer/index.html:4061-4062`.
4. **Vendor & Guide List/Edit Contract Drift:** `GET /vendor/properties` omits `gallery_images` and room `bed_configuration`/`is_active`; `GET /guides` (`LocalGuideSummary`) omits `associated_resort_ids` and `license_number` expected by `vendor/index.html:1669` and `admin/index.html:1635`.
5. **Missing Endpoints & Route Doc Drift:** No `GET /reviews` endpoint; `reviews.py:44-51` prioritizes `property_id` over `guide_id`, blocking guide reviews when both are sent; `ADMIN_CRUD_GUIDE.md:106-112` documents non-existent `PUT`, `/restore`, `/hard-delete` routes.
6. **Input Validation & Error Handling Gaps:** `UserCreate.password` (`schemas/user.py:16`) has no `min_length`; `set_room_allocations_batch` has no max date range; `RoomType.property_id`, `is_active`, `max_occupancy`, and `guide_bundle.service_date` checks are skipped in booking/quote; no global `SQLAlchemyError` sanitizer exists.
7. **CORS & Rate-Limit Governance:** `BACKEND_CORS_ORIGINS` contains `"*"` (`config.py:45`) alongside `allow_credentials=True` (`main.py:67`); `RateLimitMiddleware` trusts spoofable `CF-Connecting-IP`/`X-Forwarded-For` headers (`rate_limit.py:68-72`).

---

## 13. Security Issues

1. **P0 — Arbitrary `ADMIN`/`VENDOR` Self-Registration (`CWE-269`):** `POST /api/v1/auth/register` (`schemas/user.py:12`, `auth_service.py:51`) persists caller-supplied `role` (`"ADMIN"` allowed); `POST /auth/vendor-profile` self-promotes to `VENDOR` without checking `VendorProfile.is_verified` (`deps.py:48-56`).
2. **P0 — OTP Secret Leakage & Verification Bypass (`CWE-287`/`CWE-200`):** `AuthService.send_otp` (`auth_service.py:168`) returns `dev_code_hint=otp_code` in HTTP JSON (and `consumer/index.html:2525` toasts it); `verify_otp` ignores `purpose` and `user.is_active`; OTPs are stored plaintext in `otp_verifications` and printed to stdout.
3. **P0 — Broken Authorization on `/api/v1/guides` (`CWE-285`/`CWE-862`):** `POST`, `PATCH`, `DELETE`, and `POST .../availabilities` (`guides.py:72-204`) check only `get_current_user` and permit `is_verified=True` on creation.
4. **P0 — Global `idempotency_key` IDOR (`CWE-639`):** `booking_service.py:171-176` looks up `idempotency_key` without `Reservation.user_id == user_id`, leaking other users' bookings.
5. **P0 — Payment Verification Bypass:** `POST /api/v1/bookings` marks reservations `CONFIRMED` & `PAID` without payment capture (`booking_service.py:351-352`).
6. **P1 — Pervasive DOM XSS (`CWE-79`):** **75 `innerHTML` occurrences** (`14` in `admin/index.html`, `44` in `consumer/index.html`, `17` in `vendor/index.html`) interpolate unescaped API strings (`name`, `city`, `tagline`, `comment`, `full_name`) into HTML and inline `onclick` attributes.
7. **P1 — `localStorage` JWTs & Hardcoded Auto-Login:** Bearer tokens in `localStorage` are readable by XSS and never validated against `/auth/me` on portal load; `admin/index.html:901`, `vendor/index.html:799`, `consumer/index.html:4232-4234`, and `mobile_app` (`app_state.dart:110`, `my_trips_screen.dart:26`) auto-login with hardcoded `Password123!`.
8. **P1 — Default `SECRET_KEY` & Demo Seeding in Production:** `.env.example` and `docker-compose.yml` set `ENVIRONMENT=production` with the known default `SECRET_KEY` (only `warnings.warn` in `config.py:53`), and `main.py:36-40` auto-seeds `admin@plane-travel.com` / `Password123!` in production.
9. **P1 — Missing Transport, CSP, HSTS & SRI:** Nginx listens on HTTP `:80` without TLS/HSTS; no `Content-Security-Policy` header; CDN scripts lack SRI hashes; Android sets `android:usesCleartextTraffic="true"` (`AndroidManifest.xml:9`) and signs release builds with `debug` key (`build.gradle.kts:36`).
10. **P1 — Zero Audit Trail & Unrevokable 7-Day JWTs:** No `audit_logs` table for privileged/financial/privacy events; 7-day JWTs lack `jti`/token-version revocation on logout, password reset, or GDPR erasure.

---

## 14. Performance Issues

1. **In-Memory Search & Python Pagination (`hotel_service.py`, `resort_service.py`):** Every `/hotels` and `/resorts` request eagerly loads all published properties and all `RoomAllocation` / `GuideAvailability` rows (365+ rows per room/guide) into Python memory before filtering, sorting, and slicing.
2. **N+1 Queries (`booking_service.py`, `vendor/index.html`):** `get_user_reservations` (`592-600`) calls `get_reservation_by_id` in a loop; `calculate_price_quote` (`69-77`) queries `RoomType` in a loop; `vendor/index.html:827-863` fires sequential `/vendor/allocations` requests per room type, risking `429` rate limits.
3. **In-Memory `RateLimiter` Memory Leak & 4-Worker Split (`rate_limit.py`):** `cleanup()` (`45-51`) is never called (unbounded `_clients` dict growth), and 4 Uvicorn workers (`Dockerfile:46`) maintain separate dicts.
4. **4-Worker Startup Seeding Race (`main.py:29-40`, `Dockerfile:46`):** All 4 workers run `create_all` and `count(Property.id) == 0` -> `init_db` / `seed_500_user_ecosystem` concurrently on empty DB boot.
5. **Mobile Concurrent Startup Race & Map Marker Loops (`mobile_app/`):** `AppState()` fires `fetchHotels()` + `fetchResorts()` simultaneously (`app_state.dart:80-84`) sharing a single `isLoading`/`errorMessage`; `MapboxMapView._addPropertyMarkers()` sequentially `await`s `addCircle`/`addSymbol` (`2N` platform calls) and clears/re-adds all markers on every tap; `ApiService` uses bare `http.get`/`post` without persistent `http.Client` or timeouts.
6. **Uncached External Assets & Unbounded Endpoints:** Unbounded `/admin/properties`, `/vendor/properties`, `/guides`, `/my-reservations`; web portals depend synchronously on external CDNs and Tailwind Play runtime JIT compilation.

---

## 15. Testing Gaps

- **Observed Baseline & Host Blockers:**
  - **Executed & Passed (Read-Only):** Python AST (`54` files, `0` errors), OpenAPI schema (`42` paths / `52` ops), `pytest --collect-only` (`12` tests across `6` files), Alembic metadata (`0001_initial_schema`), SQLite `plane.db` 13-table parity, HTML static checks, and synchronous unit assertions on `security.py`, `rate_limit.py`, and `RegionalPolicyManager`.
  - **Blocked on Windows Host:** `pytest` async execution hung on `socket.socketpair()` (`asyncio.ProactorEventLoop._make_self_pipe` `accept()` timeout) inside the sandbox; Flutter/Dart SDK, Node.js, Docker, and WSL2 are not installed on this host.
- **Coverage Gaps:**
  1. **Backend Endpoint Coverage (~28/46 `/api/v1` operations untested):** Zero tests for `/auth/otp/*`, `/auth/vendor-profile`, `/guides/*` CRUD & authZ, `/bookings/{id}` IDOR, `/bookings/{id}/cancel`, `/bookings/my-trips`, `idempotency_key` deduplication, `/reviews`, `/compliance/*`, `/vendor/*` property/room CRUD & cross-vendor isolation, and `/admin/rooms/{id}` delete.
  2. **Unit Tests (0%):** Zero isolated tests for `RegionalPolicyManager` (all presets), `PaymentGatewayFactory`, `NotificationService`, `security.py`, or `RateLimiter`.
  3. **PostgreSQL & Migration Tests (0%):** All 12 tests use in-memory SQLite, which skips `SELECT ... FOR UPDATE`, PostgreSQL `CHECK` constraints, `ENUM`/`JSONB`, `schema.sql`, `seed.sql`, and Alembic upgrades.
  4. **Concurrency, Negative Security & Performance Tests (0%):** No multi-coroutine overbooking/deadlock stress tests, no privilege-escalation/XSS/OTP brute-force/429 tests, no N+1/load benchmarks.
  5. **Web Portals (0%):** Zero Playwright/Cypress/unit tests and zero HTML/JS linters (`package.json` absent).
  6. **Mobile App:** Only 1 minimal smoke test (`mobile_app/test/widget_test.dart:15-23`) calling live unmocked `AppState()`; zero model, `ApiService`, `AppState`, or widget/integration tests.

---

## 16. Deployment Blockers

1. **Host Environment Gaps:** Current Windows host lacks Docker, WSL2, Flutter/Dart SDK, and Node.js, and sandbox blocks loopback `socketpair()`.
2. **Railway Packaging Break (`backend/Dockerfile:35`):** `COPY . /app` from `./backend` omits `web_portal/` (supplied only by `docker-compose.yml:50`), causing `/`, `/consumer`, `/vendor`, `/admin` `FileResponse` routes to fail in standalone Railway builds; no `railway.toml`/`Procfile` exists.
3. **Broken `nginx/Dockerfile` & Missing Healthchecks:** `nginx/Dockerfile:6-7` omits `consumer/`, `index.html`, and `assets/`; `docker-compose.yml` omits `web` `healthcheck:`; `/health` (`main.py:133-135`) never pings PostgreSQL (`SELECT 1`).
4. **Missing `.env` & Insecure `.env.example`:** No `.env` exists; `.env.example` sets `ENVIRONMENT=production` with default `SECRET_KEY` and `DEFAULT_CURRENCY=USD` (overriding `BDT`); `deploy.sh` auto-copies `.env.example` -> `.env`.
5. **Production Auto-Seeding & Multi-Worker Race (`main.py:29-40`, `Dockerfile:46`):** `main.py` seeds demo credentials (`Password123!`) and 500 mock records even when `ENVIRONMENT=production`, while 4 workers race on `create_all` and seeding.
6. **Empty Alembic Migration & Stale Postgres Seed:** `alembic upgrade head` is a no-op; `backend/sql/seed.sql` seeds San Francisco/Bangalore instead of Dhaka.
7. **Zero Backup/Restore & Mobile Store Blockers:** No `pg_dump`/WAL backup or restore drill; Android uses `com.example.plane_travel_app`, debug release signing, and `usesCleartextTraffic="true"`.

---

## 17. Technical Debt

- **Dead / Unused Backend Code:** `NotificationService.dispatch_vendor_alert`, `RateLimiter.cleanup`, `PaymentGatewayInterface.create_intent`/`capture_or_confirm`, `RegionalPolicyManager.set_active_region`, and 10 unused Pydantic schemas (`PaginationParams`, `PaginatedResponse`, `GeoBoundingBox`, `GeoLocation`, `UserUpdate`, `TokenPayload`, `LocalGuideCreate`, `RoomAllocationCreate`, `ReviewCreate`/`ReviewResponse` duplicated inline in `reviews.py`).
- **Mobile Debt:** `45` deprecated `Color.withOpacity(...)` calls (`mobile_app/lib/`), unused `flutter_rating_bar` and `uuid` packages, duplicated search/detail screen code (`hotel_*` vs `resort_*`), untyped `List<dynamic>` in `MapboxMapView`/`HotelCard`/`ResortCard`, no `http.Client` DI in `ApiService`, legacy `MapboxMapView` filename for MapLibre, starter `mobile_app/README.md` and `web/manifest.json`.
- **Web Portal Monoliths:** Four 500–4,372-line single-file HTML documents relying on Tailwind Play runtime CDN, dead CSS selector `#detailStickyBar`, non-standard `sm:h-84`, undeclared global `currentVendorUser`, and `nav-guides` `className` overwrite.
- **Documentation & Repository Debt:** `backend/plane.db` committed in Git; `PROJECT_KNOWLEDGE.md` duplicate `## 11.` headings (`lines 327, 438`), Phase 5 status contradiction (`PENDING` vs checked items), and overstated `"READY (100%)"` claims; `ADMIN_CRUD_GUIDE.md` route drift; `docs/SYSTEM_REQUIREMENTS.md` JWT `role` claim drift; `Test_Guide.txt` (`PLN-*`, `"Elena Silva"`) and `seed_500_users.py` docstring drift; Mapbox vs MapLibre/Leaflet naming drift.

---

## 18. Existing Working Functionality That Must Be Protected

1. **Uncommitted User Work & Git Branch Topology:**
   - Preserve uncommitted `AGENTS.md:30-34` (`## Session Continuity & GUI/CLI Mode Switching`) — never revert or overwrite.
   - Preserve `main` / `production` (`f08a72b`) and Phase 2 archive `feature/guide-bundling-active` (`debe2d7`).
2. **Windows SAC Execution Convention (`PROJECT_KNOWLEDGE.md:430-434`):** Preserve pinned `sqlalchemy==2.0.36`, `greenlet==3.0.3`, and `python -m pytest` / `python -m uvicorn` workflow.
3. **Backend Architectural Foundations:**
   - Modular `endpoints -> services -> models/schemas` layout and `APIResponse[T]` envelope.
   - Dual-pipeline Hotel vs Resort separation (`HotelService`, `ResortService`, forbidding `guide_bundle` on hotels in `BookingService:193-199`).
   - Core relational allocation locking model (`uq_room_type_date`, `chk_booked_le_allocated`, `uq_guide_date`, `with_for_update()`), `RegionalPolicyManager` `Decimal` math, `security.py` bcrypt/JWT, and Admin/Vendor ownership-scoped CRUD structure.
4. **Web Portals Functional UX (`web_portal/`):**
   - Launchpad zero-jitter theme switcher and hero query-param forwarding (`index.html`).
   - Consumer dual/triple journey switcher, Leaflet `MapDock` pin-to-card sync, multi-photo gallery & keyboard lightbox, live quote/booking, My Trips printable `@media print` voucher, reviews, and GDPR export/anonymize endpoints (`consumer/index.html`).
   - Vendor 7-day allocation matrix display & 365-day room allocation seeding (`vendor/index.html`), Admin telemetry cards, property CRUD, inline room rate editing + 90-day auto-seeding, and guide verification toggle (`admin/index.html`).
5. **Mobile App Visual & Structural Foundations (`mobile_app/`):**
   - Desktop-web `430px` simulator wrapper (`main.dart:34-117`), zero-jitter dual-opacity `PlanELogo`, `AppNetworkImage` web/native pipeline split, `MapDock` + `MapboxMapView` pin-card sync (`ValueKey('plane_maplibre_canvas')`, `600ms` camera), `PhotoGalleryViewer`, and `Decimal`-safe `_toDouble`/`_toInt` parsing in `models.dart`.
