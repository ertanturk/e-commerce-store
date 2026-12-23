IF COL_LENGTH(N'Sales.[Order]', N'billing_tc_no') IS NULL
BEGIN
    ALTER TABLE Sales.[Order]
    ADD billing_tc_no CHAR(11) COLLATE Latin1_General_BIN2 NULL;
END;
GO
