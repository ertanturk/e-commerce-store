CREATE TABLE [Account].[Person] (
    person_id BIGINT IDENTITY(1,1) NOT NULL,
    role VARCHAR(10) NOT NULL DEFAULT 'Customer',
    username VARCHAR(20) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    first_name NVARCHAR(255) NOT NULL,
    middle_name NVARCHAR(255) NULL,
    last_name NVARCHAR(255) NOT NULL,
    email VARCHAR(255) NOT NULL,
    status VARCHAR(15) NOT NULL CONSTRAINT DF_Person_Status DEFAULT 'Active',
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Person_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Person PRIMARY KEY (person_id),
    CONSTRAINT UQ_Person_Username UNIQUE (username),
    CONSTRAINT UQ_Person_Email UNIQUE (email),
    CONSTRAINT CHK_Person_Role CHECK (role IN ('Customer', 'Admin')),
    CONSTRAINT CHK_Person_Status CHECK (status IN ('Active', 'Inactive', 'Deleted'))
);

CREATE TABLE [Account].[PhoneNumber] (
    phone_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    calling_code VARCHAR(4) NOT NULL,
    phone_number VARCHAR(20) NOT NULL,
    is_primary BIT NOT NULL CONSTRAINT DF_PhoneNumber_IsPrimary DEFAULT 0,

    CONSTRAINT PK_PhoneNumber PRIMARY KEY (phone_id),
    CONSTRAINT FK_PhoneNumber_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT UQ_PhoneNumber_CallingCode_PhoneNumber UNIQUE (calling_code, phone_number),
    CONSTRAINT CHK_PhoneNumber_CallingCode CHECK (
        LEN(calling_code) BETWEEN 1 AND 3
        AND calling_code NOT LIKE '%[^0-9]%'
    )
);

CREATE UNIQUE INDEX UX_PhoneNumber_PersonId_Primary
ON [Account].[PhoneNumber](person_id)
WHERE is_primary = 1;

CREATE INDEX IX_PhoneNumber_PersonId
ON [Account].[PhoneNumber](person_id);

CREATE TABLE [Account].[Verification] (
    verification_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    type VARCHAR(50) NOT NULL,
    target_value VARCHAR(255) NOT NULL,
    code_hash VARCHAR(255) NOT NULL,
    expires_at DATETIME2 NOT NULL,
    attempt_count INT NOT NULL CONSTRAINT DF_Verification_AttemptCount DEFAULT 0,
    verified_at DATETIME2 NULL,

    CONSTRAINT PK_Verification PRIMARY KEY (verification_id),
    CONSTRAINT FK_Verification_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT CHK_Verification_Type CHECK (type IN ('Phone', 'Email')),
    CONSTRAINT CHK_Verification_Attempt CHECK (attempt_count >= 0)
);
GO

CREATE UNIQUE INDEX UX_Verification_PersonId_Type_TargetValue
ON [Account].[Verification](person_id, type, target_value)
WHERE verified_at IS NOT NULL;

CREATE INDEX IX_Verification_PersonId_Type
ON [Account].[Verification](person_id, type);

CREATE TABLE [Sales].[eArchive] (
    earchive_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    customer_type VARCHAR(15) NOT NULL,
    company_title NVARCHAR(255) NULL,
    tc_no CHAR(11) COLLATE Latin1_General_BIN2
        ENCRYPTED WITH (
            COLUMN_ENCRYPTION_KEY = [CEK_Auto1],
            ENCRYPTION_TYPE = Deterministic,
            ALGORITHM = 'AEAD_AES_256_CBC_HMAC_SHA_256'
        ) NULL,
    tax_office NVARCHAR(100) NULL,
    tax_number VARCHAR(10) NULL,

    CONSTRAINT PK_eArchive PRIMARY KEY (earchive_id),
    CONSTRAINT FK_eArchive_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT UQ_eArchive_PersonId UNIQUE (person_id),
    CONSTRAINT CHK_eArchive_Type CHECK (customer_type IN ('Individual', 'Company')),
    CONSTRAINT CHK_eArchive_Individual CHECK (
        customer_type <> 'Individual' OR (tc_no IS NOT NULL AND company_title IS NULL AND tax_office IS NULL AND tax_number IS NULL)
    ),
    CONSTRAINT CHK_eArchive_Company CHECK (
        customer_type <> 'Company' OR (tc_no IS NULL AND company_title IS NOT NULL AND tax_office IS NOT NULL AND tax_number IS NOT NULL)
    ),
    CONSTRAINT CHK_eArchive_TaxNumber_Format CHECK (
        tax_number IS NULL OR (LEN(tax_number) = 10 AND tax_number NOT LIKE '%[^0-9]%')
    )
);

