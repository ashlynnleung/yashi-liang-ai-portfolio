-- ============================================================================
-- 002_clinician_handoffs.sql  (batch 3A)
-- Snapshot of what a patient shared with a clinician (a FHIR R4 Bundle) plus the
-- clinician's short reply. Idempotent: safe to run on an existing database.
-- The same table is also appended to schema.sql so a fresh volume gets it.
-- ============================================================================
CREATE TABLE IF NOT EXISTS clinician_handoffs (
    handoff_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    risk_status_id UUID NOT NULL REFERENCES risk_status(risk_status_id) ON DELETE CASCADE,
    request_id VARCHAR(255) NOT NULL,

    -- What the clinician queue shows (no name, no contact: pseudonym only)
    patient_pseudonym VARCHAR(64) NOT NULL,
    risk_level VARCHAR(20) NOT NULL CHECK (risk_level IN ('LOW','MODERATE','HIGH','UNKNOWN')),
    gestational_week INTEGER CHECK (gestational_week >= 0 AND gestational_week <= 45),
    rule_ids JSONB NOT NULL DEFAULT '[]'::jsonb,

    -- Exactly what was shared, frozen at send time (HL7 FHIR R4 Bundle, type collection)
    bundle JSONB NOT NULL,
    gateway_receipt VARCHAR(100),          -- NULL until a gateway accepted it

    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','replied')),
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- One short reply per hand-off
    reply_note TEXT,
    reviewer_id VARCHAR(255),
    replied_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_handoff_reply_consistency CHECK (
        (status = 'replied' AND reply_note IS NOT NULL AND reviewer_id IS NOT NULL AND replied_at IS NOT NULL)
        OR (status = 'pending' AND reply_note IS NULL)
    )
);

-- One hand-off per risk assessment: a repeated tap returns the existing one.
CREATE UNIQUE INDEX IF NOT EXISTS idx_handoff_one_per_assessment ON clinician_handoffs(risk_status_id);
CREATE INDEX IF NOT EXISTS idx_handoff_user ON clinician_handoffs(user_id, sent_at DESC);
CREATE INDEX IF NOT EXISTS idx_handoff_queue ON clinician_handoffs(status, sent_at DESC);

DROP TRIGGER IF EXISTS trigger_clinician_handoffs_updated_at ON clinician_handoffs;
CREATE TRIGGER trigger_clinician_handoffs_updated_at
    BEFORE UPDATE ON clinician_handoffs
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();
