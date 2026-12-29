# repositories/state_loader.py
"""
一次性组装 SharedUserState。

调用所有 Repository，把分散的数据拼成完整状态。
Orchestrator（Agent 1）在每次请求开始时调用。
"""
import logging
import time
from uuid import UUID

from schemas.shared_state import (
    SharedUserState, Profile, Pregnancy, MedicalHistoryItem,
    ReportItem, SymptomItem, ConsultationItem, RiskStatus,
    FollowUp, Consent,
)
from repositories.user_repo import UserRepository
from repositories.pregnancy_repo import PregnancyRepository
from repositories.medical_history_repo import MedicalHistoryRepository
from repositories.report_repo import ReportRepository
from repositories.symptom_repo import SymptomRepository
from repositories.consultation_repo import ConsultationRepository
from repositories.risk_repo import RiskRepository
from repositories.pending_update_repo import PendingUpdateRepository


logger = logging.getLogger(__name__)

def _coerce_uuid_fields(data: dict) -> dict:
    """把 dict 里的 UUID 对象转为 str。

    背景：psycopg 3 从 PostgreSQL UUID 列返回 uuid.UUID 对象，
    而 Pydantic 模型里这些字段定义为 str（更便于 JSON 序列化和 SQL 拼接）。
    """
    return {
        k: str(v) if isinstance(v, UUID) else v
        for k, v in data.items()
    }

def _safe_model(model_cls, data: dict | None):
    """把 dict 转 Pydantic 模型，None 时返回 None。

    前提：model_cls 已配置 extra='ignore'。
    """
    if data is None:
        return None
    return model_cls(**_coerce_uuid_fields(data))


class UserNotFoundError(ValueError):
    """用户不存在（与数据库读取失败区分开）。"""


class StateLoadError(RuntimeError):
    """严格模式下，某一部分状态读取失败（不能当作“没有记录”）。"""


def _safe_call(fn, default, label: str, strict: bool = False):
    """调用可能失败的方法，失败时返回默认值 + 打日志。

    默认（供 Agent 链路）用于非核心字段，避免单个 Repo 故障导致整个 state 加载失败。
    strict=True（供只读状态 API）时改为抛 StateLoadError，让调用方区分“读取失败”
    与“没有数据”。
    """
    try:
        return fn()
    except Exception as e:
        logger.warning("state_loader: %s failed: %s", label, e)
        if strict:
            raise StateLoadError(f"Could not load {label}") from e
        return default


def _build_follow_up(user_id: str, strict: bool = False) -> FollowUp:
    """组装 follow_up 摘要。部分失败时降级为 0（strict 模式下抛错）。"""
    pending_count = _safe_call(
        lambda: PendingUpdateRepository().count_pending(user_id),
        default=0,
        label="count_pending",
        strict=strict,
    )
    human_review_count = _safe_call(
        lambda: RiskRepository().count_pending_human_review(user_id),
        default=0,
        label="count_pending_human_review",
        strict=strict,
    )
    missing_info_count = _safe_call(
        lambda: ConsultationRepository().count_recent_clarifications(
            user_id, hours=24
        ),
        default=0,
        label="count_recent_clarifications",
        strict=strict,
    )

    return FollowUp(
        pending_updates_count=pending_count,
        human_review_pending_count=human_review_count,
        missing_info_count=missing_info_count,
    )


def get_shared_state(user_id: str, strict: bool = False) -> SharedUserState:
    """一次性组装完整的 SharedUserState。

    Args:
        user_id: 用户 UUID
        strict: True 时任一部分读取失败都抛 StateLoadError，而不是降级为空
            （只读状态 API 使用）。默认 False，保持 Agent 链路的容错行为。

    Raises:
        UserNotFoundError(ValueError): 用户不存在
        StateLoadError: 仅 strict 模式，某部分读取失败
    """
    t0 = time.perf_counter()

    # 1. 用户（必须有，失败不可容错）
    user = UserRepository().get_by_id(user_id)
    if not user:
        raise UserNotFoundError(f"User not found: {user_id}")

    t_user = time.perf_counter()

    # 2. 其他字段（默认失败可降级；strict 时抛错）
    pregnancy = _safe_call(
        lambda: PregnancyRepository().get_active(user_id),
        default=None,
        label="get_active_pregnancy",
        strict=strict,
    )
    medical_history = _safe_call(
        lambda: MedicalHistoryRepository().get_for_shared_state(user_id),
        default=[],
        label="get_medical_history",
        strict=strict,
    )
    reports = _safe_call(
        lambda: ReportRepository().get_for_shared_state(user_id),
        default=[],
        label="get_reports",
        strict=strict,
    )
    symptoms = _safe_call(
        lambda: SymptomRepository().get_for_shared_state(user_id),
        default=[],
        label="get_symptoms",
        strict=strict,
    )
    consultations = _safe_call(
        lambda: ConsultationRepository().get_for_shared_state(user_id),
        default=[],
        label="get_consultation_history",
        strict=strict,
    )
    risk = _safe_call(
        lambda: RiskRepository().get_for_shared_state(user_id),
        default=None,
        label="get_risk_status",
        strict=strict,
    )

    t_queries = time.perf_counter()

    # 3. follow_up 摘要
    follow_up = _build_follow_up(user_id, strict=strict)

    t_followup = time.perf_counter()

    # 4. 日志（性能埋点）
    logger.debug(
        "state_loader: user=%s user_query=%.1fms other_queries=%.1fms "
        "follow_up=%.1fms total=%.1fms",
        user_id,
        (t_user - t0) * 1000,
        (t_queries - t_user) * 1000,
        (t_followup - t_queries) * 1000,
        (t_followup - t0) * 1000,
    )

    # 5. 组装
    return SharedUserState(
        user_id=str(user_id),
        profile=Profile(
            age=user.get("age"),
            date_of_birth=user.get("date_of_birth"),
            display_name=user.get("display_name"),
            basic_profile=user.get("basic_profile") or {},
            height_cm=user.get("height_cm"),
            weight_kg=user.get("weight_kg"),
            bmi=user.get("bmi"),
            preferred_language=user.get("preferred_language"),
            timezone=user.get("timezone"),
        ),
        pregnancy=_safe_model(Pregnancy, pregnancy),
        medical_history=[
            MedicalHistoryItem(**_coerce_uuid_fields(m))
            for m in medical_history
        ],
        reports=[
            ReportItem(**{
                **_coerce_uuid_fields(r),
                "extracted_data": r.get("extracted_data") or {},
                "abnormal_findings": r.get("abnormal_findings") or [],
            })
            for r in reports
        ],
        symptoms=[
            SymptomItem(**_coerce_uuid_fields(s)) for s in symptoms
        ],
        mood=None,                        # ← 修正：与 schema 定义一致
        appointments=[],                  # schema 固定为 []
        consultation_history=[
            ConsultationItem(**_coerce_uuid_fields(c)) for c in consultations
        ],
        risk_status=_safe_model(RiskStatus, risk) or RiskStatus(),
        follow_up=follow_up,
        consent=Consent(
            allow_record_storage=user.get("allow_record_storage", False),
            allow_external_escalation=user.get("allow_external_escalation", False),
            allow_family_notification=user.get("allow_family_notification", False),
            consent_given_at=user.get("consent_given_at"),
            consent_version=user.get("consent_version"),
        ),
    )