CREATE TABLE [Account].[Address] (
    address_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    title NVARCHAR(100) NOT NULL,
    recipient_name NVARCHAR(255) NOT NULL,
    recipient_phone VARCHAR(25) NOT NULL,
    country NVARCHAR(100) NOT NULL CONSTRAINT DF_Address_Country DEFAULT N'Türkiye',
    province NVARCHAR(100) NOT NULL,
    district NVARCHAR(100) NOT NULL,
    neighborhood NVARCHAR(100) NOT NULL,
    street NVARCHAR(150) NOT NULL,
    building_no VARCHAR(20) NOT NULL,
    apartment_no VARCHAR(20) NULL,
    zip_code VARCHAR(20) NOT NULL,
    is_default BIT NOT NULL CONSTRAINT DF_Address_IsDefault DEFAULT 0,

    CONSTRAINT PK_Address PRIMARY KEY (address_id),
    CONSTRAINT FK_Address_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT CHK_Address_Country CHECK (country = N'Türkiye')
);

CREATE UNIQUE INDEX UX_Address_PersonId_Default
ON [Account].[Address](person_id)
WHERE is_default = 1;

CREATE INDEX IX_Address_PersonId
ON [Account].[Address](person_id);

CREATE TABLE [Account].[Token] (
    token_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    token_hash VARCHAR(255) NOT NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Token_CreatedAt DEFAULT SYSUTCDATETIME(),
    expires_at DATETIME2 NOT NULL,
    revoked_at DATETIME2 NULL,
    ip_address VARCHAR(45) NULL,

    CONSTRAINT PK_Token PRIMARY KEY (token_id),
    CONSTRAINT FK_Token_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT UQ_Token_Hash UNIQUE (token_hash),
    CONSTRAINT CHK_Token_ExpiresAt CHECK (expires_at > created_at)
);

CREATE INDEX IX_Token_PersonId_Active
ON [Account].[Token](person_id)
WHERE revoked_at IS NULL;

CREATE TABLE [Catalog].[Category] (
    category_id BIGINT IDENTITY(1,1) NOT NULL,
    parent_id BIGINT NULL,
    name NVARCHAR(150) NOT NULL,
    slug VARCHAR(180) NOT NULL,
    description NVARCHAR(MAX) NULL,
    is_active BIT NOT NULL CONSTRAINT DF_Category_IsActive DEFAULT 1,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Category_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Category PRIMARY KEY (category_id),
    CONSTRAINT FK_Category_Parent FOREIGN KEY (parent_id) REFERENCES [Catalog].[Category](category_id),
    CONSTRAINT UQ_Category_Slug UNIQUE (slug),
    CONSTRAINT CHK_Category_Parent CHECK (parent_id <> category_id)
);

CREATE INDEX IX_Category_ParentId
ON [Catalog].[Category](parent_id);

CREATE TABLE [Catalog].[Product] (
    product_id BIGINT IDENTITY(1,1) NOT NULL,
    category_id BIGINT NOT NULL,
    name NVARCHAR(255) NOT NULL,
    slug VARCHAR(255) NOT NULL,
    description NVARCHAR(MAX) NULL,
    is_active BIT NOT NULL CONSTRAINT DF_Product_IsActive DEFAULT 1,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Product_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Product PRIMARY KEY (product_id),
    CONSTRAINT FK_Product_Category FOREIGN KEY (category_id) REFERENCES [Catalog].[Category](category_id),
    CONSTRAINT UQ_Product_Slug UNIQUE (slug)
);

CREATE INDEX IX_Product_CategoryId_IsActive
ON [Catalog].[Product](category_id, is_active);

