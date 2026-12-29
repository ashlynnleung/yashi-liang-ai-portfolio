-- Read-only check for the fixed synthetic demo account.
SELECT 'users' AS table_name, COUNT(*) AS row_count
FROM users WHERE user_id = '00000000-0000-0000-0000-000000000001'
UNION ALL
SELECT 'pregnancy_status', COUNT(*) FROM pregnancy_status
WHERE user_id = '00000000-0000-0000-0000-000000000001'
UNION ALL
SELECT 'medical_history', COUNT(*) FROM medical_history
WHERE user_id = '00000000-0000-0000-0000-000000000001'
UNION ALL
SELECT 'reports', COUNT(*) FROM reports
WHERE user_id = '00000000-0000-0000-0000-000000000001'
UNION ALL
SELECT 'symptoms', COUNT(*) FROM symptoms
WHERE user_id = '00000000-0000-0000-0000-000000000001'
UNION ALL
SELECT 'risk_status', COUNT(*) FROM risk_status
WHERE user_id = '00000000-0000-0000-0000-000000000001'
ORDER BY table_name;
