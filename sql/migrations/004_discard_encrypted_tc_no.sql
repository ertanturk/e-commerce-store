IF OBJECT_ID(N'Sales.eArchive', N'U') IS NULL
    THROW 50010, 'Sales.eArchive must exist before this migration.', 1;

IF OBJECT_ID(N'Sales.[Order]', N'U') IS NULL
    THROW 50011, 'Sales.Order must exist before this migration.', 1;

IF EXISTS (
    SELECT 1
    FROM Sales.eArchive
    WHERE customer_type = 'Individual'
      AND EXISTS (
          SELECT 1
          FROM sys.columns
          WHERE object_id = OBJECT_ID(N'Sales.eArchive')
            AND name = N'tc_no'
            AND encryption_type IS NOT NULL
      )
)
    THROW 50012, 'Individual eArchive profiles still contain encrypted tax IDs. Remove those profiles explicitly before retrying.', 1;

IF EXISTS (
    SELECT 1
    FROM Sales.[Order]
    WHERE billing_tc_no IS NOT NULL
      AND EXISTS (
          SELECT 1
          FROM sys.columns
          WHERE object_id = OBJECT_ID(N'Sales.[Order]')
            AND name = N'billing_tc_no'
            AND encryption_type IS NOT NULL
      )
)
    THROW 50013, 'Orders still contain encrypted billing tax IDs. Explicitly discard those values before retrying.', 1;

IF EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID(N'Sales.eArchive')
      AND name = N'tc_no'
      AND encryption_type IS NOT NULL
)
BEGIN
    IF OBJECT_ID(N'Sales.CHK_eArchive_Individual', N'C') IS NOT NULL
        ALTER TABLE Sales.eArchive DROP CONSTRAINT CHK_eArchive_Individual;

    IF OBJECT_ID(N'Sales.CHK_eArchive_Company', N'C') IS NOT NULL
        ALTER TABLE Sales.eArchive DROP CONSTRAINT CHK_eArchive_Company;

    ALTER TABLE Sales.eArchive DROP COLUMN tc_no;
    ALTER TABLE Sales.eArchive ADD tc_no CHAR(11) COLLATE Latin1_General_BIN2 NULL;

    ALTER TABLE Sales.eArchive WITH CHECK
        ADD CONSTRAINT CHK_eArchive_Individual CHECK (
            customer_type <> 'Individual' OR
            (tc_no IS NOT NULL AND company_title IS NULL
             AND tax_office IS NULL AND tax_number IS NULL)
        );

    ALTER TABLE Sales.eArchive WITH CHECK
        ADD CONSTRAINT CHK_eArchive_Company CHECK (
            customer_type <> 'Company' OR
            (tc_no IS NULL AND company_title IS NOT NULL
             AND tax_office IS NOT NULL AND tax_number IS NOT NULL)
        );
END;

IF EXISTS (
    SELECT 1
    FROM sys.columns
    WHERE object_id = OBJECT_ID(N'Sales.[Order]')
      AND name = N'billing_tc_no'
      AND encryption_type IS NOT NULL
)
BEGIN
    ALTER TABLE Sales.[Order] DROP COLUMN billing_tc_no;
    ALTER TABLE Sales.[Order] ADD billing_tc_no CHAR(11) COLLATE Latin1_General_BIN2 NULL;
END
ELSE IF COL_LENGTH(N'Sales.[Order]', N'billing_tc_no') IS NULL
BEGIN
    ALTER TABLE Sales.[Order] ADD billing_tc_no CHAR(11) COLLATE Latin1_General_BIN2 NULL;
END;