CREATE TABLE [Catalog].[ProductVariant] (
    variant_id BIGINT IDENTITY(1,1) NOT NULL,
    product_id BIGINT NOT NULL,
    color NVARCHAR(50) NULL,
    size NVARCHAR(50) NULL,
    base_price DECIMAL(12,2) NOT NULL,
    discount_price DECIMAL(12,2) NULL,
    kdv_rate DECIMAL(5,2) NOT NULL,
    sku VARCHAR(100) NOT NULL,
    stock INT NOT NULL CONSTRAINT DF_ProductVariant_Stock DEFAULT 0,
    is_active BIT NOT NULL CONSTRAINT DF_ProductVariant_IsActive DEFAULT 1,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_ProductVariant_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_ProductVariant PRIMARY KEY (variant_id),
    CONSTRAINT FK_ProductVariant_Product FOREIGN KEY (product_id) REFERENCES [Catalog].[Product](product_id) ON DELETE CASCADE,
    CONSTRAINT UQ_ProductVariant_ProductId_Color_Size UNIQUE (product_id, color, size),
    CONSTRAINT UQ_ProductVariant_ProductId_VariantId UNIQUE (product_id, variant_id),
    CONSTRAINT UQ_ProductVariant_Sku UNIQUE (sku),
    CONSTRAINT CHK_ProductVariant_BasePrice CHECK (base_price > 0),
    CONSTRAINT CHK_ProductVariant_DiscountPrice CHECK (
        discount_price IS NULL OR (discount_price > 0 AND discount_price < base_price)
    ),
    CONSTRAINT CHK_ProductVariant_KdvRate CHECK (kdv_rate >= 0),
    CONSTRAINT CHK_ProductVariant_Stock CHECK (stock >= 0)
);

CREATE TABLE [Catalog].[ProductImage] (
    image_id BIGINT IDENTITY(1,1) NOT NULL,
    product_id BIGINT NOT NULL,
    variant_id BIGINT NULL,
    image_url VARCHAR(500) NOT NULL,
    alt_text NVARCHAR(255) NULL,
    display_order INT NOT NULL CONSTRAINT DF_ProductImage_DisplayOrder DEFAULT 0,
    is_primary BIT NOT NULL CONSTRAINT DF_ProductImage_IsPrimary DEFAULT 0,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_ProductImage_CreatedAt DEFAULT SYSUTCDATETIME(),

    CONSTRAINT PK_ProductImage PRIMARY KEY (image_id),
    CONSTRAINT FK_ProductImage_Product FOREIGN KEY (product_id) REFERENCES [Catalog].[Product](product_id) ON DELETE CASCADE,
    CONSTRAINT FK_ProductImage_ProductVariant FOREIGN KEY (product_id, variant_id) REFERENCES [Catalog].[ProductVariant](product_id, variant_id),
    CONSTRAINT CHK_ProductImage_DisplayOrder CHECK (display_order >= 0)
);

CREATE UNIQUE INDEX UX_ProductImage_ProductId_Primary
ON [Catalog].[ProductImage](product_id)
WHERE is_primary = 1 AND variant_id IS NULL;

CREATE UNIQUE INDEX UX_ProductImage_VariantId_Primary
ON [Catalog].[ProductImage](variant_id)
WHERE is_primary = 1 AND variant_id IS NOT NULL;

CREATE INDEX IX_ProductImage_ProductId_DisplayOrder
ON [Catalog].[ProductImage](product_id, display_order);

CREATE TABLE [Shopping].[Cart] (
    cart_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Cart_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Cart PRIMARY KEY (cart_id),
    CONSTRAINT FK_Cart_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT UQ_Cart_PersonId UNIQUE (person_id)
);

CREATE TABLE [Shopping].[CartItem] (
    cart_item_id BIGINT IDENTITY(1,1) NOT NULL,
    cart_id BIGINT NOT NULL,
    variant_id BIGINT NOT NULL,
    quantity INT NOT NULL,
    added_at DATETIME2 NOT NULL CONSTRAINT DF_CartItem_AddedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_CartItem PRIMARY KEY (cart_item_id),
    CONSTRAINT FK_CartItem_Cart FOREIGN KEY (cart_id) REFERENCES [Shopping].[Cart](cart_id) ON DELETE CASCADE,
    CONSTRAINT FK_CartItem_ProductVariant FOREIGN KEY (variant_id) REFERENCES [Catalog].[ProductVariant](variant_id) ON DELETE CASCADE,
    CONSTRAINT UQ_CartItem_CartId_VariantId UNIQUE (cart_id, variant_id),
    CONSTRAINT CHK_CartItem_Quantity CHECK (quantity >= 1)
);

