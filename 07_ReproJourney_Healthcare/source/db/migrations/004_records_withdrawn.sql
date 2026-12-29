-- ============================================================================
-- 004_records_withdrawn.sql  (batch 9: "My records")
-- A patient can withdraw a saved report or symptom. It is kept (audit trail, restore) but no longer used for risk
-- checks, charts, answers or summaries: every state read ignores rows with withdrawn_at set. Idempotent.
-- ============================================================================
ALTER TABLE reports  ADD COLUMN IF NOT EXISTS withdrawn_at TIMESTAMPTZ;
ALTER TABLE symptoms ADD COLUMN IF NOT EXISTS withdrawn_at TIMESTAMPTZ;
