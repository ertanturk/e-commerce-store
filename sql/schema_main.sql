USE [Project-Main];
GO

IF SCHEMA_ID(N'Account') IS NULL EXEC(N'CREATE SCHEMA [Account]');
IF SCHEMA_ID(N'Catalog') IS NULL EXEC(N'CREATE SCHEMA [Catalog]');
IF SCHEMA_ID(N'Sales') IS NULL EXEC(N'CREATE SCHEMA [Sales]');
IF SCHEMA_ID(N'Shipping') IS NULL EXEC(N'CREATE SCHEMA [Shipping]');
IF SCHEMA_ID(N'Shopping') IS NULL EXEC(N'CREATE SCHEMA [Shopping]');
GO

-- Account
IF OBJECT_ID(N'dbo.Address', N'U') IS NOT NULL ALTER SCHEMA [Account] TRANSFER dbo.[Address];
IF OBJECT_ID(N'dbo.Person', N'U') IS NOT NULL ALTER SCHEMA [Account] TRANSFER dbo.[Person];
IF OBJECT_ID(N'dbo.PhoneNumber', N'U') IS NOT NULL ALTER SCHEMA [Account] TRANSFER dbo.[PhoneNumber];
IF OBJECT_ID(N'dbo.Token', N'U') IS NOT NULL ALTER SCHEMA [Account] TRANSFER dbo.[Token];
IF OBJECT_ID(N'dbo.Verification', N'U') IS NOT NULL ALTER SCHEMA [Account] TRANSFER dbo.[Verification];

-- Catalog
IF OBJECT_ID(N'dbo.Category', N'U') IS NOT NULL ALTER SCHEMA [Catalog] TRANSFER dbo.[Category];
IF OBJECT_ID(N'dbo.Comment', N'U') IS NOT NULL ALTER SCHEMA [Catalog] TRANSFER dbo.[Comment];
IF OBJECT_ID(N'dbo.Product', N'U') IS NOT NULL ALTER SCHEMA [Catalog] TRANSFER dbo.[Product];
IF OBJECT_ID(N'dbo.ProductImage', N'U') IS NOT NULL ALTER SCHEMA [Catalog] TRANSFER dbo.[ProductImage];
IF OBJECT_ID(N'dbo.ProductVariant', N'U') IS NOT NULL ALTER SCHEMA [Catalog] TRANSFER dbo.[ProductVariant];

-- Sales
IF OBJECT_ID(N'dbo.eArchive', N'U') IS NOT NULL ALTER SCHEMA [Sales] TRANSFER dbo.[eArchive];
IF OBJECT_ID(N'dbo.Order', N'U') IS NOT NULL ALTER SCHEMA [Sales] TRANSFER dbo.[Order];
IF OBJECT_ID(N'dbo.OrderItem', N'U') IS NOT NULL ALTER SCHEMA [Sales] TRANSFER dbo.[OrderItem];
IF OBJECT_ID(N'dbo.Payment', N'U') IS NOT NULL ALTER SCHEMA [Sales] TRANSFER dbo.[Payment];

-- Shipping
IF OBJECT_ID(N'dbo.Shipment', N'U') IS NOT NULL ALTER SCHEMA [Shipping] TRANSFER dbo.[Shipment];
IF OBJECT_ID(N'dbo.ShipmentItem', N'U') IS NOT NULL ALTER SCHEMA [Shipping] TRANSFER dbo.[ShipmentItem];

-- Shopping
IF OBJECT_ID(N'dbo.Cart', N'U') IS NOT NULL ALTER SCHEMA [Shopping] TRANSFER dbo.[Cart];
IF OBJECT_ID(N'dbo.CartItem', N'U') IS NOT NULL ALTER SCHEMA [Shopping] TRANSFER dbo.[CartItem];
IF OBJECT_ID(N'dbo.Coupon', N'U') IS NOT NULL ALTER SCHEMA [Shopping] TRANSFER dbo.[Coupon];
IF OBJECT_ID(N'dbo.CouponUsage', N'U') IS NOT NULL ALTER SCHEMA [Shopping] TRANSFER dbo.[CouponUsage];
IF OBJECT_ID(N'dbo.Wishlist', N'U') IS NOT NULL ALTER SCHEMA [Shopping] TRANSFER dbo.[Wishlist];
IF OBJECT_ID(N'dbo.WishlistItem', N'U') IS NOT NULL ALTER SCHEMA [Shopping] TRANSFER dbo.[WishlistItem];
GO