CREATE INDEX IX_CartItem_VariantId
ON [Shopping].[CartItem](variant_id);

CREATE TABLE [Shopping].[Wishlist] (
    wishlist_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Wishlist_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Wishlist PRIMARY KEY (wishlist_id),
    CONSTRAINT FK_Wishlist_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT UQ_Wishlist_PersonId UNIQUE (person_id)
);

CREATE TABLE [Shopping].[WishlistItem] (
    wishlist_item_id BIGINT IDENTITY(1,1) NOT NULL,
    wishlist_id BIGINT NOT NULL,
    variant_id BIGINT NOT NULL,
    added_at DATETIME2 NOT NULL CONSTRAINT DF_WishlistItem_AddedAt DEFAULT SYSUTCDATETIME(),

    CONSTRAINT PK_WishlistItem PRIMARY KEY (wishlist_item_id),
    CONSTRAINT FK_WishlistItem_Wishlist FOREIGN KEY (wishlist_id) REFERENCES [Shopping].[Wishlist](wishlist_id) ON DELETE CASCADE,
    CONSTRAINT FK_WishlistItem_ProductVariant FOREIGN KEY (variant_id) REFERENCES [Catalog].[ProductVariant](variant_id) ON DELETE CASCADE,
    CONSTRAINT UQ_WishlistItem_WishlistId_VariantId UNIQUE (wishlist_id, variant_id)
);

CREATE INDEX IX_WishlistItem_VariantId
ON [Shopping].[WishlistItem](variant_id);

CREATE TABLE [Shopping].[Coupon] (
    coupon_id BIGINT IDENTITY(1,1) NOT NULL,
    code VARCHAR(50) NOT NULL,
    name NVARCHAR(150) NOT NULL,
    description NVARCHAR(MAX) NULL,
    discount_type VARCHAR(20) NOT NULL,
    discount_value DECIMAL(12,2) NOT NULL,
    max_discount DECIMAL(12,2) NULL,
    min_order_amount DECIMAL(12,2) NOT NULL CONSTRAINT DF_Coupon_MinOrderAmount DEFAULT 0,
    usage_limit_total INT NULL,
    usage_limit_per_person INT NOT NULL CONSTRAINT DF_Coupon_UsageLimitPerPerson DEFAULT 1,
    valid_from DATETIME2 NOT NULL,
    valid_until DATETIME2 NOT NULL,
    is_active BIT NOT NULL CONSTRAINT DF_Coupon_IsActive DEFAULT 1,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Coupon_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Coupon PRIMARY KEY (coupon_id),
    CONSTRAINT UQ_Coupon_Code UNIQUE (code),
    CONSTRAINT CHK_Coupon_DiscountType CHECK (discount_type IN ('Percentage', 'Fixed Amount')),
    CONSTRAINT CHK_Coupon_DiscountValue CHECK (
        discount_value > 0 AND (discount_type <> 'Percentage' OR discount_value <= 100)
    ),
    CONSTRAINT CHK_Coupon_MaxDiscount CHECK (max_discount IS NULL OR max_discount > 0),
    CONSTRAINT CHK_Coupon_MinOrderAmount CHECK (min_order_amount >= 0),
    CONSTRAINT CHK_Coupon_UsageLimitTotal CHECK (usage_limit_total IS NULL OR usage_limit_total >= 1),
    CONSTRAINT CHK_Coupon_UsageLimitPerPerson CHECK (usage_limit_per_person >= 1),
    CONSTRAINT CHK_Coupon_ValidUntil CHECK (valid_until > valid_from)
);

