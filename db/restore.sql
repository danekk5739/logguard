-- Восстановление базы logguard из backup/logguard.bak. Открытые соединения закрываются.
USE master;
GO
ALTER DATABASE logguard SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
GO
RESTORE DATABASE logguard FROM DISK = N'/var/opt/mssql/backup/logguard.bak' WITH REPLACE;
GO
ALTER DATABASE logguard SET MULTI_USER;
GO
