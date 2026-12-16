IF COL_LENGTH(N'Sales.[Order]', N'billing_tc_no') IS NULL
BEGIN
    ALTER TABLE Sales.[Order]
    ADD billing_tc_no CHAR(11) COLLATE Latin1_General_BIN2
        ENCRYPTED WITH (
            COLUMN_ENCRYPTION_KEY = [CEK_Auto1],
            ENCRYPTION_TYPE = Deterministic,
            ALGORITHM = 'AEAD_AES_256_CBC_HMAC_SHA_256'
        ) NULL;
END;
GO
