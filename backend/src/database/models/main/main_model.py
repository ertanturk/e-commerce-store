from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    UniqueConstraint,
    func,
    literal_column,
    text,
)
from sqlalchemy.dialects.mssql import (
    BIGINT,
    BIT,
    CHAR,
    DATETIME2,
    DECIMAL,
    INTEGER,
    NVARCHAR,
    VARCHAR,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Person(Base):
    __tablename__ = "Person"
    person_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    role: Mapped[str] = mapped_column(
        VARCHAR(10), nullable=False, server_default="Customer"
    )
    username: Mapped[str] = mapped_column(VARCHAR(20), nullable=False)
    password_hash: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    first_name: Mapped[str] = mapped_column(NVARCHAR(255), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(NVARCHAR(255), nullable=True)
    last_name: Mapped[str] = mapped_column(NVARCHAR(255), nullable=False)
    email: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    status: Mapped[str] = mapped_column(
        VARCHAR(15), nullable=False, server_default="Active"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2,
        nullable=False,
        server_default=func.sysutcdatetime(),
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DATETIME2,
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("person_id", name="PK_Person"),
        UniqueConstraint("username", name="UQ_Person_Username"),
        UniqueConstraint("email", name="UQ_Person_Email"),
        CheckConstraint("role IN ('Customer', 'Admin')", name="CHK_Person_Role"),
        CheckConstraint(
            "status IN ('Active', 'Inactive', 'Deleted')", name="CHK_Person_Status"
        ),
        {"schema": "Account"},
    )


class PhoneNumber(Base):
    __tablename__ = "PhoneNumber"
    phone_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    calling_code: Mapped[str] = mapped_column(VARCHAR(4), nullable=False)
    phone_number: Mapped[str] = mapped_column(VARCHAR(20), nullable=False)
    is_primary: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("0")
    )

    __table_args__ = (
        PrimaryKeyConstraint("phone_id", name="PK_PhoneNumber"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_PhoneNumber_Person",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "calling_code",
            "phone_number",
            name="UQ_PhoneNumber_CallingCode_PhoneNumber",
        ),
        CheckConstraint(
            "LEN(calling_code) BETWEEN 1 AND 3 AND calling_code NOT LIKE '%[^0-9]%'",
            name="CHK_PhoneNumber_CallingCode",
        ),
        Index(
            "UX_PhoneNumber_PersonId_Primary",
            "person_id",
            unique=True,
            mssql_where=text("is_primary = 1"),
        ),
        Index("IX_PhoneNumber_PersonId", "person_id"),
        {"schema": "Account"},
    )


class Verification(Base):
    __tablename__ = "Verification"
    verification_id: Mapped[int] = mapped_column(
        BIGINT, autoincrement=True, nullable=False
    )
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    type: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    target_value: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    code_hash: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DATETIME2, nullable=False)
    attempt_count: Mapped[int] = mapped_column(
        INTEGER, nullable=False, server_default=text("0")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("verification_id", name="PK_Verification"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_Verification_Person",
            ondelete="CASCADE",
        ),
        CheckConstraint("type IN ('Phone', 'Email')", name="CHK_Verification_Type"),
        CheckConstraint("attempt_count >= 0", name="CHK_Verification_Attempt"),
        Index(
            "UX_Verification_PersonId_Type_TargetValue",
            "person_id",
            "type",
            "target_value",
            unique=True,
            mssql_where=text("verified_at IS NOT NULL"),
        ),
        Index("IX_Verification_PersonId_Type", "person_id", "type"),
        {"schema": "Account"},
    )


