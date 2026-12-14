# PROJECT KNOWLEDGE BASE & MEMORY BANK

---

## 1. Executive Summary & Business Context

We are building a scalable, high-performance Online Travel Agency (**OTA**) platform targeting an initial beta of 200 users, architected from the ground up for high concurrency, data integrity, and modular scalability.

### Core Value Proposition & Dual User Journey
The platform enforces a strict domain and UI/UX separation between two distinct travel booking paradigms:
1. **Hotel Reservations (Transactional / Velocity-driven):**
   * Optimized for speed, low-friction discovery, and immediate conversion.
   * Target audience: Business travelers, short city stays, transit bookings.
   * Key characteristics: Strict date-range filtering, rapid sorting (price, proximity, rating), one-click checkout.
2. **Resort Reservations (Immersive Vacation Planning + Local Guide Bundles):**
   * Rich media, amenity-focused vacation planning.
   * **Local Guide Bundling:** First-class integration allowing users to browse certified local tour guides (identity, bio, languages, hourly/daily fees, review ratings, experience highlights) and attach/bundle them directly to their resort booking reservation in a single checkout flow.

### MVP Inventory Model
* **Vendor Allocation Model:** Vendors/hosts allocate a fixed block of room inventory directly into our database (`room_allocations`). This eliminates complex, latency-heavy two-way GDS (Global Distribution System) real-time syncing for the MVP phase while ensuring zero overbooking via strict database-level transactional concurrency (`SELECT ... FOR UPDATE` with `CHECK (booked_count <= total_allocated)`).

### Interfaces & Target Personas
1. **Consumer Mobile Application (Cross-Platform / Flutter):** Dual-path search (Hotels vs. Resorts), Mapbox interactive map explorer, guide bundling interface, checkout & reservation tracking.
2. **Vendor Management Portal (Web):** Inventory allocation matrix, pricing rules, guide profile management, booking reconciliation.
3. **Internal Admin Dashboard (Web):** User management, platform fee configuration, vendor vetting/approvals, guide certification oversight, system telemetry.

---

## 2. Technology Stack & Technical Constraints

| Layer | Technology | Rationale & Architectural Choice |
| :--- | :--- | :--- |
| **Backend Framework** | Python 3.11+ / FastAPI | High asynchronous throughput (ASGI / `uvloop`), native Pydantic v2 validation, auto-generating OpenAPI schemas. |
| **Database** | PostgreSQL 15+ | Strict relational constraints, robust ACID transactional guarantees for booking locks, spatial query readiness. |
| **ORM / Migrations** | SQLAlchemy 2.0 (Async) + Alembic | Modern async I/O database communication, strict typed models, deterministic schema migrations. |
| **Mapping Engine** | Mapbox GL SDK / Mapbox APIs | Cost-effective vector tiles, smooth 60fps mobile rendering, custom markers for hotels vs. resorts & guide hotspots. |
| **Client Frontend** | Flutter (Dart) | Single codebase for native iOS/Android performance, custom rendering engine for smooth split-flow UX. |
| **Vendor/Admin Web** | Modern Lightweight Web (HTML5/Tailwind/ES6) | Fast responsive data grids, inventory management tables, analytics views. |
| **Container & Infra** | Docker, Docker Compose, Nginx, Linux | Repeatable environments, isolated service boundaries, zero-drift local-to-production deployment. |

---

## 3. Project Roadmap & Sequential Phasing Tracker

### Current Phase: **Phase 5: Production Hardening & Monetization (COMPLETED — Web-Only Launch Ready)**

```mermaid
flowchart TD
    P0["Phase 0: Initialization & Context Setup (DONE)"] --> P1["Phase 1: Planning & Database Architecture (DONE)"]
    P1 --> P2["Phase 2: Backend Development - The Core Engine (DONE)"]
    P2 --> P3["Phase 3: Frontend Development - Client & Vendor Apps (DONE)"]
    P3 --> P4["Phase 4: Cloud Infrastructure & Deployment (DONE)"]
    P4 --> P5["Phase 5: Production Hardening & Monetization (DONE)"]
```

| Phase | Description | Deliverables | Status |
| :--- | :--- | :--- | :--- |
| **Phase 0** | **Initialization & Context Setup** | Context Memory Bank (`PROJECT_KNOWLEDGE.md`), project standards, tech stack alignment. | **COMPLETED** |
| **Phase 1** | **Planning & Database Architecture** | Entity-Relationship (ER) design, PostgreSQL schema (raw SQL + SQLAlchemy 2.0 models), indexes, transactional lock design, seed data. | **COMPLETED** |
| **Phase 2** | **Backend Development (The Core Engine)** | FastAPI modular app, separated Hotel vs. Resort query pipelines, Guide Bundling engine, Allocation inventory locks, 100% passing test suite. | **COMPLETED** |
| **Phase 3** | **Frontend Development (Client & Web)** | Mobile UI (Flutter), dual-path search UI, Mapbox integration, Vendor/Admin portal interfaces. | **COMPLETED** |
| **Phase 4** | **Cloud Infrastructure & Deployment** | Multi-stage Dockerfiles, Docker Compose orchestrations, `.env` config templates, deployment scripts. | **COMPLETED** |
| **Phase 5** | **Production Hardening & Monetization** | Pluggable payment lifecycle (`mock`, `stripe`, `sslcommerz`), webhook/confirm-payment/refund flow, Alembic baseline migration, security lockdown (CORS, Secrets, RBAC, OTP, idempotency), and Consumer 'My Trips' wiring. | **COMPLETED** |

---

## 4. Architectural Decision Records (ADRs)

### ADR-001: Dual-Pipeline Domain Separation (Hotels vs. Resorts)
* **Status:** Accepted
* **Decision:** Implement dedicated domain services and query pipelines (`HotelService` vs. `ResortService`) sharing core inventory/booking primitives but maintaining decoupled presentation and aggregation layers.

### ADR-002: Vendor Room Allocation Model for MVP
* **Status:** Accepted
* **Decision:** Implement an allocation inventory model where partner properties assign fixed room quotas to our platform. Inventory deduction utilizes database row-level locking (`SELECT ... FOR UPDATE`) or atomic decrement constraints to guarantee zero overbooking during concurrent booking spikes.

### ADR-003: Mapbox for Spatial Rendering & Geocoding
* **Status:** Accepted
* **Decision:** Standardize on Mapbox SDKs for vector tile map displays, custom property pin clustering, and bounding-box queries (`min_lat`, `max_lat`, `min_lon`, `max_lon`).

### ADR-004: Async FastAPI + PostgreSQL Stack
* **Status:** Accepted
* **Decision:** Python FastAPI with async SQLAlchemy against PostgreSQL. Leverages connection pooling, non-blocking I/O for external integrations, and strict relational foreign keys/check constraints.

### ADR-005: Persistent Context Retention via `PROJECT_KNOWLEDGE.md`
* **Status:** Accepted
* **Decision:** Maintain `PROJECT_KNOWLEDGE.md` as the single source of truth (SSOT). Every phase boundary strictly requires synchronizing completed deliverables, next steps, and ADRs.

### ADR-006: Composite Reservation Model with Bundled Guide Items
* **Status:** Accepted
* **Decision:** Model bookings with a parent `reservations` table and child line items: `room_booking_items` and `guide_booking_items`. The parent reservation holds overall financial aggregates, state machine transitions, and idempotency locks.

### ADR-007: Pessimistic Row-Level Locking on Allocation & Guide Calendars
* **Status:** Accepted
* **Decision:** Execute booking operations inside an explicit database transaction using `SELECT FOR UPDATE` on `room_allocations` and `guide_availabilities`. Database check constraints (`booked_count <= total_allocated`) act as safety nets.

### ADR-008: Dual-Pipeline REST API Implementation
* **Status:** Accepted
* **Decision:** Expose `/api/v1/hotels` for rapid geo-proximity/price sorting and `/api/v1/resorts` for experiential search with preloaded certified guide rosters.

### ADR-009: Pre-Checkout Quote and Atomic Allocation Checkout
* **Status:** Accepted
* **Decision:** Implement `/api/v1/bookings/quote` for real-time price estimation (rooms + guide + 5% platform fee + 8.5% lodging tax) prior to executing `/api/v1/bookings` transactional commitment.

### ADR-010: Client-Side Dual-Path Segmented Journey Navigation
* **Status:** Accepted
* **Decision:** The consumer Flutter mobile application enforces a persistent segmented control separating the **City Hotels** journey (fast transactional discovery with Mapbox list/map toggle) from the **Resorts & Guides** journey (curated luxury imagery, experience filters, and resident guide rosters).

### ADR-011: Modal Sheet & Roster UI for Local Guide Bundling
* **Status:** Accepted
* **Decision:** Resort detail views display certified resident tour guides with 1-tap bundle selection. Guide cards provide interactive modals (`GuideBundleSheet`) displaying credentials, spoken languages, specialties, daily rates, and verified badges.

### ADR-012: Multi-Container Micro-Architecture via Docker Compose
* **Status:** Accepted
* **Decision:** Containerize the ecosystem into dedicated, decoupled services: `db` (PostgreSQL 15 with healthcheck and automatic schema/seed bootstrapping), `api` (multi-stage non-root FastAPI image), and `web` (Nginx reverse proxy and static portal web server).

