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