class EArchive(Base):
    __tablename__ = "eArchive"
    earchive_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    customer_type: Mapped[str] = mapped_column(VARCHAR(15), nullable=False)
    company_title: Mapped[str | None] = mapped_column(NVARCHAR(255), nullable=True)
    tc_no: Mapped[str | None] = mapped_column(
        CHAR(11, collation="Latin1_General_BIN2"), nullable=True
    )
    tax_office: Mapped[str | None] = mapped_column(NVARCHAR(100), nullable=True)
    tax_number: Mapped[str | None] = mapped_column(VARCHAR(10), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("earchive_id", name="PK_eArchive"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_eArchive_Person",
            ondelete="CASCADE",
        ),
        UniqueConstraint("person_id", name="UQ_eArchive_PersonId"),
        CheckConstraint(
            "customer_type IN ('Individual', 'Company')", name="CHK_eArchive_Type"
        ),
        CheckConstraint(
            "customer_type <> 'Individual' OR "
            "(tc_no IS NOT NULL AND company_title IS NULL "
            "AND tax_office IS NULL AND tax_number IS NULL)",
            name="CHK_eArchive_Individual",
        ),
        CheckConstraint(
            "customer_type <> 'Company' OR "
            "(tc_no IS NULL AND company_title IS NOT NULL "
            "AND tax_office IS NOT NULL AND tax_number IS NOT NULL)",
            name="CHK_eArchive_Company",
        ),
        CheckConstraint(
            "tax_number IS NULL OR "
            "(LEN(tax_number) = 10 AND tax_number NOT LIKE '%[^0-9]%')",
            name="CHK_eArchive_TaxNumber_Format",
        ),
        {"schema": "Sales"},
    )


class Address(Base):
    __tablename__ = "Address"
    address_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    title: Mapped[str] = mapped_column(NVARCHAR(100), nullable=False)
    recipient_name: Mapped[str] = mapped_column(NVARCHAR(255), nullable=False)
    recipient_phone: Mapped[str] = mapped_column(VARCHAR(25), nullable=False)
    country: Mapped[str] = mapped_column(
        NVARCHAR(100), nullable=False, server_default=text("N'Türkiye'")
    )
    province: Mapped[str] = mapped_column(NVARCHAR(100), nullable=False)
    district: Mapped[str] = mapped_column(NVARCHAR(100), nullable=False)
    neighborhood: Mapped[str] = mapped_column(NVARCHAR(100), nullable=False)
    street: Mapped[str] = mapped_column(NVARCHAR(150), nullable=False)
    building_no: Mapped[str] = mapped_column(VARCHAR(20), nullable=False)
    apartment_no: Mapped[str | None] = mapped_column(VARCHAR(20), nullable=True)
    zip_code: Mapped[str] = mapped_column(VARCHAR(20), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("0")
    )

    __table_args__ = (
        PrimaryKeyConstraint("address_id", name="PK_Address"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_Address_Person",
            ondelete="CASCADE",
        ),
        CheckConstraint("country = N'Türkiye'", name="CHK_Address_Country"),
        Index(
            "UX_Address_PersonId_Default",
            "person_id",
            unique=True,
            mssql_where=text("is_default = 1"),
        ),
        Index("IX_Address_PersonId", "person_id"),
        {"schema": "Account"},
    )