CREATE TABLE [Sales].[Order] (
    order_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    order_number VARCHAR(50) NOT NULL,
    status VARCHAR(20) NOT NULL CONSTRAINT DF_Order_Status DEFAULT 'Pending',
    subtotal DECIMAL(12,2) NOT NULL,
    total_discount DECIMAL(12,2) NOT NULL CONSTRAINT DF_Order_TotalDiscount DEFAULT 0,
    total_kdv DECIMAL(12,2) NOT NULL,
    shipping_cost DECIMAL(12,2) NOT NULL CONSTRAINT DF_Order_ShippingCost DEFAULT 0,
    total_price DECIMAL(12,2) NOT NULL,
    shipping_address_snapshot NVARCHAR(MAX) NOT NULL,
    billing_snapshot NVARCHAR(MAX) NOT NULL,
    billing_tc_no CHAR(11) COLLATE Latin1_General_BIN2
        ENCRYPTED WITH (
            COLUMN_ENCRYPTION_KEY = [CEK_Auto1],
            ENCRYPTION_TYPE = Deterministic,
            ALGORITHM = 'AEAD_AES_256_CBC_HMAC_SHA_256'
        ) NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Order_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Order PRIMARY KEY (order_id),
    CONSTRAINT FK_Order_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id),
    CONSTRAINT UQ_Order_OrderNumber UNIQUE (order_number),
    CONSTRAINT CHK_Order_Status CHECK (
        status IN ('Pending', 'Paid', 'Preparing', 'Shipped', 'Delivered', 'Cancelled', 'Returned', 'Refunded')
    ),
    CONSTRAINT CHK_Order_Subtotal CHECK (subtotal > 0),
    CONSTRAINT CHK_Order_TotalDiscount CHECK (total_discount >= 0),
    CONSTRAINT CHK_Order_TotalKdv CHECK (total_kdv >= 0),
    CONSTRAINT CHK_Order_ShippingCost CHECK (shipping_cost >= 0),
    CONSTRAINT CHK_Order_TotalPrice CHECK (
        total_price >= 0 AND total_price = subtotal - total_discount + shipping_cost
    )
);

CREATE INDEX IX_Order_PersonId_CreatedAt
ON [Sales].[Order](person_id, created_at DESC);

CREATE INDEX IX_Order_Status_CreatedAt
ON [Sales].[Order](status, created_at);

CREATE TABLE [Sales].[OrderItem] (
    order_item_id BIGINT IDENTITY(1,1) NOT NULL,
    order_id BIGINT NOT NULL,
    variant_id BIGINT NOT NULL,
    product_name_snapshot NVARCHAR(255) NOT NULL,
    sku_snapshot VARCHAR(100) NOT NULL,
    color_snapshot NVARCHAR(50) NULL,
    size_snapshot NVARCHAR(50) NULL,
    quantity INT NOT NULL,
    base_unit_price DECIMAL(12,2) NOT NULL,
    unit_price DECIMAL(12,2) NOT NULL,
    coupon_discount DECIMAL(12,2) NOT NULL CONSTRAINT DF_OrderItem_CouponDiscount DEFAULT 0,
    kdv_rate DECIMAL(5,2) NOT NULL,
    total_kdv DECIMAL(12,2) NOT NULL,
    total_price DECIMAL(12,2) NOT NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_OrderItem_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_OrderItem PRIMARY KEY (order_item_id),
    CONSTRAINT FK_OrderItem_Order FOREIGN KEY (order_id) REFERENCES [Sales].[Order](order_id) ON DELETE CASCADE,
    CONSTRAINT FK_OrderItem_ProductVariant FOREIGN KEY (variant_id) REFERENCES [Catalog].[ProductVariant](variant_id),
    CONSTRAINT CHK_OrderItem_Quantity CHECK (quantity >= 1),
    CONSTRAINT CHK_OrderItem_BaseUnitPrice CHECK (base_unit_price > 0),
    CONSTRAINT CHK_OrderItem_UnitPrice CHECK (unit_price > 0 AND unit_price <= base_unit_price),
    CONSTRAINT CHK_OrderItem_KdvRate CHECK (kdv_rate >= 0),
    CONSTRAINT CHK_OrderItem_CouponDiscount CHECK (
        coupon_discount >= 0 AND coupon_discount <= unit_price * quantity
    ),
    CONSTRAINT CHK_OrderItem_TotalPrice CHECK (
        total_price >= 0 AND total_price = unit_price * quantity - coupon_discount
    ),
    CONSTRAINT CHK_OrderItem_TotalKdv CHECK (
        total_kdv >= 0 AND ABS(total_kdv - (total_price - total_price / (1 + kdv_rate / 100))) < 0.01
    )
);

