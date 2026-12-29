-- ============================================
-- clean.sql — Remove only the ReproJourney demo seed data.
-- This intentionally preserves every other user's data and audit rows.
-- ============================================

BEGIN;

-- audit_events.user_id uses ON DELETE SET NULL, so remove those explicit audit
-- rows first. Other linked domain rows cascade from this fixed demo account.
DELETE FROM audit_events
WHERE user_id = '00000000-0000-0000-0000-000000000001';

DELETE FROM users
WHERE user_id = '00000000-0000-0000-0000-000000000001';

COMMIT;

-- Verification: both counts below should be zero after cleanup.
SELECT 'demo_user' AS item, COUNT(*) AS remaining
FROM users WHERE user_id = '00000000-0000-0000-0000-000000000001'
UNION ALL
SELECT 'demo_audit_events', COUNT(*)
FROM audit_events WHERE user_id = '00000000-0000-0000-0000-000000000001';

-- knowledge_chunks and Agent 5's append-only JSONL audit file are intentionally kept.