class Token(Base):
    __tablename__ = "Token"
    token_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    token_hash: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    expires_at: Mapped[datetime] = mapped_column(DATETIME2, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(VARCHAR(45), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("token_id", name="PK_Token"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_Token_Person",
            ondelete="CASCADE",
        ),
        UniqueConstraint("token_hash", name="UQ_Token_Hash"),
        CheckConstraint("expires_at > created_at", name="CHK_Token_ExpiresAt"),
        Index(
            "IX_Token_PersonId_Active",
            "person_id",
            mssql_where=text("revoked_at IS NULL"),
        ),
        {"schema": "Account"},
    )


class Category(Base):
    __tablename__ = "Category"
    category_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(BIGINT, nullable=True)
    name: Mapped[str] = mapped_column(NVARCHAR(150), nullable=False)
    slug: Mapped[str] = mapped_column(VARCHAR(180), nullable=False)
    description: Mapped[str | None] = mapped_column(NVARCHAR(None), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("category_id", name="PK_Category"),
        ForeignKeyConstraint(
            ["parent_id"], ["Catalog.Category.category_id"], name="FK_Category_Parent"
        ),
        UniqueConstraint("slug", name="UQ_Category_Slug"),
        CheckConstraint("parent_id <> category_id", name="CHK_Category_Parent"),
        Index("IX_Category_ParentId", "parent_id"),
        {"schema": "Catalog"},
    )


class Product(Base):
    __tablename__ = "Product"
    product_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    category_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    name: Mapped[str] = mapped_column(NVARCHAR(255), nullable=False)
    slug: Mapped[str] = mapped_column(VARCHAR(255), nullable=False)
    description: Mapped[str | None] = mapped_column(NVARCHAR(None), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("product_id", name="PK_Product"),
        ForeignKeyConstraint(
            ["category_id"],
            ["Catalog.Category.category_id"],
            name="FK_Product_Category",
        ),
        UniqueConstraint("slug", name="UQ_Product_Slug"),
        Index("IX_Product_CategoryId_IsActive", "category_id", "is_active"),
        {"schema": "Catalog"},
    )


class ProductVariant(Base):
    __tablename__ = "ProductVariant"
    variant_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    color: Mapped[str | None] = mapped_column(NVARCHAR(50), nullable=True)
    size: Mapped[str | None] = mapped_column(NVARCHAR(50), nullable=True)
    base_price: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    discount_price: Mapped[Decimal | None] = mapped_column(
        DECIMAL(12, 2), nullable=True
    )
    kdv_rate: Mapped[Decimal] = mapped_column(DECIMAL(5, 2), nullable=False)
    sku: Mapped[str] = mapped_column(VARCHAR(100), nullable=False)
    stock: Mapped[int] = mapped_column(
        INTEGER, nullable=False, server_default=text("0")
    )
    is_active: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("variant_id", name="PK_ProductVariant"),
        ForeignKeyConstraint(
            ["product_id"],
            ["Catalog.Product.product_id"],
            name="FK_ProductVariant_Product",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "product_id", "color", "size", name="UQ_ProductVariant_ProductId_Color_Size"
        ),
        UniqueConstraint(
            "product_id", "variant_id", name="UQ_ProductVariant_ProductId_VariantId"
        ),
        UniqueConstraint("sku", name="UQ_ProductVariant_Sku"),
        CheckConstraint("base_price > 0", name="CHK_ProductVariant_BasePrice"),
        CheckConstraint(
            "discount_price IS NULL OR "
            "(discount_price > 0 AND discount_price < base_price)",
            name="CHK_ProductVariant_DiscountPrice",
        ),
        CheckConstraint("kdv_rate >= 0", name="CHK_ProductVariant_KdvRate"),
        CheckConstraint("stock >= 0", name="CHK_ProductVariant_Stock"),
        {"schema": "Catalog"},
    )


class ProductImage(Base):
    __tablename__ = "ProductImage"
    image_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    product_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    variant_id: Mapped[int | None] = mapped_column(BIGINT, nullable=True)
    image_url: Mapped[str] = mapped_column(VARCHAR(500), nullable=False)
    alt_text: Mapped[str | None] = mapped_column(NVARCHAR(255), nullable=True)
    display_order: Mapped[int] = mapped_column(
        INTEGER, nullable=False, server_default=text("0")
    )
    is_primary: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )

    __table_args__ = (
        PrimaryKeyConstraint("image_id", name="PK_ProductImage"),
        ForeignKeyConstraint(
            ["product_id"],
            ["Catalog.Product.product_id"],
            name="FK_ProductImage_Product",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["product_id", "variant_id"],
            ["Catalog.ProductVariant.product_id", "Catalog.ProductVariant.variant_id"],
            name="FK_ProductImage_ProductVariant",
        ),
        CheckConstraint("display_order >= 0", name="CHK_ProductImage_DisplayOrder"),
        Index(
            "UX_ProductImage_ProductId_Primary",
            "product_id",
            unique=True,
            mssql_where=text("is_primary = 1 AND variant_id IS NULL"),
        ),
        Index(
            "UX_ProductImage_VariantId_Primary",
            "variant_id",
            unique=True,
            mssql_where=text("is_primary = 1 AND variant_id IS NOT NULL"),
        ),
        Index("IX_ProductImage_ProductId_DisplayOrder", "product_id", "display_order"),
        {"schema": "Catalog"},
    )


class Cart(Base):
    __tablename__ = "Cart"
    cart_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("cart_id", name="PK_Cart"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_Cart_Person",
            ondelete="CASCADE",
        ),
        UniqueConstraint("person_id", name="UQ_Cart_PersonId"),
        {"schema": "Shopping"},
    )


