-- Схема базы LogGuard (Microsoft SQL Server 2022). Скрипт идемпотентный: повторный запуск ничего
-- не ломает и не дублирует данные. GO - разделитель пакетов (app/db.py режет скрипт по нему).
IF DB_ID(N'logguard') IS NULL CREATE DATABASE logguard;
GO
USE logguard;
GO

-- Оборудование. Справочник ведётся в 1С, ключ обмена - code.
IF OBJECT_ID(N'dbo.device') IS NULL
CREATE TABLE dbo.device (
    id         INT IDENTITY PRIMARY KEY,
    code       NVARCHAR(20)  NOT NULL CONSTRAINT uq_device_code UNIQUE,
    name       NVARCHAR(100) NOT NULL,
    kind       NVARCHAR(40)  NOT NULL,
    location   NVARCHAR(60)  NULL,
    inventory  NVARCHAR(20)  NULL,
    updated_at DATETIME2(0)  NOT NULL CONSTRAINT df_device_updated DEFAULT SYSUTCDATETIME()
);
GO

-- Роли и их права на запись в журнал (operator - события и аварии, engineer - ещё и настройки,
-- auditor - только чтение и проверка).
IF OBJECT_ID(N'dbo.role') IS NULL
CREATE TABLE dbo.role (
    code NVARCHAR(16) NOT NULL PRIMARY KEY,
    name NVARCHAR(40) NOT NULL
);
GO
IF OBJECT_ID(N'dbo.role_action') IS NULL
CREATE TABLE dbo.role_action (
    role_code NVARCHAR(16) NOT NULL REFERENCES dbo.role (code),
    action    NVARCHAR(16) NOT NULL CONSTRAINT ck_role_action CHECK (action IN (N'event', N'alarm', N'config')),
    CONSTRAINT pk_role_action PRIMARY KEY (role_code, action)
);
GO

-- Сотрудники с допуском к журналам. Список ведётся в 1С, ключ обмена - login.
IF OBJECT_ID(N'dbo.app_user') IS NULL
CREATE TABLE dbo.app_user (
    id         INT IDENTITY PRIMARY KEY,
    login      NVARCHAR(32)  NOT NULL CONSTRAINT uq_user_login UNIQUE,
    full_name  NVARCHAR(100) NOT NULL,
    role_code  NVARCHAR(16)  NOT NULL REFERENCES dbo.role (code),
    active     BIT           NOT NULL CONSTRAINT df_user_active DEFAULT 1,
    updated_at DATETIME2(0)  NOT NULL CONSTRAINT df_user_updated DEFAULT SYSUTCDATETIME()
);
GO

-- Журнал событий: цепочка записей каждого устройства. ts, actor, action, data, prev_hash и seq
-- подписаны HMAC (hash); ключ хранится только в окружении приложения.
-- actor без внешнего ключа: запись журнала остаётся, даже если сотрудника удалят из справочника.
IF OBJECT_ID(N'dbo.journal_entry') IS NULL
CREATE TABLE dbo.journal_entry (
    id          BIGINT IDENTITY PRIMARY KEY,
    device_id   INT           NOT NULL REFERENCES dbo.device (id),
    seq         INT           NOT NULL CONSTRAINT ck_entry_seq CHECK (seq >= 0),
    ts          NVARCHAR(19)  NOT NULL,
    actor       NVARCHAR(32)  NOT NULL,
    action      NVARCHAR(16)  NOT NULL,
    data        NVARCHAR(MAX) NOT NULL CONSTRAINT ck_entry_data CHECK (ISJSON(data) = 1),
    prev_hash   CHAR(64)      NOT NULL,
    hash        CHAR(64)      NOT NULL,
    received_at DATETIME2(0)  NOT NULL CONSTRAINT df_entry_received DEFAULT SYSUTCDATETIME(),
    ts_day      AS LEFT(ts, 10),
    CONSTRAINT uq_entry_device_seq UNIQUE (device_id, seq)
);
GO

-- Журнал только на добавление: UPDATE и DELETE запрещены на уровне базы.
-- (Администратор может отключить триггер - тогда подделку найдёт проверка контрольных сумм.)
CREATE OR ALTER TRIGGER dbo.tr_journal_append_only ON dbo.journal_entry
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 51017, N'журнал только на добавление: изменять и удалять записи запрещено', 1;
END;
GO

-- Записи, которые не попали в журнал, - с причиной.
IF OBJECT_ID(N'dbo.rejected_entry') IS NULL
CREATE TABLE dbo.rejected_entry (
    id          BIGINT IDENTITY PRIMARY KEY,
    created_at  DATETIME2(0)   NOT NULL CONSTRAINT df_rejected_created DEFAULT SYSUTCDATETIME(),
    source      NVARCHAR(20)   NOT NULL,
    category    NVARCHAR(16)   NOT NULL
        CONSTRAINT ck_rejected_category CHECK (category IN (N'format', N'device', N'user', N'rights', N'time')),
    device_code NVARCHAR(20)   NULL,
    actor       NVARCHAR(32)   NULL,
    raw         NVARCHAR(4000) NOT NULL,
    reason      NVARCHAR(500)  NOT NULL
);
GO

