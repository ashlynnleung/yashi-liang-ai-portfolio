-- ============================================================================
-- schema.sql  (PostgreSQL + pgvector)
-- 版本: v1.0
-- 执行顺序: 扩展 → 函数 → 无依赖表 → 有依赖表 → 索引 → 触发器
-- ============================================================================
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ============================================================================
-- 1. 公共函数
-- ============================================================================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- 2. users
-- ============================================================================
CREATE TABLE users (
    -- 1. 身份标识
    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id VARCHAR(255) UNIQUE,
    anonymous_id VARCHAR(255) UNIQUE,
    email VARCHAR(320) UNIQUE,
    phone_number VARCHAR(20),
    preferred_language VARCHAR(10) NOT NULL DEFAULT 'en',
    timezone VARCHAR(50) NOT NULL DEFAULT 'Asia/Singapore',

    -- 2. 基础档案
    age INTEGER CHECK (age >= 0 AND age <= 120),
    date_of_birth DATE,
    display_name VARCHAR(100),
    basic_profile JSONB DEFAULT '{}'::jsonb,

    -- 3. 身体基础数据
    height_cm NUMERIC(5, 2) CHECK (height_cm > 0 AND height_cm < 300),
    weight_kg NUMERIC(5, 2) CHECK (weight_kg > 0 AND weight_kg < 500),
    bmi NUMERIC(4, 2) GENERATED ALWAYS AS (
        CASE
            WHEN height_cm IS NOT NULL AND weight_kg IS NOT NULL AND height_cm > 0
            THEN ROUND((weight_kg / POWER(height_cm / 100.0, 2))::numeric, 2)
            ELSE NULL
        END
    ) STORED,

    -- 4. 账户状态
    account_status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (account_status IN ('active', 'inactive', 'suspended', 'deleted')),
    email_verified BOOLEAN NOT NULL DEFAULT FALSE,
    phone_verified BOOLEAN NOT NULL DEFAULT FALSE,
    last_login_at TIMESTAMPTZ,
    deletion_requested_at TIMESTAMPTZ,

    -- 5. 同意与隐私
    allow_record_storage BOOLEAN NOT NULL DEFAULT FALSE,
    allow_external_escalation BOOLEAN NOT NULL DEFAULT FALSE,
    allow_family_notification BOOLEAN NOT NULL DEFAULT FALSE,
    consent_given_at TIMESTAMPTZ,
    consent_version VARCHAR(20),

    -- 6. 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 7. 审计辅助
    data_source VARCHAR(50) DEFAULT 'user_input'
        CHECK (data_source IN ('user_input', 'hospital_system', 'imported', 'demo_seed')),
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0'
);

CREATE INDEX idx_users_external_id ON users(external_id) WHERE external_id IS NOT NULL;
CREATE INDEX idx_users_anonymous_id ON users(anonymous_id) WHERE anonymous_id IS NOT NULL;
CREATE INDEX idx_users_email ON users(email) WHERE email IS NOT NULL;
CREATE INDEX idx_users_account_status ON users(account_status);
CREATE INDEX idx_users_created_at ON users(created_at);

