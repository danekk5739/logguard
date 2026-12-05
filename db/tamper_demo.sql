-- ДЕМОНСТРАЦИЯ: так действовал бы злоумышленник с правами администратора базы.
-- Обычное изменение журнала запрещено триггером (журнал только на добавление):
--   UPDATE dbo.journal_entry SET actor = N'x' WHERE id = 1;  ->  ошибка 51017
-- Администратор отключает триггер и правит записи напрямую. Ключа HMAC у него нет (он только в .env
-- приложения), поэтому подпись подделанной записи пересчитать нельзя - проверка найдёт все правки.
-- Перед запуском сделайте резервную копию (db/backup.sql), после - восстановите (db/restore.sql).
SET NOCOUNT ON;
DISABLE TRIGGER dbo.tr_journal_append_only ON dbo.journal_entry;

-- 1. P-101: в записи №5 подменено значение (скрыть настоящее показание или уставку)
UPDATE e SET data = JSON_MODIFY(data, '$.value', 1.0)
FROM dbo.journal_entry e JOIN dbo.device d ON d.id = e.device_id WHERE d.code = N'P-101' AND e.seq = 5;

-- 2. PLC-01: удалена запись №3 (спрятать событие)
DELETE e FROM dbo.journal_entry e JOIN dbo.device d ON d.id = e.device_id WHERE d.code = N'PLC-01' AND e.seq = 3;

-- 3. C-201: время записи №4 сдвинуто на начало суток («было раньше»)
UPDATE e SET ts = LEFT(ts, 11) + N'00:00:00'
FROM dbo.journal_entry e JOIN dbo.device d ON d.id = e.device_id WHERE d.code = N'C-201' AND e.seq = 4;

-- 4. VFD-11: удалены две последние записи - цепочка остаётся целой, найдёт контрольная точка
DELETE e FROM dbo.journal_entry e JOIN dbo.device d ON d.id = e.device_id
WHERE d.code = N'VFD-11' AND e.seq > (SELECT MAX(x.seq) - 2 FROM dbo.journal_entry x WHERE x.device_id = d.id);

ENABLE TRIGGER dbo.tr_journal_append_only ON dbo.journal_entry;
PRINT N'журналы P-101, PLC-01, C-201, VFD-11 изменены в обход приложения';
