# agents/health_record/agent.py
"""
Agent 2 — Personal Health Record Agent

职责：把非结构化输入（上传文件 / 手动编辑 / chatbox 消息）变成
      Shared State 里可信的结构化字段。

核心原则（PRD 1.1 / 1.6）：
- 任何写入 Shared State 的动作都必须先经过用户确认（no silent overwrite）
- 不跳过 pending_updates 直接写目标表，即使置信度 100%
- 不做医学判断，risk_level 固定为 "UNKNOWN"

支持 6 个 task：
- extract_report          （入口 1：Profile 页上传文件）
- update_profile_field    （入口 1：Profile 页手动编辑）
- extract_from_message    （入口 2：Chatbox 隐式触发）
- confirm_update          （确认 pending_updates）
- reject_update           （拒绝 pending_updates）
- cancel_update           （取消 pending_updates）
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

from schemas.agent_io import AgentInput, AgentOutput
from schemas.shared_state import SharedUserState
from repositories.pending_update_repo import PendingUpdateRepository
from repositories.audit_repo import AuditRepository
from repositories.confirmation_service import ConfirmationForbidden, confirm_pending
from tools.ocr_extraction_tool import extract_from_file, extract_typed_values


logger = logging.getLogger(__name__)


# ============================================
# 常量
# ============================================
AGENT_NAME = "health_record"
AGENT_VERSION = "v1.0"

# 置信度阈值（PRD 待确认事项 2）
CONFIDENCE_AUTO_CONFIRM = 0.85      # >= 此值，直接进确认卡片
CONFIDENCE_MIN_ACCEPTABLE = 0.60    # < 此值，拒绝，要求重传/手输

# is_high_impact 判定规则（PRD 2.8 + 工程补充）
HIGH_IMPACT_FIELDS: dict[str, set[str]] = {
    "users": {
        "date_of_birth", "basic_profile",
        "allow_record_storage", "allow_external_escalation",
        "allow_family_notification",
    },
    "pregnancy_status": {
        "last_menstrual_period", "estimated_due_date",
        "gravida", "para", "is_high_risk",
        "risk_factors", "complications", "pregnancy_outcome",
    },
    "medical_history": {
        # 医疗史全部高影响
        "*",
    },
}


# ============================================
# 主入口：task 分发
# ============================================
def run(agent_input: AgentInput, state: SharedUserState) -> AgentOutput:
    """Agent 2 主入口。

    按 agent_input.task 分发：
    - Propose 类：extract_report / update_profile_field / extract_from_message
    - 状态机类：confirm_update / reject_update / cancel_update
    """
    task = agent_input.task

    try:
        if task == "extract_report":
            return _handle_extract_report(agent_input, state)
        elif task == "update_profile_field":
            return _handle_update_profile_field(agent_input, state)
        elif task == "extract_from_message":
            return _handle_extract_from_message(agent_input, state)
        elif task == "confirm_update":
            return _handle_confirm(agent_input, state)
        elif task == "reject_update":
            return _handle_reject(agent_input, state)
        elif task == "cancel_update":
            return _handle_cancel(agent_input, state)
        else:
            return _error_output(
                request_id=agent_input.request_id,
                message=f"Unknown task for Agent 2: {task}",
            )
    except Exception as e:
        logger.exception("Agent 2 failed: task=%s", task)
        return _error_output(
            request_id=agent_input.request_id,
            message=f"Internal error: {e}",
        )


# ============================================
# Handler 1：extract_report（入口 1，上传文件）
# ============================================
def _handle_extract_report(
    agent_input: AgentInput, state: SharedUserState
) -> AgentOutput:
    """从上传的文件生成提案。"""
    file_path = agent_input.context.get("file_path")
    report_type = agent_input.context.get("report_type")  # 可为 None
    session_id = agent_input.context.get("session_id")

    if not file_path:
        return _error_output(
            request_id=agent_input.request_id,
            message="Missing context.file_path for extract_report task",
        )

    # 1. 调 OCR 工具
    ocr_result = extract_from_file(file_path)

    if ocr_result.get("error"):
        return _needs_info_output(
            request_id=agent_input.request_id,
            summary=(
                f"Unable to extract content from the file: "
                f"{ocr_result['error']}. Please re-upload a clearer file."
            ),
            next_action=["restart_extraction"],
            state=state,
        )

    # 2. 置信度分级（PRD 待确认事项 2）
    confidence = ocr_result.get("overall_confidence", 0.0)

    if confidence < CONFIDENCE_MIN_ACCEPTABLE:
        return _needs_info_output(
            request_id=agent_input.request_id,
            summary=(
                f"Extraction confidence is too low ({confidence:.2f}). "
                f"Please re-upload a clearer file or enter the information manually."
            ),
            next_action=["restart_extraction"],
            state=state,
        )

    # 3. 生成候选 changes
    candidates = _build_report_candidates(
        ocr_result=ocr_result,
        state=state,
        report_type=report_type,
        file_path=file_path,
        change_category="report_extraction",
    )

    if not candidates:
        return _needs_info_output(
            request_id=agent_input.request_id,
            summary=(
                "No structured changes were detected in this file. "
                "Please verify the file content or enter the data manually."
            ),
            next_action=[],
            state=state,
        )

    # 4. 批量提案
    return _with_unread_note(_propose_batch(
        agent_input=agent_input,
        state=state,
        session_id=session_id,
        candidates=candidates,
        confidence=confidence,
        source_file=file_path,
        extraction_tool="ocr_extraction_tool_v1",
        action_name="propose_state_update",
        data_accessed=["reports", "pregnancy_status"],
    ), ocr_result)


# ============================================
# Handler 2：update_profile_field（入口 1，手动编辑）
# ============================================
def _handle_update_profile_field(
    agent_input: AgentInput, state: SharedUserState
) -> AgentOutput:
    """用户在 Profile 页手动编辑字段。"""
    target_table = agent_input.context.get("target_table")
    target_record_id = agent_input.context.get("target_record_id")
    target_field = agent_input.context.get("target_field")
    new_value = agent_input.context.get("new_value")
    session_id = agent_input.context.get("session_id")

    if not all([target_table, target_field]) or new_value is None:
        return _error_output(
            request_id=agent_input.request_id,
            message="Missing required context fields for update_profile_field",
        )

    # 手动编辑置信度 = 1.0
    candidate = {
        "target_table": target_table,
        "target_record_id": target_record_id,
        "target_field": target_field,
        "operation_type": "update",
        "old_value": _get_current_value(state, target_table, target_field),
        "new_value": new_value,
        "confidence": 1.0,
        "source_file": None,
        "source_span": None,
        "change_category": "profile_update",
    }

    return _propose_batch(
        agent_input=agent_input,
        state=state,
        session_id=session_id,
        candidates=[candidate],
        confidence=1.0,
        source_file=None,
        extraction_tool=None,
        action_name="propose_state_update",
        data_accessed=[f"{target_table}.{target_field}"],
    )


# ============================================
# Handler 3：extract_from_message（入口 2，chatbox）
# ============================================
def _handle_extract_from_message(
    agent_input: AgentInput, state: SharedUserState
) -> AgentOutput:
    """从 chatbox 消息提取（可能同时含报告文件和文本症状）。"""
    file_path = agent_input.context.get("file_path")
    user_message = agent_input.user_message or ""
    session_id = agent_input.context.get("session_id")

    candidates: list[dict] = []
    source_file = None
    extraction_tool = None
    ocr_result: dict = {}
    refused_typed = ""

    # 子场景 A：消息里有文件
    if file_path:
        ocr_result = extract_from_file(file_path)
        if not ocr_result.get("error"):
            report_candidates = _build_report_candidates(
                ocr_result=ocr_result,
                state=state,
                report_type=None,
                file_path=file_path,
                change_category="report_extraction",
            )
            candidates.extend(report_candidates)
            source_file = file_path
            extraction_tool = "ocr_extraction_tool_v1"

    # 子场景 A2：用户手输的检查数值（如 "BP 150/95 mmHg, fasting glucose 5.2 mmol/L"），没有文件时才处理
    if not file_path:
        typed = extract_typed_values(user_message)
        typed, refused_typed = _drop_implausible(typed)
        if typed["extracted_data"]:
            candidates.extend(_build_report_candidates(
                ocr_result=typed,
                state=state,
                report_type=None,
                file_path="",
                change_category="report_extraction",
                typed=True,
            ))
            extraction_tool = "typed_values_v1"

    # 子场景 B：消息里有症状描述（文本）
    symptom_candidates = _extract_symptoms_from_text(user_message, state, session_id)
    candidates.extend(symptom_candidates)

    if not candidates and refused_typed:
        return _needs_info_output(request_id=agent_input.request_id, summary=refused_typed, next_action=[], state=state)
    if not candidates:
        return _needs_info_output(
            request_id=agent_input.request_id,
            summary=(
                "No structured health information detected in the message. "
                "If you meant to record something, please provide more details."
            ),
            next_action=[],
            state=state,
        )

    # 计算整体置信度
    overall_confidence = min(c["confidence"] for c in candidates)

    out = _with_unread_note(_propose_batch(
        agent_input=agent_input,
        state=state,
        session_id=session_id,
        candidates=candidates,
        confidence=overall_confidence,
        source_file=source_file,
        extraction_tool=extraction_tool,
        action_name="propose_state_update",
        data_accessed=["symptoms", "reports"],
    ), ocr_result)
    if refused_typed:
        out.summary += " " + refused_typed
    return out


def _drop_implausible(typed: dict) -> tuple[dict, str]:
    """Typed numbers outside the possible range (BP 900/50) are not offered for saving: a typo would otherwise be saved and graded as a real reading.
    Blood pressure is a pair: if either number is impossible, both are left out. Returns (the values that remain, a sentence for the user or "")."""
    from services.records_service import _RANGES
    data = dict(typed.get("extracted_data") or {})
    bad = {}
    for key, value in data.items():
        if key in _RANGES and isinstance(value, (int, float)) and not (_RANGES[key][0] <= value <= _RANGES[key][1]):
            bad[key] = value
    if not bad:
        return typed, ""
    if "systolic_bp" in bad or "diastolic_bp" in bad:
        bad.update({k: data[k] for k in ("systolic_bp", "diastolic_bp") if k in data})
    names = sorted({"blood pressure" if k in ("systolic_bp", "diastolic_bp") else _FRIENDLY.get(k, k.replace("_", " ")) for k in bad})
    for k in bad:
        data.pop(k, None)
    cleaned = dict(typed)
    cleaned["extracted_data"] = data if any(k != "report_date" for k in data) else {}      # only the date left = nothing to save
    text = (f"I did not use {', '.join(names)}: the number is outside what is possible, so it is probably a typing slip. "
            f"Please check it and type it again.")
    return cleaned, text


# ============================================
# Handler 4：confirm_update
# ============================================
def _handle_confirm(
    agent_input: AgentInput, state: SharedUserState
) -> AgentOutput:
    """用户确认。支持 request_id / pending_ids 两种粒度（PRD 2.4）。

    业务写入与提案确认在 confirm_pending 内同一事务完成；归属、有效期、
    重复确认都在那里校验。任何写入失败都返回 error，绝不伪装成功。
    """
    confirm_target = agent_input.context.get("confirm_target")
    if not confirm_target:
        return _error_output(
            request_id=agent_input.request_id,
            message="Missing context.confirm_target for confirm_update",
        )
    if "request_id" not in confirm_target and "pending_ids" not in confirm_target:
        return _error_output(
            request_id=agent_input.request_id,
            message="confirm_target must contain 'request_id' or 'pending_ids'",
        )

    try:
        outcome = confirm_pending(
            state.user_id,
            request_id=confirm_target.get("request_id"),
            pending_ids=(
                None if "request_id" in confirm_target
                else list(confirm_target["pending_ids"])
            ),
        )
    except ConfirmationForbidden as e:
        logger.warning("Confirm refused for user %s: %s", state.user_id, e)
        _audit(
            request_id=agent_input.request_id,
            action="confirm_rejected_not_owner",
            decision=str(e),
            data_accessed=[],
            related_entity_type="pending_update",
            related_entity_id=None,
        )
        return _error_output(
            request_id=agent_input.request_id,
            message="You are not allowed to confirm this change.",
        )
    except Exception as e:
        # 事务已整体回滚：提案仍为 pending，可修正后重试
        logger.exception("Confirm failed and was rolled back")
        return _error_output(
            request_id=agent_input.request_id,
            message=f"Could not apply the change; nothing was saved: {e}",
        )

    for p, _ in outcome.applied:
        _audit(
            request_id=agent_input.request_id,
            action="commit_state_update",
            decision=f"applied pending_id={p['pending_id']}",
            data_accessed=[p["target_table"]],
            related_entity_type="pending_update",
            related_entity_id=str(p["pending_id"]),
        )
    for pid in outcome.expired_ids:
        _audit(
            request_id=agent_input.request_id,
            action="confirm_rejected_due_to_expiry",
            decision=f"pending_id={pid} already expired",
            data_accessed=[],
            related_entity_type="pending_update",
            related_entity_id=pid,
        )

    if not outcome.applied:
        if outcome.expired_ids:
            return _needs_info_output(
                request_id=agent_input.request_id,
                summary=(
                    "The proposal has expired and can no longer be confirmed. "
                    "Please re-upload the report or re-enter the information."
                ),
                next_action=["restart_extraction"],
                state=state,
            )
        return _needs_info_output(
            request_id=agent_input.request_id,
            summary=(
                "No pending changes to confirm. They may already have been "
                "processed, or do not exist."
            ),
            next_action=[],
            state=state,
        )

    summary = f"{len(outcome.applied)} pending change(s) confirmed and applied."
    if outcome.expired_ids:
        summary += f" {len(outcome.expired_ids)} expired and were not applied."
    return AgentOutput(
        agent=AGENT_NAME,
        status="success",
        summary=summary,
        evidence=[],
        next_action=[],
        risk_level="UNKNOWN",
        requires_human=False,
        state_update=_build_state_update(outcome.applied),
        audit_events=[],
        error=None,
    )


# ============================================
# Handler 5：reject_update
# ============================================
def _handle_reject(
    agent_input: AgentInput, state: SharedUserState
) -> AgentOutput:
    """用户拒绝（只能拒绝自己的提案）。"""
    confirm_target = agent_input.context.get("confirm_target")
    reason = agent_input.context.get("rejection_reason")

    if not confirm_target:
        return _error_output(
            request_id=agent_input.request_id,
            message="Missing context.confirm_target for reject_update",
        )

    repo = PendingUpdateRepository()
    pending_rows = _resolve_confirm_target(repo, confirm_target, state.user_id)

    rejected_count = 0
    for p in pending_rows:
        try:
            repo.reject(p["pending_id"], reason=reason, user_id=state.user_id)
            rejected_count += 1
            _audit(
                request_id=agent_input.request_id,
                action="user_rejected_update",
                decision=f"rejected pending_id={p['pending_id']}",
                data_accessed=[],
                related_entity_type="pending_update",
                related_entity_id=str(p["pending_id"]),
            )
        except ValueError as e:
            logger.warning("Reject failed for %s: %s", p["pending_id"], e)

    return AgentOutput(
        agent=AGENT_NAME,
        status="success",
        summary=f"{rejected_count} pending change(s) rejected.",
        evidence=[],
        next_action=[],
        risk_level="UNKNOWN",
        requires_human=False,
        state_update={},
        audit_events=[],
        error=None,
    )


# ============================================
# Handler 6：cancel_update
# ============================================
def _handle_cancel(
    agent_input: AgentInput, state: SharedUserState
) -> AgentOutput:
    """用户/系统取消（只能取消自己的提案）。"""
    confirm_target = agent_input.context.get("confirm_target")
    if not confirm_target:
        return _error_output(
            request_id=agent_input.request_id,
            message="Missing context.confirm_target for cancel_update",
        )

    repo = PendingUpdateRepository()
    pending_rows = _resolve_confirm_target(repo, confirm_target, state.user_id)

    cancelled_count = 0
    for p in pending_rows:
        try:
            repo.cancel(p["pending_id"], user_id=state.user_id)
            cancelled_count += 1
            _audit(
                request_id=agent_input.request_id,
                action="user_cancelled_update",
                decision=f"cancelled pending_id={p['pending_id']}",
                data_accessed=[],
                related_entity_type="pending_update",
                related_entity_id=str(p["pending_id"]),
            )
        except ValueError as e:
            logger.warning("Cancel failed for %s: %s", p["pending_id"], e)

    return AgentOutput(
        agent=AGENT_NAME,
        status="success",
        summary=f"{cancelled_count} pending change(s) cancelled.",
        evidence=[],
        next_action=[],
        risk_level="UNKNOWN",
        requires_human=False,
        state_update={},
        audit_events=[],
        error=None,
    )



# ============================================
# 核心：批量提案
# ============================================
def _propose_batch(
    agent_input: AgentInput,
    state: SharedUserState,
    session_id: Optional[str],
    candidates: list[dict],
    confidence: float,
    source_file: Optional[str],
    extraction_tool: Optional[str],
    action_name: str,
    data_accessed: list[str],
) -> AgentOutput:
    """批量写入 pending_updates，生成 needs_info 输出。"""
    repo = PendingUpdateRepository()
    session_id = _normalize_session_id(session_id)

    pending_evidence: list[dict] = []
    audit_events: list[dict] = []

    for c in candidates:
        # 1. 计算 is_high_impact
        is_high_impact = _is_high_impact(
            c["target_table"], c.get("target_field"), c["operation_type"]
        )

        # 2. 先查同 target 的旧 pending，标为 superseded
        old_ids = repo.supersede_pending_on_same_target(
            target_table=c["target_table"],
            target_record_id=c.get("target_record_id"),
            target_field=c.get("target_field"),
            user_id=state.user_id,
        )

        # 3. 写入新提案
        pending_id = repo.propose({
            "user_id": state.user_id,
            "session_id": session_id,
            "request_id": agent_input.request_id,
            "target_table": c["target_table"],
            "target_record_id": c.get("target_record_id"),
            "target_field": c.get("target_field"),
            "operation_type": c["operation_type"],
            "old_value": c.get("old_value"),
            "new_value": c["new_value"],
            "confidence": c["confidence"],
            "source_file": source_file,
            "source_span": c.get("source_span"),
            "extraction_tool": extraction_tool,
            "change_category": c["change_category"],
            "is_high_impact": is_high_impact,
        })

        # 4. 标记旧的为 superseded
        for old_id in old_ids:
            try:
                repo.supersede(old_id, pending_id)
                _audit(
                    request_id=agent_input.request_id,
                    action="supersede_previous_proposal",
                    decision=f"{old_id} -> {pending_id}",
                    data_accessed=[],
                    related_entity_type="pending_update",
                    related_entity_id=old_id,
                )
            except ValueError as e:
                logger.warning("Supersede failed for %s: %s", old_id, e)

        # 5. 收集 evidence（PRD 2.5：字段名与 pending_updates 列完全一致）
        pending_evidence.append({
            "pending_id": pending_id,
            "target_table": c["target_table"],
            "target_record_id": c.get("target_record_id"),
            "target_field": c.get("target_field"),
            "operation_type": c["operation_type"],
            "old_value": c.get("old_value"),
            "new_value": c["new_value"],
            "confidence": c["confidence"],
            "source_file": source_file,
            "source_span": c.get("source_span"),
            "extraction_tool": extraction_tool,
            "change_category": c["change_category"],
            "is_high_impact": is_high_impact,
        })

    # 6. 写审计（每个 pending 一条，PRD 2.7）
    _audit(
        request_id=agent_input.request_id,
        action=action_name,
        decision="proposed_pending_confirmation",
        data_accessed=data_accessed,
        related_entity_type="request",
        related_entity_id=None,
    )

    # 7. 生成 summary（PRD 待确认事项 2：分级文案）
    summary = _build_summary(candidates, confidence)

    return AgentOutput(
        agent=AGENT_NAME,
        status="needs_info",
        summary=summary,
        evidence=pending_evidence,
        next_action=["await_user_confirmation"],
        risk_level="UNKNOWN",
        requires_human=False,
        state_update={},
        audit_events=[],
        error=None,
    )


# ============================================
# 候选 changes 生成
# ============================================
def _build_report_candidates(
    ocr_result: dict,
    state: SharedUserState,
    report_type: Optional[str],
    file_path: str,
    change_category: str,
    typed: bool = False,
) -> list[dict]:
    """从 OCR 结果生成候选 changes（reports + 可能的 pregnancy_status 更新）。"""
    candidates: list[dict] = []
    extracted = ocr_result.get("extracted_data", {})
    confidence_map = ocr_result.get("confidence", {})
    spans = ocr_result.get("source_spans", {})

    if not extracted:
        return candidates

    # 1. 推断 report_type
    inferred_type = report_type or _infer_report_type(extracted)

    # 2. 推断 report_date
    report_date = extracted.get("report_date")
    if not report_date:
        report_date = date.today().isoformat()

    # 3. 从 extracted_data 抽高频字段
    high_freq = {
        "gestational_week_at_report": extracted.get("gestational_week"),
        "fetal_count": extracted.get("fetal_count"),
        "fetal_heart_rate": extracted.get("fetal_heart_rate"),
        "estimated_fetal_weight_g": extracted.get("estimated_fetal_weight_g"),
    }

    # 4. 构造 reports INSERT 候选
    reports_new_value = {
        "user_id": state.user_id,
        "pregnancy_id": state.pregnancy.pregnancy_id if state.pregnancy else None,
        "report_type": inferred_type,
        "report_date": report_date,
        "source_file": None if typed else file_path,
        "file_format": None if typed else (file_path.rsplit(".", 1)[-1].lower() if "." in file_path else None),
        "extracted_data": extracted,
        "extracted_data_schema_version": f"{inferred_type}_v1",
        # typed by the user: no file and no OCR, so say so instead of pretending a scan happened
        "ocr_status": "not_applicable" if typed else "completed",
        "ocr_confidence": ocr_result.get("overall_confidence"),
        "ocr_engine": "typed_by_user" if typed else "rapidocr",
        "ocr_raw_text": ocr_result.get("raw_text"),
        **({"report_title": "Numbers I typed"} if typed else {}),
        **high_freq,
    }

    # 报告整体置信度
    report_confidence = ocr_result.get("overall_confidence", 0.7)

    candidates.append({
        "target_table": "reports",
        "target_record_id": None,
        "target_field": None,
        "operation_type": "insert",
        "old_value": None,
        "new_value": reports_new_value,
        "confidence": report_confidence,
        "source_span": None,
        "change_category": change_category,
    })

    # 5. 如果提取到 gestational_week，且和 state 里不一致 → 提出 pregnancy_status 更新
    if state.pregnancy and extracted.get("gestational_week"):
        new_week = int(extracted["gestational_week"])
        old_week = state.pregnancy.gestational_week

        if old_week != new_week:
            candidates.append({
                "target_table": "pregnancy_status",
                "target_record_id": state.pregnancy.pregnancy_id,
                "target_field": "gestational_week",
                "operation_type": "update",
                "old_value": old_week,
                "new_value": new_week,
                "confidence": confidence_map.get("gestational_week", report_confidence),
                "source_span": spans.get("gestational_week"),
                "change_category": "pregnancy_update",
            })

    return candidates


MAX_SYMPTOMS_PER_MESSAGE = 5
MAX_DESCRIPTION = 1000
# The name stored for a symptom (what Agent 4 and the patient both understand). Agent 4's catalogue names that would mislead
# ("severe_headache" for a mild headache) are stored in plain form; Agent 4 still recognises them as aliases.
_STORED_NAME = {"severe_headache": "headache", "mild_edema": "edema", "mild_nausea": "nausea", "back_ache": "backache"}
_LEGACY = {"抽筋": "leg_cramp", "leg cramp": "leg_cramp", "leg cramps": "leg_cramp"}


def _extract_symptoms_from_text(
    text: str, state: SharedUserState, session_id: Optional[str]
) -> list[dict]:
    """Every symptom named in the message (Agent 4's catalogue, negation-guarded), one proposal each.

    * severity is set only when she said something about it ("heavy", "severe", "mild" ... near the symptom); otherwise
      "unknown", and the patient is asked on the confirm card (never guessed);
    * her own words (up to 1000 characters) are kept with each symptom, so the doctor can read what she actually wrote.
    """
    if not text:
        return []
    from agents import chat_risk       # late import: chat_risk reads Agent 4's rule table

    description = text.strip()[:MAX_DESCRIPTION]
    now = datetime.now(timezone.utc).isoformat()
    found = [(t["canonical"], t["severity"], t["matched_text"]) for t in chat_risk.transient_symptoms(text)]
    lowered = text.lower()
    for phrase, name in _LEGACY.items():
        if phrase in lowered and not any(n == name for n, _s, _m in found):
            found.append((name, "unknown", phrase))

    candidates: list[dict] = []
    for canonical, severity, matched in found[:MAX_SYMPTOMS_PER_MESSAGE]:
        candidates.append({
            "target_table": "symptoms",
            "target_record_id": None,
            "target_field": None,
            "operation_type": "insert",
            "old_value": None,
            "new_value": {
                "user_id": state.user_id,
                "pregnancy_id": state.pregnancy.pregnancy_id if state.pregnancy else None,
                "symptom": _STORED_NAME.get(canonical, canonical),
                "severity": severity,
                "timestamp": now,
                "user_description": description,
                "data_source": "chatbox",
                "user_confirmation_status": "pending",
            },
            "confidence": 0.7,  # keyword match: moderate confidence
            "source_span": matched,
            "change_category": "symptom_record",
        })
    return candidates


# ============================================
# state_update 组装
# ============================================
def _build_state_update(applied: list[tuple[dict, Any]]) -> dict:
    """把已应用的 pending 组装成 state_update（PRD 场景 B）。"""
    state_update: dict[str, Any] = {}

    for pending, result in applied:
        target = pending["target_table"]

        if target == "users":
            state_update.setdefault("profile", {}).update(
                result if isinstance(result, dict) else {}
            )
        elif target == "pregnancy_status":
            state_update.setdefault("pregnancy", {}).update(
                result if isinstance(result, dict) else {}
            )
        elif target == "medical_history":
            state_update.setdefault("medical_history", []).append(result)
        elif target == "reports":
            state_update.setdefault("reports", []).append(result)
        elif target == "symptoms":
            state_update.setdefault("symptoms", []).append(result)

    return state_update


# ============================================
# 辅助函数
# ============================================
def _resolve_confirm_target(
    repo: PendingUpdateRepository, confirm_target: dict, user_id: str
) -> list[dict]:
    """根据 confirm_target 解析出该用户自己的待处理 pending 行列表。"""
    try:
        if "request_id" in confirm_target:
            return repo.get_pending_by_request_id(
                confirm_target["request_id"], user_id=user_id
            )
        if "pending_ids" in confirm_target:
            return repo.get_pending_by_ids(
                list(confirm_target["pending_ids"]), user_id=user_id
            )
    except Exception:
        # 非法 UUID 等：按“没有可处理的提案”处理，不泄露细节
        logger.warning("Invalid confirm_target for user %s", user_id)
    return []


def _normalize_session_id(session_id: Optional[str]) -> str:
    """pending_updates.session_id 是 UUID NOT NULL：缺省或非 UUID 时稳定地派生一个。"""
    if not session_id:
        return str(uuid.uuid4())
    try:
        return str(uuid.UUID(str(session_id)))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"reprojourney-session:{session_id}"))


def _is_high_impact(
    target_table: str, target_field: Optional[str], operation_type: str
) -> bool:
    """判定 is_high_impact（PRD 2.8 + 工程规则）。"""
    # insert / delete 都是高影响
    if operation_type in ("insert", "delete"):
        return True

    # 医疗史全高影响
    if target_table == "medical_history":
        return True

    # reports / symptoms 一般不高影响（可以慢慢改）
    if target_table in ("reports", "symptoms"):
        return False

    # 查白名单
    if target_field is None:
        return False

    high_fields = HIGH_IMPACT_FIELDS.get(target_table, set())
    if "*" in high_fields:
        return True
    return target_field in high_fields


def _infer_report_type(extracted: dict) -> str:
    """从提取字段推断 report_type。"""
    keys = set(extracted.keys())

    if {"biparietal_diameter_mm", "femur_length_mm", "amniotic_fluid_index"} & keys:
        return "ultrasound"
    if {"trisomy_21_risk", "trisomy_18_risk"} & keys:
        return "nipt"
    # a sheet with blood-count values is a blood test even if it also lists glucose; glucose alone is a glucose test
    if {"hemoglobin_g_dl", "platelet_count_k_ul", "platelet_count_unit_unsupported",
        "wbc_k_ul", "rbc_million_ul", "mcv_fl", "mch_pg", "mchc_g_dl", "neutrophil_pct"} & keys:
        return "blood_test"
    if {"fasting_glucose", "fasting_glucose_mg_dl", "fasting_glucose_unit_unknown",
        "fasting_glucose_unit_unsupported", "one_hour_glucose_mg_dl"} & keys:
        return "gtt"

    return "other"


def _get_current_value(
    state: SharedUserState, target_table: str, target_field: str
) -> Any:
    """从当前 state 取字段旧值（用于 update 的 old_value）。"""
    if target_table == "users" and hasattr(state.profile, target_field):
        return getattr(state.profile, target_field, None)
    if target_table == "pregnancy_status" and state.pregnancy:
        return getattr(state.pregnancy, target_field, None)
    return None


_FRIENDLY = {
    "hemoglobin_g_dl": "hemoglobin", "platelet_count_k_ul": "platelet count", "wbc_k_ul": "white blood cell count",
    "rbc_million_ul": "red blood cell count", "hematocrit_pct": "hematocrit", "systolic_bp": "blood pressure (top number)",
    "diastolic_bp": "blood pressure (bottom number)", "fasting_glucose": "fasting glucose",
    "fasting_glucose_mg_dl": "fasting glucose", "fasting_glucose_unit_unknown": "fasting glucose",
    "gestational_week": "pregnancy week", "fetal_heart_rate": "fetal heart rate",
}


def _with_unread_note(output: AgentOutput, ocr_result: dict) -> AgentOutput:
    """Say so when repeated readings of a picture disagreed about a number and it was left out (never saved as a guess)."""
    unread = ocr_result.get("unreliable_fields") or []
    if unread:
        names = sorted({_FRIENDLY.get(k, k.replace("_", " ")) for k in unread})
        output.summary += (f" Note: I could not read {', '.join(names)} reliably from the picture, so I left "
                           f"{'it' if len(names) == 1 else 'them'} out. You can type {'it' if len(names) == 1 else 'them'} in.")
    return output


def _build_summary(candidates: list[dict], confidence: float) -> str:
    """构造给用户看的变更摘要（PRD 待确认事项 2 分级文案）。"""
    n = len(candidates)
    changes_desc = "; ".join(
        f"{c['target_table']}.{c.get('target_field') or 'record'}"
        for c in candidates[:3]
    )

    if confidence >= CONFIDENCE_AUTO_CONFIRM:
        return (
            f"Detected {n} candidate change(s): {changes_desc}. "
            f"Please confirm."
        )
    elif confidence >= CONFIDENCE_MIN_ACCEPTABLE:
        return (
            f"Detected {n} candidate change(s) with moderate confidence: "
            f"{changes_desc}. Please review carefully before confirming."
        )
    else:
        return (
            f"Detected {n} candidate change(s) but confidence is low "
            f"({confidence:.2f}). Please verify carefully."
        )


def _audit(
    request_id: str,
    action: str,
    decision: str,
    data_accessed: list,
    related_entity_type: Optional[str] = None,
    related_entity_id: Optional[str] = None,
    tool_used: Optional[str] = None,
    source: Optional[list] = None,
) -> Optional[str]:
    """写审计事件。返回 event_id。"""
    try:
        event_id = AuditRepository().insert({
            "request_id": request_id,
            "agent": AGENT_NAME,
            "action": action,
            "data_accessed": data_accessed,
            "tool_used": tool_used,
            "source": source or [],
            "decision": decision,
            "risk_level": "UNKNOWN",
            "human_required": False,
            "related_entity_type": related_entity_type,
            "related_entity_id": related_entity_id,
            "agent_version": AGENT_VERSION,
        })
        return event_id
    except Exception:
        logger.exception("Failed to write audit event: %s", action)
        return None


# ============================================
# 输出构造
# ============================================
def _needs_info_output(
    request_id: str,
    summary: str,
    next_action: list[str],
    state: SharedUserState,
) -> AgentOutput:
    return AgentOutput(
        agent=AGENT_NAME,
        status="needs_info",
        summary=summary,
        evidence=[],
        next_action=next_action,
        risk_level="UNKNOWN",
        requires_human=False,
        state_update={},
        audit_events=[],
        error=None,
    )


def _error_output(request_id: str, message: str) -> AgentOutput:
    return AgentOutput(
        agent=AGENT_NAME,
        status="error",
        summary=message,
        evidence=[],
        next_action=[],
        risk_level="UNKNOWN",
        requires_human=False,
        state_update={},
        audit_events=[],
        error=message,
    )