CREATE TRIGGER trigger_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 3. pregnancy_status
-- ============================================================================
CREATE TABLE pregnancy_status (
    pregnancy_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    -- 孕期核心时间线
    gestational_week INTEGER CHECK (gestational_week >= 0 AND gestational_week <= 45),
    gestational_day INTEGER CHECK (gestational_day >= 0 AND gestational_day <= 6),
    estimated_due_date DATE,
    last_menstrual_period DATE,
    conception_date DATE,
    pregnancy_start_date DATE,
    pregnancy_end_date DATE,

    -- 当前孕次状态
    gravida INTEGER CHECK (gravida >= 0),
    para INTEGER CHECK (para >= 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    pregnancy_type VARCHAR(30) CHECK (
        pregnancy_type IN ('singleton','twins','triplets','multiple','unknown')
    ) DEFAULT 'unknown',
    conception_method VARCHAR(30) CHECK (
        conception_method IN ('natural','ivf','iui','other','unknown')
    ) DEFAULT 'unknown',

    -- 胎儿信息
    fetal_count INTEGER CHECK (fetal_count >= 0 AND fetal_count <= 8),
    fetal_position VARCHAR(50),
    fetal_heart_rate INTEGER CHECK (fetal_heart_rate >= 0 AND fetal_heart_rate <= 300),

    -- 孕期风险标记
    is_high_risk BOOLEAN NOT NULL DEFAULT FALSE,
    risk_factors JSONB DEFAULT '[]'::jsonb,
    complications JSONB DEFAULT '[]'::jsonb,

    -- 孕期体重与体征
    pre_pregnancy_weight_kg NUMERIC(5, 2) CHECK (pre_pregnancy_weight_kg > 0 AND pre_pregnancy_weight_kg < 500),
    current_weight_kg NUMERIC(5, 2) CHECK (current_weight_kg > 0 AND current_weight_kg < 500),
    height_cm NUMERIC(5, 2) CHECK (height_cm > 0 AND height_cm < 300),

    pre_pregnancy_bmi NUMERIC(4, 2) GENERATED ALWAYS AS (
        CASE
            WHEN height_cm IS NOT NULL AND pre_pregnancy_weight_kg IS NOT NULL AND height_cm > 0
            THEN ROUND((pre_pregnancy_weight_kg / POWER(height_cm / 100.0, 2))::numeric, 2)
            ELSE NULL
        END
    ) STORED,
    current_bmi NUMERIC(4, 2) GENERATED ALWAYS AS (
        CASE
            WHEN height_cm IS NOT NULL AND current_weight_kg IS NOT NULL AND height_cm > 0
            THEN ROUND((current_weight_kg / POWER(height_cm / 100.0, 2))::numeric, 2)
            ELSE NULL
        END
    ) STORED,
    weight_gain_kg NUMERIC(5, 2) GENERATED ALWAYS AS (
        CASE
            WHEN pre_pregnancy_weight_kg IS NOT NULL AND current_weight_kg IS NOT NULL
            THEN ROUND((current_weight_kg - pre_pregnancy_weight_kg)::numeric, 2)
            ELSE NULL
        END
    ) STORED,

    -- 历史孕产史
    previous_pregnancies INTEGER CHECK (previous_pregnancies >= 0) DEFAULT 0,
    previous_live_births INTEGER CHECK (previous_live_births >= 0) DEFAULT 0,
    previous_miscarriages INTEGER CHECK (previous_miscarriages >= 0) DEFAULT 0,
    previous_preterm_births INTEGER CHECK (previous_preterm_births >= 0) DEFAULT 0,
    previous_c_sections INTEGER CHECK (previous_c_sections >= 0) DEFAULT 0,
    obstetric_history_notes TEXT,

    -- 状态与生命周期
    pregnancy_outcome VARCHAR(30) CHECK (
        pregnancy_outcome IN ('ongoing','live_birth','miscarriage','stillbirth','termination','ectopic','unknown')
    ) DEFAULT 'ongoing',
    pregnancy_status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (
        pregnancy_status IN ('active','completed','ended','archived')
    ),

    -- 审计辅助
    data_source VARCHAR(50) DEFAULT 'user_input' CHECK (
        data_source IN ('user_input','hospital_system','imported','demo_seed','calculated')
    ),
    verified_by_clinician BOOLEAN NOT NULL DEFAULT FALSE,
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',

    -- 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_gestational_week_edd_consistency CHECK (
        estimated_due_date IS NULL
        OR last_menstrual_period IS NULL
        OR estimated_due_date = (last_menstrual_period + INTERVAL '280 days')::date
    ),
    -- P1-6: is_active 与 pregnancy_status 一致
    CONSTRAINT chk_active_status_consistency CHECK (
        (is_active = TRUE AND pregnancy_status = 'active')
        OR (is_active = FALSE)
    )
);

CREATE INDEX idx_pregnancy_user_id ON pregnancy_status(user_id);
CREATE INDEX idx_pregnancy_active ON pregnancy_status(user_id, is_active) WHERE is_active = TRUE;
CREATE INDEX idx_pregnancy_edd ON pregnancy_status(estimated_due_date) WHERE is_active = TRUE;
CREATE INDEX idx_pregnancy_status ON pregnancy_status(pregnancy_status);
CREATE INDEX idx_pregnancy_high_risk ON pregnancy_status(is_high_risk) WHERE is_high_risk = TRUE;

CREATE UNIQUE INDEX idx_unique_active_pregnancy
ON pregnancy_status(user_id)
WHERE is_active = TRUE;

CREATE TRIGGER trigger_pregnancy_status_updated_at
    BEFORE UPDATE ON pregnancy_status
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 4. medical_history
-- ============================================================================
CREATE TABLE medical_history (
    history_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    record_type VARCHAR(30) NOT NULL CHECK (
        record_type IN ('condition','surgery','allergy','medication','family_history','immunization','lifestyle','other')
    ),

    -- 疾病/症状详情
    condition_name VARCHAR(255),
    condition_code VARCHAR(20),
    condition_category VARCHAR(50) CHECK (
        condition_category IN (
            'cardiovascular','endocrine','respiratory','gastrointestinal','neurological',
            'psychiatric','musculoskeletal','renal','hepatic','hematologic','autoimmune',
            'infectious','gynecologic','obstetric','oncologic','genetic','other'
        )
    ),

    -- 疾病状态
    status VARCHAR(30) CHECK (
        status IN ('active','controlled','in_remission','resolved','chronic','recurrent','unknown')
    ) DEFAULT 'unknown',
    severity VARCHAR(20) CHECK (
        severity IN ('mild','moderate','severe','critical','unknown')
    ) DEFAULT 'unknown',
    diagnosed_date DATE,
    resolved_date DATE,
    is_ongoing BOOLEAN NOT NULL DEFAULT FALSE,

    -- 手术史
    surgery_name VARCHAR(255),
    surgery_date DATE,
    surgery_hospital VARCHAR(255),
    surgery_notes TEXT,
    has_complications BOOLEAN DEFAULT FALSE,
    complications_detail TEXT,

    -- 过敏史
    allergen VARCHAR(255),
    allergen_type VARCHAR(30) CHECK (
        allergen_type IN ('drug','food','environmental','insect','latex','other')
    ),
    reaction_type VARCHAR(50),
    reaction_severity VARCHAR(20) CHECK (
        reaction_severity IN ('mild','moderate','severe','life_threatening','unknown')
    ) DEFAULT 'unknown',
    allergy_notes TEXT,

    -- 用药史
    medication_name VARCHAR(255),
    medication_generic_name VARCHAR(255),
    medication_dosage VARCHAR(100),
    medication_frequency VARCHAR(100),
    medication_route VARCHAR(50) CHECK (
        medication_route IN ('oral','topical','injection','inhalation','sublingual','rectal','other')
    ),
    medication_start_date DATE,
    medication_end_date DATE,
    medication_indication VARCHAR(255),
    is_current BOOLEAN NOT NULL DEFAULT FALSE,

    -- 家族史
    family_relation VARCHAR(50) CHECK (
        family_relation IN (
            'mother','father','sister','brother',
            'maternal_grandmother','maternal_grandfather',
            'paternal_grandmother','paternal_grandfather',
            'aunt','uncle','cousin','other'
        )
    ),
    family_condition VARCHAR(255),
    family_condition_code VARCHAR(20),
    family_age_of_onset INTEGER CHECK (family_age_of_onset >= 0 AND family_age_of_onset <= 120),

    -- 孕期相关性
    pregnancy_relevance VARCHAR(30) CHECK (
        pregnancy_relevance IN ('contraindicated','caution','safe','monitor','unknown')
    ) DEFAULT 'unknown',
    requires_medication_adjustment BOOLEAN DEFAULT FALSE,
    affects_pregnancy_plan BOOLEAN DEFAULT FALSE,
    clinical_notes TEXT,

    -- 数据来源与审计
    data_source VARCHAR(50) DEFAULT 'user_input' CHECK (
        data_source IN ('user_input','hospital_system','imported','demo_seed','clinician_verified')
    ),
    verified_by_clinician BOOLEAN NOT NULL DEFAULT FALSE,
    confidence NUMERIC(3, 2) CHECK (confidence >= 0 AND confidence <= 1),
    source_file VARCHAR(512),
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',

    -- 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_record_type_fields CHECK (
        (record_type = 'condition' AND condition_name IS NOT NULL)
        OR (record_type = 'surgery' AND surgery_name IS NOT NULL)
        OR (record_type = 'allergy' AND allergen IS NOT NULL)
        OR (record_type = 'medication' AND medication_name IS NOT NULL)
        OR (record_type = 'family_history' AND family_condition IS NOT NULL)
        OR (record_type IN ('immunization','lifestyle','other'))
    ),
    -- P1-7: is_ongoing 与 resolved_date 一致
    CONSTRAINT chk_ongoing_no_resolved CHECK (
        (is_ongoing = TRUE AND resolved_date IS NULL)
        OR (is_ongoing = FALSE)
    ),
    -- P1-8: is_current 仅对 medication 有意义
    CONSTRAINT chk_current_only_medication CHECK (
        (is_current = TRUE AND record_type = 'medication')
        OR (is_current = FALSE)
    )
);

CREATE INDEX idx_medical_history_user_id ON medical_history(user_id);
CREATE INDEX idx_medical_history_record_type ON medical_history(record_type);
CREATE INDEX idx_medical_history_condition_code ON medical_history(condition_code) WHERE condition_code IS NOT NULL;
CREATE INDEX idx_medical_history_is_ongoing ON medical_history(is_ongoing) WHERE is_ongoing = TRUE;
CREATE INDEX idx_medical_history_is_current ON medical_history(is_current) WHERE is_current = TRUE;
CREATE INDEX idx_medical_history_pregnancy_relevance ON medical_history(pregnancy_relevance) WHERE pregnancy_relevance <> 'unknown';

CREATE TRIGGER trigger_medical_history_updated_at
    BEFORE UPDATE ON medical_history
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 5. reports
-- ============================================================================
CREATE TABLE reports (
    report_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    pregnancy_id UUID REFERENCES pregnancy_status(pregnancy_id) ON DELETE SET NULL,

    -- 报告基础信息
    report_type VARCHAR(50) NOT NULL CHECK (
        report_type IN (
            'ultrasound','blood_test','urine_test','nt_scan','nipt','amniocentesis',
            'cvs','gtt','gbs','fetal_mri','ecg','imaging_other','lab_other',
            'pathology','discharge_summary','other'
        )
    ),
    report_date DATE NOT NULL,
    report_time TIME,
    report_title VARCHAR(255),
    hospital_name VARCHAR(255),
    department VARCHAR(100),
    ordering_physician VARCHAR(255),
    performing_physician VARCHAR(255),
    lab_reference_number VARCHAR(100),

    -- 文件与来源
    source_file VARCHAR(512),
    file_format VARCHAR(20) CHECK (
        file_format IN ('pdf','jpg','jpeg','png','dicom','docx','other')
    ),
    file_size_bytes BIGINT CHECK (file_size_bytes >= 0),
    file_hash VARCHAR(64),
    file_storage_url TEXT,
    page_count INTEGER CHECK (page_count > 0),
    data_source VARCHAR(50) DEFAULT 'user_upload' CHECK (
        data_source IN ('user_upload','hospital_system','clinician_upload','imported','demo_seed')
    ),

    -- OCR 处理状态
    ocr_status VARCHAR(30) NOT NULL DEFAULT 'pending' CHECK (
        ocr_status IN ('pending','processing','completed','failed','manual_review','not_applicable')
    ),
    ocr_completed_at TIMESTAMPTZ,
    ocr_confidence NUMERIC(3, 2) CHECK (ocr_confidence >= 0 AND ocr_confidence <= 1),
    ocr_engine VARCHAR(50),
    ocr_raw_text TEXT,
    extraction_version VARCHAR(20),

    -- 结构化提取数据
    extracted_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    extracted_data_schema_version VARCHAR(20),

    -- 关键指标
    gestational_week_at_report INTEGER CHECK (gestational_week_at_report >= 0 AND gestational_week_at_report <= 45),
    fetal_count INTEGER CHECK (fetal_count >= 0 AND fetal_count <= 8),
    fetal_heart_rate INTEGER CHECK (fetal_heart_rate >= 0 AND fetal_heart_rate <= 300),
    estimated_fetal_weight_g INTEGER CHECK (estimated_fetal_weight_g >= 0),

    -- 异常与关键发现
    has_abnormal_findings BOOLEAN NOT NULL DEFAULT FALSE,
    abnormal_findings JSONB DEFAULT '[]'::jsonb,

    -- 医生确认
    verified_by_clinician BOOLEAN NOT NULL DEFAULT FALSE,
    verified_at TIMESTAMPTZ,
    verified_by VARCHAR(255),
    clinician_notes TEXT,

    -- 用户确认状态
    user_confirmation_status VARCHAR(30) NOT NULL DEFAULT 'pending' CHECK (
        user_confirmation_status IN ('pending','confirmed','rejected','edited')
    ),
    user_confirmed_at TIMESTAMPTZ,

    -- 审计辅助
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',
    retention_until DATE,

    -- 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_verified_consistency CHECK (
        (verified_by_clinician = TRUE AND verified_at IS NOT NULL)
        OR (verified_by_clinician = FALSE)
    ),
    -- P0-3: edited 也要求 user_confirmed_at
    CONSTRAINT chk_user_confirmation_consistency CHECK (
        (user_confirmation_status IN ('confirmed', 'edited') AND user_confirmed_at IS NOT NULL)
        OR (user_confirmation_status NOT IN ('confirmed', 'edited'))
    )
);

CREATE INDEX idx_reports_user_id ON reports(user_id);
CREATE INDEX idx_reports_pregnancy_id ON reports(pregnancy_id) WHERE pregnancy_id IS NOT NULL;
CREATE INDEX idx_reports_report_type ON reports(report_type);
CREATE INDEX idx_reports_report_date ON reports(report_date DESC);
CREATE INDEX idx_reports_ocr_status ON reports(ocr_status) WHERE ocr_status <> 'completed';
CREATE INDEX idx_reports_user_confirmation ON reports(user_confirmation_status) WHERE user_confirmation_status = 'pending';
CREATE INDEX idx_reports_gestational_week ON reports(gestational_week_at_report) WHERE gestational_week_at_report IS NOT NULL;
CREATE INDEX idx_reports_abnormal ON reports(has_abnormal_findings) WHERE has_abnormal_findings = TRUE;
CREATE INDEX idx_reports_file_hash ON reports(file_hash) WHERE file_hash IS NOT NULL;
CREATE INDEX idx_reports_extracted_data_gin ON reports USING GIN (extracted_data);
CREATE INDEX idx_reports_abnormal_findings_gin ON reports USING GIN (abnormal_findings);
-- P1-2: 复合索引
CREATE INDEX idx_reports_user_date ON reports(user_id, report_date DESC);

CREATE TRIGGER trigger_reports_updated_at
    BEFORE UPDATE ON reports
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 6. symptoms
-- ============================================================================
CREATE TABLE symptoms (
    symptom_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    pregnancy_id UUID REFERENCES pregnancy_status(pregnancy_id) ON DELETE SET NULL,
    report_id UUID REFERENCES reports(report_id) ON DELETE SET NULL,

    -- 症状核心信息
    symptom VARCHAR(255) NOT NULL,
    severity VARCHAR(20) NOT NULL CHECK (
        severity IN ('mild','moderate','severe','unknown')
    ) DEFAULT 'unknown',
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 症状分类
    symptom_category VARCHAR(50) CHECK (
        symptom_category IN (
            'general','cardiovascular','respiratory','gastrointestinal','neurological',
            'musculoskeletal','genitourinary','obstetric','dermatological','psychiatric','other'
        )
    ),
    symptom_type VARCHAR(30) CHECK (
        symptom_type IN ('physical','psychological','behavioral','unknown')
    ) DEFAULT 'physical',

    -- 症状详情
    duration_minutes INTEGER CHECK (duration_minutes >= 0),
    duration_text VARCHAR(100),
    frequency VARCHAR(50) CHECK (
        frequency IN ('once','intermittent','continuous','recurrent','unknown')
    ) DEFAULT 'unknown',
    onset_pattern VARCHAR(30) CHECK (
        onset_pattern IN ('sudden','gradual','unknown')
    ) DEFAULT 'unknown',
    body_location VARCHAR(100),
    laterality VARCHAR(20) CHECK (
        laterality IN ('left','right','bilateral','central','unknown')
    ) DEFAULT 'unknown',
    character VARCHAR(100),
    intensity_scale INTEGER CHECK (intensity_scale >= 0 AND intensity_scale <= 10),

    -- 触发与缓解因素
    triggers JSONB DEFAULT '[]'::jsonb,
    relieving_factors JSONB DEFAULT '[]'::jsonb,
    aggravating_factors JSONB DEFAULT '[]'::jsonb,

    -- 伴随症状
    associated_symptoms JSONB DEFAULT '[]'::jsonb,

    -- 用户描述原文
    user_description TEXT,
    source_message_id VARCHAR(255),

    -- 孕期关联
    gestational_week_at_onset INTEGER CHECK (gestational_week_at_onset >= 0 AND gestational_week_at_onset <= 45),
    is_pregnancy_related BOOLEAN DEFAULT FALSE,
    pregnancy_trimester VARCHAR(20) CHECK (
        pregnancy_trimester IN ('first','second','third','postpartum','unknown')
    ) DEFAULT 'unknown',

    -- 风险标记
    is_red_flag BOOLEAN NOT NULL DEFAULT FALSE,
    red_flag_reason VARCHAR(255),
    risk_level VARCHAR(20) CHECK (
        risk_level IN ('LOW','MODERATE','HIGH','UNKNOWN')
    ) DEFAULT 'UNKNOWN',
    requires_human BOOLEAN NOT NULL DEFAULT FALSE,
    escalated_at TIMESTAMPTZ,
    escalation_reason TEXT,

    -- 数据来源与确认
    data_source VARCHAR(50) DEFAULT 'user_input' CHECK (
        data_source IN ('user_input','chatbox','report_extraction','clinician_input','imported','demo_seed')
    ),
    confidence NUMERIC(3, 2) CHECK (confidence >= 0 AND confidence <= 1),
    user_confirmation_status VARCHAR(30) NOT NULL DEFAULT 'pending' CHECK (
        user_confirmation_status IN ('pending','confirmed','rejected','auto_confirmed')
    ),
    user_confirmed_at TIMESTAMPTZ,

    -- 审计辅助
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',
    retention_until DATE,

    -- 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_red_flag_consistency CHECK (
        (is_red_flag = TRUE AND red_flag_reason IS NOT NULL)
        OR (is_red_flag = FALSE)
    ),
    -- P1-4: 修正 risk_level 一致性逻辑
    CONSTRAINT chk_risk_level_consistency CHECK (
        (risk_level = 'UNKNOWN' AND requires_human = FALSE AND escalated_at IS NULL)
        OR (risk_level = 'HIGH' AND requires_human = TRUE)
        OR (risk_level IN ('LOW', 'MODERATE') AND escalated_at IS NULL)
    ),
    -- P0-2: user_confirmation_status 与 user_confirmed_at 一致
    CONSTRAINT chk_symptom_confirmation_consistency CHECK (
        (user_confirmation_status IN ('confirmed', 'auto_confirmed') AND user_confirmed_at IS NOT NULL)
        OR (user_confirmation_status NOT IN ('confirmed', 'auto_confirmed'))
    )
);

CREATE INDEX idx_symptoms_user_id ON symptoms(user_id);
CREATE INDEX idx_symptoms_pregnancy_id ON symptoms(pregnancy_id) WHERE pregnancy_id IS NOT NULL;
CREATE INDEX idx_symptoms_timestamp ON symptoms(timestamp DESC);
CREATE INDEX idx_symptoms_symptom ON symptoms(symptom);
CREATE INDEX idx_symptoms_category ON symptoms(symptom_category);
CREATE INDEX idx_symptoms_severity ON symptoms(severity);
CREATE INDEX idx_symptoms_red_flag ON symptoms(is_red_flag) WHERE is_red_flag = TRUE;
CREATE INDEX idx_symptoms_risk_level ON symptoms(risk_level) WHERE risk_level <> 'UNKNOWN';
CREATE INDEX idx_symptoms_requires_human ON symptoms(requires_human) WHERE requires_human = TRUE;
CREATE INDEX idx_symptoms_gestational_week ON symptoms(gestational_week_at_onset) WHERE gestational_week_at_onset IS NOT NULL;
CREATE INDEX idx_symptoms_user_confirmation ON symptoms(user_confirmation_status) WHERE user_confirmation_status = 'pending';
CREATE INDEX idx_symptoms_triggers_gin ON symptoms USING GIN (triggers);
CREATE INDEX idx_symptoms_associated_gin ON symptoms USING GIN (associated_symptoms);
-- P1-3: 复合索引
CREATE INDEX idx_symptoms_user_time ON symptoms(user_id, timestamp DESC);

CREATE TRIGGER trigger_symptoms_updated_at
    BEFORE UPDATE ON symptoms
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 7. knowledge_chunks
-- ============================================================================
CREATE TABLE knowledge_chunks (
    chunk_id VARCHAR(255) PRIMARY KEY,
    source_doc VARCHAR(512) NOT NULL,
    section VARCHAR(255),
    page INTEGER,
    content TEXT NOT NULL,
    -- P2-12: embedding 加 NOT NULL（如需允许先插文本后补向量，请去掉 NOT NULL）
    embedding VECTOR(768) NOT NULL,
    token_count INTEGER,
    metadata JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- P2-3: 增加 updated_at
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_knowledge_chunks_embedding
ON knowledge_chunks
USING hnsw (embedding vector_cosine_ops);

CREATE INDEX idx_knowledge_chunks_content_fts
ON knowledge_chunks
USING GIN (to_tsvector('english', content));

-- P1-1: metadata GIN 索引
CREATE INDEX idx_knowledge_chunks_metadata_gin
ON knowledge_chunks USING GIN (metadata jsonb_path_ops);

CREATE TRIGGER trigger_knowledge_chunks_updated_at
    BEFORE UPDATE ON knowledge_chunks
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 8. consultation_history
-- ============================================================================
CREATE TABLE consultation_history (
    consultation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    pregnancy_id UUID REFERENCES pregnancy_status(pregnancy_id) ON DELETE SET NULL,
    session_id UUID NOT NULL,
    parent_consultation_id UUID REFERENCES consultation_history(consultation_id) ON DELETE SET NULL,

    -- 核心问答
    query TEXT NOT NULL,
    response TEXT NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 证据追溯
    evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_count INTEGER NOT NULL DEFAULT 0,
    has_unconfirmed_evidence BOOLEAN NOT NULL DEFAULT FALSE,
    chunk_ids TEXT[] DEFAULT '{}',
    -- 注意：VECTOR[] 无法建 HNSW 索引；如需检索，请拆表（见 P2-9）
    evidence_embeddings VECTOR(768)[] DEFAULT '{}',

    -- 问题向量
    query_embedding VECTOR(768),

    -- 推理过程
    required_variables JSONB DEFAULT '[]'::jsonb,
    reasoning_path VARCHAR(50) CHECK (
        reasoning_path IN (
            'direct_answer','ask_clarification','insufficient_evidence',
            'fallback_general','suggest_doctor','out_of_scope','error'
        )
    ),

    -- 追问机制
    clarification_round INTEGER DEFAULT 0 CHECK (clarification_round >= 0),
    -- P0-1: max_clarification_round 加 NOT NULL
    max_clarification_round INTEGER NOT NULL DEFAULT 2,
    clarification_fields JSONB DEFAULT '[]'::jsonb,
    is_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    fallback_reason VARCHAR(100),

    -- 未确认数据标记
    referenced_unconfirmed_fields JSONB DEFAULT '[]'::jsonb,

    -- 用户反馈
    user_feedback_rating INTEGER CHECK (user_feedback_rating >= 1 AND user_feedback_rating <= 5),
    user_feedback_text TEXT,
    user_feedback_at TIMESTAMPTZ,
    was_helpful BOOLEAN,

    -- 风险关联
    related_symptom_ids UUID[] DEFAULT '{}',
    risk_level_snapshot VARCHAR(20) CHECK (
        risk_level_snapshot IN ('LOW','MODERATE','HIGH','UNKNOWN')
    ) DEFAULT 'UNKNOWN',
    escalated BOOLEAN NOT NULL DEFAULT FALSE,
    escalation_reason TEXT,

    -- 会话上下文
    turn_index INTEGER NOT NULL DEFAULT 0,
    context_window JSONB DEFAULT '{}'::jsonb,
    prompt_tokens INTEGER CHECK (prompt_tokens >= 0),
    completion_tokens INTEGER CHECK (completion_tokens >= 0),
    total_tokens INTEGER CHECK (total_tokens >= 0),

    -- 数据来源与审计
    agent_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    model_name VARCHAR(100),
    embedding_model VARCHAR(100),
    retrieval_tool_version VARCHAR(20),
    knowledge_base_version VARCHAR(20),
    data_source VARCHAR(50) DEFAULT 'user_input' CHECK (
        data_source IN ('user_input','chatbox','demo_seed','imported')
    ),
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',
    retention_until DATE,

    -- 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_clarification_round CHECK (
        clarification_round <= max_clarification_round + 1
    ),
    CONSTRAINT chk_escalation_consistency CHECK (
        (escalated = TRUE AND escalation_reason IS NOT NULL)
        OR (escalated = FALSE)
    ),
    CONSTRAINT chk_fallback_consistency CHECK (
        (is_fallback = TRUE AND fallback_reason IS NOT NULL)
        OR (is_fallback = FALSE)
    )
);

CREATE INDEX idx_consultation_user_id ON consultation_history(user_id);
CREATE INDEX idx_consultation_pregnancy_id ON consultation_history(pregnancy_id) WHERE pregnancy_id IS NOT NULL;
CREATE INDEX idx_consultation_session_id ON consultation_history(session_id);
CREATE INDEX idx_consultation_parent_id ON consultation_history(parent_consultation_id) WHERE parent_consultation_id IS NOT NULL;
CREATE INDEX idx_consultation_timestamp ON consultation_history(timestamp DESC);
CREATE INDEX idx_consultation_reasoning_path ON consultation_history(reasoning_path);
CREATE INDEX idx_consultation_clarification ON consultation_history(clarification_round) WHERE clarification_round > 0;
CREATE INDEX idx_consultation_fallback ON consultation_history(is_fallback) WHERE is_fallback = TRUE;
CREATE INDEX idx_consultation_escalated ON consultation_history(escalated) WHERE escalated = TRUE;
CREATE INDEX idx_consultation_unconfirmed ON consultation_history(has_unconfirmed_evidence) WHERE has_unconfirmed_evidence = TRUE;
CREATE INDEX idx_consultation_turn ON consultation_history(session_id, turn_index);

CREATE INDEX idx_consultation_evidence_gin ON consultation_history USING GIN (evidence jsonb_path_ops);
CREATE INDEX idx_consultation_unconfirmed_gin ON consultation_history USING GIN (referenced_unconfirmed_fields jsonb_path_ops);

CREATE INDEX idx_consultation_symptom_ids ON consultation_history USING GIN (related_symptom_ids);
CREATE INDEX idx_consultation_chunk_ids ON consultation_history USING GIN (chunk_ids);

CREATE INDEX idx_consultation_query_embedding_hnsw
ON consultation_history
USING hnsw (query_embedding vector_cosine_ops)
WITH (m = 16, ef_construction = 64);

CREATE INDEX idx_consultation_query_fts
ON consultation_history
USING GIN (to_tsvector('english', query));

-- P1-4: 复合索引
CREATE INDEX idx_consultation_user_session ON consultation_history(user_id, session_id, turn_index);

CREATE TRIGGER trigger_consultation_history_updated_at
    BEFORE UPDATE ON consultation_history
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 9. risk_status
-- ============================================================================
CREATE TABLE risk_status (
    risk_status_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    pregnancy_id UUID REFERENCES pregnancy_status(pregnancy_id) ON DELETE SET NULL,

    -- 风险核心信息
    level VARCHAR(20) NOT NULL CHECK (
        level IN ('LOW','MODERATE','HIGH','UNKNOWN')
    ) DEFAULT 'UNKNOWN',
    reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    requires_human BOOLEAN NOT NULL DEFAULT FALSE,

    -- 风险来源
    trigger_type VARCHAR(30) CHECK (
        trigger_type IN ('symptom','report','medical_history','combination','scheduled_check','user_request','unknown')
    ),
    related_symptom_ids UUID[] DEFAULT '{}',
    related_report_ids UUID[] DEFAULT '{}',
    rule_id VARCHAR(100),
    rule_version VARCHAR(20),

    -- 风险详情
    risk_category VARCHAR(50) CHECK (
        risk_category IN ('obstetric','maternal','fetal','medication','mental_health','lifestyle','other')
    ),
    urgency VARCHAR(20) CHECK (
        urgency IN ('routine','soon','urgent','emergency')
    ) DEFAULT 'routine',
    severity_score INTEGER CHECK (severity_score >= 0 AND severity_score <= 100),
    confidence NUMERIC(3, 2) CHECK (confidence >= 0 AND confidence <= 1),
    clinical_summary TEXT,

    -- 升级机制
    escalation_status VARCHAR(30) CHECK (
        escalation_status IN ('not_required','pending','escalated','acknowledged','resolved','cancelled')
    ) DEFAULT 'not_required',
    escalated_at TIMESTAMPTZ,
    escalation_target VARCHAR(50) CHECK (
        escalation_target IN ('clinician','emergency_services','family','user_self','none')
    ),
    escalation_reason TEXT,
    escalation_notes TEXT,
    acknowledged_at TIMESTAMPTZ,
    resolved_at TIMESTAMPTZ,
    resolution_notes TEXT,

    -- 人工介入
    human_review_required BOOLEAN NOT NULL DEFAULT FALSE,
    human_review_status VARCHAR(30) CHECK (
        human_review_status IN ('not_required','pending','in_review','completed','rejected')
    ) DEFAULT 'not_required',
    human_reviewer_id VARCHAR(255),
    human_reviewed_at TIMESTAMPTZ,
    human_review_notes TEXT,

    -- 风险历史
    previous_level VARCHAR(20) CHECK (
        previous_level IN ('LOW','MODERATE','HIGH','UNKNOWN')
    ),
    level_change_direction VARCHAR(20) CHECK (
        level_change_direction IN ('increased','decreased','unchanged','new')
    ) DEFAULT 'new',
    is_current BOOLEAN NOT NULL DEFAULT TRUE,

    -- 用户通知
    user_notified BOOLEAN NOT NULL DEFAULT FALSE,
    notification_method VARCHAR(30) CHECK (
        notification_method IN ('in_app','email','sms','push','phone_call','none')
    ),
    notified_at TIMESTAMPTZ,
    notification_content TEXT,

    -- 数据来源与审计
    assessed_by VARCHAR(50) CHECK (
        assessed_by IN ('agent_4','clinician','system_rule','imported')
    ) DEFAULT 'agent_4',
    agent_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    rule_engine_version VARCHAR(20),
    data_source VARCHAR(50) DEFAULT 'system' CHECK (
        data_source IN ('system','clinician','imported','demo_seed')
    ),
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',
    retention_until DATE,

    -- 时间戳
    assessed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_escalation_consistency CHECK (
        (escalation_status = 'escalated' AND escalated_at IS NOT NULL)
        OR (escalation_status <> 'escalated')
    ),
    CONSTRAINT chk_high_risk_requires_human CHECK (
        (level = 'HIGH' AND requires_human = TRUE)
        OR (level <> 'HIGH')
    ),
    CONSTRAINT chk_resolved_consistency CHECK (
        (escalation_status = 'resolved' AND resolved_at IS NOT NULL)
        OR (escalation_status <> 'resolved')
    )
);

CREATE INDEX idx_risk_user_id ON risk_status(user_id);
CREATE INDEX idx_risk_pregnancy_id ON risk_status(pregnancy_id) WHERE pregnancy_id IS NOT NULL;
CREATE INDEX idx_risk_level ON risk_status(level);
CREATE INDEX idx_risk_current ON risk_status(user_id, is_current) WHERE is_current = TRUE;
CREATE INDEX idx_risk_requires_human ON risk_status(requires_human) WHERE requires_human = TRUE;
CREATE INDEX idx_risk_escalation ON risk_status(escalation_status) WHERE escalation_status <> 'not_required';
CREATE INDEX idx_risk_assessed_at ON risk_status(assessed_at DESC);
CREATE INDEX idx_risk_trigger_type ON risk_status(trigger_type);
CREATE INDEX idx_risk_category ON risk_status(risk_category);
CREATE INDEX idx_risk_urgency ON risk_status(urgency) WHERE urgency <> 'routine';

CREATE INDEX idx_risk_symptom_ids ON risk_status USING GIN (related_symptom_ids);
CREATE INDEX idx_risk_report_ids ON risk_status USING GIN (related_report_ids);
CREATE INDEX idx_risk_reasons_gin ON risk_status USING GIN (reasons jsonb_path_ops);

CREATE UNIQUE INDEX idx_unique_current_risk
ON risk_status(user_id)
WHERE is_current = TRUE;

-- P1-5: 复合索引
CREATE INDEX idx_risk_user_assessed ON risk_status(user_id, assessed_at DESC);

CREATE TRIGGER trigger_risk_status_updated_at
    BEFORE UPDATE ON risk_status
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- 10. pending_updates
-- ============================================================================
CREATE TABLE pending_updates (
    pending_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    session_id UUID NOT NULL,
    request_id VARCHAR(255) NOT NULL,

    -- 提案目标
    target_table VARCHAR(100) NOT NULL CHECK (
        target_table IN ('users','pregnancy_status','medical_history','reports','symptoms')
    ),
    target_record_id UUID,
    target_field VARCHAR(100),
    operation_type VARCHAR(20) NOT NULL CHECK (
        operation_type IN ('insert','update','delete','batch_update')
    ),

    -- 变更内容
    old_value JSONB,
    new_value JSONB NOT NULL,
    confidence NUMERIC(3, 2) CHECK (confidence >= 0 AND confidence <= 1),
    source_file VARCHAR(512),
    source_span TEXT,
    extraction_tool VARCHAR(100),

    -- 变更分类
    change_category VARCHAR(50) CHECK (
        change_category IN (
            'profile_update','pregnancy_update','medical_history_update',
            'report_extraction','symptom_record','correction','other'
        )
    ),
    is_high_impact BOOLEAN NOT NULL DEFAULT FALSE,

    -- 状态机
    status VARCHAR(30) NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending','confirmed','rejected','expired','superseded','cancelled')
    ),
    confirmed_at TIMESTAMPTZ,
    rejected_at TIMESTAMPTZ,
    rejection_reason VARCHAR(255),
    expired_at TIMESTAMPTZ,
    superseded_by UUID REFERENCES pending_updates(pending_id) ON DELETE SET NULL,

    -- 会话管理
    -- P0-4: 使用 clock_timestamp() 而不是 NOW()
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp() + INTERVAL '30 minutes'),
    user_notified_at TIMESTAMPTZ,
    reminder_sent_count INTEGER NOT NULL DEFAULT 0,
    last_reminder_at TIMESTAMPTZ,

    -- 审计辅助
    proposed_by VARCHAR(50) NOT NULL CHECK (
        proposed_by IN ('agent_2','user','clinician')
    ) DEFAULT 'agent_2',
    agent_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',
    audit_event_id UUID,

    -- 时间戳
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- 约束
    CONSTRAINT chk_update_target CHECK (
        (operation_type = 'update' AND target_record_id IS NOT NULL AND target_field IS NOT NULL)
        OR (operation_type = 'insert' AND target_record_id IS NULL)
        OR (operation_type = 'delete' AND target_record_id IS NOT NULL)
        OR (operation_type = 'batch_update' AND target_record_id IS NOT NULL)
    ),
    CONSTRAINT chk_confirmed_consistency CHECK (
        (status = 'confirmed' AND confirmed_at IS NOT NULL)
        OR (status <> 'confirmed')
    ),
    CONSTRAINT chk_rejected_consistency CHECK (
        (status = 'rejected' AND rejected_at IS NOT NULL)
        OR (status <> 'rejected')
    ),
    CONSTRAINT chk_expired_consistency CHECK (
        (status = 'expired' AND expired_at IS NOT NULL)
        OR (status <> 'expired')
    ),
    CONSTRAINT chk_superseded_consistency CHECK (
        (status = 'superseded' AND superseded_by IS NOT NULL)
        OR (status <> 'superseded')
    )
);