-- Проверки целостности, итоги по устройствам и найденные нарушения.
IF OBJECT_ID(N'dbo.verification') IS NULL
CREATE TABLE dbo.verification (
    id          INT IDENTITY PRIMARY KEY,
    started_at  DATETIME2(0) NOT NULL,
    finished_at DATETIME2(0) NOT NULL,
    devices     INT NOT NULL,
    entries     INT NOT NULL,
    problems    INT NOT NULL,
    broken      INT NOT NULL
);
GO
IF OBJECT_ID(N'dbo.verification_device') IS NULL
CREATE TABLE dbo.verification_device (
    verification_id INT NOT NULL REFERENCES dbo.verification (id),
    device_id       INT NOT NULL REFERENCES dbo.device (id),
    entries         INT NOT NULL,
    problems        INT NOT NULL,
    verdict         NVARCHAR(10) NOT NULL CONSTRAINT ck_vd_verdict CHECK (verdict IN (N'ok', N'broken', N'empty')),
    head_seq        INT NULL,
    head_hash       CHAR(64) NULL,
    CONSTRAINT pk_verification_device PRIMARY KEY (verification_id, device_id)
);
GO
IF OBJECT_ID(N'dbo.verification_problem') IS NULL
CREATE TABLE dbo.verification_problem (
    id              BIGINT IDENTITY PRIMARY KEY,
    verification_id INT NOT NULL REFERENCES dbo.verification (id),
    device_id       INT NOT NULL REFERENCES dbo.device (id),
    seq             INT NOT NULL,
    kind            NVARCHAR(12)  NOT NULL,
    message         NVARCHAR(300) NOT NULL
);
GO

-- Контрольные точки: подписанная ссылка на последнюю запись целого журнала. Удаление «хвоста»
-- журнала цепочка не замечает, контрольная точка - замечает.
IF OBJECT_ID(N'dbo.journal_checkpoint') IS NULL
CREATE TABLE dbo.journal_checkpoint (
    id              INT IDENTITY PRIMARY KEY,
    device_id       INT NOT NULL REFERENCES dbo.device (id),
    seq             INT NOT NULL,
    hash            CHAR(64) NOT NULL,
    mac             CHAR(64) NOT NULL,
    verification_id INT NOT NULL REFERENCES dbo.verification (id),
    created_at      DATETIME2(0) NOT NULL CONSTRAINT df_checkpoint_created DEFAULT SYSUTCDATETIME()
);
GO

-- Начальные данные. Добавляется только то, чего ещё нет: правки оператора и данные из 1С не затираются.
INSERT INTO dbo.role (code, name)
SELECT v.code, v.name FROM (VALUES (N'operator', N'Оператор'), (N'engineer', N'Инженер'),
                                   (N'auditor', N'Аудитор')) v (code, name)
WHERE NOT EXISTS (SELECT 1 FROM dbo.role r WHERE r.code = v.code);
GO
INSERT INTO dbo.role_action (role_code, action)
SELECT v.role_code, v.action FROM (VALUES (N'operator', N'event'), (N'operator', N'alarm'),
                                          (N'engineer', N'event'), (N'engineer', N'alarm'),
                                          (N'engineer', N'config')) v (role_code, action)
WHERE NOT EXISTS (SELECT 1 FROM dbo.role_action a WHERE a.role_code = v.role_code AND a.action = v.action);
GO
INSERT INTO dbo.device (code, name, kind, location, inventory)
SELECT v.code, v.name, v.kind, v.location, v.inventory FROM (VALUES
    (N'P-101',  N'Насос сетевой №1',                      N'насос',           N'Насосная станция №1', N'ОС-000201'),
    (N'P-102',  N'Насос сетевой №2',                      N'насос',           N'Насосная станция №1', N'ОС-000202'),
    (N'C-201',  N'Компрессор воздушный',                  N'компрессор',      N'Компрессорная',       N'ОС-000203'),
    (N'B-301',  N'Котёл водогрейный №1',                  N'котёл',           N'Котельная',           N'ОС-000204'),
    (N'PLC-01', N'Контроллер насосной станции',           N'контроллер',      N'Насосная станция №1', N'ОС-000205'),
    (N'VFD-11', N'Частотный преобразователь насоса P-101', N'преобразователь', N'Насосная станция №1', N'ОС-000206')
) v (code, name, kind, location, inventory)
WHERE NOT EXISTS (SELECT 1 FROM dbo.device d WHERE d.code = v.code);
GO
INSERT INTO dbo.app_user (login, full_name, role_code)
SELECT v.login, v.full_name, v.role_code FROM (VALUES
    (N'ivanov.a',   N'Иванов Алексей Петрович',   N'operator'),
    (N'smirnova.e', N'Смирнова Елена Викторовна', N'operator'),
    (N'petrov.s',   N'Петров Сергей Николаевич',  N'engineer'),
    (N'volkov.d',   N'Волков Дмитрий Андреевич',  N'engineer'),
    (N'orlova.m',   N'Орлова Марина Игоревна',    N'auditor')
) v (login, full_name, role_code)
WHERE NOT EXISTS (SELECT 1 FROM dbo.app_user u WHERE u.login = v.login);
GO