### ADR-013: Target Testing Strategy & Device Emulation
* **Status:** Accepted
* **Decision:**
  1. **Mobile Application (`mobile_app`):** To avoid the heavy CPU/RAM virtualization overhead of Android Studio's standard QEMU AVD emulator on the host machine, the primary simulation strategies are:
     * **Strategy A (Fastest & Resource-Lightest):** Run as **Flutter Web** in Google Chrome (`flutter run -d chrome`) with Chrome DevTools Device Mode (`Ctrl+Shift+M`) set to mobile viewport dimensions (e.g., Pixel 7 / iPhone). Consumes ~250 MB RAM, provides instant hot reload, and natively talks to `http://127.0.0.1:8000/api/v1`.
     * **Strategy B (Real Hardware / Production Fidelity):** Connect a **Physical Android Device over USB with `scrcpy`** (`adb reverse tcp:8000 tcp:8000`). App runs directly on the phone processor with 0% emulation strain on the PC.
  2. **Web Portals (`web_portal` - Vendor, Admin, Consumer):** Tested side-by-side using **Standard Web Browsers (Chrome / Firefox)** connected to the local Docker Nginx reverse proxy on port 80.
  3. **Backend Stack:** Tested via the containerized Docker Compose environment (`postgres` + `api` + `web`), maintaining a minimal ~350 MB RAM footprint with instant rollback/seed capabilities.

### ADR-014: Multi-Jurisdiction Compliance & Dynamic Regional Taxation
* **Status:** Accepted
* **Decision:** Implement a localized regional policy engine (`app.core.regional_policy.RegionalPolicyManager`) supporting dynamic currencies, adaptive tax mechanisms ('inclusive' VAT for EU/UK/Australia vs. 'exclusive' sales tax for US/Canada), statutory cooling-off cancellation windows, and GDPR/CCPA/DPDP endpoints for data portability and right-to-erasure.

### ADR-015: Pluggable Regional Payment Gateway Strategy
* **Status:** Accepted
* **Decision:** Fully decouple the reservation engine from single-vendor payment solutions. Establish an abstract `PaymentGatewayInterface` and factory (`PaymentGatewayFactory`) allowing plug-and-play regional payment providers (bKash, Razorpay, Adyen, Pix, M-Pesa, etc.) without altering core transactional booking or room allocation logic.

### ADR-016: Primary Trunk Strategy with Phased Guide Feature Rollout
* **Status:** Accepted (Updated)
* **Context:** The platform contains a fully developed Local Guide Bundling engine, composite checkout, and vendor/admin guide management. For initial commercial launch (Production v1.0), the business strategy requires deploying the primary hotel and resort booking engine first, while gating the guide bundling flow as "Coming Soon (Phase 2)" to finalize physical guide licensing, background checks, and resident partner onboarding.
* **Decision:**
  1. **Primary Development & Release Trunk (`main`):**
     * Serves as the primary branch where all active development happens and from which production releases are deployed.
     * **Decoupled Architecture:** The Local Tour Guide feature is completely decoupled from Hotels and Resorts. Both Hotels and Resorts operate cleanly with direct room-only checkout and zero guide bundling dependency or UI clutter.
     * **Dedicated Standalone Guides Journey:** The Local Tour Guide feature is maintained exclusively in its own dedicated discovery tab/journey as **"Coming Soon (Phase 2)"** with VIP early-access waitlist capture (`handleGuideWaitlist()`) and verified preview profiles.
     * **Vendor & Admin Portals:** Tour Guides are managed as an independent directory with "Pre-Launch Staging (Phase 2)" badges.
     * **Master Launchpad:** Displays "City Hotels" and "Resort Sanctuaries" with clean room discovery and instant checkout.
  2. **Phase 2 Feature Archive (`feature/guide-bundling-active`):**
     * Preserves the fully active, un-gated Guide Bundling engine, dual line-item checkout, and active booking tests. When physical guide onboarding and licensing complete for Phase 2, this branch provides the baseline for activating live guide bookings.
  3. **Deployment Branch (`production`):**
     * Tracks `main` directly for live production deployment pipelines.

### ADR-017: Platform Administrator Comprehensive Property & Rate Management (Full Admin CRUD)
* **Status:** Accepted
* **Decision:** Grant platform administrators platform-wide CRUD authority over all Hotels, Resorts, Room Types, and Nightly Pricing:
  1. **Backend Endpoints (`admin.py`):** Added `GET/POST/PATCH/DELETE /api/v1/admin/properties` and `POST/PATCH/DELETE /api/v1/admin/rooms` protected by `get_current_active_admin`. Enables updating any property field (name, type, tagline, description, coordinates, star rating, cover image, gallery, amenities, operational times, policies, published state) and every room field (especially nightly base price `base_price_per_night`, occupancy, bed configuration, amenities, images, and active status).
  2. **Automated Inventory Seeding:** When administrators add a new room type to any property via `POST /api/v1/admin/properties/{id}/rooms`, the engine automatically seeds 90 days of room allocations (`total_allocated=10`, `rate_multiplier=1.00`) making it instantly searchable and bookable by travelers.
  3. **Admin Portal UI (`web_portal/admin/index.html`):** Built an intuitive Property Inventory Management dashboard featuring real-time search, category tabs (`All`, `Hotels`, `Resorts`), status filters (`Published`, `Drafts`), a Property Form Modal with 1-click test presets, and a dedicated Rooms & Rates Modal with prominent base price inputs for instant updates.

---

## 5. Complete Milestone Checklist & Verification

- [x] **Phase 0:** Context Memory Bank (`PROJECT_KNOWLEDGE.md`) established.
- [x] **Phase 1:** Relational PostgreSQL DDL, Mermaid ER diagrams, and SQLAlchemy 2.0 Async declarative models created.
- [x] **Phase 2:** Asynchronous FastAPI backend engine, separated Hotel/Resort search pipelines, Guide Bundling engine, row-level allocation locking, and 100% passing Pytest suite (10/10 tests).
- [x] **Phase 3:** Flutter mobile app (Dual-path search, Mapbox integration, Guide Bundling sheet, Composite checkout), Vendor Allocation portal, and Admin Operations dashboard.
- [x] **Phase 4:** Multi-stage `Dockerfile`, Nginx reverse proxy config, `docker-compose.yml`, `.env.example`, and one-click `deploy.sh` script verified.
- [x] **Phase 5.1:** **Financial Engine & Gateway:** Pluggable `PaymentGatewayInterface` (`MockRegionalPaymentGateway`, `StripePaymentGateway`, `SSLCommerzPaymentGateway`) wired end-to-end into `BookingService` (`create_intent`, `capture_or_confirm`, `confirm-payment`, HMAC-verified `/webhooks/{provider}`, refund-before-`REFUNDED`) with `payment_provider` & `payment_transaction_id` persisted on `Reservation`.
- [x] **Phase 5.2:** **Consumer Portal ("My Trips"):** Live reservation dashboard wired up with booking vouchers, bundled guide cards, and instant cancellation & auto-refund actions.
- [x] **Phase 5.3:** **Automated Communications:** Pluggable notification service dispatching booking confirmations, cancellations, host alerts, and guide alerts.
- [x] **Phase 5.4:** **Security Lockdown:** Sliding-window IP rate limiting, production secret auditing, CORS whitelisting, and strict security HTTP headers (`X-Frame-Options`, `nosniff`, `Referrer-Policy`).
- [x] **Phase 5.5:** **Database Scalability:** Alembic async migration suite (`alembic.ini`, `env.py`, baseline revision), composite high-velocity indexes on reservations and allocations, and standardized query pagination (`page` and `page_size`).
- [x] **Phase 5.6:** **Global Compliance Engine:** Multi-region compliance engine with dynamic VAT/GST calculation, statutory cooling-off windows, and GDPR/CCPA data export/anonymization.



---

## 6. Operational Runbook & Developer Quickstart

### A. One-Click Bootstrap
```bash
chmod +x deploy.sh
./deploy.sh
```

### B. Manual Local Execution
```bash
# 1. Run Backend Engine
cd backend
uvicorn app.main:app --reload --port 8000

# 2. Run Test Suite
python3 -m pytest tests -v

# 3. Run Mobile App
cd mobile_app
flutter run
```

### C. Service Directory & Live Browser Routes
* 🌐 **Master Unified Launchpad Hub:** `http://localhost:8000/`
* 📱 **Traveler Experience (Consumer App):** `http://localhost:8000/consumer`
* 🏨 **Vendor Management Portal:** `http://localhost:8000/vendor`
* 🛡️ **Internal Admin Operations Dashboard:** `http://localhost:8000/admin`
* 📖 **Interactive Swagger / OpenAPI Specs:** `http://localhost:8000/api/v1/docs`
* 📱 **Native Flutter Mobile App:** `cd mobile_app && flutter run`

### D. Testing & Device Emulation Workflow (Low-Resource E2E Strategy)
* **Backbone Stack:**
  * Start backend + DB + Nginx: `docker compose up -d`
  * Reset clean seed state: `docker compose down -v && docker compose up -d`
* **Mobile App Verification:**
  * *Option A (Recommended, Fastest):* `cd mobile_app && flutter run -d chrome`. Open Chrome DevTools (`F12`), press `Ctrl+Shift+M` to emulate mobile screen dimensions.
  * *Option B (Native Hardware):* Connect Android phone via USB, run `adb reverse tcp:8000 tcp:8000`, run `scrcpy`, then `cd mobile_app && flutter run`.
  * *Note:* Avoid Android Studio AVD emulator on low/mid-spec hosts to prevent system freezing.
* **Portals Verification:**
  * Admin Portal: `http://localhost/admin/` (or `http://localhost:8000/admin`)
  * Vendor Portal: `http://localhost/vendor/` (or `http://localhost:8000/vendor`)
  * Consumer Web: `http://localhost/consumer/` (or `http://localhost:8000/consumer`)
  * Open side-by-side with the mobile app for live multi-role closed-loop testing.

---

## 7. Pending Business Decisions & Governance

Per the Master Specification, the following operational decisions are tracked for stakeholder alignment before multi-market scaling:

1. **Payment Gateway Provider & Escrow Holds:**
   * *Issue:* Direct immediate settlement vs. platform escrow hold.
   * *Status:* The abstract `PaymentGatewayInterface` is implemented with mock provider. Final choice between Stripe, Razorpay, or bKash pending merchant account registration.
   * *Working Policy:* Funds authorized upon booking; captured on check-in date.