CREATE INDEX IX_OrderItem_OrderId
ON [Sales].[OrderItem](order_id);

CREATE INDEX IX_OrderItem_VariantId
ON [Sales].[OrderItem](variant_id);

CREATE TABLE [Shopping].[CouponUsage] (
    coupon_usage_id BIGINT IDENTITY(1,1) NOT NULL,
    coupon_id BIGINT NOT NULL,
    person_id BIGINT NOT NULL,
    order_id BIGINT NOT NULL,
    discount_applied DECIMAL(12,2) NOT NULL,
    used_at DATETIME2 NOT NULL CONSTRAINT DF_CouponUsage_UsedAt DEFAULT SYSUTCDATETIME(),

    CONSTRAINT PK_CouponUsage PRIMARY KEY (coupon_usage_id),
    CONSTRAINT FK_CouponUsage_Coupon FOREIGN KEY (coupon_id) REFERENCES [Shopping].[Coupon](coupon_id),
    CONSTRAINT FK_CouponUsage_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id),
    CONSTRAINT FK_CouponUsage_Order FOREIGN KEY (order_id) REFERENCES [Sales].[Order](order_id),
    CONSTRAINT UQ_CouponUsage_OrderId UNIQUE (order_id),
    CONSTRAINT CHK_CouponUsage_DiscountApplied CHECK (discount_applied > 0)
);

CREATE INDEX IX_CouponUsage_CouponId_PersonId
ON [Shopping].[CouponUsage](coupon_id, person_id);

CREATE TABLE [Sales].[Payment] (
    payment_id BIGINT IDENTITY(1,1) NOT NULL,
    order_id BIGINT NOT NULL,
    parent_payment_id BIGINT NULL,
    provider_txn_id VARCHAR(255) NULL,
    type VARCHAR(15) NOT NULL,
    method VARCHAR(20) NOT NULL,
    status VARCHAR(15) NOT NULL CONSTRAINT DF_Payment_Status DEFAULT 'Pending',
    amount DECIMAL(12,2) NOT NULL,
    installment_count INT NOT NULL CONSTRAINT DF_Payment_InstallmentCount DEFAULT 1,
    failure_reason NVARCHAR(255) NULL,
    paid_at DATETIME2 NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Payment_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Payment PRIMARY KEY (payment_id),
    CONSTRAINT FK_Payment_Order FOREIGN KEY (order_id) REFERENCES [Sales].[Order](order_id),
    CONSTRAINT FK_Payment_Parent FOREIGN KEY (parent_payment_id) REFERENCES [Sales].[Payment](payment_id),
    CONSTRAINT CHK_Payment_Type CHECK (type IN ('Charge', 'Refund')),
    CONSTRAINT CHK_Payment_Method CHECK (method IN ('Credit Card', 'Bank Transfer', 'Debit Card')),
    CONSTRAINT CHK_Payment_Status CHECK (status IN ('Pending', 'Succeeded', 'Failed', 'Refunded')),
    CONSTRAINT CHK_Payment_Amount CHECK (amount > 0),
    CONSTRAINT CHK_Payment_InstallmentCount CHECK (
        installment_count >= 1
        AND (installment_count = 1 OR (type = 'Charge' AND method = 'Credit Card'))
    ),
    CONSTRAINT CHK_Payment_Parent CHECK (
        (type = 'Charge' AND parent_payment_id IS NULL)
        OR (type = 'Refund' AND parent_payment_id IS NOT NULL)
    )
);

CREATE UNIQUE INDEX UX_Payment_ProviderTxnId
ON [Sales].[Payment](provider_txn_id)
WHERE provider_txn_id IS NOT NULL;

CREATE UNIQUE INDEX UX_Payment_ParentPaymentId
ON [Sales].[Payment](parent_payment_id)
WHERE parent_payment_id IS NOT NULL;

CREATE INDEX IX_Payment_OrderId
ON [Sales].[Payment](order_id);

