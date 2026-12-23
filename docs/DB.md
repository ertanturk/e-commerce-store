# E-Commerce Store Project Database

## Table of Contents

1. [ER Diagram](#1-er-diagram)
2. [Relational Schema](#2-relational-schema)
3. [Relationships](#3-relationships)
4. [Constraints & Business Rules](#4-constraints--business-rules)
5. [Indexes](#5-indexes)

---

## 1. ER Diagram

```mermaid
erDiagram
    Person {
        BIGINT person_id PK "NOT NULL"
        VARCHAR(10) role "NOT NULL"
        VARCHAR(20) username UK "NOT NULL"
        VARCHAR(255) password_hash "NOT NULL"
        NVARCHAR(255) first_name "NOT NULL"
        NVARCHAR(255) middle_name "NULLABLE"
        NVARCHAR(255) last_name "NOT NULL"
        VARCHAR(255) email UK "NOT NULL"
        VARCHAR(15) status "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    PhoneNumber {
        BIGINT phone_id PK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        VARCHAR(4) calling_code "NOT NULL, COMPOSITE UK (calling_code, phone_number)"
        VARCHAR(20) phone_number "NOT NULL, COMPOSITE UK (calling_code, phone_number)"
        BIT is_primary "NOT NULL"
    }
    Verification {
        BIGINT verification_id PK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        VARCHAR(50) type "NOT NULL"
        VARCHAR(255) target_value "NOT NULL"
        VARCHAR(255) code_hash "NOT NULL"
        DATETIME2 expires_at "NOT NULL"
        INT attempt_count "NOT NULL"
        DATETIME2 verified_at "NULLABLE"
    }
    eArchive {
        BIGINT earchive_id PK "NOT NULL"
        BIGINT person_id FK, UK "NOT NULL"
        VARCHAR(15) customer_type "NOT NULL"
        NVARCHAR(255) company_title "NULLABLE"
        CHAR(11) tc_no "NULLABLE; plaintext in demo"
        NVARCHAR(100) tax_office "NULLABLE"
        VARCHAR(10) tax_number "NULLABLE"
    }
    Address {
        BIGINT address_id PK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        NVARCHAR(100) title "NOT NULL"
        NVARCHAR(255) recipient_name "NOT NULL"
        VARCHAR(25) recipient_phone "NOT NULL"
        NVARCHAR(100) country "NOT NULL"
        NVARCHAR(100) province "NOT NULL"
        NVARCHAR(100) district "NOT NULL"
        NVARCHAR(100) neighborhood "NOT NULL"
        NVARCHAR(150) street "NOT NULL"
        VARCHAR(20) building_no "NOT NULL"
        VARCHAR(20) apartment_no "NULLABLE"
        VARCHAR(20) zip_code "NOT NULL"
        BIT is_default "NOT NULL"
    }
    Token {
        BIGINT token_id PK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        VARCHAR(255) token_hash UK "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 expires_at "NOT NULL"
        DATETIME2 revoked_at "NULLABLE"
        VARCHAR(45) ip_address "NULLABLE"
    }
    Category {
        BIGINT category_id PK "NOT NULL"
        BIGINT parent_id FK "NULLABLE"
        NVARCHAR(150) name "NOT NULL"
        VARCHAR(180) slug UK "NOT NULL"
        NVARCHAR(MAX) description "NULLABLE"
        BIT is_active "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    Product {
        BIGINT product_id PK "NOT NULL"
        BIGINT category_id FK "NOT NULL"
        NVARCHAR(255) name "NOT NULL"
        VARCHAR(255) slug UK "NOT NULL"
        NVARCHAR(MAX) description "NULLABLE"
        BIT is_active "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    ProductVariant {
        BIGINT variant_id PK "NOT NULL"
        BIGINT product_id FK "NOT NULL"
        NVARCHAR(50) color "NULLABLE"
        NVARCHAR(50) size "NULLABLE"
        DECIMAL(12,2) base_price "NOT NULL"
        DECIMAL(12,2) discount_price "NULLABLE"
        DECIMAL(5,2) kdv_rate "NOT NULL"
        VARCHAR(100) sku UK "NOT NULL"
        INT stock "NOT NULL"
        BIT is_active "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    ProductImage {
        BIGINT image_id PK "NOT NULL"
        BIGINT product_id FK "NOT NULL, COMPOSITE FK -> ProductVariant(product_id, variant_id)"
        BIGINT variant_id FK "NULLABLE, COMPOSITE FK -> ProductVariant(product_id, variant_id)"
        VARCHAR(500) image_url "NOT NULL"
        NVARCHAR(255) alt_text "NULLABLE"
        INT display_order "NOT NULL"
        BIT is_primary "NOT NULL"
        DATETIME2 created_at "NOT NULL"
    }
    Cart {
        BIGINT cart_id PK "NOT NULL"
        BIGINT person_id FK, UK "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    CartItem {
        BIGINT cart_item_id PK "NOT NULL"
        BIGINT cart_id FK "NOT NULL"
        BIGINT variant_id FK "NOT NULL"
        INT quantity "NOT NULL"
        DATETIME2 added_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    Wishlist {
        BIGINT wishlist_id PK "NOT NULL"
        BIGINT person_id FK, UK "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    WishlistItem {
        BIGINT wishlist_item_id PK "NOT NULL"
        BIGINT wishlist_id FK "NOT NULL"
        BIGINT variant_id FK "NOT NULL"
        DATETIME2 added_at "NOT NULL"
    }
    Coupon {
        BIGINT coupon_id PK "NOT NULL"
        VARCHAR(50) code UK "NOT NULL"
        NVARCHAR(150) name "NOT NULL"
        NVARCHAR(MAX) description "NULLABLE"
        VARCHAR(20) discount_type "NOT NULL"
        DECIMAL(12,2) discount_value "NOT NULL"
        DECIMAL(12,2) max_discount "NULLABLE"
        DECIMAL(12,2) min_order_amount "NOT NULL"
        INT usage_limit_total "NULLABLE"
        INT usage_limit_per_person "NOT NULL"
        DATETIME2 valid_from "NOT NULL"
        DATETIME2 valid_until "NOT NULL"
        BIT is_active "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    CouponUsage {
        BIGINT coupon_usage_id PK "NOT NULL"
        BIGINT coupon_id FK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        BIGINT order_id FK, UK "NOT NULL"
        DECIMAL(12,2) discount_applied "NOT NULL"
        DATETIME2 used_at "NOT NULL"
    }
    Order {
        BIGINT order_id PK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        VARCHAR(50) order_number UK "NOT NULL"
        VARCHAR(20) status "NOT NULL"
        DECIMAL(12,2) subtotal "NOT NULL"
        DECIMAL(12,2) total_discount "NOT NULL"
        DECIMAL(12,2) total_kdv "NOT NULL"
        DECIMAL(12,2) shipping_cost "NOT NULL"
        DECIMAL(12,2) total_price "NOT NULL"
        NVARCHAR(MAX) shipping_address_snapshot "NOT NULL"
        NVARCHAR(MAX) billing_snapshot "NOT NULL"
        CHAR(11) billing_tc_no "NULLABLE; plaintext in demo"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    OrderItem {
        BIGINT order_item_id PK "NOT NULL"
        BIGINT order_id FK "NOT NULL"
        BIGINT variant_id FK "NOT NULL"
        NVARCHAR(255) product_name_snapshot "NOT NULL"
        VARCHAR(100) sku_snapshot "NOT NULL"
        NVARCHAR(50) color_snapshot "NULLABLE"
        NVARCHAR(50) size_snapshot "NULLABLE"
        INT quantity "NOT NULL"
        DECIMAL(12,2) base_unit_price "NOT NULL"
        DECIMAL(12,2) unit_price "NOT NULL"
        DECIMAL(12,2) coupon_discount "NOT NULL"
        DECIMAL(5,2) kdv_rate "NOT NULL"
        DECIMAL(12,2) total_kdv "NOT NULL"
        DECIMAL(12,2) total_price "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    Payment {
        BIGINT payment_id PK "NOT NULL"
        BIGINT order_id FK "NOT NULL"
        BIGINT parent_payment_id FK "NULLABLE"
        VARCHAR(255) provider_txn_id UK "NULLABLE"
        VARCHAR(15) type "NOT NULL"
        VARCHAR(20) method "NOT NULL"
        VARCHAR(15) status "NOT NULL"
        DECIMAL(12,2) amount "NOT NULL"
        INT installment_count "NOT NULL"
        NVARCHAR(255) failure_reason "NULLABLE"
        DATETIME2 paid_at "NULLABLE"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    Shipment {
        BIGINT shipment_id PK "NOT NULL"
        BIGINT order_id FK "NOT NULL"
        VARCHAR(15) type "NOT NULL"
        NVARCHAR(100) carrier "NOT NULL"
        VARCHAR(100) tracking_number UK "NULLABLE"
        VARCHAR(500) tracking_url "NULLABLE"
        VARCHAR(20) status "NOT NULL"
        DATETIME2 shipped_at "NULLABLE"
        DATETIME2 delivered_at "NULLABLE"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }
    ShipmentItem {
        BIGINT shipment_item_id PK "NOT NULL"
        BIGINT shipment_id FK "NOT NULL"
        BIGINT order_item_id FK "NOT NULL"
        INT quantity "NOT NULL"
    }
    Comment {
        BIGINT comment_id PK "NOT NULL"
        BIGINT person_id FK "NOT NULL"
        BIGINT variant_id FK "NOT NULL"
        BIGINT order_item_id FK, UK "NULLABLE"
        INT rating "NOT NULL"
        NVARCHAR(MAX) text "NULLABLE"
        VARCHAR(15) status "NOT NULL"
        DATETIME2 created_at "NOT NULL"
        DATETIME2 updated_at "NULLABLE"
    }

    Person ||--o{ PhoneNumber : "has"
    Person ||--o{ Verification : "verifies"
    Person ||--o| eArchive : "has_billing_profile"
    Person ||--o{ Address : "has"
    Person ||--o{ Token : "owns"

    Category o|--o{ Category : "parent_of"
    Category ||--o{ Product : "contains"
    Product ||--|{ ProductVariant : "has_variant"
    Product ||--o{ ProductImage : "has_image"
    ProductVariant o|--o{ ProductImage : "has_variant_image"

    Person ||--o| Cart : "owns"
    Cart ||--o{ CartItem : "contains"
    ProductVariant ||--o{ CartItem : "added_to"
    Person ||--|| Wishlist : "creates"
    Wishlist ||--o{ WishlistItem : "contains"
    ProductVariant ||--o{ WishlistItem : "saved_in"

    Person ||--o{ Order : "places"
    Order ||--|{ OrderItem : "includes"
    ProductVariant ||--o{ OrderItem : "ordered_as"
    Order ||--o{ Payment : "paid_via"
    Payment ||--o| Payment : "refunded_by"
    Order ||--o{ Shipment : "shipped_via"
    Shipment ||--|{ ShipmentItem : "contains"
    OrderItem ||--o{ ShipmentItem : "shipped_as"

    Person ||--o{ CouponUsage : "uses"
    Order ||--o| CouponUsage : "applies"
    Coupon ||--o{ CouponUsage : "redeemed_in"

    Person ||--o{ Comment : "writes"
    ProductVariant ||--o{ Comment : "reviewed_in"
    OrderItem o|--o| Comment : "verified_by"
```

---

```mermaid
erDiagram
    Session {
        BIGINT session_id PK "NOT NULL"
        UNIQUEIDENTIFIER session_token UK "NOT NULL"
        BIGINT person_id "NULLABLE"
        UNIQUEIDENTIFIER visitor_token "NULLABLE"
        VARCHAR(45) ip_address "NULLABLE"
        NVARCHAR(512) user_agent "NULLABLE"
        VARCHAR(20) device_type "NOT NULL"
        NVARCHAR(500) landing_path "NOT NULL"
        NVARCHAR(1000) referrer_url "NULLABLE"
        DATETIME2 started_at "NOT NULL"
        DATETIME2 last_seen_at "NOT NULL"
        DATETIME2 ended_at "NULLABLE"
    }
    Event {
        BIGINT event_id PK "NOT NULL"
        BIGINT session_id FK "NOT NULL"
        BIGINT person_id "NULLABLE"
        VARCHAR(50) event_type "NOT NULL"
        NVARCHAR(500) page_url "NOT NULL"
        BIGINT category_id "NULLABLE"
        BIGINT product_id "NULLABLE"
        BIGINT variant_id "NULLABLE"
        BIGINT order_id "NULLABLE"
        NVARCHAR(255) search_query "NULLABLE"
        NVARCHAR(MAX) metadata_json "NULLABLE"
        DATETIME2 occurred_at "NOT NULL"
        DATETIME2 created_at "NOT NULL"
    }
    Session ||--o{ Event : "records"
```

---

## 2. Relational Schema

```
Person(person_id (PK), role, username, password_hash, first_name, middle_name, last_name, email, status, created_at, updated_at)
PhoneNumber(phone_id (PK), person_id (FK), calling_code, phone_number, is_primary)
Verification(verification_id (PK), person_id (FK), type, target_value, code_hash, expires_at, attempt_count, verified_at)
eArchive(earchive_id (PK), person_id (FK), customer_type, company_title, tc_no, tax_office, tax_number)
Address(address_id (PK), person_id (FK), title, recipient_name, recipient_phone, country, province, district, neighborhood, street, building_no, apartment_no, zip_code, is_default)
Token(token_id (PK), person_id (FK), token_hash, created_at, expires_at, revoked_at, ip_address)
Category(category_id (PK), parent_id (FK), name, slug, description, is_active, created_at, updated_at)
Product(product_id (PK), category_id (FK), name, slug, description, is_active, created_at, updated_at)
ProductVariant(variant_id (PK), product_id (FK), color, size, base_price, discount_price, kdv_rate, sku, stock, is_active, created_at, updated_at)
ProductImage(image_id (PK), product_id (FK), variant_id (FK), image_url, alt_text, display_order, is_primary, created_at)
Cart(cart_id (PK), person_id (FK), created_at, updated_at)
CartItem(cart_item_id (PK), cart_id (FK), variant_id (FK), quantity, added_at, updated_at)
Wishlist(wishlist_id (PK), person_id (FK), created_at, updated_at)
WishlistItem(wishlist_item_id (PK), wishlist_id (FK), variant_id (FK), added_at)
Coupon(coupon_id (PK), code, name, description, discount_type, discount_value, max_discount, min_order_amount, usage_limit_total, usage_limit_per_person, valid_from, valid_until, is_active, created_at, updated_at)
CouponUsage(coupon_usage_id (PK), coupon_id (FK), person_id (FK), order_id (FK), discount_applied, used_at)
Order(order_id (PK), person_id (FK), order_number, status, subtotal, total_discount, total_kdv, shipping_cost, total_price, shipping_address_snapshot, billing_snapshot, billing_tc_no (plaintext in demo), created_at, updated_at)
OrderItem(order_item_id (PK), order_id (FK), variant_id (FK), product_name_snapshot, sku_snapshot, color_snapshot, size_snapshot, quantity, base_unit_price, unit_price, coupon_discount, kdv_rate, total_kdv, total_price, created_at, updated_at)
Payment(payment_id (PK), order_id (FK), parent_payment_id (FK), provider_txn_id, type, method, status, amount, installment_count, failure_reason, paid_at, created_at, updated_at)
Shipment(shipment_id (PK), order_id (FK), type, carrier, tracking_number, tracking_url, status, shipped_at, delivered_at, created_at, updated_at)
ShipmentItem(shipment_item_id (PK), shipment_id (FK), order_item_id (FK), quantity)
Comment(comment_id (PK), person_id (FK), variant_id (FK), order_item_id (FK), rating, text, status, created_at, updated_at)
```

---

```
Session(session_id (PK), session_token, person_id, visitor_token, ip_address, user_agent, device_type, landing_path, referrer_url, started_at, last_seen_at, ended_at)
Event(event_id (PK), session_id (FK), person_id, event_type, page_url, category_id, product_id, variant_id, order_id, search_query, metadata_json, occurred_at, created_at)
```

---

## 3. Relationships

- One `Person` can have zero or many `PhoneNumber`s, while each `PhoneNumber` belongs to exactly one `Person` (ON DELETE CASCADE).
- One `Person` can have zero or many `Address`es, while each `Address` belongs to exactly one `Person` (ON DELETE CASCADE).
- One `Person` can have zero or many `Token`s, while each `Token` belongs to exactly one `Person` (ON DELETE CASCADE).
- One `Person` can have zero or many `Verification`s over time, while each `Verification` belongs to exactly one `Person` (ON DELETE CASCADE).
- One `Person` can have zero or at most one `eArchive` record, while each `eArchive` record belongs to exactly one `Person` (ON DELETE CASCADE).
- One parent `Category` can have zero or many subcategories, while a subcategory belongs to at most one parent `Category` (self-referencing FK, ON DELETE NO ACTION).
- One `Category` can have zero or many `Product`s, while each `Product` belongs to exactly one `Category` (`category_id` IS NOT NULL, ON DELETE NO ACTION).
- One `Product` can have one or many `ProductVariant`s, while each `ProductVariant` belongs to exactly one `Product` (`product_id` IS NOT NULL, ON DELETE CASCADE).
- One `Product` can have zero or many `ProductImage`s, while each `ProductImage` belongs to exactly one `Product` (`product_id` IS NOT NULL, ON DELETE CASCADE).
- One `ProductVariant` can have zero or many `ProductImage`s, while each `ProductImage` optionally references one `ProductVariant` (`variant_id` can be NULL, ON DELETE NO ACTION).
- One `Person` has at most one active persistent `Cart`, while each `Cart` belongs to exactly one `Person` (`person_id` IS NOT NULL, ON DELETE CASCADE).
- One `Cart` can have zero or many `CartItem`s, while each `CartItem` belongs to exactly one `Cart` (`cart_id` IS NOT NULL, ON DELETE CASCADE).
- One `ProductVariant` can appear in zero or many `CartItem`s across different carts, while each `CartItem` references exactly one `ProductVariant` (`variant_id` IS NOT NULL, ON DELETE CASCADE).
- One `Person` can have exactly one `Wishlist`, while each `Wishlist` belongs to exactly one `Person` (`person_id` IS NOT NULL, ON DELETE CASCADE).
- One `Wishlist` can have zero or many `WishlistItem`s, while each `WishlistItem` belongs to exactly one `Wishlist` (`wishlist_id` IS NOT NULL, ON DELETE CASCADE).
- One `ProductVariant` can appear in zero or many `WishlistItem`s across different wishlists, while each `WishlistItem` references exactly one `ProductVariant` (`variant_id` IS NOT NULL, ON DELETE CASCADE).
- One `Person` can have zero or many `[Order]`s, while each `[Order]` belongs to exactly one `Person` (ON DELETE NO ACTION).
- One `[Order]` must have at least one or many `OrderItem`s, while each `OrderItem` belongs to exactly one `[Order]` (ON DELETE CASCADE).
- One `ProductVariant` can appear in zero or many `OrderItem`s, while each `OrderItem` references exactly one `ProductVariant` (ON DELETE NO ACTION).
- One `[Order]` can have zero or many `Payment` transactions (e.g., failed attempts, retries, refunds), while each `Payment` belongs to exactly one `[Order]` (ON DELETE NO ACTION).
- One Charge `Payment` can have zero or at most one refund `Payment`, while each refund `Payment` references exactly one parent Charge `Payment` (`parent_payment_id`; NULL for Charge payments; self-referencing FK, ON DELETE NO ACTION).
- One `[Order]` can have zero or at most two `Shipment`s (send and return if applicable), while each `Shipment` belongs to exactly one `[Order]` (ON DELETE NO ACTION).
- One `Shipment` must have at least one or many `ShipmentItem`s, while each `ShipmentItem` belongs to exactly one `Shipment` (ON DELETE CASCADE).
- One `OrderItem` can appear in zero or at most two `ShipmentItem`s (delivery and return), while each `ShipmentItem` references exactly one `OrderItem` (ON DELETE NO ACTION).
- One `Coupon` can have zero or many `CouponUsage` records, while each `CouponUsage` belongs to exactly one `Coupon` (`coupon_id` IS NOT NULL, ON DELETE NO ACTION).
- One `Person` can have zero or many `CouponUsage` records across different campaigns/orders, while each `CouponUsage` belongs to exactly one `Person` (`person_id` IS NOT NULL, ON DELETE NO ACTION).
- One `[Order]` can have zero or at most one `CouponUsage` record, while each `CouponUsage` belongs to exactly one `[Order]` (`order_id` IS NOT NULL, ON DELETE NO ACTION).
- One `Person` can write zero or many `Comment`s, while each `Comment` belongs to exactly one `Person` (`person_id` IS NOT NULL, ON DELETE CASCADE).
- One `ProductVariant` can have zero or many `Comment`s, while each `Comment` belongs to exactly one `ProductVariant` (`variant_id` IS NOT NULL, ON DELETE CASCADE).
- One `OrderItem` can be associated with zero or at most one `Comment`, while each `Comment` optionally references one `OrderItem` (`order_item_id` can be NULL, ON DELETE SET NULL).
- One Session can record zero or many Events, while each Event belongs to exactly one Session (session_id IS NOT NULL, ON DELETE CASCADE).

---

## 4. Constraints & Business Rules

### General Conventions

- **Pricing & Tax Convention:** All unit and item prices are KDV-inclusive. `total_kdv` represents the tax portion extracted from KDV-inclusive totals for accounting/e-Archive reporting.
- **Currency:** all monetary amounts are in Turkish Lira (TRY); the schema is single-currency.
- **Sensitive data:** `Person.password_hash`, `Token.token_hash` and `Verification.code_hash` store hashes only, never raw values. In this demo, `eArchive.tc_no` and `[Order].billing_tc_no` are plaintext `CHAR(11)` values; the JSON `billing_snapshot` must not contain `tc_no`. Do not use real tax identifiers in production.
- **Legacy migration:** Stop the app and back up databases with Always Encrypted tax-ID columns. To preserve values, apply `sql/migrations/003_plaintext_tc_no.sql`, then run `sql/migrations/003_decrypt_tc_no.ps1` on Windows as the certificate-owning account. For a disposable demo database only, `sql/migrations/004_discard_encrypted_tc_no.sql` can instead drop and recreate the tax-ID columns as plaintext from a SQL client; it permanently discards tax-ID values but retains order and related history. This fallback refuses to run if any Individual eArchive profile or non-NULL order billing tax ID remains. Do not bypass those guards; use the preserving migration or explicitly remove remaining data only when that loss is acceptable. Keep the app stopped and verify both columns have `encryption_type_desc IS NULL` in `sys.columns` before restarting.
- **Concurrency (stock):** checkout decrements stock atomically inside the order transaction.
- **Concurrency (coupons):** `usage_limit_total` and `usage_limit_per_person` are checked inside the same checkout transaction while holding a row lock on the `Coupon`.
- **Order status:** `[Order].status` is the single source of truth for the order lifecycle; it is updated in the same transaction as the `Payment` or `Shipment` status change that triggers it.
- **Cross-table integrity triggers:**
    1. `ShipmentItem`: `shipment_id` and `order_item_id` must belong to the same `[Order]` (INSERT/UPDATE).
    2. `Payment`: `parent_payment_id` must reference a Charge with the same `order_id` (INSERT/UPDATE).
    3. `Comment`: when `order_item_id` is set, its `variant_id` and the `[Order]`'s `person_id` must match the comment's own, and `[Order].status` must equal `'Delivered'` (INSERT/UPDATE).
    4. `Coupon`: `code` is immutable after the first `CouponUsage` exists (UPDATE).
- **Intentional decoupling:** `[Order]` stores `shipping_address_snapshot` and `billing_snapshot` instead of FKs to `Address` or `eArchive`, so users can edit or delete saved addresses without changing order history; `Verification.target_value` is not an FK to `PhoneNumber` or `Person.email`, so a new phone or email can be verified before it is saved; `[Order]` links to `Coupon` only through `CouponUsage`, so there is no redundant `coupon_id` on `[Order]`.

### Account & Identity

#### Person

- Nullable: `middle_name`, `updated_at`.
- `role` must be one of 2 options: Customer, Admin.
- `status` is NOT NULL, defaults to 'Active', and must be one of 3 options: Active, Inactive, Deleted.
- `username` must be globally unique across all accounts (including deleted ones).
- `email` must be globally unique across all accounts (including deleted ones).

#### PhoneNumber

- (`calling_code`, `phone_number`) must be unique.
- `calling_code` stores 1 to 3 digits without the '+' sign (e.g., '90', '1', '971').
- At most 1 `is_primary` = 1 per Person (Filtered Unique Index: WHERE `is_primary` = 1).

#### Verification

- Nullable: `verified_at`.
- `type` must be one of 2 options: Phone, Email.
- `attempt_count` >= 0.
- `code_hash` stores a hash of the verification code, never the raw code.
- At most 1 confirmed record (`verified_at` IS NOT NULL) per (`person_id`, `type`, `target_value`) (Filtered Unique Index: WHERE `verified_at` IS NOT NULL).

#### eArchive

- `person_id` must be unique.
- `customer_type` must be one of 2 options: Individual, Company.
- Conditional rules:
    - If `customer_type` = 'Individual': `tc_no` is NOT NULL; `company_title`, `tax_office`, and `tax_number` must be NULL.
    - If `customer_type` = 'Company': `company_title`, `tax_office`, and `tax_number` are NOT NULL; `tc_no` must be NULL.

#### Address

- Nullable: `apartment_no`.
- At most 1 `is_default` = 1 per Person (Filtered Unique Index: WHERE `is_default` = 1).

#### Token

- Nullable: `revoked_at`, `ip_address`.
- `token_hash` must be unique.

### Catalog

#### Category

- Nullable: `description`, `updated_at`.
- `parent_id` IS NULL for root categories, and `parent_id` != `category_id`.
- `slug` must be unique.

#### Product

- Nullable: `description`, `updated_at`.
- `slug` must be unique.

#### ProductVariant

- Nullable: `color`, `size`, `discount_price`, `updated_at`.
- (`product_id`, `color`, `size`) must be unique.
- `sku` must be unique.
- (`product_id`, `variant_id`) is declared UNIQUE so that `ProductImage` can reference the pair with a composite FK.
- `base_price` > 0 (KDV-inclusive).
- `discount_price` can be NULL; when NOT NULL, 0 < `discount_price` < `base_price` (KDV-inclusive).
- `kdv_rate` >= 0 (stored as percentage, e.g., 20.00 for 20%).
- `stock` >= 0.

#### ProductImage

- Nullable: `variant_id`, `alt_text`.
- `display_order` >= 0.
- (`product_id`, `variant_id`) must reference an existing `ProductVariant (product_id, variant_id)` pair (composite FK; not checked when `variant_id` IS NULL).
- `UNIQUE (product_id) WHERE is_primary = 1 AND variant_id IS NULL`.
- `UNIQUE (variant_id) WHERE is_primary = 1 AND variant_id IS NOT NULL`.

### Shopping (Cart & Wishlist)

#### Cart

- Nullable: `updated_at`.
- `person_id` must be unique (enforces 1 active cart per Person).

#### CartItem

- Nullable: `updated_at`.
- (`cart_id`, `variant_id`) must be unique (adding an already-present variant increments `quantity` rather than inserting a duplicate row).
- `quantity` >= 1.
- **Dynamic Pricing & Stock Rule:** `CartItem` stores no price or KDV snapshots; unit prices, active discounts, `ProductVariant.is_active` = 1, and `quantity` <= `ProductVariant.stock` are evaluated live from `ProductVariant` until checkout converts `CartItem`s into `OrderItem`s and clears the cart.

#### Wishlist

- Nullable: `updated_at`.
- `person_id` must be unique (enforces 1 wishlist per Person, automatically created upon registration).

#### WishlistItem

- (`wishlist_id`, `variant_id`) must be unique (prevents adding the same variant twice to the wishlist).

### Promotions

#### Coupon

- Nullable: `description`, `max_discount`, `usage_limit_total`, `updated_at`.
- `code` must be unique (stored normalized in uppercase, e.g., 'WELCOME20').
- `code` cannot be changed once at least one `CouponUsage` record exists for the coupon (enforced by an UPDATE trigger); create a new coupon instead.
- `discount_type` must be one of 2 options: Percentage, Fixed Amount.
- `discount_value` > 0; if `discount_type` = 'Percentage', `discount_value` <= 100.
- `max_discount` can be NULL (primarily caps Percentage discounts); when NOT NULL, `max_discount` > 0.
- `min_order_amount` >= 0 (defaults to 0; evaluated against cart item total before shipping).
- `usage_limit_total` can be NULL (NULL = unlimited global uses); when NOT NULL, `usage_limit_total` >= 1.
- `usage_limit_per_person` >= 1 (defaults to 1).
- `valid_until` > `valid_from`.

#### CouponUsage

- `order_id` must be unique (enforces at most 1 coupon redemption per `[Order]`).
- `discount_applied` > 0 (KDV-inclusive discount amount deducted on the `[Order]`).
- `discount_applied` must equal the sum of `OrderItem.coupon_discount` over the `[Order]`'s items.

### Orders & Fulfillment

#### Order

- Nullable: `updated_at`.
- `order_number` must be unique.
- `status` must be one of 8 options: Pending, Paid, Preparing, Shipped, Delivered, Cancelled, Returned, Refunded.
- `subtotal` > 0 (sum of `OrderItem.base_unit_price` * `OrderItem.quantity`).
- `total_discount` >= 0 (sum over the `[Order]`'s items of (`base_unit_price` - `unit_price`) * `quantity` + `coupon_discount`).
- `total_kdv` >= 0 (sum of `OrderItem.total_kdv`).
- `shipping_cost` >= 0.
- `total_price` >= 0 (`subtotal` - `total_discount` + `shipping_cost`, which also equals the sum of `OrderItem.total_price` + `shipping_cost`); 0 is allowed for fully discounted orders.
- `billing_tc_no` is nullable for company billing profiles and stores the individual tax identifier as plaintext in this demo; checkout copies it as a bound value, not into JSON.

#### OrderItem

- Nullable: `color_snapshot`, `size_snapshot`, `updated_at`.
- `quantity` >= 1.
- `base_unit_price` > 0.
- `unit_price` > 0.
- `base_unit_price` >= `unit_price`.
- `kdv_rate` >= 0.
- `coupon_discount` >= 0 (the item's share of the `[Order]`'s coupon discount, KDV-inclusive; 0 when no coupon is applied) and `coupon_discount` <= `unit_price` * `quantity`.
- The `[Order]`'s coupon discount is allocated across items proportionally to `unit_price` * `quantity` (rounding remainder goes to the largest item) so the shares sum exactly to `CouponUsage.discount_applied`.
- `total_price` = `unit_price` * `quantity` - `coupon_discount` (>= 0).
- `total_kdv` = `total_price` - (`total_price` / (1 + (`kdv_rate` / 100))), calculated on the net `total_price` (after the coupon discount).

#### Payment

- Nullable: `parent_payment_id`, `provider_txn_id`, `failure_reason`, `paid_at`, `updated_at`.
- `provider_txn_id` can be NULL (for pre-gateway failures) and must be unique when NOT NULL (Filtered Unique Index).
- `parent_payment_id` must be unique when NOT NULL (`UNIQUE (parent_payment_id) WHERE parent_payment_id IS NOT NULL`), enforcing at most 1 refund `Payment` per Charge `Payment`.
- `type` must be one of 2 options: Charge, Refund.
- `method` must be one of 3 options: Credit Card, Bank Transfer, Debit Card.
- `status` must be one of 4 options: Pending, Succeeded, Failed, Refunded.
- `amount` > 0.
- `installment_count` >= 1 for Credit Card charges; `installment_count` = 1 for Debit Card, Bank Transfer, and Refund transactions.
- `parent_payment_id` must be NULL when `type` = 'Charge' and NOT NULL when `type` = 'Refund'; it must reference a Charge payment of the same `[Order]` that was paid (`status` = 'Succeeded' or 'Refunded'); enforced by an INSERT/UPDATE trigger.
- A Refund `Payment`'s `amount` must not exceed its parent Charge's `amount` (trigger/application-enforced inside the refund transaction).

#### Shipment

- Nullable: `tracking_number`, `tracking_url`, `shipped_at`, `delivered_at`, `updated_at`.
- (`order_id`, `type`) must be unique, enforcing at most 1 `Outbound` and 1 `Return` shipment per `[Order]`.
- `type` must be one of 2 options: Outbound, Return.
- `status` must be one of 6 options: Preparing, Shipped, In Transit, Delivered, Returned, Cancelled.
- `tracking_number` can be NULL (e.g., while Preparing) and must be unique when NOT NULL (Filtered Unique Index).

#### ShipmentItem

- (`shipment_id`, `order_item_id`) must be unique.
- `quantity` >= 1.
- The `order_item_id` must belong to the same `[Order]` as the `shipment_id` (enforced by an INSERT/UPDATE trigger).
- Since each `[Order]` has at most one `Outbound` and one `Return` shipment (no split shipments or partial item returns), `ShipmentItem.quantity` must equal `OrderItem.quantity` for `Outbound` shipments, and for `Return` shipments it must not exceed the quantity shipped outbound (trigger/application-enforced).

### Reviews

#### Comment

- Nullable: `order_item_id`, `text`, `updated_at`.
- (`person_id`, `variant_id`) must be unique (prevents duplicate review spam for the same variant; users update their existing comment instead).
- `order_item_id` must be unique when NOT NULL (Filtered Unique Index).
- When `order_item_id` IS NOT NULL, the referenced `OrderItem` must have the same `variant_id` and belong to a `Delivered` `[Order]` placed by the same `person_id` (enforced by an INSERT/UPDATE trigger).
- `rating` must be an integer between 1 and 5 (1 <= `rating` <= 5).
- `text` can be NULL (allows rating-only reviews); when NOT NULL, it must contain non-whitespace text.
- `status` must be one of 3 options: Pending, Approved, Rejected (defaults to Pending for moderation).

---

#### Session

- Nullable: person_id, visitor_token, ip_address, user_agent, referrer_url, ended_at.
- `session_token` must be unique.
- `device_type` must be one of 5 options: Desktop, Mobile, Tablet, Bot, Unknown.
- last_seen_at >= started_at.
- `ended_at` can be NULL; when NOT NULL, `ended_at >= started_at`.

#### Event

- Nullable: `person_id`, `category_id`, `product_id`, `variant_id`, `order_id`, `search_query`, `metadata_json`
- `event_type` must be one of the standardized catalog values:
    - **Navigation & Search:** `page_view`, `category_view`, `search`, `filter_apply`
    - **Product Discovery:** `product_view`, `variant_select`, `image_zoom`, `review_read`
    - **Cart & Checkout Funnel:** `wishlist_add`, `wishlist_remove`, `cart_add`, `cart_update`, `cart_remove`, `coupon_apply`, `checkout_start`, `order_placed`, `payment_succeeded`, `payment_failed`
    - **Account Lifecycle:** `login`, `register`, `logout`
- `search_query` must be NOT NULL when `event_type = 'search'`.
- `metadata_json` can be NULL; when NOT NULL, `ISJSON(metadata_json) = 1` (stores event-specific attributes such as `quantity`, `coupon_code`, `results_count`, or `scroll_depth`).
- `created_at` defaults to `SYSUTCDATETIME()`.

---

## 5. Indexes

| Table          | Index                                    | Purpose                                             |
| -------------- | ---------------------------------------- | --------------------------------------------------- |
| [PhoneNumber]  | (`person_id`)                            | List a person's phones                              |
| [Verification] | (`person_id`, `type`)                    | Find pending verifications                          |
| [Address]      | (`person_id`)                            | List a person's addresses                           |
| [Token]        | (`person_id`) WHERE `revoked_at IS NULL` | Revoke or list a person's active tokens             |
| [Category]     | (`parent_id`)                            | Walk the category tree                              |
| [Product]      | (`category_id`, `is_active`)             | Category listing pages                              |
| [ProductImage] | (`product_id`, `display_order`)          | Ordered gallery                                     |
| [CartItem]     | (`variant_id`)                           | Reverse lookup (cart is covered by the unique pair) |
| [WishlistItem] | (`variant_id`)                           | Reverse lookup                                      |
| [CouponUsage]  | (`coupon_id`, `person_id`)               | Check usage limits                                  |
| [Order]        | (`person_id`, `created_at` DESC)         | Order history                                       |
| [Order]        | (`status`, `created_at`)                 | Admin order queues                                  |
| [OrderItem]    | (`order_id`), (`variant_id`)             | Order detail, sales per variant                     |
| [Payment]      | (`order_id`)                             | Order payments                                      |
| [ShipmentItem] | (`order_item_id`)                        | Shipped/returned status per item                    |
| [Comment]      | (`variant_id`, `status`, `created_at`)   | Approved reviews per variant                        |

---

| Table     | Index                                       | Purpose                                                                     |
| --------- | ------------------------------------------- | --------------------------------------------------------------------------- |
| [Session] | (`session_token`) UNIQUE                    | Fast lookup from `X-Session-Token` header                                   |
| [Session] | (`person_id`, `started_at` DESC)            | User session history (filtered `WHERE person_id IS NOT NULL`)               |
| [Session] | (`visitor_token`, `started_at` DESC)        | Cross-session return-visitor tracking                                       |
| [Session] | (`started_at`)                              | Time-range traffic & active session reporting                               |
| [Event]   | (`session_id`, `occurred_at`)               | Reconstruct full chronological user journey per session                     |
| [Event]   | (`event_type`, `occurred_at`)               | Funnel aggregation & conversion metrics                                     |
| [Event]   | (`product_id`, `event_type`, `occurred_at`) | Product view-to-cart-to-purchase analytics (`WHERE product_id IS NOT NULL`) |
| [Event]   | (`person_id`, `occurred_at` DESC)           | Per-user behavioral timeline (`WHERE person_id IS NOT NULL`)                |

---