class CartItem(Base):
    __tablename__ = "CartItem"
    cart_item_id: Mapped[int] = mapped_column(
        BIGINT, autoincrement=True, nullable=False
    )
    cart_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    variant_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    quantity: Mapped[int] = mapped_column(INTEGER, nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("cart_item_id", name="PK_CartItem"),
        ForeignKeyConstraint(
            ["cart_id"],
            ["Shopping.Cart.cart_id"],
            name="FK_CartItem_Cart",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["variant_id"],
            ["Catalog.ProductVariant.variant_id"],
            name="FK_CartItem_ProductVariant",
            ondelete="CASCADE",
        ),
        UniqueConstraint("cart_id", "variant_id", name="UQ_CartItem_CartId_VariantId"),
        CheckConstraint("quantity >= 1", name="CHK_CartItem_Quantity"),
        Index("IX_CartItem_VariantId", "variant_id"),
        {"schema": "Shopping"},
    )


class Wishlist(Base):
    __tablename__ = "Wishlist"
    wishlist_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("wishlist_id", name="PK_Wishlist"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_Wishlist_Person",
            ondelete="CASCADE",
        ),
        UniqueConstraint("person_id", name="UQ_Wishlist_PersonId"),
        {"schema": "Shopping"},
    )


class WishlistItem(Base):
    __tablename__ = "WishlistItem"
    wishlist_item_id: Mapped[int] = mapped_column(
        BIGINT, autoincrement=True, nullable=False
    )
    wishlist_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    variant_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )

    __table_args__ = (
        PrimaryKeyConstraint("wishlist_item_id", name="PK_WishlistItem"),
        ForeignKeyConstraint(
            ["wishlist_id"],
            ["Shopping.Wishlist.wishlist_id"],
            name="FK_WishlistItem_Wishlist",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["variant_id"],
            ["Catalog.ProductVariant.variant_id"],
            name="FK_WishlistItem_ProductVariant",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "wishlist_id", "variant_id", name="UQ_WishlistItem_WishlistId_VariantId"
        ),
        Index("IX_WishlistItem_VariantId", "variant_id"),
        {"schema": "Shopping"},
    )


class Coupon(Base):
    __tablename__ = "Coupon"
    coupon_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    code: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    name: Mapped[str] = mapped_column(NVARCHAR(150), nullable=False)
    description: Mapped[str | None] = mapped_column(NVARCHAR(None), nullable=True)
    discount_type: Mapped[str] = mapped_column(VARCHAR(20), nullable=False)
    discount_value: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    max_discount: Mapped[Decimal | None] = mapped_column(DECIMAL(12, 2), nullable=True)
    min_order_amount: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2), nullable=False, server_default=text("0")
    )
    usage_limit_total: Mapped[int | None] = mapped_column(INTEGER, nullable=True)
    usage_limit_per_person: Mapped[int] = mapped_column(
        INTEGER, nullable=False, server_default=text("1")
    )
    valid_from: Mapped[datetime] = mapped_column(DATETIME2, nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DATETIME2, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        BIT, nullable=False, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("coupon_id", name="PK_Coupon"),
        UniqueConstraint("code", name="UQ_Coupon_Code"),
        CheckConstraint(
            "discount_type IN ('Percentage', 'Fixed Amount')",
            name="CHK_Coupon_DiscountType",
        ),
        CheckConstraint(
            "discount_value > 0 AND "
            "(discount_type <> 'Percentage' OR discount_value <= 100)",
            name="CHK_Coupon_DiscountValue",
        ),
        CheckConstraint(
            "max_discount IS NULL OR max_discount > 0",
            name="CHK_Coupon_MaxDiscount",
        ),
        CheckConstraint("min_order_amount >= 0", name="CHK_Coupon_MinOrderAmount"),
        CheckConstraint(
            "usage_limit_total IS NULL OR usage_limit_total >= 1",
            name="CHK_Coupon_UsageLimitTotal",
        ),
        CheckConstraint(
            "usage_limit_per_person >= 1", name="CHK_Coupon_UsageLimitPerPerson"
        ),
        CheckConstraint("valid_until > valid_from", name="CHK_Coupon_ValidUntil"),
        {"schema": "Shopping", "implicit_returning": False},
    )


