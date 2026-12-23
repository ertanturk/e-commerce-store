-- This file is not used in the project, it is only for presentation.
USE [Project-Main];
GO

CREATE OR ALTER PROCEDURE Sales.usp_GetOrdersByStatus
    @status VARCHAR(20),
    @from DATETIME2 = '1900-01-01'
AS
BEGIN
    SET NOCOUNT ON;

    SELECT order_id, person_id, order_number, status, total_price, created_at
    FROM Sales.[Order]
    WHERE status = @status
      AND created_at >= @from
    ORDER BY created_at DESC;
END;
GO

CREATE OR ALTER PROCEDURE Catalog.usp_UpdateVariantStock
    @variant_id BIGINT,
    @stock INT
AS
BEGIN
    SET NOCOUNT ON;

    UPDATE Catalog.ProductVariant
    SET stock = @stock, updated_at = SYSUTCDATETIME()
    WHERE variant_id = @variant_id;

    IF @@ROWCOUNT = 0
        THROW 50010, 'Variant not found.', 1;

    SELECT variant_id, sku, stock
    FROM Catalog.ProductVariant
    WHERE variant_id = @variant_id;
END;
GO

CREATE OR ALTER PROCEDURE Account.usp_InsertPhoneNumber
    @person_id BIGINT,
    @calling_code VARCHAR(4),
    @phone_number VARCHAR(20),
    @is_primary BIT = 0
AS
BEGIN
    SET NOCOUNT ON;

    INSERT INTO Account.PhoneNumber (person_id, calling_code, phone_number, is_primary)
    VALUES (@person_id, @calling_code, @phone_number, @is_primary);

    SELECT CAST(SCOPE_IDENTITY() AS BIGINT) AS phone_id;
END;
GO

CREATE OR ALTER PROCEDURE Account.usp_DeletePerson
    @person_id BIGINT
AS
BEGIN
    SET NOCOUNT ON;

    IF NOT EXISTS (SELECT 1 FROM Account.Person WHERE person_id = @person_id)
        THROW 50011, 'Person not found.', 1;

    DELETE FROM Account.Person WHERE person_id = @person_id;

    SELECT person_id, username, status
    FROM Account.Person
    WHERE person_id = @person_id;
END;
GO

CREATE OR ALTER VIEW Sales.vw_OrderDetails
AS
SELECT
    o.order_id,
    o.order_number,
    o.status AS order_status,
    o.created_at,
    p.person_id,
    p.username,
    c.name AS category_name,
    pr.name AS product_name,
    v.sku,
    oi.quantity,
    oi.unit_price,
    oi.total_price AS line_total
FROM Sales.[Order] AS o
INNER JOIN Account.Person AS p ON p.person_id = o.person_id
INNER JOIN Sales.OrderItem AS oi ON oi.order_id = o.order_id
INNER JOIN Catalog.ProductVariant AS v ON v.variant_id = oi.variant_id
INNER JOIN Catalog.Product AS pr ON pr.product_id = v.product_id
INNER JOIN Catalog.Category AS c ON c.category_id = pr.category_id;
GO
