-- ============================================================================
-- 003_handoff_trigger.sql  (batch 3B)
-- Record HOW a hand-off was started: 'patient' (tap) or 'auto' (standing consent + HIGH risk).
-- Idempotent.
-- ============================================================================
ALTER TABLE clinician_handoffs
    ADD COLUMN IF NOT EXISTS trigger_source VARCHAR(20) NOT NULL DEFAULT 'patient';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_handoff_trigger_source') THEN
        ALTER TABLE clinician_handoffs
            ADD CONSTRAINT chk_handoff_trigger_source CHECK (trigger_source IN ('patient', 'auto'));
    END IF;
END $$;