class Order(Base):
    __tablename__ = "Order"
    order_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    order_number: Mapped[str] = mapped_column(VARCHAR(50), nullable=False)
    status: Mapped[str] = mapped_column(
        VARCHAR(20), nullable=False, server_default="Pending"
    )
    subtotal: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    total_discount: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2), nullable=False, server_default=text("0")
    )
    total_kdv: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    shipping_cost: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2), nullable=False, server_default=text("0")
    )
    total_price: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    shipping_address_snapshot: Mapped[str] = mapped_column(
        NVARCHAR(None), nullable=False
    )
    billing_snapshot: Mapped[str] = mapped_column(NVARCHAR(None), nullable=False)
    billing_tc_no: Mapped[str | None] = mapped_column(
        CHAR(11, collation="Latin1_General_BIN2"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("order_id", name="PK_Order"),
        ForeignKeyConstraint(
            ["person_id"], ["Account.Person.person_id"], name="FK_Order_Person"
        ),
        UniqueConstraint("order_number", name="UQ_Order_OrderNumber"),
        CheckConstraint(
            "status IN ('Pending', 'Paid', 'Preparing', 'Shipped', 'Delivered', "
            "'Cancelled', 'Returned', 'Refunded')",
            name="CHK_Order_Status",
        ),
        CheckConstraint("subtotal > 0", name="CHK_Order_Subtotal"),
        CheckConstraint("total_discount >= 0", name="CHK_Order_TotalDiscount"),
        CheckConstraint("total_kdv >= 0", name="CHK_Order_TotalKdv"),
        CheckConstraint("shipping_cost >= 0", name="CHK_Order_ShippingCost"),
        CheckConstraint(
            "total_price >= 0 AND "
            "total_price = subtotal - total_discount + shipping_cost",
            name="CHK_Order_TotalPrice",
        ),
        Index(
            "IX_Order_PersonId_CreatedAt",
            "person_id",
            text("created_at DESC"),
        ),
        Index(
            "IX_Order_Status_CreatedAt",
            "status",
            text("created_at DESC"),
            mssql_include=["order_number", "total_price"],
        ),
        {"schema": "Sales", "implicit_returning": False},
    )


class OrderItem(Base):
    __tablename__ = "OrderItem"
    order_item_id: Mapped[int] = mapped_column(
        BIGINT, autoincrement=True, nullable=False
    )
    order_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    variant_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    product_name_snapshot: Mapped[str] = mapped_column(NVARCHAR(255), nullable=False)
    sku_snapshot: Mapped[str] = mapped_column(VARCHAR(100), nullable=False)
    color_snapshot: Mapped[str | None] = mapped_column(NVARCHAR(50), nullable=True)
    size_snapshot: Mapped[str | None] = mapped_column(NVARCHAR(50), nullable=True)
    quantity: Mapped[int] = mapped_column(INTEGER, nullable=False)
    base_unit_price: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    coupon_discount: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2), nullable=False, server_default=text("0")
    )
    kdv_rate: Mapped[Decimal] = mapped_column(DECIMAL(5, 2), nullable=False)
    total_kdv: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    total_price: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("order_item_id", name="PK_OrderItem"),
        ForeignKeyConstraint(
            ["order_id"],
            ["Sales.Order.order_id"],
            name="FK_OrderItem_Order",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["variant_id"],
            ["Catalog.ProductVariant.variant_id"],
            name="FK_OrderItem_ProductVariant",
        ),
        CheckConstraint("quantity >= 1", name="CHK_OrderItem_Quantity"),
        CheckConstraint("base_unit_price > 0", name="CHK_OrderItem_BaseUnitPrice"),
        CheckConstraint(
            "unit_price > 0 AND unit_price <= base_unit_price",
            name="CHK_OrderItem_UnitPrice",
        ),
        CheckConstraint("kdv_rate >= 0", name="CHK_OrderItem_KdvRate"),
        CheckConstraint(
            "coupon_discount >= 0 AND coupon_discount <= unit_price * quantity",
            name="CHK_OrderItem_CouponDiscount",
        ),
        CheckConstraint(
            "total_price >= 0 AND "
            "total_price = unit_price * quantity - coupon_discount",
            name="CHK_OrderItem_TotalPrice",
        ),
        CheckConstraint(
            "total_kdv >= 0 AND "
            "ABS(total_kdv - (total_price - total_price / (1 + kdv_rate / 100))) < 0.01",
            name="CHK_OrderItem_TotalKdv",
        ),
        Index("IX_OrderItem_OrderId", "order_id"),
        Index(
            "IX_OrderItem_VariantId",
            "variant_id",
            mssql_include=["quantity", "total_price"],
        ),
        {"schema": "Sales"},
    )


