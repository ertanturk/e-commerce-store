# E-Commerce Store Project API

## Table of Contents

1. [General Conventions](#1-general-conventions)
2. [Authentication (`/auth`)](#2-authentication-auth)
3. [Accounts & Identity (`/accounts`)](#3-accounts--identity-accounts)
4. [Catalog (`/categories`, `/products`)](#4-catalog-categories-products)
5. [Shopping (`/cart`, `/wishlist`)](#5-shopping-cart--wishlist)
6. [Promotions (`/coupons`)](#6-promotions-coupons)
7. [Orders (`/orders`)](#7-orders-orders)
8. [Payments (`/payments`)](#8-payments-payments)
9. [Shipments (`/shipments`)](#9-shipments-shipments)
10. [Reviews (`/comments`)](#10-reviews-comments)
11. [Telemetry (`/telemetry`)](#11-telemetry-telemetry)

---

## 1. General Conventions

- **Base URL:** `/api/v1`
- **Content-Type:** All requests with a body and all responses use `application/json` (UTF-8).
- **Authentication:** Protected endpoints require `Authorization: Bearer <access_token>`. The server hashes the raw token and validates it against `Token.token_hash` (`revoked_at IS NULL` and `expires_at > SYSUTCDATETIME()`), while also verifying `Person.status = 'Active'`.
- **Roles:** `Customer` and `Admin` (derived from `Person.role`).
- **Timestamps:** All date-time fields are returned in ISO-8601 UTC format (`YYYY-MM-DDTHH:MM:SSZ`).
- **Pagination:** List endpoints accept `?page=1&limit=20` (`page >= 1`, `1 <= limit <= 100`) and return a `pagination` metadata object (`page`, `limit`, `total_items`, `total_pages`).
- **Security:** `Person.password_hash`, `Token.token_hash`, and `Verification.code_hash` are never returned in any response. `eArchive.tc_no` is decrypted transparently via SQL Server Always Encrypted (AES-256) only for the owning user.
- **Session Header (`X-Session-Token`):** When a visitor enters the site, the frontend initializes a session via `POST /telemetry/sessions` and attaches `X-Session-Token: <session_token>` on subsequent telemetry calls (as well as `/auth/login` and `/auth/register` for session stitching and `/auth/logout` to end the active session).
- **Optional Auth:** Ingestion endpoints (`POST /telemetry/sessions`, `POST /telemetry/events`) accept requests both with `Authorization: Bearer <access_token>` (resolving person_id from Token) and without a token (recording `person_id = null`). Successful register, login, and logout calls record their matching auth event when an active `X-Session-Token` is supplied; logout also ends that session.

---

## 2. Authentication (`/auth`)

### `POST /auth/register`

- **Auth:** Public (No token required)
- **Request Payload (`application/json`):**
    - `username`: `string` (`VARCHAR(20)`, required, globally unique across all accounts)
    - `password`: `string` (required, raw password — hashed server-side before storing in `Person.password_hash`)
    - `first_name`: `string` (`NVARCHAR(255)`, required)
    - `middle_name`: `string | null` (`NVARCHAR(255)`, optional, defaults to `null`)
    - `last_name`: `string` (`NVARCHAR(255)`, required)
    - `email`: `string` (`VARCHAR(255)`, required, globally unique across all accounts)
    - `calling_code`: `string` (`VARCHAR(4)`, required, 1–3 digits without `+`, e.g., `"90"`)
    - `phone_number`: `string` (`VARCHAR(20)`, required, unique together with `calling_code`)

- **Database Side Effects & Validation Flow:**
    1. Validates the password can be processed by Argon2 and checks global uniqueness of `Person.username`, `Person.email`, and `PhoneNumber (calling_code, phone_number)` before hashing.
    2. Creates the `Person`, primary `PhoneNumber`, 1:1 `Cart` and `Wishlist`, and pending email/phone `Verification` records in one database transaction.
    3. Sends a distinct OTP to the email address and phone number. If delivery fails, registration is rolled back and no access token is issued.
    4. If `X-Session-Token` is provided, links the active anonymous telemetry session to the new person.
    5. Returns the verification IDs and expiry. Registration does not issue a bearer token; the user must verify both contacts before logging in.

- **Success Response (`201`):**

    ```json
    {
        "person": {
            "person_id": 1,
            "role": "Customer",
            "username": "ertan",
            "first_name": "Ertan",
            "middle_name": null,
            "last_name": "Yilmaz",
            "email": "ertan@example.com",
            "status": "Active",
            "created_at": "2026-11-23T11:18:00Z",
            "updated_at": null
        },
        "phone_number": {
            "phone_id": 1,
            "person_id": 1,
            "calling_code": "90",
            "phone_number": "5551234567",
            "is_primary": true
        },
        "email_verification_id": 11,
        "phone_verification_id": 12,
        "verification_expires_at": "2026-11-23T11:28:00Z",
        "message": "Verification codes sent; verify both contacts before logging in."
    }
    ```

- **Status Codes:**
    - `201`: User registered successfully
    - `401`: User is already registered
    - `409`: User Conflict has occurred
    - `500`: Internal Server Error

---

### `POST /auth/login`

- **Auth:** Public (No token required)
- **Request Payload (`application/json`):**
    - `username`: `string` (`VARCHAR(20)`, required)
    - `password`: `string` (required, raw password)

- **Database Side Effects & Validation Flow:**
    1. Queries `Person` by `username`; unknown and deleted accounts receive the same response as an invalid password.
    2. Verifies raw `password` against `Person.password_hash`; invalid credentials return `401`.
    3. Requires both email and phone verification records to be confirmed before issuing credentials.
    4. If `Person.status == 'Inactive'` (suspended), updates `status = 'Active'` and `updated_at = SYSUTCDATETIME()`.
    5. Generates a new raw bearer token and inserts a row into `Token` (`token_hash`, `created_at`, `expires_at`, `ip_address`).

- **Success Response (`200`):**

    ```json
    {
        "person": {
            "person_id": 1,
            "role": "Customer",
            "username": "ertan",
            "first_name": "Ertan",
            "middle_name": null,
            "last_name": "Yilmaz",
            "email": "ertan@example.com",
            "status": "Active",
            "created_at": "2026-11-23T11:18:00Z",
            "updated_at": "2026-11-23T11:27:00Z"
        },
        "access_token": "raw_token_string",
        "expires_at": "2026-11-30T11:27:00Z"
    }
    ```

- **Status Codes:**
    - `200`: Login successful
    - `401`: Invalid credentials
    - `403`: Required contact verification incomplete
    - `500`: Internal Server Error

---

### `POST /auth/logout`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None (uses bearer token from `Authorization` header)

- **Database Side Effects & Validation Flow:**
    1. Updates `Token` matching the current `token_hash` by setting `revoked_at = SYSUTCDATETIME()`.
    2. If `X-Session-Token` is provided and belongs to the authenticated person, ends that active telemetry session and updates `last_seen_at`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Logged out successfully"
    }
    ```

- **Status Codes:**
    - `200`: Token revoked successfully
    - `401`: Invalid, expired, or already revoked token
    - `500`: Internal Server Error

---

## 3. Accounts & Identity (`/accounts`)

### `GET /accounts/me`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Fetches the authenticated `Person` record along with associated `PhoneNumber`s, `Address`es, and optional `eArchive` profile.

- **Success Response (`200`):**

    ```json
    {
        "person": {
            "person_id": 1,
            "role": "Customer",
            "username": "ertan",
            "first_name": "Ertan",
            "middle_name": null,
            "last_name": "Yilmaz",
            "email": "ertan@example.com",
            "status": "Active",
            "created_at": "2026-11-23T11:18:00Z",
            "updated_at": null
        },
        "phones": [
            {
                "phone_id": 1,
                "calling_code": "90",
                "phone_number": "5551234567",
                "is_primary": true
            }
        ],
        "addresses": [],
        "earchive": null
    }
    ```

- **Status Codes:**
    - `200`: Profile retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `PATCH /accounts/me`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):** (all fields optional)
    - `first_name`: `string` (`NVARCHAR(255)`)
    - `middle_name`: `string | null` (`NVARCHAR(255)`)
    - `last_name`: `string` (`NVARCHAR(255)`)
    - `email`: `string` (`VARCHAR(255)`, must be globally unique and confirmed in `Verification`)
    - `current_password`: `string` (required if `new_password` is provided)
    - `new_password`: `string` (raw password — re-hashed into `Person.password_hash`)

- **Database Side Effects & Validation Flow:**
    1. If `email` is changed, verifies a confirmed `Verification` record (`type = 'Email'`, `target_value = email`, `verified_at IS NOT NULL`) exists and `email` is globally unique.
    2. If `new_password` is provided, verifies `current_password` against `Person.password_hash` and hashes the new password.
    3. Updates `Person` and sets `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "person": {
            "person_id": 1,
            "role": "Customer",
            "username": "ertan",
            "first_name": "Ertan",
            "middle_name": "Can",
            "last_name": "Yilmaz",
            "email": "ertan@example.com",
            "status": "Active",
            "created_at": "2026-11-23T11:18:00Z",
            "updated_at": "2026-11-23T12:00:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Profile updated
    - `401`: Unauthorized
    - `409`: Email conflict or unverified email
    - `403`: Current password mismatch
    - `500`: Internal Server Error

---

### `DELETE /accounts/me`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Checks that the user has no active in-flight orders (`status` in `'Paid'`, `'Preparing'`, `'Shipped'`).
    2. Soft-deletes the account inside a transaction: updates `Person.status = 'Deleted'`, `updated_at = SYSUTCDATETIME()`, and sets `revoked_at = SYSUTCDATETIME()` on all active `Token`s for `person_id`. (`username` and `email` remain permanently reserved).

- **Success Response (`200`):**

    ```json
    {
        "message": "Account closed successfully"
    }
    ```

- **Status Codes:**
    - `200`: Account soft-deleted
    - `401`: Unauthorized
    - `409`: Cannot close account with active orders in progress
    - `500`: Internal Server Error

---

### `POST /accounts/me/deactivate`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Temporarily suspends the account by setting `Person.status = 'Inactive'` and `updated_at = SYSUTCDATETIME()`.
    2. Revokes all active `Token`s for the account in the same transaction. The account is not deleted; a later successful login reactivates it by setting `Person.status = 'Active'`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Account suspended successfully"
    }
    ```

- **Status Codes:**
    - `200`: Account suspended and active tokens revoked
    - `401`: Unauthorized
    - `404`: Account not found
    - `500`: Internal Server Error

---

### `POST /accounts/me/phones`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `calling_code`: `string` (`VARCHAR(4)`, required, 1–3 digits without `+`)
    - `phone_number`: `string` (`VARCHAR(20)`, required)
    - `is_primary`: `boolean` (optional, defaults to `false`)

- **Database Side Effects & Validation Flow:**
    1. Checks global uniqueness of `(calling_code, phone_number)`.
    2. Inside a transaction, if `is_primary = true`, sets `is_primary = 0` on existing `PhoneNumber` rows for `person_id` first (respecting the filtered unique index `WHERE is_primary = 1`), then inserts the new `PhoneNumber`.

- **Success Response (`201`):**

    ```json
    {
        "phone_number": {
            "phone_id": 2,
            "person_id": 1,
            "calling_code": "90",
            "phone_number": "5559876543",
            "is_primary": false
        }
    }
    ```

- **Status Codes:**
    - `201`: Phone number added
    - `401`: Unauthorized
    - `409`: Phone number already registered
    - `500`: Internal Server Error

---

### `PATCH /accounts/me/phones/{phone_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `phone_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - `is_primary`: `boolean` (required, `true` promotes this phone to primary)

- **Database Side Effects & Validation Flow:**
    1. Verifies `phone_id` belongs to the authenticated `person_id`.
    2. Inside a transaction, sets `is_primary = 0` on the user's current primary phone and `is_primary = 1` on `phone_id`.

- **Success Response (`200`):**

    ```json
    {
        "phone_number": {
            "phone_id": 2,
            "person_id": 1,
            "calling_code": "90",
            "phone_number": "5559876543",
            "is_primary": true
        }
    }
    ```

- **Status Codes:**
    - `200`: Primary phone updated
    - `401`: Unauthorized
    - `404`: Phone number not found
    - `500`: Internal Server Error

---

### `DELETE /accounts/me/phones/{phone_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `phone_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Verifies `phone_id` belongs to `person_id`. Rejects deletion if `is_primary = 1` while other phone numbers exist (must promote another phone first).
    2. Deletes row from `PhoneNumber`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Phone number deleted"
    }
    ```

- **Status Codes:**
    - `200`: Phone number deleted
    - `401`: Unauthorized
    - `409`: Cannot delete primary phone while secondary phones exist
    - `404`: Phone number not found
    - `500`: Internal Server Error

---

### `GET /accounts/me/addresses`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Queries all `Address` records for the authenticated `person_id` ordered by `is_default DESC, address_id ASC`.

- **Success Response (`200`):**

    ```json
    {
        "addresses": [
            {
                "address_id": 1,
                "person_id": 1,
                "title": "Home",
                "recipient_name": "Ertan Yilmaz",
                "recipient_phone": "+905551234567",
                "country": "Turkiye",
                "province": "Istanbul",
                "district": "Kadikoy",
                "neighborhood": "Caferaga",
                "street": "Moda Cad.",
                "building_no": "12",
                "apartment_no": "4",
                "zip_code": "34710",
                "is_default": true
            }
        ]
    }
    ```

- **Status Codes:**
    - `200`: Addresses retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `POST /accounts/me/addresses`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `title`: `string` (`NVARCHAR(100)`, required)
    - `recipient_name`: `string` (`NVARCHAR(255)`, required)
    - `recipient_phone`: `string` (`VARCHAR(25)`, required)
    - `country`: `string` (`NVARCHAR(100)`, required)
    - `province`: `string` (`NVARCHAR(100)`, required)
    - `district`: `string` (`NVARCHAR(100)`, required)
    - `neighborhood`: `string` (`NVARCHAR(100)`, required)
    - `street`: `string` (`NVARCHAR(150)`, required)
    - `building_no`: `string` (`VARCHAR(20)`, required)
    - `apartment_no`: `string | null` (`VARCHAR(20)`, optional)
    - `zip_code`: `string` (`VARCHAR(20)`, required)
    - `is_default`: `boolean` (optional, defaults to `true` if user has no other addresses)

- **Database Side Effects & Validation Flow:**
    1. Inside a transaction, if `is_default = true`, clears `is_default = 0` on existing `Address` rows for `person_id` (enforcing filtered unique index `WHERE is_default = 1`), then inserts the new `Address`.

- **Success Response (`201`):**

    ```json
    {
        "address": {
            "address_id": 1,
            "person_id": 1,
            "title": "Home",
            "recipient_name": "Ertan Yilmaz",
            "recipient_phone": "+905551234567",
            "country": "Turkiye",
            "province": "Istanbul",
            "district": "Kadikoy",
            "neighborhood": "Caferaga",
            "street": "Moda Cad.",
            "building_no": "12",
            "apartment_no": "4",
            "zip_code": "34710",
            "is_default": true
        }
    }
    ```

- **Status Codes:**
    - `201`: Address created
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `PATCH /accounts/me/addresses/{address_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `address_id` (`BIGINT`)
- **Request Payload (`application/json`):** (all fields optional)
    - `title`, `recipient_name`, `recipient_phone`, `country`, `province`, `district`, `neighborhood`, `street`, `building_no`, `apartment_no`, `zip_code`, `is_default`

- **Database Side Effects & Validation Flow:**
    1. Verifies `address_id` belongs to `person_id`.
    2. If `is_default = true`, resets `is_default = 0` on other addresses of `person_id` in the same transaction, then updates `address_id`. (Past orders remain unaffected because `[Order]` stores `shipping_address_snapshot`).

- **Success Response (`200`):**

    ```json
    {
        "address": {
            "address_id": 1,
            "person_id": 1,
            "title": "Office",
            "recipient_name": "Ertan Yilmaz",
            "recipient_phone": "+905551234567",
            "country": "Turkiye",
            "province": "Istanbul",
            "district": "Besiktas",
            "neighborhood": "Levent",
            "street": "Buyukdere Cad.",
            "building_no": "100",
            "apartment_no": null,
            "zip_code": "34330",
            "is_default": true
        }
    }
    ```

- **Status Codes:**
    - `200`: Address updated
    - `401`: Unauthorized
    - `404`: Address not found
    - `500`: Internal Server Error

---

### `DELETE /accounts/me/addresses/{address_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `address_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Verifies `address_id` belongs to `person_id` and deletes the row from `Address`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Address deleted"
    }
    ```

- **Status Codes:**
    - `200`: Address deleted
    - `401`: Unauthorized
    - `404`: Address not found
    - `500`: Internal Server Error

---

### `GET /accounts/me/earchive`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Fetches the 0..1 `eArchive` record for `person_id` (`tc_no` is decrypted via SQL Server Always Encrypted).

- **Success Response (`200`):**

    ```json
    {
        "earchive": {
            "earchive_id": 1,
            "person_id": 1,
            "customer_type": "Individual",
            "company_title": null,
            "tc_no": "12345678901",
            "tax_office": null,
            "tax_number": null
        }
    }
    ```

- **Status Codes:**
    - `200`: Billing profile retrieved (returns `null` if not configured yet)
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `PUT /accounts/me/earchive`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `customer_type`: `string` (`"Individual"` | `"Company"`, required)
    - `tc_no`: `string | null` (`CHAR(11)`, required if `Individual`, must be `null` if `Company`)
    - `company_title`: `string | null` (`NVARCHAR(255)`, required if `Company`, must be `null` if `Individual`)
    - `tax_office`: `string | null` (`NVARCHAR(100)`, required if `Company`, must be `null` if `Individual`)
    - `tax_number`: `string | null` (`VARCHAR(10)`, required if `Company`, must be `null` if `Individual`)

- **Database Side Effects & Validation Flow:**
    1. Enforces conditional `Individual` vs. `Company` nullability rules.
    2. Upserts the single `eArchive` row for `person_id` (`UNIQUE (person_id)`). `tc_no` is encrypted in transit and at rest via Always Encrypted (AES-256).

- **Success Response (`200`):**

    ```json
    {
        "earchive": {
            "earchive_id": 1,
            "person_id": 1,
            "customer_type": "Company",
            "company_title": "Acme Teknoloji A.S.",
            "tc_no": null,
            "tax_office": "Maslak",
            "tax_number": "1234567890"
        }
    }
    ```

- **Status Codes:**
    - `200`: Billing profile saved
    - `401`: Unauthorized
    - `409`: Conditional field validation failed (`Individual` vs `Company`)
    - `500`: Internal Server Error

---

### `POST /accounts/me/verifications`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `type`: `string` (`"Phone"` | `"Email"`, required)
    - `target_value`: `string` (`VARCHAR(255)`, required — e.g., `"new@example.com"` or `"+905551234567"`)

- **Database Side Effects & Validation Flow:**
    1. Generates a one-time verification code, hashes it into `Verification.code_hash`, and inserts a `Verification` row (`attempt_count = 0`, `expires_at = DATEADD(MINUTE, 10, SYSUTCDATETIME())`, `verified_at = NULL`).
    2. Dispatches the OTP code via SMS or email provider.

- **Success Response (`201`):**

    ```json
    {
        "verification_id": 10,
        "type": "Email",
        "target_value": "new@example.com",
        "expires_at": "2026-11-23T11:40:00Z"
    }
    ```

- **Status Codes:**
    - `201`: Verification code sent
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `POST /accounts/me/verifications/confirm`

- **Auth:** Optional Bearer Token (`Customer`, `Admin`). If supplied, the verification record must belong to the authenticated account. Without a token, this endpoint is restricted to the original registration pair.
- **Request Payload (`application/json`):**
    - `verification_id`: `integer` (`BIGINT`, required; the record whose `code` is being confirmed)
    - `code`: `string` (required, raw OTP code)
    - `registration_email_verification_id`: `integer` (`BIGINT`, required when no bearer token; the email verification ID returned by `POST /auth/register`)
    - `registration_phone_verification_id`: `integer` (`BIGINT`, required when no bearer token; the phone verification ID returned by `POST /auth/register`)

    For unauthenticated registration confirmation, send both registration IDs with each confirmation request. The email and phone records must be the initial records for the same active, pending customer account, and `verification_id` must equal one of the pair. Confirm the other contact in a separate request using its own code. Authenticated requests need only `verification_id` and `code`.

- **Database Side Effects & Validation Flow:**
    1. With a bearer token, fetch `Verification` by `verification_id` and the authenticated `person_id`. Without a token, validate both supplied IDs as the first email and phone verification records matching one active customer's current email and primary phone; reject mixed-account, non-registration, or completed pairs.
    2. Check `verified_at IS NULL`, `expires_at > SYSUTCDATETIME()`, and `attempt_count < 5`. Compare the submitted code hash against `code_hash`; on mismatch, increment `attempt_count` and return `403`.
    3. On match, set `verified_at = SYSUTCDATETIME()` (subject to filtered unique index `WHERE verified_at IS NOT NULL` per `(person_id, type, target_value)`).

- **Success Response (`200`):**

    ```json
    {
        "verification_id": 10,
        "type": "Email",
        "target_value": "new@example.com",
        "verified_at": "2026-11-23T11:32:00Z"
    }
    ```

- **Status Codes:**
    - `200`: Target verified successfully
    - `401`: Unauthorized
    - `409`: Verification expired or max attempts exceeded
    - `403`: Invalid verification code
    - `404`: Verification record not found
    - `500`: Internal Server Error

---

### `GET /accounts` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Query Parameters:** `role` (`Customer` | `Admin`), `status` (`Active` | `Inactive` | `Deleted`), `search` (matches `username`, `email`, `first_name`, `last_name`), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Queries `Person` with optional filters and pagination (excluding `password_hash`).

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "person_id": 1,
                "role": "Customer",
                "username": "ertan",
                "first_name": "Ertan",
                "middle_name": null,
                "last_name": "Yilmaz",
                "email": "ertan@example.com",
                "status": "Active",
                "created_at": "2026-11-23T11:18:00Z",
                "updated_at": null
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Accounts listed
    - `401`: Unauthorized
    - `403`: Forbidden (Admin role required)
    - `500`: Internal Server Error

---

### `PATCH /accounts/{person_id}/status` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `person_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - `status`: `string` (`"Active"` | `"Inactive"` | `"Deleted"`, required)

- **Database Side Effects & Validation Flow:**
    1. Updates `Person.status` and `updated_at = SYSUTCDATETIME()`.
    2. If new status is `'Inactive'` or `'Deleted'`, revokes all active `Token`s for `person_id`.

- **Success Response (`200`):**

    ```json
    {
        "person_id": 1,
        "status": "Inactive",
        "updated_at": "2026-11-23T12:15:00Z"
    }
    ```

- **Status Codes:**
    - `200`: Account status updated
    - `401`: Unauthorized
    - `403`: Forbidden (Admin role required)
    - `404`: User not found
    - `500`: Internal Server Error

---

## 4. Catalog (`/categories`, `/products`)

### `GET /categories`

- **Auth:** Public (No token required)
- **Query Parameters:** `include_inactive` (`boolean`, default `false` — `Admin` only if `true`), `parent_id` (`BIGINT | null`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Queries `Category` rows (`WHERE is_active = 1` for public requests) and builds the hierarchical category tree via `parent_id`.

- **Success Response (`200`):**

    ```json
    {
        "categories": [
            {
                "category_id": 1,
                "parent_id": null,
                "name": "Electronics",
                "slug": "electronics",
                "description": "Devices and accessories",
                "is_active": true,
                "children": [
                    {
                        "category_id": 2,
                        "parent_id": 1,
                        "name": "Headphones",
                        "slug": "headphones",
                        "description": null,
                        "is_active": true,
                        "children": []
                    }
                ]
            }
        ]
    }
    ```

- **Status Codes:**
    - `200`: Categories retrieved
    - `500`: Internal Server Error

---

### `POST /categories` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Request Payload (`application/json`):**
    - `parent_id`: `integer | null` (`BIGINT`, optional, `null` for root category)
    - `name`: `string` (`NVARCHAR(150)`, required)
    - `slug`: `string` (`VARCHAR(180)`, required, unique)
    - `description`: `string | null` (`NVARCHAR(MAX)`, optional)
    - `is_active`: `boolean` (optional, defaults to `true`)

- **Database Side Effects & Validation Flow:**
    1. Verifies `slug` is unique and `parent_id` (if provided) exists in `Category`.
    2. Inserts row into `Category`.

- **Success Response (`201`):**

    ```json
    {
        "category": {
            "category_id": 2,
            "parent_id": 1,
            "name": "Headphones",
            "slug": "headphones",
            "description": null,
            "is_active": true,
            "created_at": "2026-11-23T12:20:00Z",
            "updated_at": null
        }
    }
    ```

- **Status Codes:**
    - `201`: Category created
    - `401`: Unauthorized
    - `409`: Duplicate `slug`
    - `403`: Forbidden (Admin role required)
    - `404`: Parent category not found
    - `500`: Internal Server Error

---

### `PATCH /categories/{category_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `category_id` (`BIGINT`)
- **Request Payload (`application/json`):** (all fields optional)
    - `parent_id`, `name`, `slug`, `description`, `is_active`

- **Database Side Effects & Validation Flow:**
    1. Enforces `parent_id != category_id` and prevents circular parent chains.
    2. Updates `Category` and sets `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "category": {
            "category_id": 2,
            "parent_id": 1,
            "name": "Wireless Headphones",
            "slug": "wireless-headphones",
            "description": "Bluetooth & ANC headphones",
            "is_active": true,
            "created_at": "2026-11-23T12:20:00Z",
            "updated_at": "2026-11-23T12:25:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Category updated
    - `401`: Unauthorized
    - `409`: Duplicate `slug` or self-parenting cycle
    - `403`: Forbidden (Admin role required)
    - `404`: Category not found
    - `500`: Internal Server Error

---

### `DELETE /categories/{category_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `category_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Deletes `Category` row. Rejected by `ON DELETE NO ACTION` if child categories or `Product`s still reference `category_id`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Category deleted"
    }
    ```

- **Status Codes:**
    - `200`: Category deleted
    - `401`: Unauthorized
    - `409`: Category has subcategories or products attached
    - `403`: Forbidden (Admin role required)
    - `404`: Category not found
    - `500`: Internal Server Error

---

### `GET /products`

- **Auth:** Public (No token required)
- **Query Parameters:** `category_id` (`BIGINT`), `search` (matches `Product.name` / `ProductVariant.sku`), `min_price`, `max_price`, `in_stock` (`boolean`), `include_inactive` (`boolean`, Admin only), `sort` (`newest` | `price_asc` | `price_desc`), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. By default, queries active `Product`s and active variants with their primary image. Admin callers may set `include_inactive=true` to include inactive products and variants for catalog management; this option returns `403` to non-admin callers.

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "product_id": 10,
                "category_id": 2,
                "name": "Studio Pro ANC Headphones",
                "slug": "studio-pro-anc-headphones",
                "is_active": true,
                "starting_price": 4499.0,
                "base_price": 4999.0,
                "primary_image_url": "https://cdn.example.com/products/10/main.jpg",
                "created_at": "2026-11-23T12:30:00Z"
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Products retrieved
    - `500`: Internal Server Error

---

### `GET /products/{product_id}`

- **Auth:** Public (No token required)
- **Path Parameters:** `product_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Fetches `Product` details, all active `ProductVariant`s, ordered `ProductImage`s (`ORDER BY display_order ASC`), and aggregated review summary (`average_rating`, `review_count` from `Approved` `Comment`s across all variants of `product_id`).

- **Success Response (`200`):**

    ```json
    {
        "product": {
            "product_id": 10,
            "category_id": 2,
            "name": "Studio Pro ANC Headphones",
            "slug": "studio-pro-anc-headphones",
            "description": "Over-ear wireless noise-cancelling headphones.",
            "is_active": true,
            "average_rating": 4.8,
            "review_count": 24,
            "created_at": "2026-11-23T12:30:00Z",
            "updated_at": null
        },
        "variants": [
            {
                "variant_id": 101,
                "product_id": 10,
                "color": "Matte Black",
                "size": null,
                "base_price": 4999.0,
                "discount_price": 4499.0,
                "kdv_rate": 20.0,
                "sku": "SP-ANC-BLK",
                "stock": 15,
                "is_active": true
            }
        ],
        "images": [
            {
                "image_id": 501,
                "product_id": 10,
                "variant_id": null,
                "image_url": "https://cdn.example.com/products/10/main.jpg",
                "alt_text": "Studio Pro Front View",
                "display_order": 0,
                "is_primary": true
            }
        ]
    }
    ```

- **Status Codes:**
    - `200`: Product details retrieved
    - `404`: Product not found or inactive
    - `500`: Internal Server Error

---

### `POST /products` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Request Payload (`application/json`):**
    - `category_id`: `integer` (`BIGINT`, required)
    - `name`: `string` (`NVARCHAR(255)`, required)
    - `slug`: `string` (`VARCHAR(255)`, required, unique)
    - `description`: `string | null` (`NVARCHAR(MAX)`, optional)
    - `is_active`: `boolean` (optional, defaults to `true`)
    - `variants`: `array` (required, minimum 1 item — enforces `Product ||--|{ ProductVariant` cardinality):
        - `color`: `string | null` (`NVARCHAR(50)`)
        - `size`: `string | null` (`NVARCHAR(50)`)
        - `base_price`: `decimal` (`DECIMAL(12,2)`, `> 0`, KDV-inclusive)
        - `discount_price`: `decimal | null` (`DECIMAL(12,2)`, `0 < discount_price < base_price`)
        - `kdv_rate`: `decimal` (`DECIMAL(5,2)`, `>= 0`)
        - `sku`: `string` (`VARCHAR(100)`, required, unique)
        - `stock`: `integer` (`INT`, `>= 0`)
        - `is_active`: `boolean` (defaults to `true`)

- **Database Side Effects & Validation Flow:**
    1. Inside an atomic transaction, inserts `Product` and all initial `ProductVariant` rows, validating `slug` uniqueness, `sku` uniqueness, and `(product_id, color, size)` uniqueness.

- **Success Response (`201`):**

    ```json
    {
        "product": {
            "product_id": 10,
            "category_id": 2,
            "name": "Studio Pro ANC Headphones",
            "slug": "studio-pro-anc-headphones",
            "description": "Over-ear wireless noise-cancelling headphones.",
            "is_active": true,
            "created_at": "2026-11-23T12:30:00Z",
            "updated_at": null
        },
        "variants": [
            {
                "variant_id": 101,
                "product_id": 10,
                "color": "Matte Black",
                "size": null,
                "base_price": 4999.0,
                "discount_price": 4499.0,
                "kdv_rate": 20.0,
                "sku": "SP-ANC-BLK",
                "stock": 15,
                "is_active": true
            }
        ]
    }
    ```

- **Status Codes:**
    - `201`: Product and initial variants created
    - `401`: Unauthorized
    - `409`: Duplicate `slug`, duplicate `sku`, or invalid price rules
    - `403`: Forbidden (Admin role required)
    - `404`: Category not found
    - `500`: Internal Server Error

---

### `PATCH /products/{product_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`)
- **Request Payload (`application/json`):** (all fields optional)
    - `category_id`, `name`, `slug`, `description`, `is_active`

- **Database Side Effects & Validation Flow:**
    1. Updates `Product` and sets `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "product": {
            "product_id": 10,
            "category_id": 2,
            "name": "Studio Pro ANC Headphones (2026 Edition)",
            "slug": "studio-pro-anc-headphones",
            "description": "Updated description.",
            "is_active": true,
            "created_at": "2026-11-23T12:30:00Z",
            "updated_at": "2026-11-23T12:40:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Product updated
    - `401`: Unauthorized
    - `409`: Duplicate `slug`
    - `403`: Forbidden (Admin role required)
    - `404`: Product or category not found
    - `500`: Internal Server Error

---

### `DELETE /products/{product_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Deletes `Product` (cascades to `ProductVariant`, `ProductImage`, `CartItem`, `WishlistItem`, `Comment`). Blocked if any variant is referenced by `OrderItem` (`ON DELETE NO ACTION` — deactivate via `is_active = false` instead).

- **Success Response (`200`):**

    ```json
    {
        "message": "Product deleted"
    }
    ```

- **Status Codes:**
    - `200`: Product deleted
    - `401`: Unauthorized
    - `409`: Product has historical orders and cannot be deleted
    - `403`: Forbidden (Admin role required)
    - `404`: Product not found
    - `500`: Internal Server Error

---

### `POST /products/{product_id}/variants` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - `color`: `string | null` (`NVARCHAR(50)`)
    - `size`: `string | null` (`NVARCHAR(50)`)
    - `base_price`: `decimal` (`DECIMAL(12,2)`, `> 0`)
    - `discount_price`: `decimal | null` (`DECIMAL(12,2)`, `0 < discount_price < base_price`)
    - `kdv_rate`: `decimal` (`DECIMAL(5,2)`, `>= 0`)
    - `sku`: `string` (`VARCHAR(100)`, required, unique)
    - `stock`: `integer` (`INT`, `>= 0`)
    - `is_active`: `boolean` (defaults to `true`)

- **Database Side Effects & Validation Flow:**
    1. Validates `(product_id, color, size)` and `sku` uniqueness and inserts into `ProductVariant`.

- **Success Response (`201`):**

    ```json
    {
        "variant": {
            "variant_id": 102,
            "product_id": 10,
            "color": "Silver",
            "size": null,
            "base_price": 4999.0,
            "discount_price": null,
            "kdv_rate": 20.0,
            "sku": "SP-ANC-SLV",
            "stock": 20,
            "is_active": true,
            "created_at": "2026-11-23T12:45:00Z",
            "updated_at": null
        }
    }
    ```

- **Status Codes:**
    - `201`: Variant created
    - `401`: Unauthorized
    - `409`: Duplicate `(product_id, color, size)` or `sku`, or invalid price
    - `403`: Forbidden (Admin role required)
    - `404`: Product not found
    - `500`: Internal Server Error

---

### `PATCH /products/{product_id}/variants/{variant_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`), `variant_id` (`BIGINT`)
- **Request Payload (`application/json`):** (all fields optional)
    - `color`, `size`, `base_price`, `discount_price`, `kdv_rate`, `sku`, `stock`, `is_active`

- **Database Side Effects & Validation Flow:**
    1. Verifies `variant_id` belongs to `product_id`, enforces `0 < discount_price < base_price`, updates `ProductVariant`, and sets `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "variant": {
            "variant_id": 102,
            "product_id": 10,
            "color": "Silver",
            "size": null,
            "base_price": 4999.0,
            "discount_price": 4299.0,
            "kdv_rate": 20.0,
            "sku": "SP-ANC-SLV",
            "stock": 25,
            "is_active": true,
            "created_at": "2026-11-23T12:45:00Z",
            "updated_at": "2026-11-23T12:50:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Variant updated
    - `401`: Unauthorized
    - `409`: Constraint or uniqueness violation
    - `403`: Forbidden (Admin role required)
    - `404`: Product or variant not found
    - `500`: Internal Server Error

---

### `DELETE /products/{product_id}/variants/{variant_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`), `variant_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Ensures the product still has at least 1 other variant (`Product ||--|{ ProductVariant`) and no `OrderItem` references `variant_id`.
    2. Deletes `ProductVariant` (cascades to `CartItem`, `WishlistItem`, `Comment`).

- **Success Response (`200`):**

    ```json
    {
        "message": "Variant deleted"
    }
    ```

- **Status Codes:**
    - `200`: Variant deleted
    - `401`: Unauthorized
    - `409`: Cannot delete the last variant of a product or a variant with existing orders
    - `403`: Forbidden (Admin role required)
    - `404`: Variant not found
    - `500`: Internal Server Error

---

### `POST /products/{product_id}/images` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - `variant_id`: `integer | null` (`BIGINT`, optional — must belong to `product_id` via composite FK `(product_id, variant_id)`)
    - `image_url`: `string` (`VARCHAR(500)`, required)
    - `alt_text`: `string | null` (`NVARCHAR(255)`, optional)
    - `display_order`: `integer` (`INT`, `>= 0`, defaults to `0`)
    - `is_primary`: `boolean` (defaults to `false`)

- **Database Side Effects & Validation Flow:**
    1. Inside a transaction, if `is_primary = true`, clears existing `is_primary = 1` for the same scope (`variant_id IS NULL` for product-level primary, or `variant_id = @vid` for variant-level primary), then inserts into `ProductImage`.

- **Success Response (`201`):**

    ```json
    {
        "image": {
            "image_id": 502,
            "product_id": 10,
            "variant_id": 101,
            "image_url": "https://cdn.example.com/products/10/black-side.jpg",
            "alt_text": "Matte Black Side Angle",
            "display_order": 1,
            "is_primary": true,
            "created_at": "2026-11-23T12:55:00Z"
        }
    }
    ```

- **Status Codes:**
    - `201`: Image added
    - `401`: Unauthorized
    - `409`: `variant_id` does not belong to `product_id`
    - `403`: Forbidden (Admin role required)
    - `404`: Product not found
    - `500`: Internal Server Error

---

### `DELETE /products/{product_id}/images/{image_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `product_id` (`BIGINT`), `image_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Verifies `image_id` belongs to `product_id` and deletes the row from `ProductImage`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Image deleted"
    }
    ```

- **Status Codes:**
    - `200`: Image deleted
    - `401`: Unauthorized
    - `403`: Forbidden (Admin role required)
    - `404`: Image not found
    - `500`: Internal Server Error

---

## 5. Shopping (`/cart`, `/wishlist`)

### `GET /cart`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Fetches the user's `Cart` and joins `CartItem` with live `ProductVariant`, `Product`, and primary `ProductImage` data (evaluating current `base_price`, `discount_price`, `kdv_rate`, `stock`, and `is_active` live per the Dynamic Pricing & Stock Rule).

- **Success Response (`200`):**

    ```json
    {
        "cart_id": 1,
        "items": [
            {
                "cart_item_id": 15,
                "variant_id": 101,
                "product_id": 10,
                "product_name": "Studio Pro ANC Headphones",
                "color": "Matte Black",
                "size": null,
                "sku": "SP-ANC-BLK",
                "quantity": 2,
                "base_unit_price": 4999.0,
                "effective_unit_price": 4499.0,
                "kdv_rate": 20.0,
                "line_total": 8998.0,
                "available_stock": 15,
                "is_available": true
            }
        ],
        "summary": {
            "subtotal": 9998.0,
            "variant_discount": 1000.0,
            "items_total": 8998.0
        }
    }
    ```

- **Status Codes:**
    - `200`: Cart retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `POST /cart/items`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `variant_id`: `integer` (`BIGINT`, required)
    - `quantity`: `integer` (`INT`, `>= 1`, required)

- **Database Side Effects & Validation Flow:**
    1. Checks that `ProductVariant` and parent `Product` have `is_active = 1` and `ProductVariant.stock >= desired_total_quantity`.
    2. If `(cart_id, variant_id)` already exists in `CartItem`, increments `quantity` and sets `updated_at = SYSUTCDATETIME()`; otherwise inserts a new `CartItem` row.

- **Success Response (`201`):**

    ```json
    {
        "cart_item": {
            "cart_item_id": 15,
            "cart_id": 1,
            "variant_id": 101,
            "quantity": 2,
            "added_at": "2026-11-23T13:00:00Z",
            "updated_at": "2026-11-23T13:05:00Z"
        }
    }
    ```

- **Status Codes:**
    - `201`: Item added or quantity incremented in cart
    - `401`: Unauthorized
    - `409`: Variant inactive or insufficient stock
    - `404`: Variant not found
    - `500`: Internal Server Error

---

### `PATCH /cart/items/{cart_item_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `cart_item_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - `quantity`: `integer` (`INT`, `>= 1`, required)

- **Database Side Effects & Validation Flow:**
    1. Verifies `cart_item_id` belongs to the user's `Cart` and checks `quantity <= ProductVariant.stock`.
    2. Updates `CartItem.quantity` and `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "cart_item": {
            "cart_item_id": 15,
            "cart_id": 1,
            "variant_id": 101,
            "quantity": 3,
            "added_at": "2026-11-23T13:00:00Z",
            "updated_at": "2026-11-23T13:08:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Cart item updated
    - `401`: Unauthorized
    - `409`: Insufficient stock
    - `404`: Cart item not found
    - `500`: Internal Server Error

---

### `DELETE /cart/items/{cart_item_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `cart_item_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Deletes `cart_item_id` from `CartItem` after verifying ownership via `Cart.person_id`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Item removed from cart"
    }
    ```

- **Status Codes:**
    - `200`: Item removed
    - `401`: Unauthorized
    - `404`: Cart item not found
    - `500`: Internal Server Error

---

### `GET /wishlist`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Fetches the user's 1:1 `Wishlist` and joins `WishlistItem` with `ProductVariant`, `Product`, and primary `ProductImage`.

- **Success Response (`200`):**

    ```json
    {
        "wishlist_id": 1,
        "items": [
            {
                "wishlist_item_id": 7,
                "variant_id": 102,
                "product_id": 10,
                "product_name": "Studio Pro ANC Headphones",
                "color": "Silver",
                "size": null,
                "base_price": 4999.0,
                "discount_price": 4299.0,
                "in_stock": true,
                "added_at": "2026-11-23T13:10:00Z"
            }
        ]
    }
    ```

- **Status Codes:**
    - `200`: Wishlist retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `POST /wishlist/items`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `variant_id`: `integer` (`BIGINT`, required)

- **Database Side Effects & Validation Flow:**
    1. Verifies `ProductVariant` exists and inserts `(wishlist_id, variant_id)` into `WishlistItem` (`UNIQUE (wishlist_id, variant_id)`).

- **Success Response (`201`):**

    ```json
    {
        "wishlist_item": {
            "wishlist_item_id": 7,
            "wishlist_id": 1,
            "variant_id": 102,
            "added_at": "2026-11-23T13:10:00Z"
        }
    }
    ```

- **Status Codes:**
    - `201`: Item added to wishlist
    - `401`: Unauthorized
    - `409`: Variant already exists in wishlist
    - `404`: Variant not found
    - `500`: Internal Server Error

---

### `DELETE /wishlist/items/{wishlist_item_id}`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Path Parameters:** `wishlist_item_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Deletes `wishlist_item_id` from `WishlistItem` after verifying ownership via `Wishlist.person_id`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Item removed from wishlist"
    }
    ```

- **Status Codes:**
    - `200`: Item removed
    - `401`: Unauthorized
    - `404`: Wishlist item not found
    - `500`: Internal Server Error

---

## 6. Promotions (`/coupons`)

### `POST /coupons/validate`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `code`: `string` (`VARCHAR(50)`, required — normalized to uppercase)

- **Database Side Effects & Validation Flow:**
    1. Evaluates the user's current `Cart` item total (before shipping) against `Coupon` rules: `is_active = 1`, `valid_from <= SYSUTCDATETIME() < valid_until`, `items_total >= min_order_amount`, global `CouponUsage` count `< usage_limit_total`, and user's `CouponUsage` count `< usage_limit_per_person`.
    2. Calculates preview discount (capped at `max_discount` if `Percentage`) without inserting a `CouponUsage` record. Previewing does not emit `coupon_apply`; that event is recorded only after checkout successfully redeems the coupon.

- **Success Response (`200`):**

    ```json
    {
        "valid": true,
        "code": "WELCOME20",
        "discount_type": "Percentage",
        "discount_value": 20.0,
        "estimated_discount": 1000.0,
        "final_items_total": 7998.0
    }
    ```

- **Status Codes:**
    - `200`: Coupon is valid for the current cart
    - `401`: Unauthorized
    - `409`: Coupon expired, minimum order amount not met, or usage limit reached
    - `404`: Coupon code not found
    - `500`: Internal Server Error

---

### `GET /coupons` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Query Parameters:** `is_active` (`boolean`), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Queries `Coupon` rows with pagination and total redemption count from `CouponUsage`.

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "coupon_id": 1,
                "code": "WELCOME20",
                "name": "Welcome 20% Off",
                "description": "20% discount capped at 1000 TRY",
                "discount_type": "Percentage",
                "discount_value": 20.0,
                "max_discount": 1000.0,
                "min_order_amount": 500.0,
                "usage_limit_total": 500,
                "usage_limit_per_person": 1,
                "valid_from": "2026-11-01T00:00:00Z",
                "valid_until": "2026-12-31T23:59:59Z",
                "is_active": true,
                "times_used": 42
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Coupons retrieved
    - `401`: Unauthorized
    - `403`: Forbidden (Admin role required)
    - `500`: Internal Server Error

---

### `POST /coupons` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Request Payload (`application/json`):**
    - `code`: `string` (`VARCHAR(50)`, required, stored uppercase, unique)
    - `name`: `string` (`NVARCHAR(150)`, required)
    - `description`: `string | null` (`NVARCHAR(MAX)`, optional)
    - `discount_type`: `string` (`"Percentage"` | `"Fixed Amount"`, required)
    - `discount_value`: `decimal` (`DECIMAL(12,2)`, `> 0`; `<= 100` if `Percentage`)
    - `max_discount`: `decimal | null` (`DECIMAL(12,2)`, `> 0` when not null)
    - `min_order_amount`: `decimal` (`DECIMAL(12,2)`, `>= 0`, defaults to `0`)
    - `usage_limit_total`: `integer | null` (`INT`, `>= 1` when not null)
    - `usage_limit_per_person`: `integer` (`INT`, `>= 1`, defaults to `1`)
    - `valid_from`: `datetime` (required)
    - `valid_until`: `datetime` (required, must be `> valid_from`)
    - `is_active`: `boolean` (defaults to `true`)

- **Database Side Effects & Validation Flow:**
    1. Validates coupon constraints and inserts into `Coupon`.

- **Success Response (`201`):**

    ```json
    {
        "coupon": {
            "coupon_id": 1,
            "code": "WELCOME20",
            "name": "Welcome 20% Off",
            "description": "20% discount capped at 1000 TRY",
            "discount_type": "Percentage",
            "discount_value": 20.0,
            "max_discount": 1000.0,
            "min_order_amount": 500.0,
            "usage_limit_total": 500,
            "usage_limit_per_person": 1,
            "valid_from": "2026-11-01T00:00:00Z",
            "valid_until": "2026-12-31T23:59:59Z",
            "is_active": true,
            "created_at": "2026-11-23T13:15:00Z",
            "updated_at": null
        }
    }
    ```

- **Status Codes:**
    - `201`: Coupon created
    - `401`: Unauthorized
    - `409`: Duplicate `code` or invalid discount/date bounds
    - `403`: Forbidden (Admin role required)
    - `500`: Internal Server Error

---

### `PATCH /coupons/{coupon_id}` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `coupon_id` (`BIGINT`)
- **Request Payload (`application/json`):** (all fields optional)
    - `code` (rejected by UPDATE trigger if any `CouponUsage` exists), `name`, `description`, `discount_type`, `discount_value`, `max_discount`, `min_order_amount`, `usage_limit_total`, `usage_limit_per_person`, `valid_from`, `valid_until`, `is_active`

- **Database Side Effects & Validation Flow:**
    1. Updates `Coupon` and sets `updated_at = SYSUTCDATETIME()`. If `code` is modified after redemption, the database trigger blocks the update.

- **Success Response (`200`):**

    ```json
    {
        "coupon": {
            "coupon_id": 1,
            "code": "WELCOME20",
            "name": "Welcome 20% Off (Extended)",
            "description": "20% discount capped at 1000 TRY",
            "discount_type": "Percentage",
            "discount_value": 20.0,
            "max_discount": 1000.0,
            "min_order_amount": 500.0,
            "usage_limit_total": 1000,
            "usage_limit_per_person": 1,
            "valid_from": "2026-11-01T00:00:00Z",
            "valid_until": "2027-01-31T23:59:59Z",
            "is_active": true,
            "created_at": "2026-11-23T13:15:00Z",
            "updated_at": "2026-11-23T13:20:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Coupon updated
    - `401`: Unauthorized
    - `409`: `code` is immutable after first usage or invalid constraints
    - `403`: Forbidden (Admin role required)
    - `404`: Coupon not found
    - `500`: Internal Server Error

---

## 7. Orders (`/orders`)

### `POST /orders/checkout`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `shipping_address_id`: `integer` (`BIGINT`, required — must belong to `person_id`)
    - `coupon_code`: `string | null` (`VARCHAR(50)`, optional)

- **Database Side Effects & Validation Flow (Single Atomic Transaction):**
    1. Loads `CartItem`s for `person_id`; fails with `409` if cart is empty.
    2. Loads `shipping_address_id` and the user's `eArchive` profile to serialize immutable JSON strings for `shipping_address_snapshot` and `billing_snapshot` (fails with `409` if `eArchive` billing profile is missing). `tc_no` is excluded from the JSON and copied to `[Order].billing_tc_no`, whose destination column uses the same SQL Server Always Encrypted settings as `eArchive.tc_no`; the ODBC driver encrypts the bound value.
    3. For each item, atomically decrements stock: `UPDATE ProductVariant SET stock = stock - @qty WHERE variant_id = @id AND is_active = 1 AND stock >= @qty`. If `@@ROWCOUNT = 0`, rolls back and returns `409` (out of stock).
    4. If `coupon_code` is provided, locks the `Coupon` row (`WITH (UPDLOCK, HOLDLOCK)`), verifies validity and usage limits (`usage_limit_total`, `usage_limit_per_person`), and allocates `coupon_discount` proportionally across `OrderItem`s (assigning rounding remainder to the largest item).
    5. Computes `subtotal`, `total_discount`, `total_kdv` (extracted from KDV-inclusive net item totals), `shipping_cost`, and `total_price`.
    6. Inserts `[Order]` (`status = 'Pending'`, unique `order_number`), `OrderItem`s (with product/SKU/color/size/price snapshots), and `CouponUsage` (if coupon applied).
    7. Deletes all `CartItem` rows from the user's `Cart`.

    `billing_snapshot` intentionally excludes `tc_no`; that value is stored separately in the Always Encrypted `[Order].billing_tc_no` column and is not part of the API response.

- **Success Response (`201`):**

    ```json
    {
        "order": {
            "order_id": 1001,
            "person_id": 1,
            "order_number": "ORD-20261123-001001",
            "status": "Pending",
            "subtotal": 9998.0,
            "total_discount": 2000.0,
            "total_kdv": 1333.0,
            "shipping_cost": 0.0,
            "total_price": 7998.0,
            "created_at": "2026-11-23T13:30:00Z"
        },
        "items": [
            {
                "order_item_id": 2001,
                "variant_id": 101,
                "product_name_snapshot": "Studio Pro ANC Headphones",
                "sku_snapshot": "SP-ANC-BLK",
                "color_snapshot": "Matte Black",
                "size_snapshot": null,
                "quantity": 2,
                "base_unit_price": 4999.0,
                "unit_price": 4499.0,
                "coupon_discount": 1000.0,
                "kdv_rate": 20.0,
                "total_kdv": 1333.0,
                "total_price": 7998.0
            }
        ]
    }
    ```

- **Status Codes:**
    - `201`: Order placed (`Pending` payment)
    - `401`: Unauthorized
    - `409`: Empty cart, missing `eArchive` profile, insufficient stock, or invalid coupon
    - `404`: Shipping address not found
    - `500`: Internal Server Error

---

### `GET /orders`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Query Parameters:** `status` (`Pending` | `Paid` | `Preparing` | `Shipped` | `Delivered` | `Cancelled` | `Returned` | `Refunded`), `person_id` (`Admin` only), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. `Customer` queries are automatically scoped to `WHERE person_id = @current_person_id ORDER BY created_at DESC`. `Admin` queries can list all orders or filter by `person_id` and `status`.

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "order_id": 1001,
                "person_id": 1,
                "order_number": "ORD-20261123-001001",
                "status": "Paid",
                "subtotal": 9998.0,
                "total_discount": 2000.0,
                "total_kdv": 1333.0,
                "shipping_cost": 0.0,
                "total_price": 7998.0,
                "created_at": "2026-11-23T13:30:00Z",
                "updated_at": "2026-11-23T13:31:00Z"
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Orders retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `GET /orders/{order_id}`

- **Auth:** Bearer Token (`Customer` owner or `Admin`)
- **Path Parameters:** `order_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Fetches `[Order]` (verifying `order.person_id == current_user.person_id` unless `Admin`), along with `OrderItem`s, `CouponUsage`, `Payment`s, and `Shipment`s (with `ShipmentItem`s).

- **Success Response (`200`):**

    ```json
    {
        "order": {
            "order_id": 1001,
            "person_id": 1,
            "order_number": "ORD-20261123-001001",
            "status": "Delivered",
            "subtotal": 9998.0,
            "total_discount": 2000.0,
            "total_kdv": 1333.0,
            "shipping_cost": 0.0,
            "total_price": 7998.0,
            "shipping_address_snapshot": "{...}",
            "billing_snapshot": "{...}",
            "created_at": "2026-11-23T13:30:00Z",
            "updated_at": "2026-11-25T16:00:00Z"
        },
        "items": [],
        "coupon_usage": {
            "coupon_usage_id": 50,
            "coupon_id": 1,
            "discount_applied": 1000.0,
            "used_at": "2026-11-23T13:30:00Z"
        },
        "payments": [],
        "shipments": []
    }
    ```

- **Status Codes:**
    - `200`: Order detail retrieved
    - `401`: Unauthorized
    - `403`: Forbidden (order belongs to another user)
    - `404`: Order not found
    - `500`: Internal Server Error

---

### `POST /orders/{order_id}/cancel`

- **Auth:** Bearer Token (`Customer` owner or `Admin`)
- **Path Parameters:** `order_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Verifies ownership and requires `[Order].status == 'Pending'`. Paid or preparing orders cannot be cancelled through this endpoint, avoiding cancellation without refunding a successful charge.
    2. Inside a single atomic transaction:
        - Restores stock on `ProductVariant` (`stock = stock + OrderItem.quantity`) for all items in the order.
        - Updates `[Order].status = 'Cancelled'` and `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "order_id": 1001,
        "status": "Cancelled",
        "updated_at": "2026-11-23T14:00:00Z"
    }
    ```

- **Status Codes:**
    - `200`: Pending order cancelled and stock restored
    - `401`: Unauthorized
    - `409`: Order is not pending and cannot be cancelled
    - `403`: Forbidden
    - `404`: Order not found
    - `500`: Internal Server Error

---

### `PATCH /orders/{order_id}/status` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `order_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - `status`: `string` (`"Pending"` | `"Paid"` | `"Preparing"` | `"Shipped"` | `"Delivered"` | `"Cancelled"` | `"Returned"` | `"Refunded"`, required)

- **Database Side Effects & Validation Flow:**
    1. Validates state transition and updates `[Order].status` and `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "order_id": 1001,
        "status": "Preparing",
        "updated_at": "2026-11-23T14:10:00Z"
    }
    ```

- **Status Codes:**
    - `200`: Order status updated
    - `401`: Unauthorized
    - `403`: Forbidden (Admin role required)
    - `404`: Order not found
    - `500`: Internal Server Error

---

## 8. Payments (`/payments`)

### `POST /payments`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `order_id`: `integer` (`BIGINT`, required)
    - `method`: `string` (`"Credit Card"` | `"Bank Transfer"` | `"Debit Card"`, required)
    - `installment_count`: `integer` (`INT`, `>= 1` for `"Credit Card"`; must be `1` for `"Debit Card"` and `"Bank Transfer"`)

- **Database Side Effects & Validation Flow:**
    1. Verifies `[Order]` belongs to `person_id`, `[Order].status == 'Pending'`, and no pending or successful `Charge` payment already exists for `order_id`.
    2. Inserts a `Payment` row (`type = 'Charge'`, `parent_payment_id = NULL`, `status = 'Pending'`, `amount = [Order].total_price`).
    3. Initializes checkout session with the payment gateway and returns gateway redirect/token info.

- **Success Response (`201`):**

    ```json
    {
        "payment": {
            "payment_id": 3001,
            "order_id": 1001,
            "parent_payment_id": null,
            "provider_txn_id": null,
            "type": "Charge",
            "method": "Credit Card",
            "status": "Pending",
            "amount": 7998.0,
            "installment_count": 3,
            "created_at": "2026-11-23T13:30:30Z"
        },
        "gateway_redirect_url": "https://pay.provider.example.com/checkout/abc123"
    }
    ```

- **Status Codes:**
    - `201`: Payment attempt initialized
    - `401`: Unauthorized
    - `409`: Order is not in `Pending` status or invalid `installment_count` for method
    - `403`: Forbidden
    - `404`: Order not found
    - `500`: Internal Server Error

---

### `POST /payments/webhook`

- **Auth:** Public (Verified via payment provider HMAC signature header)
- **Request Payload (`application/json`):**
    - `payment_id`: `integer` (`BIGINT`, required)
    - `provider_txn_id`: `string` (`VARCHAR(255)`, required, unique when not null)
    - `status`: `string` (`"Succeeded"` | `"Failed"`, required)
    - `failure_reason`: `string | null` (`NVARCHAR(255)`, optional)

- **Database Side Effects & Validation Flow:**
    1. Inside an atomic main-database transaction:
        - Updates `Payment` (`provider_txn_id`, `status`, `failure_reason`, `paid_at = SYSUTCDATETIME()` if `Succeeded`, `updated_at = SYSUTCDATETIME()`).
        - If `status == 'Succeeded'`, updates `[Order].status = 'Paid'` and `updated_at = SYSUTCDATETIME()`.
    2. Best-effort telemetry records `payment_succeeded` or `payment_failed` against the session that recorded `checkout_start`; telemetry failure does not undo the payment result.

- **Success Response (`200`):**

    ```json
    {
        "payment_id": 3001,
        "status": "Succeeded",
        "order_status": "Paid"
    }
    ```

- **Status Codes:**
    - `200`: Webhook processed
    - `409`: Duplicate `provider_txn_id` or invalid state transition
    - `403`: Invalid gateway signature
    - `404`: Payment not found
    - `500`: Internal Server Error

---

### `GET /payments`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Query Parameters:** `order_id` (`BIGINT`), `status` (`Pending` | `Succeeded` | `Failed` | `Refunded`), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. `Customer` queries join `Payment` with `[Order]` filtered by `WHERE [Order].person_id = @current_person_id`. `Admin` can list all payments.

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "payment_id": 3001,
                "order_id": 1001,
                "parent_payment_id": null,
                "provider_txn_id": "prov_987654321",
                "type": "Charge",
                "method": "Credit Card",
                "status": "Succeeded",
                "amount": 7998.0,
                "installment_count": 3,
                "failure_reason": null,
                "paid_at": "2026-11-23T13:31:00Z",
                "created_at": "2026-11-23T13:30:30Z"
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Payments retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `POST /payments/{payment_id}/refund` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `payment_id` (`BIGINT` — must be a `Charge` payment with `status = 'Succeeded'`)
- **Request Payload (`application/json`):**
    - `amount`: `decimal` (`DECIMAL(12,2)`, exactly equal to `parent Charge.amount`, required; partial refunds are not supported)

- **Database Side Effects & Validation Flow:**
    1. Verifies `payment_id` is a `Charge` with `status = 'Succeeded'`, the requested amount equals the full charge amount, and no existing `Refund` exists (`UNIQUE (parent_payment_id) WHERE parent_payment_id IS NOT NULL` enforces the 0..1 refund rule).
    2. Inside a single atomic transaction:
        - Calls payment gateway refund API and obtains `provider_txn_id`.
        - Inserts a new `Payment` row (`order_id = parent.order_id`, `parent_payment_id = payment_id`, `type = 'Refund'`, `method = parent.method`, `status = 'Succeeded'`, `amount = parent.amount`, `installment_count = 1`, `paid_at = SYSUTCDATETIME()`). Cross-table trigger validates `parent_payment_id` belongs to the same `order_id`.
        - Updates parent Charge `Payment.status = 'Refunded'` and `[Order].status = 'Refunded'`.

- **Success Response (`201`):**

    ```json
    {
        "refund_payment": {
            "payment_id": 3002,
            "order_id": 1001,
            "parent_payment_id": 3001,
            "provider_txn_id": "prov_ref_123456",
            "type": "Refund",
            "method": "Credit Card",
            "status": "Succeeded",
            "amount": 7998.0,
            "installment_count": 1,
            "paid_at": "2026-11-26T10:00:00Z",
            "created_at": "2026-11-26T10:00:00Z"
        }
    }
    ```

- **Status Codes:**
    - `201`: Refund processed
    - `401`: Unauthorized
    - `409`: Charge already refunded, charge is not succeeded, or requested amount is not the full charge amount
    - `403`: Forbidden (Admin role required)
    - `404`: Parent charge payment not found
    - `500`: Internal Server Error

---

## 9. Shipments (`/shipments`)

### `POST /shipments` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Request Payload (`application/json`):**
    - `order_id`: `integer` (`BIGINT`, required)
    - `type`: `string` (`"Outbound"` | `"Return"`, required)
    - `carrier`: `string` (`NVARCHAR(100)`, required)
    - `tracking_number`: `string | null` (`VARCHAR(100)`, optional, unique when not null)
    - `tracking_url`: `string | null` (`VARCHAR(500)`, optional)
    - `items`: `array` (required, minimum 1 item — enforces `Shipment ||--|{ ShipmentItem`):
        - `order_item_id`: `integer` (`BIGINT`, required)
        - `quantity`: `integer` (`INT`, `>= 1`, required — must equal `OrderItem.quantity` for `Outbound` shipments)

- **Database Side Effects & Validation Flow:**
    1. Enforces `UNIQUE (order_id, type)` (at most 1 `Outbound` and 1 `Return` shipment per `[Order]`).
    2. For `Outbound`, verifies `[Order].status` is `'Paid'` or `'Preparing'` and that every `OrderItem` of the order is included with `quantity == OrderItem.quantity`. For `Return`, verifies an `Outbound` shipment was already `Delivered` and `quantity <= outbound_quantity`.
    3. Inside an atomic transaction:
        - Inserts `Shipment` (`status = 'Preparing'`).
        - Inserts `ShipmentItem` rows (cross-table trigger verifies `shipment_id` and `order_item_id` belong to the same `[Order]`).
        - Updates `[Order].status = 'Preparing'` (for `Outbound`) and `updated_at = SYSUTCDATETIME()`.

- **Success Response (`201`):**

    ```json
    {
        "shipment": {
            "shipment_id": 4001,
            "order_id": 1001,
            "type": "Outbound",
            "carrier": "Yurtici Kargo",
            "tracking_number": "YK123456789TR",
            "tracking_url": "[https://www.yurticikargo.com/tr/online-servisler/gonderi-sorgula?code=YK123456789TR](https://www.yurticikargo.com/tr/online-servisler/gonderi-sorgula?code=YK123456789TR)",
            "status": "Preparing",
            "shipped_at": null,
            "delivered_at": null,
            "created_at": "2026-11-23T15:00:00Z"
        },
        "items": [
            {
                "shipment_item_id": 5001,
                "shipment_id": 4001,
                "order_item_id": 2001,
                "quantity": 2
            }
        ]
    }
    ```

- **Status Codes:**
    - `201`: Shipment created
    - `401`: Unauthorized
    - `409`: Duplicate `(order_id, type)` shipment, duplicate `tracking_number`, or item quantity mismatch
    - `403`: Forbidden (Admin role required)
    - `404`: Order or order item not found
    - `500`: Internal Server Error

---

### `POST /shipments/webhook`

- **Auth:** Public (Verified via carrier HMAC signature header, e.g., `X-Webhook-Signature`)
- **Request Payload (`application/json`):**
    - `tracking_number`: `string` (`VARCHAR(100)`, required — looks up `Shipment` via filtered unique index)
    - `status`: `string` (`"Shipped"` | `"In Transit"` | `"Delivered"` | `"Returned"`, required)
    - `occurred_at`: `datetime | null` (optional, ISO-8601 UTC event timestamp from carrier; defaults to `SYSUTCDATETIME()`)

- **Database Side Effects & Validation Flow:**
    1. Verifies the carrier HMAC signature header (`403` if invalid).
    2. Looks up `Shipment` by `tracking_number` (`404` if not found).
    3. **Idempotency check:** If `Shipment.status` already matches the incoming `status` or is already in a terminal state (`'Delivered'`, `'Returned'`, `'Cancelled'`), returns `200` immediately without modifying timestamps or re-running side effects.
    4. Inside an atomic transaction:
        - Updates `Shipment.status` and `updated_at = SYSUTCDATETIME()`.
        - Sets `shipped_at = COALESCE(occurred_at, SYSUTCDATETIME())` when transitioning to `'Shipped'`, and `delivered_at = COALESCE(occurred_at, SYSUTCDATETIME())` when transitioning to `'Delivered'` or `'Returned'`.
        - Synchronizes `[Order].status` in the same transaction (`Outbound` -> `'Shipped'` sets `[Order].status = 'Shipped'`; `Outbound` -> `'Delivered'` sets `[Order].status = 'Delivered'`, unlocking verified `Comment` submissions; `Return` -> `'Returned'` sets `[Order].status = 'Returned'`).

- **Success Response (`200`):**

    ```json
    {
        "shipment_id": 4001,
        "tracking_number": "YK123456789TR",
        "status": "Delivered",
        "order_status": "Delivered"
    }
    ```

- **Status Codes:**
    - `200`: Webhook processed (or already applied idempotently)
    - `409`: Invalid shipment status transition
    - `403`: Invalid carrier webhook signature
    - `404`: Shipment with `tracking_number` not found
    - `500`: Internal Server Error

---

### `GET /shipments`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Query Parameters:** `order_id` (`BIGINT`), `status` (`Preparing` | `Shipped` | `In Transit` | `Delivered` | `Returned` | `Cancelled`), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. `Customer` queries join `Shipment` with `[Order]` filtered by `WHERE [Order].person_id = @current_person_id`. `Admin` can list all shipments.

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "shipment_id": 4001,
                "order_id": 1001,
                "type": "Outbound",
                "carrier": "Yurtici Kargo",
                "tracking_number": "YK123456789TR",
                "tracking_url": "[https://www.yurticikargo.com/tr/online-servisler/gonderi-sorgula?code=YK123456789TR](https://www.yurticikargo.com/tr/online-servisler/gonderi-sorgula?code=YK123456789TR)",
                "status": "Shipped",
                "shipped_at": "2026-11-23T17:00:00Z",
                "delivered_at": null,
                "created_at": "2026-11-23T15:00:00Z"
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Shipments retrieved
    - `401`: Unauthorized
    - `500`: Internal Server Error

---

### `PATCH /shipments/{shipment_id}` (Admin Override)

- **Auth:** Bearer Token (`Admin` only)
- **Path Parameters:** `shipment_id` (`BIGINT`)
- **Request Payload (`application/json`):** (all fields optional — used for correcting tracking metadata, cancelling before dispatch, or manually overriding status if a carrier webhook is unavailable)
    - `carrier`: `string` (`NVARCHAR(100)`)
    - `tracking_number`: `string | null` (`VARCHAR(100)`)
    - `tracking_url`: `string | null` (`VARCHAR(500)`)
    - `status`: `string` (`"Preparing"` | `"Shipped"` | `"In Transit"` | `"Delivered"` | `"Returned"` | `"Cancelled"`)

- **Database Side Effects & Validation Flow:**
    1. Inside an atomic transaction:
        - Updates `Shipment` fields and sets `updated_at = SYSUTCDATETIME()`.
        - Automatically sets `shipped_at = SYSUTCDATETIME()` when `status` transitions to `'Shipped'`, and `delivered_at = SYSUTCDATETIME()` when `status` transitions to `'Delivered'` or `'Returned'`.
        - Synchronizes `[Order].status` in the same transaction (`Outbound` -> `'Shipped'` sets `[Order].status = 'Shipped'`; `Outbound` -> `'Delivered'` sets `[Order].status = 'Delivered'`; `Return` -> `'Returned'` sets `[Order].status = 'Returned'`).

- **Success Response (`200`):**

    ```json
    {
        "shipment": {
            "shipment_id": 4001,
            "order_id": 1001,
            "type": "Outbound",
            "carrier": "Yurtici Kargo",
            "tracking_number": "YK123456789TR",
            "tracking_url": "[https://www.yurticikargo.com/tr/online-servisler/gonderi-sorgula?code=YK123456789TR](https://www.yurticikargo.com/tr/online-servisler/gonderi-sorgula?code=YK123456789TR)",
            "status": "Delivered",
            "shipped_at": "2026-11-23T17:00:00Z",
            "delivered_at": "2026-11-25T16:00:00Z",
            "updated_at": "2026-11-25T16:00:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Shipment and order status updated
    - `401`: Unauthorized
    - `409`: Duplicate `tracking_number`
    - `403`: Forbidden (Admin role required)
    - `404`: Shipment not found
    - `500`: Internal Server Error

---

## 10. Reviews (`/comments`)

### `GET /comments`

- **Auth:** Public (No token required for `Approved` comments; `Admin` may filter by `Pending` or `Rejected`)
- **Query Parameters:** `product_id` (`BIGINT`), `variant_id` (`BIGINT`), `status` (`Approved` default for public; `Pending` | `Approved` | `Rejected` for `Admin`), `page`, `limit`
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Queries `Comment` joined with `Person` (author display name) and `ProductVariant` (color/size), filtered by `variant_id` or aggregated across all variants of `product_id` (`ProductVariant.product_id = @product_id`), ordered by `created_at DESC`.

- **Success Response (`200`):**

    ```json
    {
        "items": [
            {
                "comment_id": 7001,
                "person_id": 1,
                "author_name": "Ertan Y.",
                "variant_id": 101,
                "variant_color": "Matte Black",
                "variant_size": null,
                "verified_purchase": true,
                "rating": 5,
                "text": "Active noise cancellation works great on flights.",
                "status": "Approved",
                "created_at": "2026-11-26T09:00:00Z",
                "updated_at": null
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 20,
            "total_items": 1,
            "total_pages": 1
        }
    }
    ```

- **Status Codes:**
    - `200`: Comments retrieved
    - `500`: Internal Server Error

---

### `POST /comments`

- **Auth:** Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
    - `variant_id`: `integer` (`BIGINT`, required)
    - `order_item_id`: `integer | null` (`BIGINT`, optional — attaches a verified purchase badge)
    - `rating`: `integer` (`INT`, `1 <= rating <= 5`, required)
    - `text`: `string | null` (`NVARCHAR(MAX)`, optional — when not null, must contain non-whitespace text)

- **Database Side Effects & Validation Flow:**
    1. Enforces `UNIQUE (person_id, variant_id)` (one review per user per variant) and `UNIQUE (order_item_id) WHERE order_item_id IS NOT NULL`.
    2. When `order_item_id` is provided, the cross-table trigger verifies that `OrderItem.variant_id == variant_id`, `[Order].person_id == person_id`, and `[Order].status == 'Delivered'`.
    3. Inserts into `Comment` with `status = 'Pending'` for moderation.

- **Success Response (`201`):**

    ```json
    {
        "comment": {
            "comment_id": 7001,
            "person_id": 1,
            "variant_id": 101,
            "order_item_id": 2001,
            "rating": 5,
            "text": "Active noise cancellation works great on flights.",
            "status": "Pending",
            "created_at": "2026-11-26T09:00:00Z",
            "updated_at": null
        }
    }
    ```

- **Status Codes:**
    - `201`: Review submitted (`Pending` moderation)
    - `401`: Unauthorized
    - `409`: Duplicate review for this variant, `order_item_id` already reviewed, or order not `Delivered`
    - `404`: Variant or order item not found
    - `500`: Internal Server Error

---

### `PATCH /comments/{comment_id}`

- **Auth:** Bearer Token (`Customer` author or `Admin` moderator)
- **Path Parameters:** `comment_id` (`BIGINT`)
- **Request Payload (`application/json`):**
    - **Customer fields:** `rating` (`1 <= rating <= 5`), `text` (`string | null`)
    - **Admin fields:** `status` (`"Pending"` | `"Approved"` | `"Rejected"`)

- **Database Side Effects & Validation Flow:**
    1. If updated by the `Customer` author, updates `rating`/`text`, resets `status = 'Pending'` for re-moderation, and sets `updated_at = SYSUTCDATETIME()`.
    2. If updated by an `Admin`, updates moderation `status` and sets `updated_at = SYSUTCDATETIME()`.

- **Success Response (`200`):**

    ```json
    {
        "comment": {
            "comment_id": 7001,
            "person_id": 1,
            "variant_id": 101,
            "order_item_id": 2001,
            "rating": 5,
            "text": "Active noise cancellation works great on flights.",
            "status": "Approved",
            "created_at": "2026-11-26T09:00:00Z",
            "updated_at": "2026-11-26T09:15:00Z"
        }
    }
    ```

- **Status Codes:**
    - `200`: Comment updated
    - `401`: Unauthorized
    - `403`: Forbidden (not comment author or Admin)
    - `404`: Comment not found
    - `500`: Internal Server Error

---

### `DELETE /comments/{comment_id}`

- **Auth:** Bearer Token (`Customer` author or `Admin`)
- **Path Parameters:** `comment_id` (`BIGINT`)
- **Request Payload:** None

- **Database Side Effects & Validation Flow:**
    1. Verifies the caller is either the `Comment.person_id` author or an `Admin`, then deletes the row from `Comment`.

- **Success Response (`200`):**

    ```json
    {
        "message": "Comment deleted"
    }
    ```

- **Status Codes:**
    - `200`: Comment deleted
    - `401`: Unauthorized
    - `403`: Forbidden
    - `404`: Comment not found
    - `500`: Internal Server Error

---

## 11. Telemetry (`/telemetry`)

### `POST /telemetry/sessions`

- **Auth:** Public or Bearer Token (`Customer`, `Admin`)
- **Request Payload (`application/json`):**
- `visitor_token`: `string | null` (`UUID`, optional — persistent browser storage ID across visits)
- `device_type`: `string` (`"Desktop"` | `"Mobile"` | `"Tablet"` | `"Bot"` | `"Unknown"`, required)
- `landing_path`: `string` (`NVARCHAR(500)`, required — e.g., `"/products/studio-pro-anc-headphones"`)
- `referrer_url`: `string | null` (`NVARCHAR(1000)`, optional)
- **Database Side Effects & Validation Flow:**

1. If a valid `Authorization: Bearer <access_token>` header is present, resolves `person_id` from `Token`; otherwise sets `person_id = NULL`.
2. Captures client `ip_address` and `User-Agent` header.
3. Inserts a new row.

- **Success Response (`201`):**

```json
{
    "session": {
        "session_id": 9001,
        "session_token": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
        "person_id": null,
        "device_type": "Desktop",
        "landing_path": "/",
        "started_at": "2026-11-23T15:10:00Z"
    }
}
```

- **Status Codes:**
- `201`: Session started
- `409`: Invalid `device_type` or payload validation error
- `500`: Internal Server Error

---

### `POST /telemetry/events`

- **Auth:** Public or Bearer Token (`Customer`, `Admin`) — requires `X-Session-Token` header
- **Request Payload (`application/json`):**
- `events`: `array` (required, 1 to 50 events per batch — allows frontend buffering and periodic flushing):
- `event_type`: `string` (required — e.g., `"product_view"`, `"cart_add"`, `"search"`)
- `page_url`: `string` (`NVARCHAR(500)`, required)
- `category_id`: `integer | null` (`BIGINT`, optional)
- `product_id`: `integer | null` (`BIGINT`, optional)
- `variant_id`: `integer | null` (`BIGINT`, optional)
- `order_id`: `integer | null` (`BIGINT`, optional)
- `search_query`: `string | null` (`NVARCHAR(255)`, required if `event_type == "search"`)
- `metadata`: `object | null` (optional JSON object serialized into `metadata_json`)
- `occurred_at`: `datetime | null` (optional ISO-8601 UTC client timestamp; defaults to `SYSUTCDATETIME()`)
- **Database Side Effects & Validation Flow:**

1. Resolves `Session` from `X-Session-Token` (`404` if missing or `ended_at IS NOT NULL`).
2. Resolves `person_id` from `Authorization: Bearer` if provided, falling back to `Session.person_id`. If `Session.person_id` was `NULL` and a valid Bearer token is now present, updates `Session.person_id`.
3. Inside a single transaction:

- Bulk-inserts all items into `Event`.
- Updates `Session.last_seen_at = SYSUTCDATETIME()`.

- **Success Response (`201`):**

```json
{
    "recorded_count": 2,
    "session_token": "3fa85f64-5717-4562-b3fc-2c963f66afa6"
}
```

- **Status Codes:**
- `201`: Event batch recorded
- `409`: Invalid `event_type`, empty batch, or missing `search_query` for `search` event
- `404`: Session not found or already ended
- `500`: Internal Server Error

---

### `POST /telemetry/sessions/{session_token}/end`

- **Auth:** Public (Designed for `navigator.sendBeacon` on tab/window close)
- **Path Parameters:** `session_token` (`UUID`)
- **Request Payload:** None
- **Database Side Effects & Validation Flow:**

1. Sets `ended_at = SYSUTCDATETIME()` and `last_seen_at = SYSUTCDATETIME()` where `ended_at IS NULL`.

- **Success Response (`200`):**

```json
{
    "session_token": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "ended_at": "2026-11-23T15:28:00Z"
}
```

- **Status Codes:**
- `200`: Session closed
- `404`: Session not found
- `500`: Internal Server Error

---

### `GET /telemetry/sessions` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Query Parameters:** `person_id` (`BIGINT`), `device_type`, `date_from`, `date_to`, `page`, `limit`
- **Request Payload:** None
- **Database Side Effects & Validation Flow:**

1. Queries with optional filters and event count per session, ordered by `started_at DESC`.

- **Success Response (`200`):**

```json
{
    "items": [
        {
            "session_id": 9001,
            "session_token": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
            "person_id": 1,
            "device_type": "Desktop",
            "landing_path": "/",
            "event_count": 14,
            "started_at": "2026-11-23T15:10:00Z",
            "last_seen_at": "2026-11-23T15:28:00Z",
            "ended_at": "2026-11-23T15:28:00Z"
        }
    ],
    "pagination": {
        "page": 1,
        "limit": 20,
        "total_items": 1,
        "total_pages": 1
    }
}
```

- **Status Codes:**
- `200`: Sessions retrieved
- `401`: Unauthorized
- `403`: Forbidden (Admin role required)
- `500`: Internal Server Error

---

### `GET /telemetry/events` (Admin)

- **Auth:** Bearer Token (`Admin` only)
- **Query Parameters:** `session_token` (`UUID`), `person_id` (`BIGINT`), `event_type`, `product_id` (`BIGINT`), `date_from`, `date_to`, `page`, `limit`
- **Request Payload:** None
- **Database Side Effects & Validation Flow:**

1. Queries ordered by `occurred_at DESC`.

- **Success Response (`200`):**

```json
{
    "items": [
        {
            "event_id": 50001,
            "session_id": 9001,
            "person_id": 1,
            "event_type": "cart_add",
            "page_url": "/products/studio-pro-anc-headphones",
            "category_id": 2,
            "product_id": 10,
            "variant_id": 101,
            "order_id": null,
            "search_query": null,
            "metadata_json": "{\"quantity\": 2}",
            "occurred_at": "2026-11-23T15:14:22Z"
        }
    ],
    "pagination": {
        "page": 1,
        "limit": 20,
        "total_items": 1,
        "total_pages": 1
    }
}
```

- **Status Codes:**
- `200`: Events retrieved
- `401`: Unauthorized
- `403`: Forbidden (Admin role required)
- `500`: Internal Server Error
