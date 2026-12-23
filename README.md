# E-Commerce Store

This is a full-stack e-commerce application for a curated handmade-goods storefront. Customers can browse products, manage accounts and wishlists, place orders, and follow their payment and shipment status. Administrators manage catalog entries, coupons, and orders.

The application pairs a server-rendered customer website with a versioned FastAPI JSON API. It stores commerce data, telemetry, and application logs in three separate SQL Server databases, and uses an independent mock provider service for payment, shipping, and verification-notification flows. Backend design decisions include transactional inventory updates during checkout, signed provider callbacks, and order snapshots that preserve purchase-time details.

## Screenshots

Capture these views from the running website and place the image files in `docs/images/`. The Markdown references are ready for those manually captured screenshots.

### Homepage

Demonstrates the storefront landing page and featured catalog content.

![Handmade Creations storefront homepage](docs/images/readme-homepage.png)

### Product listing

Shows catalog browsing, product cards, and available filtering or sorting controls.

![Storefront product listing page](docs/images/readme-product-listing.png)

### Product details

Shows product information, variant selection, pricing, stock, and reviews.

![Storefront product details page](docs/images/readme-product-details.png)

### Shopping cart

Shows selected variants, quantities, and the current cart summary.

![Customer shopping cart](docs/images/readme-shopping-cart.png)

### Checkout

Shows the order review and address or billing information used during checkout.

![Storefront checkout page](docs/images/readme-checkout.png)

### User account

Shows customer account details and order or address management.

![Customer account page](docs/images/readme-account.png)

### Admin dashboard

Shows the administrative overview and order or catalog management entry points.

![Administrative dashboard](docs/images/readme-admin-dashboard.png)

## Features

### Customer accounts

- Register with a username, email address, and phone number; both contact methods require verification before login.
- Sign in and out, manage profile details, phone numbers, saved addresses, and billing information.
- View order history and order details, cancel eligible orders, and request an eligible refund.
- Deactivate or close an account subject to order-state rules.

### Catalog and administration

- Browse a hierarchical category catalog and filter or sort products by supported search, price, and stock criteria.
- Model products as purchasable variants with SKU, color, size, price, tax rate, stock, and product or variant images.
- The admin interface manages categories, products, variants, product images, coupons, and order status. Admin API routes also support account-status changes, shipment management, payment refunds, review moderation, and telemetry queries.

### Shopping and checkout

- Maintain a persistent cart and wishlist for each registered customer.
- Calculate current variant prices and stock from catalog data while items remain in the cart.
- Validate coupons against cart totals, active dates, and usage limits.
- Create orders in a database transaction that checks and decrements stock, applies coupon usage, records item and address/billing snapshots, and clears the cart.

### Payments and shipping

- Create payment attempts, view payment history, and process refunds under the applicable customer or administrator authorization rules.
- Create outbound and return shipments, retain tracking details, and update shipment and order status from signed callbacks.
- Exercise checkout and shipment flows against the local mock provider; no real payment gateway or carrier integration is included.

### Reviews and telemetry

- Submit and edit product reviews. Purchase-linked reviews are checked against delivered order items and enter a moderation workflow.
- Record anonymous or account-linked storefront sessions and batches of customer activity events.
- Inspect sessions and events through administrator-only telemetry endpoints.
- Persist application warnings and errors separately from transactional data, with structured context and secret-key redaction.

## Technology stack