2. **Guide Emergency Substitution & Force Majeure:**
   * *Issue:* Policy when a bundled certified tour guide cannot attend due to emergency.
   * *Working Policy:* Host vendor may assign a qualified replacement from their certified roster; if no replacement is accepted by the traveler, `guide_subtotal` is 100% refunded while preserving the resort room booking.
3. **Vendor Payout Settlement Schedule:**
   * *Issue:* Rolling Net-7 vs. Net-14 post-checkout disbursements.
4. **Platform Take-Rate Economics:**
   * *Current MVP Default:* 5.0% platform processing fee, 8.5% lodging tax.
   * *Target Production Model:* 10% commission on room booking subtotal; 10% service commission on guide fees.

---

## 8. Cross-Platform UI/UX Parity, Map Architecture & Technical Fixes Log (October 2026 Session)

### A. UI/UX & Layout Parity Across Platforms
* **Pure Black & Neon Brand Theme Alignment:**
  * Aligned the color palette across both the Flutter mobile/web app (`mobile_app`) and the Web Portal (`web_portal/consumer/index.html`):
    * Dark scaffold background: Pure Black (`#000000`).
    * Card surfaces: Dark neutral `#121212`.
    * Interactive buttons / active pill: Royal burgundy / deep plum brand accent (`#4A062E`) with high-contrast text (`#FFFFFF`) and refined borders (`rgba(255,255,255,0.2)`), updated from previous `#7DE720`.
    * Amenity chips, Search & Filter Components: Light/dark adaptive styling with high-contrast readable text and icons (pure black in light mode, pure white in dark mode for Search ribbon inputs, Date picker, Filters, Map toggle, and Modals).
    * Display Cards Preserved: Hotel and resort showcase cards retain their polished contrast and styling.
    * Borders / Dividers: `#2A2A2A` and `#333333`.
  * Typography: Standardized on **Google Fonts Plus Jakarta Sans** across Flutter (`GoogleFonts.plusJakartaSansTextTheme`) and Web CSS (`font-family: 'Plus Jakarta Sans', sans-serif`).
* **Locked Header/Search/Map with Independent Vertical Scroll:**
  * Both the Desktop Web, Mobile Web (and simulated phone frame), and Flutter app share an identical layout hierarchy:
    1. Fixed Top Header / Nav Bar.
    2. Fixed Search Ribbon & Filter Chips (`#searchBarContainer` / `_buildSearchHeaderBar()`).
    3. Fixed Map Explorer window (~290px height) when map is toggled on (`isMapView = true`).
    4. **Scrollable Property Feed:** Only the hotel and resort cards feed (`#resultsScrollContainer` in Web, `Expanded(ListView.builder)` in Flutter) scrolls vertically up and down underneath the locked search and map elements.
    5. The Map toggle button switches labels between "Map" and "List" without losing vertical feed scrollability.
* **Pin ↔ Card Synchronization:**
  * Clicking any map pin highlights the property marker and smoothly scrolls the list underneath to center and highlight the matching card.
  * Clicking "Show on Map" on any card opens the map (if closed) and immediately animates the camera to center and zoom on that property's coordinates.

### B. Technical Bug Fixes Resolved

