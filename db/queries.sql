-- Запросы для отчёта (выполнить в VS Code, подключение к базе logguard).

-- 1. Группировка и соединение: записей по устройствам и видам действий; LEFT JOIN - устройство без
--    записей тоже в отчёте с нулями.
SELECT d.code, d.name,
       SUM(CASE WHEN e.action = N'event'  THEN 1 ELSE 0 END) AS events,
       SUM(CASE WHEN e.action = N'alarm'  THEN 1 ELSE 0 END) AS alarms,
       SUM(CASE WHEN e.action = N'config' THEN 1 ELSE 0 END) AS configs,
       COUNT(e.id) AS total
FROM dbo.device d
LEFT JOIN dbo.journal_entry e ON e.device_id = d.id
GROUP BY d.code, d.name
ORDER BY d.code;

-- 2. Фильтр по времени: аварии за 1 декабря 2026 года, кто записал и с какой ролью.
SELECT d.code, e.seq, e.ts, e.actor, u.role_code, JSON_VALUE(e.data, '$.message') AS message
FROM dbo.journal_entry e
JOIN dbo.device d ON d.id = e.device_id
LEFT JOIN dbo.app_user u ON u.login = e.actor
WHERE e.action = N'alarm' AND e.ts_day = '2026-12-01'
ORDER BY e.ts;

-- 3. Отказы в записи по причинам и устройствам (что не попало в журнал).
SELECT category, device_code, COUNT(*) AS cnt
FROM dbo.rejected_entry
GROUP BY category, device_code
ORDER BY category, cnt DESC;

-- 4. Последняя проверка целостности: итог по устройствам и найденные нарушения.
SELECT d.code, vd.entries, vd.problems, vd.verdict, p.seq, p.kind, p.message
FROM dbo.verification_device vd
JOIN dbo.device d ON d.id = vd.device_id
LEFT JOIN dbo.verification_problem p ON p.verification_id = vd.verification_id AND p.device_id = vd.device_id
WHERE vd.verification_id = (SELECT MAX(id) FROM dbo.verification)
ORDER BY d.code, p.seq;

-- 5. Права: кто какие действия может записывать.
SELECT u.login, u.full_name, r.name AS role, u.active, STRING_AGG(a.action, ', ') AS actions
FROM dbo.app_user u
JOIN dbo.role r ON r.code = u.role_code
LEFT JOIN dbo.role_action a ON a.role_code = r.code
GROUP BY u.login, u.full_name, r.name, u.active
ORDER BY r.name, u.login;