| Responsibility                    | Technologies                                                                                                                        |
| --------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Runtime and package management    | Python `>=3.14`; [uv](https://docs.astral.sh/uv/) workspace; `uv_build` build backend `>=0.13.0,<0.14.0`                            |
| HTTP application and ASGI serving | FastAPI `>=0.165.0`; Uvicorn with standard extras `>=0.54.0`                                                                        |
| Validation and settings           | Pydantic with email extras `>=2.14.4`; pydantic-settings `>=2.16.3`                                                                 |
| Database and SQL Server access    | SQLAlchemy asyncio `>=2.1.9`; Microsoft SQL Server; `pyodbc >=5.5.0` and `aioodbc >=0.5.0`; Microsoft ODBC Driver 18                |
| Authentication and cryptography   | argon2-cffi `>=25.1.0`; PyJWT `>=2.15.1`; Python `hashlib`, `hmac`, and `secrets` for token hashing, signatures, and one-time codes |
| Server-rendered storefront        | Jinja2 `>=3.1.6`; HTML templates, CSS, and JavaScript                                                                               |
| HTTP client and tests             | HTTPX `>=0.28.1`; pytest `>=9.2.0`; pytest-asyncio `>=1.5.0`; pytest-cov `>=7.1.0`; aiosqlite `>=0.22.1`                            |
| Development checks                | Ruff `>=0.17.6`; ty `>=0.0.108`; Bandit `>=1.9.4`; pre-commit `>=4.7.0`                                                             |

The version numbers above are the minimums declared in the project manifests, not pinned runtime versions. The storefront uses the repository's Jinja templates and static files rather than a separate frontend build toolchain.

## System architecture

The customer website and JSON API share the main FastAPI application. Website routes render Jinja templates and serve static assets; API routers are mounted under `/api/v1`. Both paths use domain services, which coordinate persistence through SQLAlchemy repositories and shared security/provider dependencies.

The main database stores commerce state. Telemetry writes use a separate async SQLAlchemy session and database. The main application's warning-and-higher log records are buffered and written in batches to the log database on a dedicated worker thread. Payment, shipment, and notification provider adapters call the independent mock FastAPI service over HTTP.

```mermaid
flowchart LR
    Browser[Browser]
    Main[Main FastAPI application]
    Web[Jinja storefront routes]
    API[JSON API routes /api/v1]
    Services[Domain services]
    Repositories[SQLAlchemy repositories]
    MainDB[(Project-Main)]
    TelemetryDB[(Project-Telemetry)]
    LogWorker[Async batched log worker]
    LogDB[(Project-Log)]
    Mock[Mock provider FastAPI service]
    Queue[Bounded in-memory job queue]
    Workers[Five async workers]

    Browser --> Main
    Main --> Web
    Main --> API
    Web --> Services
    API --> Services
    Services --> Repositories
    Repositories --> MainDB
    Services --> TelemetryDB
    Main --> LogWorker
    LogWorker --> LogDB
    Services -->|HTTP provider requests| Mock
    Mock --> Queue
    Queue --> Workers
    Workers -->|Signed callbacks| API
```

The backend keeps HTTP routing, Pydantic request/response schemas, domain services, database models and repositories, provider adapters, configuration, and security utilities in separate modules. This allows the same services to support both the website routes and JSON API without duplicating domain rules.

## Database design

The project uses three SQL Server databases with separate workloads and schemas:

| Database            | Responsibility                          | Main contents                                                     |
| ------------------- | --------------------------------------- | ----------------------------------------------------------------- |
| `Project-Main`      | Transactional account and commerce data | `Account`, `Catalog`, `Shopping`, `Sales`, and `Shipping` schemas |
| `Project-Telemetry` | Visitor sessions and behavior events    | `Telemetry.Session` and `Telemetry.Event`                         |
| `Project-Log`       | Application log records                 | `dbo.Log`                                                         |

Separating these databases keeps high-volume behavioral events and operational logs away from order and account transactions. The application creates separate SQLAlchemy async engines and session factories for the main, telemetry, and log connections. Telemetry and log identity values are stored locally; their `person_id` or business identifiers are associations, not cross-database foreign keys.

### Commerce relationships

In `Project-Main`, `Person` is the account root. A person can have multiple `PhoneNumber`, `Address`, `Token`, and `Verification` records, and at most one billing `eArchive` profile. The schema also enforces one persistent `Cart` and one `Wishlist` per person. Their `CartItem` and `WishlistItem` rows reference catalog variants.

`Category` supports a parent/child hierarchy. A `Product` belongs to a category and owns one or more `ProductVariant` rows; `ProductImage` can belong to a product generally or to one of its variants. A `Coupon` is connected to a person and order through `CouponUsage`, rather than a redundant coupon ID on the order.

A `Sales.Order` belongs to a person and contains `OrderItem` rows. It can have multiple `Payment` records, including a refund linked to its parent charge, and outbound or return `Shipment` records. `ShipmentItem` connects shipments to the relevant order items. `Catalog.Comment` belongs to a person and variant and can optionally reference the delivered order item that qualifies the review.

In `Project-Telemetry`, one `Telemetry.Session` has many `Telemetry.Event` rows. The event table has a foreign key to its session; account and commerce IDs remain loose references because those records live in another database. `Project-Log` stores application events independently in `dbo.Log`.

```mermaid
erDiagram
    PERSON ||--o{ PHONE_NUMBER : has
    PERSON ||--o{ ADDRESS : saves
    PERSON ||--o{ TOKEN : receives
    PERSON ||--o{ VERIFICATION : confirms
    PERSON ||--o| EARCHIVE : bills_with
    PERSON ||--o| CART : owns
    PERSON ||--o| WISHLIST : owns
    CATEGORY ||--o{ PRODUCT : groups
    CATEGORY o|--o{ CATEGORY : contains
    PRODUCT ||--|{ PRODUCT_VARIANT : offers
    PRODUCT ||--o{ PRODUCT_IMAGE : displays
    PRODUCT_VARIANT ||--o{ CART_ITEM : selected_in
    CART ||--o{ CART_ITEM : contains
    WISHLIST ||--o{ WISHLIST_ITEM : contains
    PRODUCT_VARIANT ||--o{ WISHLIST_ITEM : saved_as
    PERSON ||--o{ SALES_ORDER : places
    SALES_ORDER ||--|{ ORDER_ITEM : contains
    SALES_ORDER ||--o{ PAYMENT : paid_by
    SALES_ORDER ||--o{ SHIPMENT : fulfilled_by
    SHIPMENT ||--|{ SHIPMENT_ITEM : includes
    ORDER_ITEM ||--o{ SHIPMENT_ITEM : shipped_as
    PERSON ||--o{ COMMENT : writes
    PRODUCT_VARIANT ||--o{ COMMENT : reviewed
    SESSION ||--o{ EVENT : records
```

### Integrity and data-handling decisions

- Every table has a primary key; foreign keys define ownership and lifecycle behavior such as cascading account-owned records or retaining order history. Unique constraints protect identifiers such as usernames, email addresses, SKUs, and order numbers.
- Filtered unique indexes enforce rules that apply only to selected rows, including one primary phone or default address per person, one primary image per product/variant scope, and uniqueness of optional provider transaction IDs, tracking numbers, and review order-item references.
- Check constraints validate enumerated roles and statuses, non-negative stock and quantities, price ranges, tax values, and JSON validity. SQL triggers enforce cross-table rules that ordinary foreign keys cannot express: coupon codes become immutable after redemption; a review tied to an order must match a delivered purchase; refunds must reference a valid charge; and shipment items must belong to the shipment's order with valid quantities.
- Checkout treats stock decrement, coupon eligibility and usage limits, order creation, order-item snapshots, and cart clearing as one transaction. Stock updates are conditional on sufficient available stock; coupon rows are locked while usage limits are checked. The order status is updated alongside the payment or shipment transition that changes it.
- Orders retain shipping and billing JSON snapshots, plus product, SKU, variant, price, and tax snapshots on each order item. Editing a saved address, billing profile, or catalog listing therefore does not rewrite historical orders. The individual tax identifier is kept out of billing JSON and stored in separate `CHAR(11)` columns.
- This demo stores `eArchive.tc_no` and `Sales.Order.billing_tc_no` as plaintext. Do not use this storage approach for production or real customer data.

See [`docs/DB.md`](docs/DB.md) for the complete schema, relationship rules, constraints, indexes, and ER diagram.

## API design

The JSON API is served at `/api/v1`. Protected routes use `Authorization: Bearer <access_token>`. The API supports `Customer` and `Admin` roles; administrator-only operations are checked in the service layer. FastAPI and Pydantic schemas validate request data and expose response models. Paginated list routes use `page` (default `1`) and `limit` (default `20`, maximum `100`) and return `page`, `limit`, `total_items`, and `total_pages` metadata.

| Domain         | Route prefix               | Representative operations                                                                                                 |
| -------------- | -------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| Authentication | `/auth`                    | Register, log in, revoke the current token                                                                                |
| Accounts       | `/accounts`                | Manage the current profile, verification, phones, addresses, and billing profile; administrator account status management |
| Catalog        | `/categories`, `/products` | Browse categories and products; administrators manage catalog entries and variants                                        |
| Shopping       | `/cart`, `/wishlist`       | Manage the authenticated customer's cart and saved variants                                                               |
| Promotions     | `/coupons`                 | Validate a coupon; administrators create and update coupons                                                               |
| Orders         | `/orders`                  | Checkout, view and cancel orders; administrators update order status                                                      |
| Payments       | `/payments`                | Create charges, list payments, handle signed callbacks, and refund                                                        |
| Shipments      | `/shipments`               | Track shipments, create or update them as an administrator, and handle signed callbacks                                   |
| Reviews        | `/comments`                | Read approved reviews, submit and edit reviews, and moderate as an administrator                                          |
| Telemetry      | `/telemetry`               | Start sessions, record events, end sessions, and administer telemetry queries                                             |

Example routes, verified against the routers and API reference:

```text
POST /api/v1/auth/login
GET  /api/v1/products?page=1&limit=20
POST /api/v1/orders/checkout
POST /api/v1/payments/webhook
POST /api/v1/shipments/webhook
POST /api/v1/telemetry/events
```

The payment and shipment webhook routes use the `X-Webhook-Signature` header and the configured HMAC secrets. Telemetry can associate guest sessions with a customer after login; event ingestion accepts batches, with a maximum of 50 events per request. See [`docs/API.md`](docs/API.md) for payload examples, status codes, validation rules, and route-specific authorization requirements. FastAPI's interactive documentation is available at `/docs` while the main application is running.

## Security

- Passwords are hashed with Argon2 before storage. Raw access tokens are signed as JWTs, while their SHA-256 hashes are stored in `Account.Token`; authentication checks the signature, expiry, revocation state, and active account status. Logout revokes the stored token.
- Email and phone verification codes are generated with a cryptographically secure random source. The database stores keyed HMAC hashes, confirmation uses constant-time comparison, and verification records track expiry and attempts. Both contact methods must be confirmed before login.
- Services enforce ownership and role checks for account, order, payment, catalog, and administrative operations. Pydantic request models constrain values and pagination parameters.
- Tax identifiers are stored as plaintext in this demo. They are validated by the application but are not encrypted at rest; do not use real customer identifiers in a production deployment.
- Mock provider callbacks are HMAC-SHA256 signed and verified with constant-time comparison. The mock server checks callback and return URL origins against a configured allowlist before it sends outbound callbacks.
- The application logger redacts extra-context keys that contain terms such as password, secret, token, OTP, credential, authorization, or signature.

## Mock provider service

[`mock_server/`](mock_server/) is a separate FastAPI application used to exercise payment, shipping, and email/SMS verification flows without external providers. The main application calls it through HTTP provider adapters. The mock service queues requests and runs five asynchronous workers against a bounded in-memory queue. The workers simulate payment outcomes, move shipments through status changes, or place verification messages in an in-memory inbox.

Payment and shipment results return to the main API as signed webhooks. Callback delivery retries transient network errors and selected server responses up to three times. The service provides simple payment-return and shipment-tracking pages, as well as an optional-token-protected notification inbox for local testing. Queue contents, failed-job history, payment state, and notification messages live in memory, so they are not durable across a process restart.

This service simulates provider behavior for development and testing. It does not connect to a real payment gateway, carrier, email service, or SMS provider.

## Project structure

```text
.
├── backend/
│   ├── src/
│   │   ├── api/                 # Routers, domain services, and dependencies
│   │   ├── config/              # Environment-backed settings
│   │   ├── database/            # Models, async connections, repositories
│   │   ├── providers/           # HTTP adapters for mock providers
│   │   ├── schemas/             # Pydantic request and response models
│   │   ├── utils/security/      # Password, JWT, OTP, and signature helpers
│   │   └── web/                 # Storefront/admin routes, Jinja templates, assets
│   ├── tests/                   # API, service, database, mock, and web tests
│   └── pyproject.toml           # Backend dependencies and development tools
├── docs/                        # API and database references; screenshot targets
├── mock_server/                 # Mock provider application, routes, jobs, workers
├── sql/                         # Database schemas, tables, triggers, seeds, migration
├── pyproject.toml               # Workspace, Python requirement, pytest settings
└── uv.lock                      # Locked workspace dependency resolution
```

## Installation and configuration

### Requirements

- Python `3.14` or newer.
- [uv](https://docs.astral.sh/uv/) for workspace and dependency management.
- Microsoft SQL Server and Microsoft ODBC Driver 18 for SQL Server. On Linux, configure `DB_USER` and `DB_PASSWORD` for SQL authentication, or explicitly configure Kerberos for integrated authentication.

### Set up the project

From the repository root, install workspace and development dependencies:

```powershell
uv sync --all-packages --all-groups
```

Create `backend/.env` from [`backend/.env.example`](backend/.env.example) and provide local values. Do not commit the resulting file or put real secrets in the README. The application loads this file for both services.

At minimum, configure:

| Setting                                             | Purpose                                                                                          |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `DB_HOST`, `DB_PORT`, `DB_DRIVER`                   | SQL Server connection; the driver defaults to `ODBC Driver 18 for SQL Server`                    |
| `DB_USER`, `DB_PASSWORD`                            | SQL login credentials; required on Linux unless Kerberos integrated authentication is configured |
| `MAIN_DB_NAME`, `TELEMETRY_DB_NAME`, `LOG_DB_NAME`  | Names of the three SQL Server databases                                                          |
| `JWT_SECRET_KEY`, `OTP_SECRET_KEY`                  | Application signing and OTP HMAC secrets; each must be at least 32 characters                    |
| `MOCK_SERVER_URL`                                   | Base URL of the mock service, such as `http://127.0.0.1:8001`                                    |
| `APP_BASE_URL`                                      | Main application base URL including `/api/v1`, used to build provider callback URLs              |
| `PAYMENT_WEBHOOK_SECRET`, `SHIPMENT_WEBHOOK_SECRET` | HMAC secrets shared by the main app and mock service; each must be at least 32 characters        |
| `MOCK_CALLBACK_ALLOWED_ORIGINS`                     | Comma-separated allowed origins for outbound mock callbacks; defaults to localhost on port 8000  |

`MOCK_INBOX_TOKEN` is optional and protects the mock notification inbox when configured. Optional storefront settings include `BRAND_NAME`, `CONTACT_EMAIL`, `WHATSAPP_PHONE_E164`, `PUBLIC_SITE_URL`, and `APP_ENV`. Never reuse production secrets for local development.

Create `Project-Main`, `Project-Telemetry`, and `Project-Log` in SQL Server. Run each script against the matching database in this order:

1. `Project-Main`: [`sql/schema_main.sql`](sql/schema_main.sql), [`sql/table-main.sql`](sql/table-main.sql), [`sql/triger.sql`](sql/triger.sql), then [`sql/seed.sql`](sql/seed.sql).
2. `Project-Telemetry`: [`sql/schema_telemetry.sql`](sql/schema_telemetry.sql), then [`sql/table-telemetry.sql`](sql/table-telemetry.sql).
3. `Project-Log`: [`sql/table-log.sql`](sql/table-log.sql).

The schema scripts create schemas and transfer legacy `dbo` tables where applicable. Fresh installs store tax identifiers as ordinary `CHAR(11)` values. For an existing database that has Always Encrypted tax-ID columns, stop the app and take a backup before migrating. To preserve existing values, apply [`sql/migrations/003_plaintext_tc_no.sql`](sql/migrations/003_plaintext_tc_no.sql), then run [`sql/migrations/003_decrypt_tc_no.ps1`](sql/migrations/003_decrypt_tc_no.ps1) on Windows under the same user account that can access the current certificate. Install the PowerShell module first with `Install-Module SqlServer -Scope CurrentUser`.

For a disposable demo database only, [`sql/migrations/004_discard_encrypted_tc_no.sql`](sql/migrations/004_discard_encrypted_tc_no.sql) is an alternative that can be run from a SQL client such as Beekeeper Studio, including on Ubuntu. It drops and recreates the encrypted tax-ID columns as plaintext and permanently discards their values; it does not delete orders or other order/payment/shipment history. It refuses to run while any Individual eArchive profile or any non-NULL order billing tax ID remains. If that guard fires, do not bypass it: use the Windows migration to preserve values, or explicitly remove the remaining Individual profiles / tax-ID values only if that loss is acceptable for this demo. After either migration, verify both columns have `encryption_type_desc IS NULL` in `sys.columns` before restarting the app. For example, run this against `Project-Main`; both rows should be returned and show `NULL` for `encryption_type_desc`:

```sql
SELECT s.name AS schema_name, t.name AS table_name,
       c.name AS column_name, c.encryption_type_desc
FROM sys.columns AS c
JOIN sys.tables AS t ON t.object_id = c.object_id
JOIN sys.schemas AS s ON s.schema_id = t.schema_id
WHERE s.name = N'Sales'
  AND ((t.name = N'eArchive' AND c.name = N'tc_no')
    OR (t.name = N'Order' AND c.name = N'billing_tc_no'));
```

## Running the application

Run the main application and mock provider service in separate terminals from the repository root. The commands use the backend workspace package and serve the application with reload enabled for development.

Main storefront and API, at `http://127.0.0.1:8000`:

```powershell
uv run --package backend uvicorn src.main:app --app-dir backend --reload
```

Mock provider service, at `http://127.0.0.1:8001`:

```powershell
uv run --package backend uvicorn mock_server.main:app --reload --port 8001
```

The storefront is served at the main application root. The API is mounted under `/api/v1`, and interactive API documentation is available at `http://127.0.0.1:8000/docs`. Start both services and configure matching callback secrets before testing payment, shipment, or verification flows.

## Testing and quality checks

The pytest configuration is in the root `pyproject.toml`; it discovers tests in `backend/tests` and enables automatic asyncio handling. After syncing all workspace development dependencies, run the suite from `backend/` so the web tests resolve static assets correctly:

```powershell
Set-Location backend
uv run pytest
```

From the repository root, the project also declares Ruff, ty, and Bandit for linting, type checking, and static security analysis:

```powershell
uv run ruff check backend/src backend/tests
uv run ty check backend/src
uv run bandit -r backend/src
```

The test suite covers API and service domains, SQL Server query compilation, mock payment callbacks, structured logging, and storefront/admin routes. Tests use configured fixtures; applying the legacy tax-ID decryption migration still requires a Windows client with access to the existing certificate and a SQL Server connection.

## Documentation

- [`docs/`](docs/) contains the project API and database documentation, along with the destination directory for manually captured README screenshots.
- [`docs/API.md`](docs/API.md) documents route payloads, response shapes, authentication, pagination, and API behavior.
- [`docs/DB.md`](docs/DB.md) explains the relational model, table relationships, constraints, indexes, and database business rules.
- [`sql/`](sql/) contains SQL Server schema, table, trigger, seed, and migration scripts used to initialize or update the databases.
- [`mock_server/`](mock_server/) contains the mock provider routes, request models, queue manager, workers, callbacks, and notification inbox.

## License

This project is licensed under the [MIT License](LICENSE).
