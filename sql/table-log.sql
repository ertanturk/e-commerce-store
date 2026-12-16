USE [Project-Log];
GO

CREATE TABLE Log (
    log_id BIGINT IDENTITY(1,1) NOT NULL,
    timestamp DATETIME2 NOT NULL CONSTRAINT DF_Log_Timestamp DEFAULT SYSUTCDATETIME(),
    level VARCHAR(10) NOT NULL,
    module VARCHAR(150) NOT NULL,
    message NVARCHAR(MAX) NOT NULL,
    extra_context NVARCHAR(MAX) NULL,

    CONSTRAINT PK_Log PRIMARY KEY (log_id),
    CONSTRAINT CHK_Level CHECK (level IN ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')),
    CONSTRAINT CHK_Log_ExtraContext_JSON CHECK (extra_context IS NULL OR ISJSON(extra_context) = 1)
);

CREATE INDEX IX_Log_Timestamp_Level
ON Log (timestamp DESC, level);
GO

CREATE TRIGGER dbo.TRG_Log_PreventUpdate
ON dbo.Log
INSTEAD OF UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 50007, 'Log entries cannot be updated.', 1;
END;
GO
