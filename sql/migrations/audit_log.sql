USE [Project-Main];
GO

IF SCHEMA_ID(N'Audit') IS NULL EXEC(N'CREATE SCHEMA [Audit]');
GO

CREATE TABLE Audit.AuditLog (
    audit_id BIGINT IDENTITY(1,1) NOT NULL,
    table_name NVARCHAR(128) NOT NULL,
    record_id BIGINT NOT NULL,
    operation VARCHAR(6) NOT NULL,
    changed_by NVARCHAR(128) NOT NULL
        CONSTRAINT DF_AuditLog_ChangedBy DEFAULT COALESCE(
            CAST(SESSION_CONTEXT(N'person_id') AS NVARCHAR(128)), SUSER_SNAME()),
    changed_at DATETIME2 NOT NULL
        CONSTRAINT DF_AuditLog_ChangedAt DEFAULT SYSUTCDATETIME(),
    old_values NVARCHAR(MAX) NULL,
    new_values NVARCHAR(MAX) NULL,

    CONSTRAINT PK_AuditLog PRIMARY KEY (audit_id),
    CONSTRAINT CHK_AuditLog_Operation CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    CONSTRAINT CHK_AuditLog_Old CHECK (old_values IS NULL OR ISJSON(old_values) = 1),
    CONSTRAINT CHK_AuditLog_New CHECK (new_values IS NULL OR ISJSON(new_values) = 1)
);

CREATE INDEX IX_AuditLog_Table_Record
ON Audit.AuditLog (table_name, record_id, changed_at DESC, audit_id DESC)
INCLUDE (operation)
GO