class CouponUsage(Base):
    __tablename__ = "CouponUsage"
    coupon_usage_id: Mapped[int] = mapped_column(
        BIGINT, autoincrement=True, nullable=False
    )
    coupon_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    order_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    discount_applied: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    used_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )

    __table_args__ = (
        PrimaryKeyConstraint("coupon_usage_id", name="PK_CouponUsage"),
        ForeignKeyConstraint(
            ["coupon_id"], ["Shopping.Coupon.coupon_id"], name="FK_CouponUsage_Coupon"
        ),
        ForeignKeyConstraint(
            ["person_id"], ["Account.Person.person_id"], name="FK_CouponUsage_Person"
        ),
        ForeignKeyConstraint(
            ["order_id"], ["Sales.Order.order_id"], name="FK_CouponUsage_Order"
        ),
        UniqueConstraint("order_id", name="UQ_CouponUsage_OrderId"),
        CheckConstraint("discount_applied > 0", name="CHK_CouponUsage_DiscountApplied"),
        Index("IX_CouponUsage_CouponId_PersonId", "coupon_id", "person_id"),
        {"schema": "Shopping"},
    )


class Payment(Base):
    __tablename__ = "Payment"
    payment_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    order_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    parent_payment_id: Mapped[int | None] = mapped_column(BIGINT, nullable=True)
    provider_txn_id: Mapped[str | None] = mapped_column(VARCHAR(255), nullable=True)
    type: Mapped[str] = mapped_column(VARCHAR(15), nullable=False)
    method: Mapped[str] = mapped_column(VARCHAR(20), nullable=False)
    status: Mapped[str] = mapped_column(
        VARCHAR(15), nullable=False, server_default="Pending"
    )
    amount: Mapped[Decimal] = mapped_column(DECIMAL(12, 2), nullable=False)
    installment_count: Mapped[int] = mapped_column(
        INTEGER, nullable=False, server_default=text("1")
    )
    failure_reason: Mapped[str | None] = mapped_column(NVARCHAR(255), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("payment_id", name="PK_Payment"),
        ForeignKeyConstraint(
            ["order_id"], ["Sales.Order.order_id"], name="FK_Payment_Order"
        ),
        ForeignKeyConstraint(
            ["parent_payment_id"],
            ["Sales.Payment.payment_id"],
            name="FK_Payment_Parent",
        ),
        CheckConstraint("type IN ('Charge', 'Refund')", name="CHK_Payment_Type"),
        CheckConstraint(
            "method IN ('Credit Card', 'Bank Transfer', 'Debit Card')",
            name="CHK_Payment_Method",
        ),
        CheckConstraint(
            "status IN ('Pending', 'Succeeded', 'Failed', 'Refunded')",
            name="CHK_Payment_Status",
        ),
        CheckConstraint("amount > 0", name="CHK_Payment_Amount"),
        CheckConstraint(
            "installment_count >= 1 AND "
            "(installment_count = 1 OR (type = 'Charge' AND method = 'Credit Card'))",
            name="CHK_Payment_InstallmentCount",
        ),
        CheckConstraint(
            "(type = 'Charge' AND parent_payment_id IS NULL) OR "
            "(type = 'Refund' AND parent_payment_id IS NOT NULL)",
            name="CHK_Payment_Parent",
        ),
        Index(
            "UX_Payment_ProviderTxnId",
            "provider_txn_id",
            unique=True,
            mssql_where=text("provider_txn_id IS NOT NULL"),
        ),
        Index(
            "UX_Payment_ParentPaymentId",
            "parent_payment_id",
            unique=True,
            mssql_where=text("parent_payment_id IS NOT NULL"),
        ),
        Index("IX_Payment_OrderId", "order_id"),
        {"schema": "Sales", "implicit_returning": False},
    )


