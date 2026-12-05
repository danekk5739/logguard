-- Полная резервная копия базы logguard в папку backup проекта (том ./backup:/var/opt/mssql/backup).
BACKUP DATABASE logguard TO DISK = N'/var/opt/mssql/backup/logguard.bak' WITH INIT, FORMAT, NAME = N'logguard full';
GO
RESTORE VERIFYONLY FROM DISK = N'/var/opt/mssql/backup/logguard.bak';
GO
