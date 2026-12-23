USE [Project-Main];
GO

CREATE OR ALTER TRIGGER Shopping.TRG_Coupon_PreventCodeChange
ON Shopping.Coupon
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
        FROM inserted AS i
        INNER JOIN deleted AS d
            ON i.coupon_id = d.coupon_id
        WHERE i.code <> d.code
          AND EXISTS (
              SELECT 1
              FROM Shopping.CouponUsage AS cu
              WHERE cu.coupon_id = i.coupon_id
          )
    )
    BEGIN
        THROW 50001, 'The code of a previously used coupon cannot be changed.', 1;
    END;
END;
GO

CREATE OR ALTER TRIGGER Catalog.TRG_Comment_ValidatePurchase
ON Catalog.Comment
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF NOT (UPDATE(order_item_id) OR UPDATE(variant_id) OR UPDATE(person_id))
        RETURN;

    IF EXISTS (
        SELECT 1
        FROM inserted AS i
        INNER JOIN Sales.OrderItem AS oi ON oi.order_item_id = i.order_item_id
        INNER JOIN Sales.[Order]   AS o  ON o.order_id = oi.order_id
        WHERE oi.variant_id <> i.variant_id
           OR o.person_id   <> i.person_id
           OR o.status      <> 'Delivered'
    )
    BEGIN
        THROW 50002, 'A comment must reference a delivered order item of the same person and variant.', 1;
    END;
END;
GO

CREATE OR ALTER TRIGGER Sales.TRG_Payment_ValidateRefund
ON Sales.Payment
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
        FROM inserted AS i
        INNER JOIN Sales.Payment AS p ON p.payment_id = i.parent_payment_id
        WHERE p.type <> 'Charge'
           OR p.order_id <> i.order_id
           OR p.status NOT IN ('Succeeded', 'Refunded')
           OR i.amount > p.amount
    )
    BEGIN
        THROW 50003, 'A refund must reference a paid Charge of the same order and cannot exceed its amount.', 1;
    END;
END;
GO

CREATE OR ALTER TRIGGER Shipping.TRG_ShipmentItem_ValidateItem
ON Shipping.ShipmentItem
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (
        SELECT 1
        FROM inserted AS i
        INNER JOIN Shipping.Shipment AS s  ON s.shipment_id    = i.shipment_id
        INNER JOIN Sales.OrderItem   AS oi ON oi.order_item_id = i.order_item_id
        WHERE s.order_id <> oi.order_id
    )
    BEGIN
        THROW 50004, 'A shipment item must belong to the same order as its shipment.', 1;
    END;

    IF EXISTS (
        SELECT 1
        FROM inserted AS i
        INNER JOIN Shipping.Shipment AS s  ON s.shipment_id    = i.shipment_id
        INNER JOIN Sales.OrderItem   AS oi ON oi.order_item_id = i.order_item_id
        WHERE s.type = 'Outbound'
          AND i.quantity <> oi.quantity
    )
    BEGIN
        THROW 50005, 'An outbound shipment item quantity must equal the ordered quantity.', 1;
    END;

    IF EXISTS (
        SELECT 1
        FROM inserted AS i
        INNER JOIN Shipping.Shipment AS s ON s.shipment_id = i.shipment_id
        WHERE s.type = 'Return'
          AND NOT EXISTS (
              SELECT 1
              FROM Shipping.ShipmentItem AS out_si
              INNER JOIN Shipping.Shipment AS out_s ON out_s.shipment_id = out_si.shipment_id
              WHERE out_s.type = 'Outbound'
                AND out_si.order_item_id = i.order_item_id
                AND out_si.quantity >= i.quantity
          )
    )
    BEGIN
        THROW 50006, 'A return quantity cannot exceed the quantity shipped outbound.', 1;
    END;
END;
GO

CREATE OR ALTER TRIGGER Account.TRG_Person_SoftDelete
ON Account.Person
INSTEAD OF DELETE
AS
BEGIN
    SET NOCOUNT ON;

    UPDATE p
    SET status = 'Deleted', updated_at = SYSUTCDATETIME()
    FROM Account.Person AS p
    INNER JOIN deleted AS d ON d.person_id = p.person_id;
END;
GO

CREATE OR ALTER TRIGGER Shopping.TRG_Coupon_Audit
ON Shopping.Coupon
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;

    INSERT INTO Audit.AuditLog (table_name, record_id, operation, old_values, new_values)
    SELECT
        N'Shopping.Coupon',
        COALESCE(i.coupon_id, d.coupon_id),
        CASE WHEN d.coupon_id IS NULL THEN 'INSERT'
             WHEN i.coupon_id IS NULL THEN 'DELETE'
             ELSE 'UPDATE' END,
        CASE WHEN d.coupon_id IS NULL THEN NULL
             ELSE (SELECT d.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END,
        CASE WHEN i.coupon_id IS NULL THEN NULL
             ELSE (SELECT i.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END
    FROM inserted AS i
    FULL OUTER JOIN deleted AS d ON i.coupon_id = d.coupon_id;
END;
GO

CREATE OR ALTER TRIGGER Sales.TRG_Payment_Audit
ON Sales.Payment
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;

    INSERT INTO Audit.AuditLog (table_name, record_id, operation, old_values, new_values)
    SELECT
        N'Sales.Payment',
        COALESCE(i.payment_id, d.payment_id),
        CASE WHEN d.payment_id IS NULL THEN 'INSERT'
             WHEN i.payment_id IS NULL THEN 'DELETE'
             ELSE 'UPDATE' END,
        CASE WHEN d.payment_id IS NULL THEN NULL
             ELSE (SELECT d.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END,
        CASE WHEN i.payment_id IS NULL THEN NULL
             ELSE (SELECT i.* FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END
    FROM inserted AS i
    FULL OUTER JOIN deleted AS d ON i.payment_id = d.payment_id;
END;
GO

CREATE OR ALTER TRIGGER Sales.TRG_Order_Audit
ON Sales.[Order]
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;

    INSERT INTO Audit.AuditLog (table_name, record_id, operation, old_values, new_values)
    SELECT
        N'Sales.Order',
        COALESCE(i.order_id, d.order_id),
        CASE WHEN d.order_id IS NULL THEN 'INSERT'
             WHEN i.order_id IS NULL THEN 'DELETE'
             ELSE 'UPDATE' END,
        CASE WHEN d.order_id IS NULL THEN NULL ELSE (
            SELECT d.order_id, d.person_id, d.order_number, d.status, d.subtotal,
                   d.total_discount, d.total_kdv, d.shipping_cost, d.total_price,
                   d.created_at, d.updated_at
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END,
        CASE WHEN i.order_id IS NULL THEN NULL ELSE (
            SELECT i.order_id, i.person_id, i.order_number, i.status, i.subtotal,
                   i.total_discount, i.total_kdv, i.shipping_cost, i.total_price,
                   i.created_at, i.updated_at
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) END
    FROM inserted AS i
    FULL OUTER JOIN deleted AS d ON i.order_id = d.order_id;
END;
GO