CREATE INDEX idx_pending_user_id ON pending_updates(user_id);
CREATE INDEX idx_pending_session_id ON pending_updates(session_id);
CREATE INDEX idx_pending_request_id ON pending_updates(request_id);
CREATE INDEX idx_pending_status ON pending_updates(status) WHERE status = 'pending';
CREATE INDEX idx_pending_expires_at ON pending_updates(expires_at) WHERE status = 'pending';
CREATE INDEX idx_pending_target ON pending_updates(target_table, target_record_id);
CREATE INDEX idx_pending_category ON pending_updates(change_category);
CREATE INDEX idx_pending_high_impact ON pending_updates(is_high_impact) WHERE is_high_impact = TRUE;
CREATE INDEX idx_pending_proposed_by ON pending_updates(proposed_by);
CREATE INDEX idx_pending_created_at ON pending_updates(created_at DESC);
CREATE INDEX idx_pending_user_pending ON pending_updates(user_id, created_at DESC) WHERE status = 'pending';
CREATE INDEX idx_pending_new_value_gin ON pending_updates USING GIN (new_value jsonb_path_ops);

CREATE TRIGGER trigger_pending_updates_updated_at
    BEFORE UPDATE ON pending_updates
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- 后台任务（由 Agent 1 定时执行）：
-- UPDATE pending_updates
-- SET status = 'expired', expired_at = clock_timestamp()
-- WHERE status = 'pending' AND expires_at < clock_timestamp();

