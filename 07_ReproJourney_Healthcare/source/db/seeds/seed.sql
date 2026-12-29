-- ============================================
-- seed.sql — Synthetic ReproJourney demo data
-- Idempotent for the fixed demo user: rerunning resets only this user's rows.
-- Do not use this fixed demo account for real patient information.
-- ============================================

BEGIN;

-- ---------- 0. 清理旧 Demo 数据 ----------
-- PostgreSQL audit_events uses ON DELETE SET NULL, so remove its demo rows first.
DELETE FROM audit_events WHERE user_id = '00000000-0000-0000-0000-000000000001';

-- Delete only this fixed demo account; dependent domain rows cascade.
DELETE FROM users WHERE user_id = '00000000-0000-0000-0000-000000000001';

-- ---------- 1. Demo 用户 ----------
INSERT INTO users (
    user_id, email, preferred_language, timezone, age, display_name,
    height_cm, weight_kg,
    allow_record_storage, allow_external_escalation, allow_family_notification,
    consent_given_at, consent_version
) VALUES (
    '00000000-0000-0000-0000-000000000001',
    'demo@reprojourney.local', 'en', 'Asia/Singapore', 32, 'Demo Patient',
    165.00, 68.00,
    TRUE, TRUE, FALSE,
    NOW(), 'v1'
);

-- ---------- 2. 活跃孕次 ----------
INSERT INTO pregnancy_status (
    pregnancy_id, user_id,
    gestational_week, gestational_day,
    estimated_due_date, last_menstrual_period,
    is_active, pregnancy_type, conception_method,
    gravida, para, is_high_risk
) VALUES (
    '00000000-0000-0000-0000-000000000010',
    '00000000-0000-0000-0000-000000000001',
    26, 0,
    (CURRENT_DATE + INTERVAL '98 days')::date,
    (CURRENT_DATE - INTERVAL '182 days')::date,
    TRUE, 'singleton', 'natural',
    1, 0, FALSE
);

-- ---------- 2a. Demo medical history ----------
INSERT INTO medical_history (
    user_id, record_type, allergen, allergen_type, reaction_type,
    reaction_severity, allergy_notes, pregnancy_relevance, data_source
) VALUES (
    '00000000-0000-0000-0000-000000000001',
    'allergy', 'penicillin', 'drug', 'rash', 'mild',
    'Synthetic demo allergy record.', 'caution', 'demo_seed'
);

-- ---------- 2b. Demo confirmed ultrasound report ----------
INSERT INTO reports (
    user_id, pregnancy_id, report_type, report_date, report_title,
    hospital_name, department, data_source, ocr_status,
    extracted_data, gestational_week_at_report, fetal_count,
    fetal_heart_rate, has_abnormal_findings, abnormal_findings,
    user_confirmation_status, user_confirmed_at
) VALUES (
    '00000000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-000000000010',
    'ultrasound', (CURRENT_DATE - INTERVAL '7 days')::date,
    'Routine prenatal ultrasound (demo)',
    'Demo Community Clinic', 'Obstetrics', 'demo_seed', 'completed',
    '{"summary":"Synthetic normal demo report","fetal_count":1,"fetal_heart_rate":145}'::jsonb,
    25, 1, 145, FALSE, '[]'::jsonb, 'confirmed', NOW()
);

-- ---------- 2c. Demo symptom for Agent 4 (moderate risk rule R-SY-02) ----------
INSERT INTO symptoms (
    user_id, pregnancy_id, symptom, severity, timestamp,
    symptom_category, symptom_type, frequency, user_description,
    gestational_week_at_onset, is_pregnancy_related, pregnancy_trimester,
    is_red_flag, risk_level, requires_human, data_source,
    user_confirmation_status, user_confirmed_at
) VALUES (
    '00000000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-000000000010',
    'dizziness', 'mild', NOW() - INTERVAL '1 day',
    'neurological', 'physical', 'once',
    'Synthetic demo symptom: mild dizziness once.',
    26, TRUE, 'second', FALSE, 'UNKNOWN', FALSE, 'demo_seed',
    'auto_confirmed', NOW()
);

-- ---------- 3. 初始风险状态 ----------
INSERT INTO risk_status (
    user_id, pregnancy_id,
    level, reasons, requires_human,
    is_current, assessed_by, agent_version
) VALUES (
    '00000000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-000000000010',
    'UNKNOWN', '[]'::jsonb, FALSE,
    TRUE, 'agent_4', 'v1.0'
);

COMMIT;