class Shipment(Base):
    __tablename__ = "Shipment"
    shipment_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    order_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    type: Mapped[str] = mapped_column(VARCHAR(15), nullable=False)
    carrier: Mapped[str] = mapped_column(NVARCHAR(100), nullable=False)
    tracking_number: Mapped[str | None] = mapped_column(VARCHAR(100), nullable=True)
    tracking_url: Mapped[str | None] = mapped_column(VARCHAR(500), nullable=True)
    status: Mapped[str] = mapped_column(
        VARCHAR(20), nullable=False, server_default="Preparing"
    )
    shipped_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("shipment_id", name="PK_Shipment"),
        ForeignKeyConstraint(
            ["order_id"], ["Sales.Order.order_id"], name="FK_Shipment_Order"
        ),
        UniqueConstraint("order_id", "type", name="UQ_Shipment_OrderId_Type"),
        CheckConstraint("type IN ('Outbound', 'Return')", name="CHK_Shipment_Type"),
        CheckConstraint(
            "status IN ('Preparing', 'Shipped', 'In Transit', 'Delivered', "
            "'Returned', 'Cancelled')",
            name="CHK_Shipment_Status",
        ),
        Index(
            "UX_Shipment_TrackingNumber",
            "tracking_number",
            unique=True,
            mssql_where=text("tracking_number IS NOT NULL"),
        ),
        {"schema": "Shipping"},
    )


class ShipmentItem(Base):
    __tablename__ = "ShipmentItem"
    shipment_item_id: Mapped[int] = mapped_column(
        BIGINT, autoincrement=True, nullable=False
    )
    shipment_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    order_item_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    quantity: Mapped[int] = mapped_column(INTEGER, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("shipment_item_id", name="PK_ShipmentItem"),
        ForeignKeyConstraint(
            ["shipment_id"],
            ["Shipping.Shipment.shipment_id"],
            name="FK_ShipmentItem_Shipment",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["order_item_id"],
            ["Sales.OrderItem.order_item_id"],
            name="FK_ShipmentItem_OrderItem",
        ),
        UniqueConstraint(
            "shipment_id",
            "order_item_id",
            name="UQ_ShipmentItem_ShipmentId_OrderItemId",
        ),
        CheckConstraint("quantity >= 1", name="CHK_ShipmentItem_Quantity"),
        Index("IX_ShipmentItem_OrderItemId", "order_item_id"),
        {"schema": "Shipping", "implicit_returning": False},
    )


class Comment(Base):
    __tablename__ = "Comment"
    comment_id: Mapped[int] = mapped_column(BIGINT, autoincrement=True, nullable=False)
    person_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    variant_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    order_item_id: Mapped[int | None] = mapped_column(BIGINT, nullable=True)
    rating: Mapped[int] = mapped_column(INTEGER, nullable=False)
    text: Mapped[str | None] = mapped_column("text", NVARCHAR(None), nullable=True)
    status: Mapped[str] = mapped_column(
        VARCHAR(15), nullable=False, server_default="Pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME2, nullable=False, server_default=func.sysutcdatetime()
    )
    updated_at: Mapped[datetime | None] = mapped_column(DATETIME2, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("comment_id", name="PK_Comment"),
        ForeignKeyConstraint(
            ["person_id"],
            ["Account.Person.person_id"],
            name="FK_Comment_Person",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["variant_id"],
            ["Catalog.ProductVariant.variant_id"],
            name="FK_Comment_ProductVariant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["order_item_id"],
            ["Sales.OrderItem.order_item_id"],
            name="FK_Comment_OrderItem",
            ondelete="SET NULL",
        ),
        UniqueConstraint(
            "person_id", "variant_id", name="UQ_Comment_PersonId_VariantId"
        ),
        CheckConstraint("rating BETWEEN 1 AND 5", name="CHK_Comment_Rating"),
        CheckConstraint(
            "[text] IS NULL OR [text] LIKE N'%[^ ' + NCHAR(9) + NCHAR(10) "
            "+ NCHAR(13) + N']%'",
            name="CHK_Comment_Text",
        ),
        CheckConstraint(
            "status IN ('Pending', 'Approved', 'Rejected')",
            name="CHK_Comment_Status",
        ),
        Index(
            "UX_Comment_OrderItemId",
            "order_item_id",
            unique=True,
            mssql_where=literal_column("order_item_id IS NOT NULL"),
        ),
        Index(
            "IX_Comment_VariantId_Status_CreatedAt",
            "variant_id",
            "status",
            "created_at",
        ),
        {"schema": "Catalog", "implicit_returning": False},
    )