-- ============================================================================
-- 11. audit_events
-- ============================================================================
CREATE TABLE audit_events (
    event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    request_id VARCHAR(255) NOT NULL,

    agent VARCHAR(50) NOT NULL CHECK (
        agent IN ('orchestrator','health_record','consultant','risk','governance','system','frontend')
    ),
    action VARCHAR(100) NOT NULL,

    data_accessed JSONB NOT NULL DEFAULT '[]'::jsonb,
    tool_used VARCHAR(100),
    source JSONB NOT NULL DEFAULT '[]'::jsonb,
    decision VARCHAR(255),

    risk_level VARCHAR(20) NOT NULL CHECK (
        risk_level IN ('LOW','MODERATE','HIGH','UNKNOWN')
    ) DEFAULT 'UNKNOWN',
    human_required BOOLEAN NOT NULL DEFAULT FALSE,

    user_id UUID REFERENCES users(user_id) ON DELETE SET NULL,
    pregnancy_id UUID REFERENCES pregnancy_status(pregnancy_id) ON DELETE SET NULL,
    session_id UUID,

    parent_event_id UUID REFERENCES audit_events(event_id) ON DELETE SET NULL,
    related_entity_type VARCHAR(50),
    related_entity_id UUID,

    retention_until DATE,
    is_archived BOOLEAN NOT NULL DEFAULT FALSE,
    archived_at TIMESTAMPTZ,

    agent_version VARCHAR(20),
    schema_version VARCHAR(10) NOT NULL DEFAULT 'v1.0',

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_timestamp ON audit_events(timestamp DESC);
CREATE INDEX idx_audit_request_id ON audit_events(request_id);
CREATE INDEX idx_audit_agent ON audit_events(agent);
CREATE INDEX idx_audit_action ON audit_events(action);
CREATE INDEX idx_audit_risk_level ON audit_events(risk_level) WHERE risk_level <> 'UNKNOWN';
CREATE INDEX idx_audit_human_required ON audit_events(human_required) WHERE human_required = TRUE;
CREATE INDEX idx_audit_user_id ON audit_events(user_id) WHERE user_id IS NOT NULL;
CREATE INDEX idx_audit_pregnancy_id ON audit_events(pregnancy_id) WHERE pregnancy_id IS NOT NULL;
CREATE INDEX idx_audit_session_id ON audit_events(session_id) WHERE session_id IS NOT NULL;
CREATE INDEX idx_audit_parent_event ON audit_events(parent_event_id) WHERE parent_event_id IS NOT NULL;
CREATE INDEX idx_audit_related_entity ON audit_events(related_entity_type, related_entity_id) WHERE related_entity_id IS NOT NULL;
CREATE INDEX idx_audit_retention ON audit_events(retention_until) WHERE is_archived = FALSE;
CREATE INDEX idx_audit_pending_high_risk ON audit_events(timestamp DESC) WHERE risk_level = 'HIGH' AND human_required = TRUE;
CREATE INDEX idx_audit_data_accessed_gin ON audit_events USING GIN (data_accessed jsonb_path_ops);
CREATE INDEX idx_audit_source_gin ON audit_events USING GIN (source jsonb_path_ops);
CREATE INDEX idx_audit_agent_action ON audit_events(agent, action, timestamp DESC);

-- audit_events 不设 updated_at 触发器（不可变审计日志）

-- ============================================================================
-- P2-9 (可选): evidence embedding 拆表
-- 如不需要按 evidence 向量检索，可不创建此表。
-- ============================================================================
-- CREATE TABLE consultation_evidence_embeddings (
--     id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
--     consultation_id UUID NOT NULL REFERENCES consultation_history(consultation_id) ON DELETE CASCADE,
--     evidence_index INTEGER NOT NULL,
--     embedding VECTOR(768) NOT NULL,
--     UNIQUE (consultation_id, evidence_index)
-- );
-- CREATE INDEX idx_evidence_embedding_hnsw
-- ON consultation_evidence_embeddings
-- USING hnsw (embedding vector_cosine_ops);

-- ============================================================================
-- schema.sql 结束
-- ============================================================================

-- 潜在风险提示
-- chk_current_only_medication：如果你的业务里 is_current 也用于其他 record_type（如 condition），这条约束会阻止插入。请确认后再启用。
-- chk_active_status_consistency：如果业务允许 is_active = TRUE 但 pregnancy_status = 'ended'（理论上不该），这条会阻止。请确认。
-- knowledge_chunks.embedding NOT NULL：如果知识库导入流程是"先插文本，后异步补向量"，这条会阻止。如果这样，请去掉 NOT NULL。
-- chk_risk_level_consistency（symptoms）：新逻辑要求 HIGH 必须 requires_human = TRUE。如果 Agent 4 分两步更新，会失败。请确认更新是否同事务。

-- ============================================================================
-- 12. clinician_handoffs (batch 3A; also available as migrations/002_clinician_handoffs.sql)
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
    trigger_source VARCHAR(20) NOT NULL DEFAULT 'patient' CHECK (trigger_source IN ('patient','auto')),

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

-- batch 9 ("My records"): a withdrawn report/symptom is kept but ignored by every state read
ALTER TABLE reports  ADD COLUMN IF NOT EXISTS withdrawn_at TIMESTAMPTZ;
ALTER TABLE symptoms ADD COLUMN IF NOT EXISTS withdrawn_at TIMESTAMPTZ;

-- batch 13: the simplest login (salted scrypt hash; NULL for sample profiles)
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;