CREATE TABLE [Shipping].[Shipment] (
    shipment_id BIGINT IDENTITY(1,1) NOT NULL,
    order_id BIGINT NOT NULL,
    type VARCHAR(15) NOT NULL,
    carrier NVARCHAR(100) NOT NULL,
    tracking_number VARCHAR(100) NULL,
    tracking_url VARCHAR(500) NULL,
    status VARCHAR(20) NOT NULL CONSTRAINT DF_Shipment_Status DEFAULT 'Preparing',
    shipped_at DATETIME2 NULL,
    delivered_at DATETIME2 NULL,
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Shipment_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Shipment PRIMARY KEY (shipment_id),
    CONSTRAINT FK_Shipment_Order FOREIGN KEY (order_id) REFERENCES [Sales].[Order](order_id),
    CONSTRAINT UQ_Shipment_OrderId_Type UNIQUE (order_id, type),
    CONSTRAINT CHK_Shipment_Type CHECK (type IN ('Outbound', 'Return')),
    CONSTRAINT CHK_Shipment_Status CHECK (
        status IN ('Preparing', 'Shipped', 'In Transit', 'Delivered', 'Returned', 'Cancelled')
    )
);

CREATE UNIQUE INDEX UX_Shipment_TrackingNumber
ON [Shipping].[Shipment](tracking_number)
WHERE tracking_number IS NOT NULL;

CREATE TABLE [Shipping].[ShipmentItem] (
    shipment_item_id BIGINT IDENTITY(1,1) NOT NULL,
    shipment_id BIGINT NOT NULL,
    order_item_id BIGINT NOT NULL,
    quantity INT NOT NULL,

    CONSTRAINT PK_ShipmentItem PRIMARY KEY (shipment_item_id),
    CONSTRAINT FK_ShipmentItem_Shipment FOREIGN KEY (shipment_id) REFERENCES [Shipping].[Shipment](shipment_id) ON DELETE CASCADE,
    CONSTRAINT FK_ShipmentItem_OrderItem FOREIGN KEY (order_item_id) REFERENCES [Sales].[OrderItem](order_item_id),
    CONSTRAINT UQ_ShipmentItem_ShipmentId_OrderItemId UNIQUE (shipment_id, order_item_id),
    CONSTRAINT CHK_ShipmentItem_Quantity CHECK (quantity >= 1)
);

CREATE INDEX IX_ShipmentItem_OrderItemId
ON [Shipping].[ShipmentItem](order_item_id);

CREATE TABLE [Catalog].[Comment] (
    comment_id BIGINT IDENTITY(1,1) NOT NULL,
    person_id BIGINT NOT NULL,
    variant_id BIGINT NOT NULL,
    order_item_id BIGINT NULL,
    rating INT NOT NULL,
    [text] NVARCHAR(MAX) NULL,
    status VARCHAR(15) NOT NULL CONSTRAINT DF_Comment_Status DEFAULT 'Pending',
    created_at DATETIME2 NOT NULL CONSTRAINT DF_Comment_CreatedAt DEFAULT SYSUTCDATETIME(),
    updated_at DATETIME2 NULL,

    CONSTRAINT PK_Comment PRIMARY KEY (comment_id),
    CONSTRAINT FK_Comment_Person FOREIGN KEY (person_id) REFERENCES [Account].[Person](person_id) ON DELETE CASCADE,
    CONSTRAINT FK_Comment_ProductVariant FOREIGN KEY (variant_id) REFERENCES [Catalog].[ProductVariant](variant_id) ON DELETE CASCADE,
    CONSTRAINT FK_Comment_OrderItem FOREIGN KEY (order_item_id) REFERENCES [Sales].[OrderItem](order_item_id) ON DELETE SET NULL,
    CONSTRAINT UQ_Comment_PersonId_VariantId UNIQUE (person_id, variant_id),
    CONSTRAINT CHK_Comment_Rating CHECK (rating BETWEEN 1 AND 5),
    CONSTRAINT CHK_Comment_Text CHECK (
        [text] IS NULL OR [text] LIKE N'%[^ ' + NCHAR(9) + NCHAR(10) + NCHAR(13) + N']%'
    ),
    CONSTRAINT CHK_Comment_Status CHECK (status IN ('Pending', 'Approved', 'Rejected'))
);

CREATE UNIQUE INDEX UX_Comment_OrderItemId
ON [Catalog].[Comment](order_item_id)
WHERE order_item_id IS NOT NULL;

CREATE INDEX IX_Comment_VariantId_Status_CreatedAt
ON [Catalog].[Comment](variant_id, status, created_at);