#### 1. Flutter Web Image Loading (`AppNetworkImage`)
* **Problem:** In Flutter Web, external images (Unsplash) failed to load, displaying the fallback grey hotel/beach icon box.
* **Root Cause:** `CachedNetworkImage` relies on `flutter_cache_manager`, which attempts raw byte streams and local `IndexedDB` disk caching. In browser environments, this fails due to web storage/decoding exceptions.
* **Fix:** Created [`AppNetworkImage`](file:///home/chakma-s/Desktop/Plan-E/mobile_app/lib/widgets/app_network_image.dart) and [`appNetworkImageProvider`](file:///home/chakma-s/Desktop/Plan-E/mobile_app/lib/widgets/app_network_image.dart#L105-L113). On Flutter Web (`kIsWeb`), it delegates directly to Flutter's native `Image.network` and `NetworkImage` browser rendering pipeline, preserving `CachedNetworkImage` on native mobile (Android/iOS). Applied across all hotel/resort cards, details, avatars, and gallery viewers.

#### 2. Flutter Map TypeError & Canvas Duplication
* **Problem:** Clicking "Show on Map" in the Flutter app threw a red error banner (`TypeError: Instance of '() => Null': type '() => Null' is not a subtype of type '(() => HotelCardModel)?'`), and the map created duplicate zoom controls and spliced canvas partitions.
* **Root Causes:**
  1. In [`mapbox_map_view.dart`](file:///home/chakma-s/Desktop/Plan-E/mobile_app/lib/widgets/mapbox_map_view.dart), `widget.properties.firstWhere(..., orElse: () => null)` violated Dart null-safety on typed lists `List<HotelCardModel>`.
  2. Initial camera target was hardcoded to Bangalore instead of prioritizing the clicked property.
  3. When the exception crashed Flutter's build, MapLibre Web re-mounted a second canvas over the crashed platform view without disposing of the existing instance.
* **Fix:**
  - Implemented type-safe `_findProperty(String? id)` helper method.
  - Implemented `_getInitialCameraPosition()` that dynamically targets the selected property's lat/long at street-level zoom (`14.0`).
  - Added stable platform-view keys (`ValueKey('plane_maplibre_canvas')`) and cleanup in `dispose()` to prevent canvas duplication.
  - **Camera Fly-To Speed Optimization (2x Speedup):** Configured `animateCamera` with `duration: const Duration(milliseconds: 600)` (reduced from the default ~1500–2000ms), providing a snappy 2x faster location transition that matches the Web Portal's 0.6s fly-to speed.

#### 4. Consumer Web Map Dark Background on Journey / View Mode Switch
* **Problem:** In Desktop/Mobile Web view (`web_portal/consumer/index.html`), after navigating between Resorts and Hotels, the interactive map would occasionally render completely dark/black behind property pins.
* **Root Cause:**
  1. In `applyDeviceLayout()`, switching between Mobile and Desktop simulation mode reassigned `consumerMap.className = "..."`, which erased Leaflet's internal `.leaflet-container` class. Without `.leaflet-container`, Leaflet's `overflow: hidden` and `position: relative` rules stopped applying, causing the tile panes to collapse and exposing the dark container background (`dark:bg-slate-950`).
  2. In `switchJourney()`, `leafletMap.invalidateSize()` was missing when switching between journey types, preventing Leaflet from recalculating viewport dimensions.
* **Fix:**
  - Preserved `.leaflet-container` on `#consumerMap` by using `classList.remove/add` for responsive height utilities instead of overwriting `className`.
  - Added explicit `.leaflet-container` existence checks in `initLeafletMap()`, `applyDeviceLayout()`, and `renderMapMarkers()`.
  - Added `leafletMap.invalidateSize()` inside `switchJourney()` and `renderMapMarkers()` to guarantee instant tile re-projection on all journey transitions.

### C. Map Architecture Comparison & Commercial Release Strategy
* **Platform Map Architecture Comparison:**
  * **Web Portal (`web_portal`):** Uses **Leaflet.js** (raster map tiles via OpenStreetMap). Clicking a pin opens an HTML popup (`marker.bindPopup`) containing the thumbnail image, rating, title, price, and action button.
  * **Flutter App (`mobile_app`):** Uses **MapLibre GL** (vector tile rendering on GPU/WebGL canvas). Tapping a pin highlights it and scrolls to the card underneath (`showBottomMiniCard: false`).
* **Commercial Launch Strategy for Worldwide Remote & Village Coverage:**
  * **OpenStreetMap (OSM) Data:** Offers the highest density of rural villages, unpaved roads, and remote destinations globally due to community crowd-sourcing.
  * **Tile Usage Policy:** Direct requests to `tile.openstreetmap.org` are prohibited for commercial production apps.
  * **Recommended Zero-Cost Scalable Architecture:** **Protomaps + Cloudflare R2** (single `.pmtiles` archive hosted on R2 with $0 egress fees, 10M free requests/mo, 100% free OSM global coverage, zero commercial per-request fees, drop-in compatible with MapLibre & Leaflet).
  * **Recommended Hosted Turnkey Alternatives:** **MapTiler** (100k free requests/month, commercial friendly) or **Stadia Maps** (200k free credits/month).

---

## 9. Platform Scope & Isolation Policy

To prevent unintended modifications between independent codebase platforms:
* **Targeted Platform Scope:**
  * When a request specifies the **Flutter app** (`mobile_app`), only inspect and modify code in `mobile_app/`. Do **not** touch the Web Portals (`web_portal/`).
  * When a request specifies the **Desktop Web or Mobile View** (`web_portal/consumer/index.html` or other web portals), only inspect and modify the web portal code. Do **not** touch `mobile_app/`.
  * **Strict Isolation Rule:** Never touch or alter a platform/view that was not specifically requested. Cross-platform edits are only permitted when explicitly requested by the user.

---

## 10. MapDock Pluggable Architecture (Swappable Map Engines)

Both platforms now implement the **MapDock Provider Pattern** for painless, zero-refactoring map provider swaps:
1. **Flutter App (`mobile_app/lib/config/map_dock.dart`):**
   * Plugs into MapLibre GL via `MapDock.activeStyleUrl`.
   * Swapping vendors is a 1-line constant change: `static const MapProvider activeProvider = MapProvider.cartoVoyager;` (supports `cartoVoyager`, `mapTiler`, `stadia`, `osmPositron`).
2. **Web Portal Desktop & Mobile View (`web_portal/consumer/index.html`):**
   * Plugs into Leaflet via `MapDock.createTileLayer()`.
   * Swapping vendors is a 1-line property change: `activeProvider: 'osm'` (supports `'osm'`, `'mapTiler'`, `'stadia'`, `'cartoVoyager'`).

---

## 11. Plan-E Vector Brand Identity & Adaptive Dual-Theme System

The official Plan-E brand assets feature a supersonic aircraft breaking through a squircle boundary with an accent on `-E`:
* **Geometry:** Squircle outline with top-right breakout opening, housing a solid 45° supersonic aircraft with twin stabilizers.
* **Colors:**
  * **Dark Mode:** White (`#FFFFFF`) icon & `PLAN`, warm caramel/amber (`#F2C48C`) for `-E`.
  * **Light Mode:** Deep navy/slate (`#0B1324`) icon & `PLAN`, warm caramel/amber (`#F2C48C`) for `-E`.
* **Canonical Cross-Platform Image Assets:**
  * Identical byte-for-byte image files deployed to `web_portal/assets/` and `mobile_app/assets/images/`:
    * Light Theme SVG: `logo_light.svg` (MD5: `2ee753a82d6dcee7a527a95717c93080`)
    * Dark Theme SVG: `logo_dark.svg` (MD5: `4396c43a04b21a7479d9b704d92f51f4`)
    * Light Theme PNG: `logo_light.png` (MD5: `8a845ba28bf93937db978c960f24108b`)
    * Dark Theme PNG: `logo_dark.png` (MD5: `ddbe37e2a4e30943dfaa1281278016de`)
  * Full logo assets are self-contained with vectorized typography paths for "PLAN-E" (Plus Jakarta Sans 900), eliminating cross-platform font rendering variations.
* **Flutter Component:** [`mobile_app/lib/widgets/app_logo.dart`](file:///home/chakma-s/Desktop/Plan-E/mobile_app/lib/widgets/app_logo.dart) using a pre-warmed dual-layer `Stack` with strictly calculated layout bounds (`effectiveWidth = effectiveHeight * (702.0 / 160.0)`).
* **Web Portals:** Integrated across [`index.html`](file:///home/chakma-s/Desktop/Plan-E/web_portal/index.html), [`consumer/index.html`](file:///home/chakma-s/Desktop/Plan-E/web_portal/consumer/index.html), [`vendor/index.html`](file:///home/chakma-s/Desktop/Plan-E/web_portal/vendor/index.html), and [`admin/index.html`](file:///home/chakma-s/Desktop/Plan-E/web_portal/admin/index.html).

---

## 12. Zero-Jitter Theme Switching Architecture

To ensure elements never move, shift, or jump during theme toggling between light and dark modes:
1. **Rigid Logo Containers:**
   * Logo image swaps are placed inside rigid layout containers (`w-[175.5px] h-10` on the main landing hub, `w-[140.4px] h-8` on consumer and vendor portals) with `absolute inset-0 w-full h-full object-contain`. This prevents the intrinsic width from momentarily collapsing to 0 when toggling `dark:hidden` / `hidden dark:block`.
2. **Scrollbar Gutter Stabilization:**
   * All portal HTML templates enforce `html { scrollbar-gutter: stable; }` to eliminate Cumulative Layout Shift caused by vertical scrollbars appearing/disappearing.
3. **Transition Freezing (`.theme-transitioning`):**
   * Toggling theme adds `.theme-transitioning` to `<html>`, which forces `transition: none !important;` across all descendants during the theme swap frame, then cleanly restores normal transitions via `requestAnimationFrame`. This eliminates layout and box-shadow interpolation wobbles.
4. **Flutter Pre-warmed Stack:**
   * Flutter's `PlanELogo` and `PlanELogoIcon` widgets hold both light and dark SVGs in a pre-warmed `Stack` with explicit bounds. When theme toggles, opacity switches instantaneously with zero asynchronous asset loading delays, zero placeholder flashes, and zero title bar movement.

---

## 13. Session State & Context Resumption Cheatsheet

### A. Completed Work in this Session
1. **Full-Stack Orchestration & Testing Rules:** Documented in [`AGENTS.md`](file:///home/chakma-s/Desktop/Plan-E/AGENTS.md) and [`PROJECT_KNOWLEDGE.md`](file:///home/chakma-s/Desktop/Plan-E/PROJECT_KNOWLEDGE.md). Zero Android Studio/AVD emulator usage due to host resource limits. Flutter Web (`flutter run -d chrome`) is the primary simulation route.
2. **Web Portal Map Blackout Fix:** Resolved Leaflet map canvas collapsing to dark/black when switching between Hotels and Resorts in [`web_portal/consumer/index.html`](file:///home/chakma-s/Desktop/Plan-E/web_portal/consumer/index.html) by preserving Leaflet internal classes on the map container and calling `invalidateSize()`.
3. **Strict Platform Isolation Policy:** Strictly enforced in [`AGENTS.md`](file:///home/chakma-s/Desktop/Plan-E/AGENTS.md) — never touch `mobile_app/` during web requests, and never touch `web_portal/` during Flutter requests unless cross-platform updates are explicitly asked.
4. **"Battery-Swap" MapDock Architecture:**
   - **Flutter (`mobile_app/lib/config/map_dock.dart`):** Pluggable vector style URLs (`MapDock.activeStyleUrl`). Default is Carto Voyager vector (zero-key, zero-cost, watermark-free).
   - **Web Portal (`web_portal/consumer/index.html`):** Pluggable tile layers (`MapDock.createTileLayer()`). Default is OpenStreetMap standard raster (zero-key, zero-cost, watermark-free).
5. **Profile Button Light Mode Theming:** Fixed `#authHeaderBtn` staying dark in light mode by replacing hardcoded `bg-slate-900 text-white` with dynamic theme-aware Tailwind classes in [`web_portal/consumer/index.html`](file:///home/chakma-s/Desktop/Plan-E/web_portal/consumer/index.html).
6. **Canonical Dual-Theme Logo Assets:**
   - Single-image vector assets (`logo_light.svg`, `logo_dark.svg`) and high-res PNGs (`logo_light.png`, `logo_dark.png`) deployed across `web_portal/assets/` and `mobile_app/assets/images/` with identical MD5 checksums.
7. **Zero-Jitter Theme Switching:**
   - Fixed all layout movement across Web and Flutter Mobile so components remain placed exactly where they are in both themes.
8. **Consumer Desktop Web Full-Width & Comprehensive Feature Expansion:**
   - Applied full-width responsive layouts across Launchpad, Admin, Vendor, and Consumer portals removing `max-w-7xl` constraints.
   - Completed all 7 Consumer Web Portal roadmap features:
     1. Adults & Children guest count selector with dynamic `/api/v1/bookings/quote` and `/api/v1/bookings` sync.
     2. 5-star traveler reviews modal wired to `POST /api/v1/reviews` with My Trips status badges.
     3. GDPR/CCPA Privacy & Regional Compliance Hub (Article 20 JSON data export, Article 17 account erasure, and statutory regional policy badge).
     4. Printable & downloadable booking voucher with QR code and print styles (`@media print`).
     5. Dedicated 3-tab **Guides** discovery journey querying `GET /api/v1/guides` with verified badges, languages, and specialty chips.
     6. Extended amenities multi-checkbox filtering (Pool, Beach, Spa, Wi-Fi, Gym, Dining).
     7. Real-time map viewport "Search as I move" bounding box filter and multi-option checkout payment selector (Card, Apple/Google Pay, Regional Instant Gateway).

### B. Current Running Environment
- **Docker Compose Stack:** PostgreSQL (`localhost:5432`), FastAPI (`http://localhost:8000`), Nginx (`http://localhost:80`).
- **Web Portals Accessible At:**
  - Launchpad: `http://localhost/`
  - Traveler Web (Consumer Portal): `http://localhost/consumer/`
  - Vendor Portal: `http://localhost/vendor/`
  - Admin Portal: `http://localhost/admin/`
- **Flutter Web App:** Running via `cd mobile_app && flutter run -d chrome` (connects to backend via `http://127.0.0.1:8000/api/v1`).

### C. Daily User Simulation & End-to-End Sanity (October 17, 2026 Session)
1. **Consumer Web Lifecycle & Scope Hotfix:**
   - Declared filter and interactive state variables (`selectedSort`, `filterMaxPrice`, `filterMinRating`, `filterAmenities`, `selectedPaymentMethod`, `searchAsMapMoves`, `currentTripsById`, `currentGuides`) at top of script to eliminate runtime `ReferenceError`.
   - Upgraded initialization trigger from `window.onload` to `DOMContentLoaded` to avoid CDN image download delays stalling the skeleton loader.
   - Fixed `desktopJourneySwitcher` styling to `w-[340px]` ensuring clean 3-tab layout across Hotels, Resorts, and Guides.
2. **Backend Review Schema & Target Type Enforcement (`POST /api/v1/reviews`):**
   - Fixed missing `target_type` in `backend/app/api/v1/endpoints/reviews.py` violating the PostgreSQL `reviews.target_type` NOT NULL constraint.
   - Enforced mutual exclusivity: `PROPERTY` XOR `GUIDE` target type mapping per database check constraint.
3. **Async Relationship Eager Loading in Cancellation (`booking_service.py`):**
   - Added `selectinload(Reservation.property)` to `cancel_reservation` query to prevent SQLAlchemy AsyncSession lazy-loading greenlet exceptions when dispatching post-cancellation email notifications.
4. **Automated End-to-End Daily Journey Test Results:**
   - 100% of tested user journeys passed with zero discrepancies:
     - User Authentication (`POST /api/v1/auth/login`) -> `HTTP 200`
     - Hotel & Resort Search and Detail Views -> `HTTP 200`
     - Local Certified Guide Roster -> `HTTP 200`
     - Pre-Checkout Quote Calculations -> `HTTP 200`
     - ACID Atomic Reservation Lock (`POST /api/v1/bookings`) -> `HTTP 201`
     - My Trips & Itinerary Retrieval -> `HTTP 200`
     - 5-Star Traveler Review Submission -> `HTTP 200`
     - Reservation Cancellation & Automated Inventory Release -> `HTTP 200`
     - Cancellation Review Guard (preventing reviewing cancelled stays) -> `HTTP 400`
     - Statutory GDPR Article 20 Personal Data Export -> `HTTP 200`


### D. Git Branching Architecture & Phased Rollout Topology (ADR-016)
To balance rapid ongoing engineering with commercial market readiness, the repository employs a clear branch structure:
1. **`main` Branch (Active Development & Primary Trunk):**
   - Serves as the primary active branch where ongoing work takes place.
   - The Local Guide feature is configured as **"Coming Soon (Phase 2)"** with early-access VIP waitlist capture across the web portals.
   - Core hotel and resort reservations operate with 100% velocity and zero external guide dependency.
   - Hosts and admins utilize pre-launch staging to register and audit guides in advance.
2. **`feature/guide-bundling-active` Branch (Phase 2 Archive):**
   - Preserves the fully developed active Guide Bundling engine, dual line-item composite checkout, and active booking tests for Phase 2 activation.
3. **`production` Branch (Live Deployment Tracking):**
   - Mirrors `main` directly for automated CI/CD and live production deployment pipelines.

### E. Host Environment Integrity & Execution Rules (Windows / SAC)
- **Windows 11 Smart App Control (SAC):** In active enforcement mode. Pip-generated wrappers in `Scripts/` (e.g., `uvicorn.exe`, `pytest.exe`) are blocked by SAC policy.
  - **Resolution:** Always invoke Python CLI tools via the Microsoft-signed binary: `python -m uvicorn app.main:app ...` and `python -m pytest tests/ -v`.
- **Package Pinning:** Pinned `sqlalchemy==2.0.36` and `greenlet==3.0.3` to avoid untrusted C-extension binaries blocked by SAC.
- **Static Assets:** Mounted `/assets` in FastAPI backend (`backend/app/main.py`) to serve branded logos and static graphics reliably.

---

## 14. Web-Only Launch Stack Review & Production Audit (November 2026)

### A. Launch Scope & Platform Prioritization
* **Strategy:** **Web-Only First Launch.** The native Flutter mobile application (`mobile_app/`) is deferred to Phase 2. The commercial launch targets standard browsers across **Desktop Web and Mobile Web** viewports via `web_portal/`.
* **Platform Scope Rule:** In accordance with `AGENTS.md`, modifications are strictly confined to `web_portal/` and `backend/`. The `mobile_app/` codebase remains untouched.

### B. Comprehensive Web Stack Component Review

| Component / Layer | Implementation Architecture | Production Readiness | Technical Notes & Validated Features |
| :--- | :--- | :---: | :--- |
| **Consumer Web (Desktop View)** | `web_portal/consumer/index.html` | **READY (100%)** | Full-width sticky header, 12-col search ribbon (destination, dates, guests, filters, map toggle), Leaflet + CartoDB interactive map with pin-to-card sync, split view, room selection, live quote engine, instant booking lock, printable PDF voucher, "My Trips" dashboard with 1-click cancellation, verified review submission, GDPR data export. |
| **Consumer Web (Mobile View)** | `web_portal/consumer/index.html` | **READY (100%)** | Responsive mobile breakpoints (`md:hidden`), compact mobile search bar, touch-friendly segmented journey row, bottom mobile navigation bar (`#mobileBottomNav`), safe-area insets (`env(safe-area-inset-top/bottom)`), touch momentum scrolling (`-webkit-overflow-scrolling: touch`). |
| **Vendor Portal** | `web_portal/vendor/index.html` | **READY (100%)** | Host login/switching, real-time inventory allocation matrix (`room_allocations`), date-range quota and rate multiplier adjustment, property listing overview, guide staging. |
| **Admin Operations Portal** | `web_portal/admin/index.html` | **READY (100%)** | Real-time ecosystem metrics (gross volume, 5% fee revenue, active properties, guides), **Full Property & Room Inventory CRUD** with search/filter, property modal with 1-click test presets, dedicated rooms & pricing modal with live base price editing, safe unpublish vs. delete, guide vetting queue with verification toggle. |
| **Ecosystem Launchpad** | `web_portal/index.html` | **READY (100%)** | Unified branded entry point, direct links to all portals, live backend pulse indicator, theme switcher. |
| **Backend ASGI Engine** | FastAPI + Uvicorn (Python 3.11) | **READY (100%)** | Async I/O, uvloop, 4 worker processes, lifespan startup checks, OpenAPI/Swagger docs, modular routers. |
| **Database & Concurrency** | PostgreSQL 15 + SQLAlchemy 2.0 Async | **READY (100%)** | Declarative models, connection pooling, pessimistic row-level locking (`SELECT FOR UPDATE`) on allocations preventing double-booking during concurrent spikes. |
| **Security & Hardening** | `RateLimitMiddleware` + CORS + Headers | **READY (100%)** | Sliding-window anti-scraping rate limiter, JWT stateless auth with Bcrypt hashing, strict HTTP security headers (`nosniff`, `SAMEORIGIN`, `strict-origin-when-cross-origin`). |
| **Reverse Proxy & Gateway** | Nginx 1.25 (Alpine) | **READY (100%)** | Upstream keepalive (`keepalive 32`), Gzip level 6 compression, dynamic `/api/` proxying, static caching. |
| **Containerization** | Multi-Stage `Dockerfile` + `docker-compose.yml` | **READY (100%)** | Non-root runtime user (`appuser:1001`), automated healthcheck probes, isolated bridge network. |

### C. Automated Test Suite Verification
* **Test Suite Status:** 100% Passing (**12 passed in ~23s**):
  * `tests/test_admin_crud.py`: Full admin CRUD on properties, rooms, pricing, and 403 authorization guards.
  * `tests/test_auth.py`: Authentication lifecycle, JWT issuance, and validation.
  * `tests/test_bookings.py`: Quote calculations, atomic reservation lock, and allocation concurrency protection.
  * `tests/test_hotels.py`: Spatial bounding-box query, proximity, and price sorting.
  * `tests/test_resorts.py`: Experiential search and amenity filtering.
  * `tests/test_vendor_admin.py`: Vendor allocation batch management and admin telemetry.

### D. Production Deployment Architecture & Selected Hosting Platform (Railway)
* **Selected Hosting Platform:** **Railway** (`railway.com`)
  * **Unified Multi-Service Topology:** Single project housing:
    1. **Managed PostgreSQL Service:** 1-click provisioned PostgreSQL 15/16 database with automated connection string injection (`DATABASE_URL`), automated daily backups, and SSL enforcement.
    2. **FastAPI + Web Portal Full-Stack Service:** Runs the containerized Python 3.11 ASGI engine serving both the `/api/v1` backend endpoints and the mounted static web portal interfaces (`/`, `/consumer`, `/vendor`, `/admin`, `/assets`).
    3. **Future Extension (Phase 2):** Native support for Flutter web hosting, background workers (Celery/Redis), and external storage pipelines within the same unified project dashboard.
  * **Custom Domain & SSL Architecture:**
    * Automatic custom domain provisioning with free managed TLS/SSL certificates (`Let's Encrypt`) and zero-downtime automated certificate renewal.
    * Route apex (`yourdomain.com`) or subdomains (`app.yourdomain.com`, `api.yourdomain.com`) directly via standard CNAME / ALIAS DNS records.
  * **CI/CD & Git Deployment Workflow:**
    * Seamless automated deployment triggered on every push to the `production` or `main` branches on GitHub.
    * Instant rollback capability, environment variable isolation (`SECRET_KEY`, `DATABASE_URL`, `ENVIRONMENT=production`), and health check validation before traffic routing.

### E. Production Deployment Checklist for Live Web Launch
1. **Railway Project Setup:** Link GitHub repository `chakma-s/Plan-E` to a new Railway project and add a Railway PostgreSQL database plugin.
2. **Environment Variables Configuration:** Set `DATABASE_URL` (auto-wired by Railway), `SECRET_KEY`, `ENVIRONMENT=production`, and `BACKEND_CORS_ORIGINS`.
3. **Domain & SSL/HTTPS Termination:** Add your custom domain in Railway's service settings and configure your registrar's DNS records.
4. **External Media Storage (S3/R2):** Wire Cloudflare R2 or AWS S3 credentials for direct-to-cloud photo uploads.
5. **Live Payment Gateway:** Activate live payment gateway merchant API keys (e.g., bKash, SSLCommerz, Stripe, Razorpay) in `PaymentGatewayFactory`.
6. **Active Currency Configuration:** Bangladeshi Taka (`৳` / ISO code `BDT`) is configured as the active platform default currency across backend configuration (`config.py`), regional compliance policy (`regional_policy.py`), reservation data models, price quote calculations, and consumer/vendor/admin web portal UI interfaces.
7. **Dhaka Regional Property Ecosystem:** All seed and demo accommodations, luxury retreats, and certified local guides are placed across premier business, diplomatic, and leisure destinations in Dhaka and Greater Dhaka (Gulshan-2 Diplomatic Zone, Banani Central, Ramna Heritage, Gazipur Bhawal Forest, and Mawa Padma Riverfront) with accurate GPS coordinates and localized descriptions.
8. **Environment Flag:** Set `ENVIRONMENT=production` to ensure demo mock data auto-seeding is suppressed on startup.

---

## 15. M1–M4 Production Hardening, Phase 5.1 Payment Lifecycle & Warp Workspace Log (December 2026)

### A. Summary of Implemented Changes
1. **M1 — Railway Packaging, Runtime Config & `/health` DB Probe:**
   * **`backend/app/core/config.py`:** Added `Settings.normalize_database_url` (`postgres://` / `postgresql://` → `postgresql+asyncpg://`), `Annotated[List[str], NoDecode]` `BACKEND_CORS_ORIGINS` parser (JSON array / CSV / list), fail-fast `validate_production_security()` raising `ValueError` for insecure/short `<32`-char `SECRET_KEY` and stripping `"*"` in `production`, plus `PAYMENT_PROVIDER`, `STRIPE_*`, `SSLCOMMERZ_*`, `S3_*`, and `AUTO_SEED_DEMO_DATA: bool = False`.
   * **`backend/app/core/database.py` & `backend/alembic/env.py`:** Normalized `DATABASE_URL` prior to engine/Alembic initialization (with `%` → `%%` escaping for Alembic `ConfigParser` and conditional Windows sandbox `ProactorEventLoop` policy fallback in `env.py`).
   * **`backend/app/main.py`:** Guarded `Base.metadata.create_all` & demo seeding in `lifespan` (`not is_production or settings.AUTO_SEED_DEMO_DATA`), added `resolve_cors_config()` (never pairing `"*"` with `allow_credentials=True` in production), added `404` `.exists()` checks on portal routes, and upgraded `GET /health` to execute `SELECT 1` (`200` connected / `503` disconnected).
   * **Packaging & Env:** Added repo-root `Dockerfile` (bundling `backend/` → `/app/` and `web_portal/` → `/web_portal/` with dynamic `${PORT:-8000}`), `railway.toml` (`healthcheckPath = "/health"`), and `.dockerignore` (excluding `mobile_app/`, `*.db`, `plane.db`, `.env`, `backend/tests/`). Updated `backend/Dockerfile` (`${PORT:-8000}`), `nginx/Dockerfile` (copying `index.html`, `consumer/`, `vendor/`, `admin/`, `assets/`), `nginx/nginx.conf` (`/assets/` location), `docker-compose.yml` (`web` `wget` healthcheck + safe `ENVIRONMENT` default), and `.env.example` (`DEFAULT_CURRENCY=BDT` + payment/S3 guidance).

2. **M2 — Phase 5.1 Payment Lifecycle, P0 Security/Concurrency Fixes & Alembic Baseline:**
   * **`backend/app/models/booking.py` & `backend/app/schemas/booking.py`:** Added `payment_provider` (`String(50)`) and `payment_transaction_id` (`String(120)`) to `Reservation` & `ReservationResponse`, scoped `idempotency_key` uniqueness per `(user_id, idempotency_key)` (`uq_reservations_user_idempotency`), added `region_code` to quote/booking requests, added `platform_fee_percentage` & `tax_rate_percentage` to `PriceQuoteResponse`, and added `PaymentConfirmRequest`.
   * **`backend/app/services/payment_gateway.py`:** Added config-driven `StripePaymentGateway` (including HMAC-SHA256 `Stripe-Signature` verification) and `SSLCommerzPaymentGateway` alongside `MockRegionalPaymentGateway`, with `PaymentGatewayFactory.get_active_gateway(provider=...)` raising `ValueError` on unknown providers or missing production secrets.
   * **`backend/app/services/booking_service.py` & `backend/app/api/v1/endpoints/bookings.py`:**
     * Wired `create_intent` + `capture_or_confirm` into `create_reservation` (`PENDING`/`UNPAID` when `requires_action`/`pending`, `CONFIRMED`/`PAID` when `succeeded`).
     * Added `POST /api/v1/bookings/{reservation_id}/confirm-payment` and `POST /api/v1/bookings/webhooks/{provider}` with state guards.
     * Moved `gateway.process_refund(...)` **before** committing `CANCELLED`/`REFUNDED` or releasing inventory in `cancel_reservation` (raising `502` and preserving `PAID` if refund fails).
     * Replaced `with_for_update()`-only locking with deterministic sorted room lock order + atomic conditional SQL `UPDATE` (`WHERE (total_allocated - booked_count) >= qty` / `is_booked = False`) preventing concurrent overbooking on both SQLite and PostgreSQL.
     * Scoped `idempotency_key` lookup by `(idempotency_key, user_id)` and wired `X-Region-Code` / `cf-ipcountry` headers into quote & booking regional calculations.
   * **Auth, OTP & `/guides` RBAC (`schemas/user.py`, `auth_service.py`, `endpoints/guides.py`):**
     * Enforced `password` `min_length=8` on `UserCreate` and locked `POST /api/v1/auth/register` to `UserRole.CUSTOMER`.
     * Suppressed `dev_code_hint` when `ENVIRONMENT == "production"`, enforced `OTPVerification.purpose == req.purpose`, and blocked `is_active == False` users on `otp/verify`.
     * Locked `POST`/`PATCH`/`DELETE`/`availabilities` on `/api/v1/guides` to `get_current_active_vendor` (`VENDOR`/`ADMIN`) with vendor ownership checks, admin-only `is_verified=True`, and booking-reference delete protection (`400`).
   * **Alembic Baseline (`backend/alembic/versions/20260905_0001_initial_schema.py`):** Populated full 13-table `upgrade()` and `downgrade()` (`revision = '20260905_0001_initial_schema'`), verified via clean-slate `upgrade head` → `downgrade base` → `upgrade head`.

3. **M3 — Web Portal Fixes & Warp Terminal Split-Pane Automation:**
   * **`web_portal/admin/index.html`:** Replaced remaining `₹` symbols (`lines 1029, 1499`) with `৳` (`0` INR symbols across `web_portal/`).
   * **`web_portal/vendor/index.html`:** Fixed `handleVendorLogout()` to null-guard and reset `allocationTableBody`, `vendorPropertiesList`, and `guideRosterList`.
   * **`web_portal/consumer/index.html`:** Guarded `dev_code_hint` toast behind loopback hostname and non-null/non-`"undefined"` checks.
   * **Warp Split Panes (`scripts/warp/plane_workspace.toml` & `scripts/warp/open_plane_panes.ps1`):**
     * Deployed to `%APPDATA%\warp\Warp\data\tab_configs\plane_workspace.toml` and launched via `warp://tab_config/plane_workspace?new_window=true` (Windows Warp `Oz v0.2026.11.18.08.17.stable_06` disables `warpctrl` local control with `code=no_instance`).
     * **4 Dedicated Split Panes:**
       1. `api_server` (`C:\Users\cshan\Desktop\PLAN-E\backend`): `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload`
       2. `test_runner` (`C:\Users\cshan\Desktop\PLAN-E\backend`): `python -m pytest tests/ -v`
       3. `health_probes` (`C:\Users\cshan\Desktop\PLAN-E`): PowerShell ready for `/health` and E2E curl probes
       4. `git_docs` (`C:\Users\cshan\Desktop\PLAN-E`): `git status -sb`

### B. Automated Verification Summary
* **Command Run (from `C:\Users\cshan\Desktop\PLAN-E\backend`):**
  ```powershell
  python -m pytest tests -v -p no:cacheprovider --tb=short
  ```
* **Result:** **`203 passed in 146.83s (0:02:26)`** (`0` failed, `0` skipped), covering unit, security, rate-limit, regional policy, payment gateway, DB isolation, Railway/Docker config, Web Portal static checks (`13/13`), E2E harness smoke (`7/7`), and the 108-case Tiers 1–4 E2E suite (`test_phase5_e2e.py`, including 5-way concurrent booking isolation and clean-slate Alembic `upgrade`/`downgrade`/`upgrade` roundtrip).
* **Invariants Verified:** `backend/plane.db` unchanged (`git diff -- backend/plane.db` empty; SHA-256 `C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379`), `mobile_app/` untouched, and no `.env` file committed or created in repo root or `backend/`.

### C. Remaining Host / Deployment Next Steps
1. **Docker & Compose Build Verification:** Docker Desktop / CLI is not installed on this Windows host; run `docker build -t plane-railway-test .` and `docker compose config -q` on a Docker-enabled Linux/CI host or push to Railway.
2. **Railway Production Environment Variables:** Configure `SECRET_KEY` (`>=32` random chars), `DATABASE_URL` (auto-injected by Railway Postgres), `ENVIRONMENT=production`, `BACKEND_CORS_ORIGINS`, `PAYMENT_PROVIDER` + live merchant secrets (`STRIPE_*` / `SSLCOMMERZ_*`), and optional `S3_*` / R2 credentials.
3. **Commit & Push:** Review `git status` and commit the M1–M4 / E2E changes to `main` (and sync `production` when ready to deploy).

---

## 16. Full-Stack Cybersecurity Audit & Readiness Evaluation (December 7, 2026)

### A. Audit Outputs & Integrity
* **Read-Only Audit Completed:** Three cybersecurity expert subagents audited `138` primary files across Backend, Web Portals, Flutter Mobile App, Nginx, and Docker/Deploy configs (`VULNERABILITY_AUDIT_REPORT.md` + `security_audit_logs/expert1_auth_rbac_infra.md`, `expert2_payments_bookings_data.md`, `expert3_web_mobile_nginx.md`). Zero application source files were modified (`backend/plane.db` SHA-256 unchanged: `C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379`).
* **Verified Finding Counts (`60` Total):** **`4` Critical**, **`17` High**, **`24` Medium**, **`15` Low**:
  * **Expert 1 (Auth, RBAC, Compliance & Infra — `16`):** `1` Critical (`FINDING-E1-04`: `purpose="recovery"` OTP replay & privileged `ADMIN`/`VENDOR` JWT issuance without `new_password`), `6` High (`TRUST_PROXY_HEADERS=True` rate-limit spoofing/DoS, `verify_otp` TOCTOU, cross-tenant `link_guide_to_resort` BOLA, auto-seeding/demo creds, Alembic `reservations.expires_at` drift, `docker-compose.yml`/`deploy.sh` exposed DB/API & `.env` handling), `6` Medium, `3` Low.
  * **Expert 2 (Payments, Bookings & Data Integrity — `22`):** `0` Critical, `6` High (`cancel_reservation` missing row lock & post-check-in 100% refund, payment verification/currency/provider/webhook gaps, client-controlled `X-Region-Code`/`CF-IPCountry` fee arbitrage, unbounded date-range/in-memory DoS, `schema.sql` drift vs. ORM models), `9` Medium, `7` Low (including coverage blind spots and tests codifying insecure behavior).
  * **Expert 3 (Web Portals, Flutter Mobile & Nginx — `22`):** `3` Critical (`app_state.dart`, `home_screen.dart`, `my_trips_screen.dart`, `auth_bottom_sheet.dart`: hardcoded `john.doe@example.com` / `Password123!`, silent auto-login fallback, discarded login form inputs), `5` High (permissive CSP / missing TLS & HSTS, Stored XSS in `consumer/index.html` & `admin/index.html`, `localStorage` JWTs/PII, cleartext HTTP API URLs in `api_service.dart`, `usesCleartextTraffic="true"` in `AndroidManifest.xml`), `9` Medium, `5` Low.

### B. Readiness & Test Baseline Verification
* **Verdict:** **NOT production-ready / NOT solid.** Passing `pytest` and audit report verification gates do not mitigate the 4 Critical and 17 High open vulnerabilities.
* **Checks Executed (`backend/`):** `python -m pytest -v` exited `0` (**`242 passed, 3 xfailed, 0 failed, 0 skipped`** in `155.22s`). The 3 strict `xfail`s in `backend/tests/e2e/test_6gate_beta_audit.py` remain unimplemented (guide substitution, `/admin/bookings` override + `audit_logs`, mobile `idempotency_key`).
* **Checks Not Run on Windows Host:** `flutter test` (`flutter`/`dart` unavailable; `mobile_app/test/widget_test.dart` is a 9-line smoke test), `docker`, `nginx`, PostgreSQL, and live services (no listeners on `80, 443, 5432, 8000, 8080, 3000`).
* **Test Blind Spots:** `pytest` runs on SQLite (`aiosqlite`, which ignores `SELECT ... FOR UPDATE`) + mocked gateways and explicitly asserts some insecure behaviors (unsigned/amount-less webhooks, `X-Region-Code` fee arbitrage, spoofable proxy headers, `PENDING` booking reviews, weak static portal assertions).

### C. Next Session Remediation Priorities (Paused by User)
1. **P0 Critical Fixes:** Fix `auth_service.py` OTP recovery commit/reset/role rules (`FINDING-E1-04`), and remove hardcoded credentials/auto-login bypasses in `mobile_app` (`FINDING-E3-12`, `E3-16`, `E3-18`).
2. **P1 High Fixes (Backend/Infra):** Lock `cancel_reservation` & cancellation window rules (`E2-01`/`E2-02`), harden payment webhook/currency/provider validation (`E2-03`), derive regional policy server-side (`E2-04`), bound date-range queries (`E2-10`), default `TRUST_PROXY_HEADERS=False` (`E1-01`), fix `link_guide_to_resort` BOLA (`E1-08`), sync Alembic/`schema.sql` (`E1-13`/`E2-17`), and lock down `docker-compose.yml`/`deploy.sh` (`E1-15`).
3. **P1 High Fixes (Web/Nginx/Mobile):** Escape XSS sinks in `consumer/index.html` & `admin/index.html` (`E3-06`), harden Nginx TLS/CSP (`E3-01`), address `localStorage` token exposure (`E3-07`), and enforce HTTPS / release hardening in `mobile_app` (`E3-13`, `E3-19`).

---

## 17. Security Remediation Stage 1 & Stage 2 Closure (December 8–11, 2026)

### A. Stage 1 & Track A (Backend, Infra, Nginx TLS, Redis & PostgreSQL MVCC CI)
* **Backend Core Security:** Hardened CORS allowlists (`BACKEND_CORS_ORIGINS`), OTP single-use/role/recovery controls (`auth_service.py`), `.with_for_update()` cancellation locking + cooling-off rules, fail-closed webhooks/callbacks (`booking_service.py`), property-derived regional jurisdiction, rate-limiter CIDR proxy verification + optional `REDIS_URL` multi-worker shared counters (`rate_limit.py`), DB/Redis persisted regional policy overrides (`regional_policy_overrides` ORM/SQL/Alembic `20261211_0003`), and admin `PUT /api/v1/compliance/policy`.
* **Nginx & Compose TLS (`E3-02`):** Added `nginx/conf.d/security_headers.conf`, `nginx/conf.d/routes.conf`, `nginx/conf.d/subdomain_portals.conf.template`, `nginx/nginx.tls.conf` (TLS 1.2/1.3 + `301` redirect + HSTS), `nginx/docker-entrypoint-tls.sh`, and `redis:7.4-alpine` service in `docker-compose.yml`.
* **CI Matrix (`.github/workflows/ci.yml`):** Added automated GitHub Actions jobs for SQLite + Alembic, PostgreSQL 15.8 MVCC + Redis 7.4 concurrency tests (`TEST_DATABASE_URL`), Nginx `nginx -t` (HTTP & TLS), and Flutter `analyze` / `test`.

### B. Track B (Web Portals Strict CSP, Self-Hosted Assets & Per-Portal Cookies)
* **Self-Hosted Compilation & Assets (`E1-14`, `E3-01`, `E3-04`, `E3-08`):** Removed all external CDNs (`cdn.tailwindcss.com`, `cdnjs.cloudflare.com`, `unpkg.com`, `fonts.googleapis.com`) and all inline `<style>`, `<script>`, and `on*=` attributes across `/`, `/consumer`, `/vendor`, and `/admin`. Compiled purged `web_portal/assets/css/tailwind.min.css`, vendored `Plus Jakarta Sans`, Font Awesome `6.4.0`, and Leaflet `1.9.4` under `web_portal/assets/`, moved logic into `portal-common.js` + `{hub,consumer,vendor,admin}.js`, and enforced `script-src 'self'; style-src 'self'` across both FastAPI and Nginx.
* **Per-Portal Cookie & CSRF Auth (`E3-07`, `E3-08`):** Eliminated `localStorage` bearer tokens & user PII (`plane_*_token`, `plane_*_user`, `plane_user_info`) across all portals. Added `X-Portal-Context`-scoped `HttpOnly; SameSite=Strict` cookies (`plane_consumer_session`, `plane_vendor_session`, `plane_admin_session`) paired with matching CSRF double-submit cookies/headers (`plane_*_csrf` <-> `X-CSRF-Token`) in `app/api/deps.py`, `app/api/v1/endpoints/auth.py`, and `portal-common.js`.

### C. Track C (Flutter Mobile & Android Hardening `E3-12`–`E3-22`)
* **Auth & Secure Storage:** Removed `loginAsBetaUser()` and hardcoded credentials (`Password123!`, `john.doe@example.com`), wired real `AuthBottomSheet` form validation + OTP/recovery controllers to `/auth/*`, introduced `SessionStorage` / `SecureSessionStorage` (`flutter_secure_storage`), disabled `IndexedStack` startup auto-login, added `AuthRequiredException` checkout gate, and added Profile display + Sign-Out in `HomeScreen` & `MyTripsScreen`.
* **Transport, Models & Release Build:** Enforced HTTPS `API_BASE_URL` in `kReleaseMode` with `dart:io` SHA-256 certificate pinning hook (`API_CERT_SHA256`), UUID v4 `idempotency_key` on reservations, `Uri.encodeComponent` path encoding, safe error message extraction, honest `'PENDING'`/`'UNPAID'` model defaults and live currency/availability checks, `http(s)` URI filtering in `AppNetworkImage`, Android `allowBackup="false"` + strict `network_security_config.xml` (dev localhost isolated to `debug/`), production package `com.plane.travel`, externalized `key.properties` release signing + R8 shrinking, locally vendored `maplibre-gl@3.6.2` for Flutter Web, and unit/widget security tests in `mobile_app/test/widget_test.dart`.

### D. Verification Snapshot & Pre-Launch Engineering Closure (2026-12-11)
* **Phase 2 Deployment & Migration Hygiene:** Removed auto-seeded `02_seed.sql` from production `docker-compose.yml` into `docker-compose.dev.yml`, added `backend/docker-entrypoint.sh` (`alembic upgrade head`) to root and backend Dockerfiles, strengthened `deploy.sh` placeholder secret checks (`REPLACE_WITH_*`), and added idempotent `python -m app.scripts.bootstrap_admin`.
* **Phase 5 Operations Parity (`audit_logs` + Guide Substitution):** Added `AuditLog` ORM/DDL/Alembic `20261212_0004_audit_logs_and_guide_substitution`, `/api/v1/admin/bookings`, `/api/v1/admin/bookings/{reservation_id}/override`, `/api/v1/admin/audit-logs`, and `/api/v1/bookings/{reservation_id}/guide/{decline,substitute}` — closing both remaining `xfail` gaps in `test_6gate_beta_audit.py`.
* **Backend & Static Suite (`backend/`):** `python -m pytest tests/ -q --tb=short` -> **`263 passed in 223.75s`** (`0` failed, `0` skipped, `0` `xfail`; `backend/plane.db` SHA-256 unchanged `C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379`).
* **Live `:8000` Stage 2 Probes:** `14 / 14` checks passed (strict CSP `'self'`, self-hosted `/assets/`, CORS origin rejection, per-portal cookies, and CSRF `403`/`200`).
* **Not Run Locally (Toolchain Absent on Windows Host):** `flutter analyze` / `flutter test`, `docker`, `nginx -t`, and live PostgreSQL 15 MVCC (`postgres`) are automated in `.github/workflows/ci.yml` for Linux/CI execution.

### E. Hosting & Cloudflare Edge Architecture (Updated December 13, 2026)
* **Saved User Hosting Choice (24/7 Cloud, PC Can Stay Off, `$0/mo` Domain SSL & Hosting Priority):**
  1. **Edge, Custom Domain DNS, SSL & Global CDN (`$0/mo`):** **Cloudflare Free Plan** — custom domain connection, `Full (Strict)` + `Always Use HTTPS` SSL, edge Cache Rule for `/assets/*` (fast global asset delivery), WAF/DDoS, and optional `10 GB` free **Cloudflare R2** (`S3_*` env vars).
  2. **Managed PostgreSQL (`$0/mo`, Upgrades Without Migration):** **Neon Free PostgreSQL** (`neon.tech`, `512 MB`) — use `?ssl=require` instead of `?sslmode=require&channel_binding=require` so `asyncpg` connects cleanly (`config.py`).
  3. **24/7 Always-On Container Origin (`$0/mo` Target -> Clean Upgrade Path):**
     * **Primary Free 24/7 Compute (`$0/mo`):** **Oracle Cloud Infrastructure (OCI) Always Free ARM VM** (4 ARM vCPU / 24 GB RAM) running `docker compose up -d --build` + Cloudflare 15-year Origin Cert mounted at `nginx/certs/{fullchain,privkey}.pem`.
     * **Managed Zero-Ops Upgrade/Fallback (`~$3.70–$5/mo`):** Root `Dockerfile` on **Fly.io** (`shared-cpu-1x` 512 MB, `WEB_CONCURRENCY=1`, `~$3.70/mo`) or **Railway Hobby** (`$5/mo`, `railway.toml`) paired with Neon PostgreSQL (`$0/mo`).
     * **Scale-Up Path Later:** Bump container RAM/replicas (`fly scale` / VPS resize), attach free **Upstash Redis** (`REDIS_URL` for multi-worker `rate_limit.py`), enable **Cloudflare R2**, and switch `PAYMENT_PROVIDER=stripe` / `sslcommerz` + live `SMTP_*` / `SMS_*`.
* **Architectural Constraint:** Plan-E's backend depends on native C extensions (`asyncpg`, `bcrypt`, `greenlet`) and a continuous `asyncio` hold-expiry loop, so Cloudflare acts as the **edge proxy in front of a Linux container origin** rather than running on Pyodide/WebAssembly Cloudflare Workers.
* **Required Env Flags Behind Cloudflare Proxy (`rate_limit.py`):**
  * `ENVIRONMENT=production`, `AUTO_SEED_DEMO_DATA=false`, `APP_PUBLIC_BASE_URL=https://<domain>`, `BACKEND_CORS_ORIGINS=https://<domain>,https://www.<domain>`
  * `TRUST_PROXY_HEADERS=true` paired with Cloudflare's published IPv4/IPv6 CIDRs in `TRUSTED_PROXY_IPS` so `CF-Connecting-IP` extracts real client IPs without spoofing.
  * Cloudflare Dashboard: `SSL/TLS` -> `Full (Strict)`, `Always Use HTTPS`, and a Cache Rule matching `/assets/*` (`Eligible for cache`).
  * Post-deploy DB setup: `alembic upgrade head` (automatic via `docker-entrypoint.sh`) + `python -m app.scripts.bootstrap_admin`.

### F. Web-Only Launch Focus & Live E2E Verification (December 13, 2026)
* **Live `:8000` E2E Verification:** Executed full live smoke tests against `http://127.0.0.1:8000` (backed by isolated `backend/local_runtime.db`, `backend/plane.db` SHA-256 unchanged `C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379`) with zero `500` errors:
  * **Core Site Flow (`36/36 passed`):** `/`, `/consumer`, `/vendor`, `/admin`, `/assets/*`, strict CSP (`script-src 'self'; style-src 'self'`), `/health`, Hotels/Resorts/Guides search, price quote (`459.80 BDT`), registration mass-assignment block, per-portal cookie + CSRF `403` guard, atomic booking + idempotency replay, My Trips, reviews, GDPR export, cancellation/refund, RBAC `403`, JWT logout revocation (`401`), Vendor properties list, and Admin `/admin/bookings` override + `audit_logs`.
  * **Resort + Guide & Substitution Flow (`8/8 passed`):** Bundled `RESORT_WITH_GUIDE` quote & booking (`2194.50 BDT`), `/guide/decline` preserving `CONFIRMED` room stay (`SUBSTITUTION_PENDING`), `/guide/substitute` verified peer guide assignment, compliance policy (`GLOBAL`), and cancellation cleanup.
  * **Pending Manual Check:** Automated browser UI automation via `chrome_devtools` MCP could not run in this session (MCP disconnected), so manual desktop + Chrome mobile DevTools (`Ctrl+Shift+M`) click-through across `/`, `/consumer`, `/vendor`, and `/admin` remains pending.
* **v1.0 Scope Narrowed to Web Portals First:** User chose to focus on **Web Version (desktop + mobile web browsers)** first and defer Flutter/Android store signing.
* **Web Hosting Next Actions Recorded:**
  1. Manual desktop + mobile browser console/CSP check on `:8000`.
  2. Push to GitHub to run `.github/workflows/ci.yml` (`backend-sqlite`, `backend-postgres-mvcc`, `nginx-validation`).
  3. Deploy via **Path A (`$0/mo` Oracle Cloud Always Free ARM VM + `docker-compose.yml` + Cloudflare 15-yr Origin Cert in `nginx/certs/`)** OR **Path B (Fly.io/Railway + Neon Free PostgreSQL `?ssl=require` + Cloudflare Free)**.
  4. Note on `docker-compose.yml` (`services.api`): before running `docker compose up -d --build` in Path A, add `env_file: [.env]` or forward `SMTP_*`, `PAYMENT_PROVIDER`, `STRIPE_*`/`SSLCOMMERZ_*`, `APP_PUBLIC_BASE_URL`, and `TRUSTED_PROXY_IPS` under `api.environment` so the container receives `.env` secrets.
  5. Configure live `PAYMENT_PROVIDER` (`stripe` or `sslcommerz`) + `SMTP_*` (since `ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD=False`), set `ENVIRONMENT=production` + `SECRET_KEY` (`>= 32` chars) + Cloudflare `TRUST_PROXY_HEADERS=true`/`TRUSTED_PROXY_IPS`, then run `python -m app.scripts.bootstrap_admin --email ... --password ...` (`>= 12` chars).

### G. Track A Deployment Prep, DuckDNS Subdomain & OCI Wait State (December 15, 2026)
* **Track A Config Updates Completed (Still Uncommitted Locally After `294a675`):**
  * `docker-compose.yml`: Forwarded all `.env` production settings (`APP_PUBLIC_BASE_URL`, `TRUSTED_PROXY_IPS`, `PAYMENT_PROVIDER`, `STRIPE_*`, `SSLCOMMERZ_*`, `SMTP_*`, `SMS_*`, `S3_*`, `DISABLE_DOCS_IN_PROD`, `ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD`, `WEB_CONCURRENCY`) into `services.api.environment`; mounted `nginx.conf` at `/etc/nginx/nginx.http.conf:ro` so TLS boot copy doesn't hit a read-only mount error; pointed `web` healthcheck to `/nginx-health`.
  * `nginx/nginx.tls.conf`, `nginx/nginx.conf`, `nginx/docker-entrypoint-tls.sh`, `nginx/Dockerfile`: Added Cloudflare `set_real_ip_from` + `real_ip_header CF-Connecting-IP;` (no-op for direct non-Cloudflare traffic), `/nginx-health` HTTP `200`, and fallback HTTP/TLS config selection.
  * `.env.example`: Documented `TRUSTED_PROXY_IPS`, `APP_PUBLIC_BASE_URL`, `DISABLE_DOCS_IN_PROD`, `ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD`, and `SMTP_*`/`SMS_*`.
  * **Verified Post-Edit:** `python -m pytest tests/test_railway_config.py -q` -> **`28 passed in 9.58s`** (`backend/plane.db` SHA-256 unchanged `C678AFB22C730ECA987A3B26A878D6504E32DF68D5E59C8929F697286880F379`).
* **Domain & `$0/mo` Hosting Pivot (`DuckDNS + OCI Free VM + Let's Encrypt`):**
  * Initial Cloudflare `plan-e.com` placeholder was unowned; `dash.domain.digitalplat.org` blocked sign-in. User successfully registered a free **`*.duckdns.org`** subdomain (`duckdns.org`).
  * Final `$0/mo` 24/7 Web stack: **Oracle Cloud Always Free ARM VM (`Ubuntu 24.04`) + `docker-compose.yml` + DuckDNS + Let's Encrypt (`certbot` -> `nginx/certs/{fullchain,privkey}.pem`) + Gmail App Password SMTP (`smtp.gmail.com:587`) + Stripe/SSLCommerz**. *(User can swap to a paid domain + Cloudflare later without code changes.)*
  * With direct Nginx -> FastAPI over Docker bridge (`plane_network`), `.env` uses `TRUST_PROXY_HEADERS=true` and `TRUSTED_PROXY_IPS=172.16.0.0/12,127.0.0.1/32`.
* **Current Pause Point:** User is resolving Oracle Cloud account signup verification with Oracle Support; commit `294a675 first production` was pushed to GitHub, while the Track A files above plus Google OAuth additions (`config.py`, `security.py`, `auth_service.py`, `auth.py`, `consumer.js`, `test_google_oauth.py`) remain locally modified/added awaiting commit/push.
* **Google OAuth 2.0 ("Continue with Google") Implemented (December 15, 2026):**
  * Added `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `GOOGLE_OAUTH_REDIRECT_URI` to `config.py`, `docker-compose.yml`, and `.env.example`.
  * Added domain-separated signed OAuth state JWT + `HttpOnly; SameSite=Lax` cookie binding (`create_oauth_state_token` / `verify_oauth_state_token` in `security.py`), server-side code/userinfo exchange (`AuthService.authenticate_google_user` blocking unverified emails & `ADMIN`/`VENDOR` OAuth elevation), and routes `GET /api/v1/auth/oauth/providers`, `/oauth/google/login`, `/oauth/google/callback` in `auth.py` (minting consumer `HttpOnly; SameSite=Strict` cookies while preserving strict `script-src 'self'` CSP).
  * Wired `handleSocialLogin('Google')` + `handleOAuthCallbackStatus` in `web_portal/assets/js/consumer.js` and added `backend/tests/test_google_oauth.py`.
  * **Full Suite Verified After Final Code Edit:** `python -m pytest tests/ -q --tb=short` -> **`267 passed in 109.79s`** (`0` failed, `0` skipped, `0` `xfail`; `backend/plane.db` unchanged).
