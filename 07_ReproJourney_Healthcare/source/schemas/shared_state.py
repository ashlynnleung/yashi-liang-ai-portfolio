# schemas/shared_state.py
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from datetime import datetime, date


# ============================================
# 1. profile
# ============================================
class Profile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    age: Optional[int] = None
    date_of_birth: Optional[date] = None
    display_name: Optional[str] = None
    basic_profile: dict = Field(default_factory=dict)
    height_cm: Optional[float] = None
    weight_kg: Optional[float] = None
    bmi: Optional[float] = None
    preferred_language: Optional[str] = None
    timezone: Optional[str] = None

# ============================================
# 2. pregnancy
# ============================================
class Pregnancy(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pregnancy_id: Optional[str] = None
    gestational_week: Optional[int] = None
    gestational_day: Optional[int] = None
    estimated_due_date: Optional[date] = None
    is_active: bool = True
    pregnancy_type: Optional[str] = None
    conception_method: Optional[str] = None
    gravida: Optional[int] = None
    para: Optional[int] = None
    is_high_risk: bool = False
    risk_factors: list = Field(default_factory=list)
    complications: list = Field(default_factory=list)
    pre_pregnancy_weight_kg: Optional[float] = None
    current_weight_kg: Optional[float] = None
    height_cm: Optional[float] = None
    previous_pregnancies: Optional[int] = None
    previous_live_births: Optional[int] = None
    previous_miscarriages: Optional[int] = None
    previous_preterm_births: Optional[int] = None
    previous_c_sections: Optional[int] = None
    pregnancy_outcome: Optional[str] = None
    pregnancy_status: Optional[str] = None


# ============================================
# 3. medical_history
# ============================================
class MedicalHistoryItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    history_id: str
    record_type: str
    condition_name: Optional[str] = None
    condition_code: Optional[str] = None
    condition_category: Optional[str] = None
    status: Optional[str] = None
    severity: Optional[str] = None
    diagnosed_date: Optional[date] = None
    resolved_date: Optional[date] = None
    is_ongoing: bool = False
    surgery_name: Optional[str] = None
    surgery_date: Optional[date] = None
    allergen: Optional[str] = None
    allergen_type: Optional[str] = None
    reaction_type: Optional[str] = None
    reaction_severity: Optional[str] = None
    medication_name: Optional[str] = None
    medication_generic_name: Optional[str] = None
    medication_dosage: Optional[str] = None
    medication_frequency: Optional[str] = None
    is_current: bool = False
    family_relation: Optional[str] = None
    family_condition: Optional[str] = None
    family_age_of_onset: Optional[int] = None
    pregnancy_relevance: Optional[str] = None
    requires_medication_adjustment: bool = False
    affects_pregnancy_plan: bool = False
    clinical_notes: Optional[str] = None
    verified_by_clinician: bool = False
    medication_route: Optional[str] = None
    medication_start_date: Optional[date] = None
    medication_end_date: Optional[date] = None
    confidence: Optional[float] = None

# ============================================
# 4. reports
# ============================================
class ReportItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    report_id: str
    report_type: str
    report_date: date
    extracted_data: dict = Field(default_factory=dict)
    source_file: Optional[str] = None
    report_title: Optional[str] = None
    hospital_name: Optional[str] = None
    department: Optional[str] = None
    gestational_week_at_report: Optional[int] = None
    fetal_count: Optional[int] = None
    fetal_heart_rate: Optional[int] = None
    estimated_fetal_weight_g: Optional[int] = None
    has_abnormal_findings: bool = False
    abnormal_findings: list = Field(default_factory=list)
    verified_by_clinician: bool = False
    # OCR 可信度与确认状态（Agent 4 据此判断报告是否可信；不含 ocr_raw_text）
    ocr_status: Optional[str] = None
    ocr_confidence: Optional[float] = None
    user_confirmation_status: str = "pending"
    user_confirmed_at: Optional[datetime] = None


# ============================================
# 5. symptoms
# ============================================
class SymptomItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    symptom_id: str
    symptom: str
    severity: str
    timestamp: datetime
    symptom_category: Optional[str] = None
    symptom_type: Optional[str] = None
    duration_minutes: Optional[int] = None
    duration_text: Optional[str] = None
    frequency: Optional[str] = None
    onset_pattern: Optional[str] = None
    body_location: Optional[str] = None
    laterality: Optional[str] = None
    character: Optional[str] = None
    intensity_scale: Optional[int] = None
    triggers: list = Field(default_factory=list)
    relieving_factors: list = Field(default_factory=list)
    aggravating_factors: list = Field(default_factory=list)
    associated_symptoms: list = Field(default_factory=list)
    gestational_week_at_onset: Optional[int] = None
    is_pregnancy_related: bool = False
    pregnancy_trimester: Optional[str] = None
    user_description: Optional[str] = None   # her own words, as she confirmed them
    is_red_flag: bool = False
    red_flag_reason: Optional[str] = None
    risk_level: str = "UNKNOWN"
    requires_human: bool = False
    escalated_at: Optional[datetime] = None
    escalation_reason: Optional[str] = None
    user_confirmation_status: Optional[str] = None
    user_confirmed_at: Optional[datetime] = None


# ============================================
# 6. mood（开发标准保留字段，值为 null）
# ============================================
# 不定义 Pydantic 模型，State 中直接为 None


# ============================================
# 7. appointments（开发标准保留字段，值为空数组）
# ============================================
# 不定义 Pydantic 模型，State 中直接为 []


# ============================================
# 8. consultation_history
# ============================================
class ConsultationItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    consultation_id: str
    query: str
    response: str
    evidence: list = Field(default_factory=list)
    timestamp: datetime
    reasoning_path: Optional[str] = None
    clarification_round: int = 0
    is_fallback: bool = False
    fallback_reason: Optional[str] = None
    referenced_unconfirmed_fields: list = Field(default_factory=list)
    related_symptom_ids: list = Field(default_factory=list)
    risk_level_snapshot: str = "UNKNOWN"
    turn_index: int = 0
    context_window: dict = Field(default_factory=dict)
    # 注意：query_embedding, evidence_embeddings 不进入 State


# ============================================
# 9. risk_status
# ============================================
class RiskStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")
    risk_status_id: Optional[str] = None
    level: str = "UNKNOWN"
    reasons: list = Field(default_factory=list)
    requires_human: bool = False
    trigger_type: Optional[str] = None
    risk_category: Optional[str] = None
    urgency: Optional[str] = None
    severity_score: Optional[int] = None
    confidence: Optional[float] = None
    clinical_summary: Optional[str] = None
    escalation_status: Optional[str] = None
    escalated_at: Optional[datetime] = None
    escalation_target: Optional[str] = None
    escalation_reason: Optional[str] = None
    human_review_required: bool = False
    human_review_status: str = "not_required"
    previous_level: Optional[str] = None
    level_change_direction: Optional[str] = None
    user_notified: bool = False
    notified_at: Optional[datetime] = None
    assessed_at: Optional[datetime] = None
    is_current: bool = True


# ============================================
# 10. follow_up（聚合查询）
# ============================================
class FollowUp(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pending_updates_count: int = 0
    human_review_pending_count: int = 0
    missing_info_count: int = 0
    # 可根据产品需要扩展


# ============================================
# 11. consent
# ============================================
class Consent(BaseModel):
    model_config = ConfigDict(extra="ignore")
    allow_record_storage: bool = False
    allow_external_escalation: bool = False
    allow_family_notification: bool = False
    consent_given_at: Optional[datetime] = None
    consent_version: Optional[str] = None


# ============================================
# 12. SharedUserState（最终版）
# ============================================
class SharedUserState(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    profile: Profile = Field(default_factory=Profile)
    pregnancy: Optional[Pregnancy] = None       # 无活跃孕次时为 None
    medical_history: list[MedicalHistoryItem] = Field(default_factory=list)
    reports: list[ReportItem] = Field(default_factory=list)
    symptoms: list[SymptomItem] = Field(default_factory=list)
    mood: Optional[dict] = None                  # 开发标准保留字段，固定为 None
    appointments: list = Field(default_factory=list)  # 开发标准保留字段，固定为 []
    consultation_history: list[ConsultationItem] = Field(default_factory=list)
    risk_status: RiskStatus = Field(default_factory=RiskStatus)
    follow_up: FollowUp = Field(default_factory=FollowUp)
    consent: Consent = Field(default_factory=Consent)