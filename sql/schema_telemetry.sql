USE [Project-Telemetry];
GO

IF SCHEMA_ID(N'Telemetry') IS NULL EXEC(N'CREATE SCHEMA [Telemetry]');
GO

IF OBJECT_ID(N'dbo.Event', N'U') IS NOT NULL ALTER SCHEMA [Telemetry] TRANSFER dbo.[Event];
IF OBJECT_ID(N'dbo.Session', N'U') IS NOT NULL ALTER SCHEMA [Telemetry] TRANSFER dbo.[Session];
GO
