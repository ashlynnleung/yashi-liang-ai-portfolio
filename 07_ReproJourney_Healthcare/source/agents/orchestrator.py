# agents/orchestrator/agent.py
"""
Agent 1 — Journey Orchestrator

职责（不做业务逻辑，只做编排）：
1. 接收前端请求，加载 SharedUserState
2. 意图识别 + 路由到对应 Agent
3. 构造 AgentInput，调用子 Agent
4. 处理 AgentOutput（trust-and-reload 策略）
5. 组装给前端的响应

支持的子 Agent：
- Agent 2 (health_record)    ：健康记录采集 / 提案 / 确认
- Agent 3 (consultant)       ：咨询回答（RAG）
- Agent 4 (risk)             ：风险评估
- Agent 5 (governance)       ：审计查询（占位）

task 命名约定（必须与各子 Agent 的 run() 一致）：
- Agent 2：extract_report / update_profile_field / extract_from_message
           confirm_update / reject_update / cancel_update
- Agent 3：consult
- Agent 4：assess_risk
- Agent 5：record_audit / check_and_execute / query_audit
"""
from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Optional

from schemas.agent_io import AgentInput, AgentOutput
from agents import chat_risk
from repositories.state_loader import StateLoadError, UserNotFoundError, get_shared_state
from repositories.pending_update_repo import PendingUpdateRepository
from repositories.risk_repo import RiskRepository
from tools.ocr_extraction_tool import extract_typed_values

from agents import health_record as agent2
from agents import consultant as agent3
from agents import risk as agent4
from agents import governance as agent5


logger = logging.getLogger(__name__)

AGENT_NAME = "orchestrator"
AGENT_VERSION = "v1.0"


# ============================================
# task → Agent 路由表
# ============================================
AGENT2_TASKS = {
    "extract_report",
    "update_profile_field",
    "extract_from_message",
    "confirm_update",
    "reject_update",
    "cancel_update",
}

AGENT3_TASKS = {
    "consult",
    "interpret",   # explain what was just saved, before any risk check
    "follow_up",   # the patient's reply to a clarifying question from Agent 3
}

AGENT4_TASKS = {
    "assess_risk",
}

AGENT5_TASKS = {
    "record_audit",
    "check_and_execute",
    "query_audit",
}


# ============================================
# 主入口
# ============================================
def run(
    user_id: str,
    task: str,
    request_id: Optional[str] = None,
    user_message: Optional[str] = None,
    context: Optional[dict] = None,
    requested_by: str = "user",
) -> AgentOutput:
    """Orchestrator 主入口。

    Args:
        user_id: 用户 UUID
        task: 任务类型（决定路由到哪个 Agent）
        request_id: 请求 ID；缺省时自动生成
        user_message: 用户原始消息（如 chatbox 输入）
        context: 自由上下文（file_path、session_id、confirm_target 等）
        requested_by: "user" | "orchestrator" | "agent_name"

    Returns:
        AgentOutput，或复合请求的 CompositeOutput（见 run_composite）
    """
    request_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
    context = dict(context or {})

    logger.info(
        "Orchestrator received: request_id=%s, user_id=%s, task=%s",
        request_id, user_id, task,
    )

    # 1. 加载 State（风险评估必须严格读取：读失败 ≠ 没有记录 ≠ 低风险）
    try:
        state = get_shared_state(user_id, strict=task in AGENT4_TASKS)
    except StateLoadError as e:
        logger.warning("Risk assessment unavailable, state not readable: %s", e)
        return _risk_unavailable_output(request_id, f"could not read your records ({e})")
    except ValueError as e:
        return _error_output(
            request_id=request_id,
            message=f"Failed to load user state: {e}",
        )

    # 2. 构造 AgentInput
    agent_input = AgentInput(
        request_id=request_id,
        user_id=user_id,
        task=task,
        user_message=user_message,
        state=state,
        context=context,
        requested_by=requested_by,
    )

    # 3. 路由 + 调用
    output = _route_and_run(task, agent_input, state)

    # 4. 补充：把 pending 摘要注入输出（前端渲染需要）
    output = _enrich_with_pending_summary(output, user_id)

    # 5. 确认成功保存报告/症状后：重新加载状态并评估风险
    if task == "confirm_update":
        output = _after_confirm(output, user_id, request_id, context)

    logger.info(
        "Orchestrator done: request_id=%s, status=%s",
        request_id, output.status,
    )
    return output


# ============================================
# 路由
# ============================================
def _route_and_run(
    task: str, agent_input: AgentInput, state
) -> AgentOutput:
    """按 task 路由到对应 Agent。"""
    if task in AGENT2_TASKS:
        return _run_safe(agent2.run, agent_input, state, agent_name="health_record")

    if task in AGENT3_TASKS:
        return _forward_audit(
            _run_safe(agent3.run, agent_input, state, agent_name="consultant"), agent_input, state)

    if task in AGENT4_TASKS:
        return _run_risk_with_governance(agent_input, state)

    if task in AGENT5_TASKS:
        return _run_safe(agent5.run, agent_input, state, agent_name="governance")

    return _error_output(
        request_id=agent_input.request_id,
        message=f"Unknown task: {task}. "
                f"Agent 2 accepts {sorted(AGENT2_TASKS)}; "
                f"Agent 3 accepts {sorted(AGENT3_TASKS)}; "
                f"Agent 4 accepts {sorted(AGENT4_TASKS)}; "
                f"Agent 5 accepts {sorted(AGENT5_TASKS)}.",
    )


def _run_risk_with_governance(
    agent_input: AgentInput, state, persist: bool = True, escalate: bool = True
) -> AgentOutput:
    """Run Agent 4, save its risk row, then audit and gate any escalation via Agent 5.

    persist=False: assess and audit only, never write risk_status (used for chat turns
    whose input includes unconfirmed text). escalate=False: skip the consent/escalation
    step, so nothing (not even Agent 5's simulated notifier) fires on unconfirmed input.
    """
    risk_output = _run_safe(agent4.run, agent_input, state, agent_name="risk")

    record_input = AgentInput(
        request_id=agent_input.request_id,
        user_id=agent_input.user_id,
        task="record_audit",
        user_message=None,
        state=state,
        context={
            "audit_events": [event.model_dump(mode="json") for event in risk_output.audit_events],
            "session_id": agent_input.context.get("session_id"),
        },
        requested_by="orchestrator",
    )
    record_output = _run_safe(
        agent5.run, record_input, state, agent_name="governance"
    )
    if record_output.status == "error":
        return risk_output.model_copy(update={
            "status": "error",
            "risk_level": "UNKNOWN",
            "requires_human": False,
            "summary": "The risk assessment was saved, but its audit record failed.",
            "error": "risk_audit_persistence_failed",
            "audit_events": [*risk_output.audit_events, *record_output.audit_events],
        })

    # Persist Agent 4's state patch only after its audit events are recorded.
    # RiskRepository keeps one current assessment per user and closes the prior row.
    risk_patch = risk_output.state_update.get("risk_status")
    if not persist:
        risk_output = risk_output.model_copy(update={"state_update": {}})
    if persist and risk_patch and risk_output.status != "error":
        try:
            risk_data = dict(risk_patch)
            risk_data["user_id"] = agent_input.user_id
            risk_data["pregnancy_id"] = (
                state.pregnancy.pregnancy_id if state.pregnancy else None
            )
            RiskRepository().insert_new(risk_data)
        except Exception:
            logger.exception("Failed to persist Agent 4 risk status")
            return risk_output.model_copy(update={
                "status": "error",
                "risk_level": "UNKNOWN",
                "requires_human": False,
                "state_update": {},
                "summary": "Risk assessment audit was recorded, but its status could not be saved.",
                "error": "risk_status_persistence_failed",
                "audit_events": [*risk_output.audit_events, *record_output.audit_events],
            })

    result = risk_output.model_copy(update={
        "audit_events": [*risk_output.audit_events, *record_output.audit_events],
    })

    if escalate and risk_output.requires_human and risk_output.status != "error":
        consent_input = AgentInput(
            request_id=agent_input.request_id,
            user_id=agent_input.user_id,
            task="check_and_execute",
            user_message=None,
            state=state,
            context={
                "action": "external_escalation",
                "payload": {
                    "risk_level": risk_output.risk_level,
                    "rule_ids": list(risk_patch.get("reasons", [])) if risk_patch else [],
                },
                "session_id": agent_input.context.get("session_id"),
            },
            requested_by="orchestrator",
        )
        consent_output = _run_safe(
            agent5.run, consent_input, state, agent_name="governance"
        )
        result = result.model_copy(update={
            "evidence": [*result.evidence, *consent_output.evidence],
            "next_action": [*result.next_action, *consent_output.next_action],
            "audit_events": [*result.audit_events, *consent_output.audit_events],
            "error": consent_output.error if consent_output.status == "error" else result.error,
        })
        if consent_output.status == "error":
            result = result.model_copy(update={
                "status": "error",
                "summary": "Risk was assessed, but the consent and escalation audit step failed.",
            })

    return result


def _forward_audit(output: AgentOutput, agent_input: AgentInput, state) -> AgentOutput:
    """Send a sub-agent's audit events through Agent 5 (validated, hash-chained, mirrored to the DB).

    The answer is never dropped because of an audit problem: failure is reported in workflow.audit_recorded.
    """
    if not output.audit_events:
        return output
    record_input = AgentInput(
        request_id=agent_input.request_id, user_id=agent_input.user_id, task="record_audit",
        user_message=None, state=state,
        context={"audit_events": [e.model_dump(mode="json") for e in output.audit_events],
                 "session_id": agent_input.context.get("session_id")},
        requested_by="orchestrator")
    recorded = _run_safe(agent5.run, record_input, state, agent_name="governance")
    ok = recorded.status != "error"
    if not ok:
        logger.error("Audit recording failed for %s: %s", output.agent, recorded.error)
    return output.model_copy(update={"workflow": {**output.workflow, "audit_recorded": ok}})


def _run_safe(
    run_fn, agent_input: AgentInput, state, agent_name: str
) -> AgentOutput:
    """调用子 Agent，捕获未预期异常（子 Agent 内部已 try/except，这里是双保险）。"""
    try:
        return run_fn(agent_input, state)
    except Exception as e:
        logger.exception("Agent %s raised uncaught exception", agent_name)
        return _error_output(
            request_id=agent_input.request_id,
            message=f"Agent {agent_name} failed unexpectedly: {e}",
        )


# ============================================
# 确认后自动评估风险（Agent 4/5 编排在后端完成，前端不用拼）
# ============================================
def _step(name: str, agent: str, status: str, **extra: Any) -> dict:
    """One executed (or deliberately skipped) workflow step. Never lists steps that did not run."""
    return {"step": name, "agent": agent, "status": status, **extra}


def _notification_info(evidence: list) -> dict:
    """Real notifications are never sent in this build; only Agent 5's mock may 'send'."""
    simulated = any(
        isinstance(e, dict) and e.get("kind") == "mock_notification" for e in evidence
    )
    return {"sent": False, "simulated_by_mock": simulated}


def _after_confirm(
    output: AgentOutput, user_id: str, request_id: str, context: dict
) -> AgentOutput:
    """After a confirm that really saved a report/symptom: reload state, run Agent 4/5.

    The confirm transaction is already committed here and is never touched again:
    a failure below is reported as "saved, but risk assessment not completed".
    """
    saved_kinds = [k for k in ("reports", "symptoms") if output.state_update.get(k)]
    records_saved = output.status == "success" and bool(output.state_update)
    steps = [_step(
        "confirm_update", "health_record",
        "completed" if output.status == "success"
        else "failed" if output.status == "error" else "no_change",
        records_saved=records_saved,
    )]
    workflow: dict[str, Any] = {
        "request_id": request_id,
        "steps": steps,
        "records_saved": records_saved,
        "partial_success": False,
        "external_notification": {"sent": False, "simulated_by_mock": False},
    }

    if output.status == "success" and saved_kinds and context.get("assess_risk") is False:
        # step-by-step mode (the patient app): saving is one step, the risk check is a separate step she agrees to
        steps.append(_step("assess_risk", "risk", "skipped", reason="waiting for the patient's OK"))
        workflow["risk_assessment"] = {"performed": False, "completed": False, "reason": "awaiting_user_agreement"}
        return output.model_copy(update={"workflow": workflow})

    if output.status != "success" or not saved_kinds:
        reason = (
            "this request did not save a report or symptom"
            if output.status == "success"
            else f"confirm did not save anything (status={output.status})"
        )
        steps.append(_step("assess_risk", "risk", "skipped", reason=reason))
        workflow["risk_assessment"] = {"performed": False, "completed": False, "reason": reason}
        return output.model_copy(update={"workflow": workflow})

    failure: Optional[str] = None
    risk_out: Optional[AgentOutput] = None
    try:
        fresh = get_shared_state(user_id, strict=True)
        steps.append(_step("reload_state", "orchestrator", "completed"))
    except Exception as e:  # noqa: BLE001 — the commit is done; report, don't raise
        logger.exception("State reload after confirm failed")
        steps.append(_step("reload_state", "orchestrator", "failed", error=type(e).__name__))
        failure = "state_reload_failed"
        fresh = None

    if fresh is not None:
        try:
            risk_out = _run_risk_with_governance(
                AgentInput(
                    request_id=request_id, user_id=user_id, task="assess_risk",
                    state=fresh,
                    context={"session_id": context.get("session_id"), "trigger": "confirm_update"},
                    requested_by="orchestrator",
                ),
                fresh,
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("Risk assessment after confirm raised")
            failure = f"risk_assessment_exception:{type(e).__name__}"
        else:
            if risk_out.status == "error":
                failure = risk_out.error or "risk_assessment_failed"

    if failure or risk_out is None:
        steps.append(_step("assess_risk", "risk", "failed", error=failure))
        workflow["partial_success"] = True
        workflow["risk_assessment"] = {
            "performed": True, "completed": False, "error": failure,
            "risk_level": "UNKNOWN",
            "note": "Not a low-risk result: the assessment did not complete.",
        }
        return output.model_copy(update={
            "summary": (
                f"{output.summary} Your record was saved, but the risk assessment could not "
                "be completed. This is not a low-risk result; please retry, and contact your "
                "care provider if you have concerns."
            ),
            "next_action": [*output.next_action, "retry_risk_assessment"],
            "workflow": workflow,
        })

    steps.append(_step(
        "assess_risk", "risk", "completed",
        risk_level=risk_out.risk_level, agent_status=risk_out.status,
    ))
    steps.append(_step("governance_audit", "governance", "completed"))
    workflow["risk_assessment"] = {
        "performed": True, "completed": True, "agent_status": risk_out.status,
        "risk_level": risk_out.risk_level, "requires_human": risk_out.requires_human,
        "summary": risk_out.summary, "next_action": list(risk_out.next_action),
        "evidence": risk_out.evidence, "persisted": "risk_status" in risk_out.state_update,
    }
    workflow["external_notification"] = _notification_info(risk_out.evidence)
    summary = f"{output.summary}\n\nRisk check: {risk_out.summary}"
    return output.model_copy(update={
        "status": "escalate" if risk_out.status == "escalate" else output.status,
        "risk_level": risk_out.risk_level,
        "requires_human": risk_out.requires_human,
        "summary": summary,
        "next_action": [*output.next_action, *risk_out.next_action],
        "state_update": {
            **output.state_update,
            **({"risk_status": risk_out.state_update["risk_status"]}
               if "risk_status" in risk_out.state_update else {}),
        },
        "audit_events": [*output.audit_events, *risk_out.audit_events],
        "workflow": workflow,
    })


def _risk_unavailable_output(request_id: str, why: str) -> AgentOutput:
    """Risk could not be assessed because required state was unreadable: never 'low'."""
    msg = f"Risk assessment unavailable: {why}. This is not a low-risk result."
    return AgentOutput(
        agent="risk", status="error", summary=msg, risk_level="UNKNOWN",
        requires_human=False, error="risk_assessment_unavailable",
        next_action=["retry_risk_assessment"],
        workflow={"request_id": request_id, "steps": [
            _step("load_state", "orchestrator", "failed"),
            _step("assess_risk", "risk", "not_run", reason="state_unavailable"),
        ]},
    )


# ============================================
# 聊天中的风险检查（当轮未确认信息只作临时输入，不写入健康记录）
# ============================================
_RESULTS_WORDS = re.compile(
    r"report|result|abnormal|test|lab|blood|结果|报告|异常|指标|化验|检查", re.IGNORECASE
)
_SEVERITY_PREFIX_LEVELS = {"HIGH", "MODERATE"}


def _chat_risk_check(
    user_id: str, message: str, request_id: str, session_id: Optional[str], tasks: list[str]
) -> Optional[dict]:
    """Run Agent 4/5 for a chat turn when the message is health-relevant; else None.

    * input = confirmed records (strictly loaded) + this turn's UNCONFIRMED symptoms,
      kept distinct (`basis`); nothing is written to the record or to risk_status;
    * no escalation / notification step on unconfirmed input;
    * unreadable state -> "assessment unavailable", never low risk.
    """
    transient = chat_risk.transient_symptoms(message)
    relevant = bool(transient) or "extract_from_message" in tasks or bool(_RESULTS_WORDS.search(message or ""))
    if not relevant:
        return None

    basis = {
        "confirmed_records_used": True,
        "unconfirmed_message_symptoms": [
            {"symptom": t["symptom"], "severity": t["severity"], "matched_text": t["matched_text"]}
            for t in transient
        ],
        "note": (
            "Symptoms mentioned in this message are unconfirmed and were NOT saved; "
            "they were only used as temporary input to the risk check."
            if transient else "Based on your confirmed records only."
        ),
    }
    check: dict[str, Any] = {
        "performed": True, "completed": False, "basis": basis, "persisted": False,
        "escalation": {"executed": False, "reason": "chat-turn check does not escalate"},
        "external_notification": {"sent": False, "simulated_by_mock": False},
    }
    try:
        state = get_shared_state(user_id, strict=True)
    except UserNotFoundError:
        return None  # the other tasks report the missing user
    except Exception as e:  # noqa: BLE001
        logger.warning("Chat risk check: state unreadable: %s", e)
        basis["confirmed_records_used"] = False
        return {**check, "risk_level": "UNKNOWN", "error": "state_unavailable",
                "summary": "Risk check unavailable: your records could not be read. "
                           "This is not a low-risk result."}

    assess_state = chat_risk.state_with_transient(state, transient, request_id)
    try:
        out = _run_risk_with_governance(
            AgentInput(
                request_id=request_id, user_id=user_id, task="assess_risk",
                state=assess_state,
                context={"session_id": session_id, "trigger": "chat",
                         "includes_unconfirmed_input": bool(transient)},
                requested_by="orchestrator",
            ),
            assess_state, persist=False, escalate=False,
        )
    except Exception as e:  # noqa: BLE001
        logger.exception("Chat risk check raised")
        return {**check, "risk_level": "UNKNOWN", "error": f"risk_check_exception:{type(e).__name__}",
                "summary": "Risk check could not be completed. This is not a low-risk result."}

    if out.status == "error":
        return {**check, "risk_level": "UNKNOWN", "error": out.error or "risk_check_failed",
                "summary": "Risk check could not be completed. This is not a low-risk result."}
    return {
        **check, "completed": True, "error": None, "agent_status": out.status,
        "risk_level": out.risk_level, "requires_human": out.requires_human,
        "summary": out.summary, "next_action": list(out.next_action), "evidence": out.evidence,
    }


def _risk_notice(check: dict) -> Optional[str]:
    """Text that must lead the reply when the check found HIGH/MODERATE risk."""
    if not check.get("completed") or check.get("risk_level") not in _SEVERITY_PREFIX_LEVELS:
        return None
    text = f"[Risk notice: {check['risk_level']}] {check['summary']}"
    if check.get("next_action"):
        text += " Suggested next steps: " + "; ".join(check["next_action"]) + "."
    if check["basis"]["unconfirmed_message_symptoms"]:
        text += " (Based partly on symptoms from this message, which have not been saved to your record.)"
    return text


def _apply_risk_check(reply: dict, check: Optional[dict], steps: list[dict], request_id: str) -> dict:
    """Attach additive fields; the risk notice always comes BEFORE the consult answer."""
    if check is None:
        reply["workflow"] = {"request_id": request_id, "steps": steps}
        return reply
    steps.insert(0, _step(
        "risk_check", "risk",
        "completed" if check["completed"] else "failed",
        **({"risk_level": check["risk_level"]} if check["completed"] else {"error": check.get("error")}),
    ))
    reply["risk_check"] = check
    reply["workflow"] = {"request_id": request_id, "steps": steps,
                         "external_notification": check["external_notification"]}
    notice = _risk_notice(check)
    if check["completed"]:
        reply["risk_level"] = check["risk_level"]
        reply["requires_human"] = check["requires_human"]
    if notice:
        reply["safety_notice"] = {"level": check["risk_level"], "text": notice}
        key = "merged_summary" if "merged_summary" in reply else "summary"
        reply[key] = f"{notice}\n\n{reply.get(key) or ''}".strip()
    return reply


# ============================================
# 复合请求
# ============================================
def run_composite(
    user_id: str,
    tasks: list[str],
    request_id: Optional[str] = None,
    user_message: Optional[str] = None,
    context: Optional[dict] = None,
    requested_by: str = "orchestrator",
) -> dict:
    """处理复合请求（同时触发多个 Agent）。

    典型场景（PRD 第 3 节）：
        用户在 chatbox 输入 "我头晕，这是产检 B 超单"
        → 同时调 Agent 2（记录）和 Agent 3（咨询）

    返回：
        {
            "request_id": "...",
            "results": {
                "extract_from_message": AgentOutput,
                "consult": AgentOutput,
            },
            "merged_summary": "...",
            "merged_pending_changes": [...],
        }
    """
    request_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
    context = dict(context or {})

    try:
        state = get_shared_state(user_id)
    except ValueError as e:
        return {
            "request_id": request_id,
            "error": f"Failed to load user state: {e}",
            "results": {},
        }

    results: dict[str, AgentOutput] = {}
    for task in tasks:
        agent_input = AgentInput(
            request_id=request_id,
            user_id=user_id,
            task=task,
            user_message=user_message,
            state=state,
            context=context,
            requested_by=requested_by,
        )
        results[task] = _route_and_run(task, agent_input, state)

    # 合并摘要：优先展示 Agent 3 的咨询回答，其次是 Agent 2 的待确认提示
    merged_summary = _merge_summaries(results)

    # 合并待确认变更（从 Agent 2 的 evidence 里抽）
    merged_pending = _merge_pending_changes(results)

    return {
        "request_id": request_id,
        "results": {k: v.model_dump() for k, v in results.items()},
        "merged_summary": merged_summary,
        "merged_pending_changes": merged_pending,
    }


def _merge_summaries(results: dict[str, AgentOutput]) -> str:
    """合并多个 Agent 的摘要。"""
    parts: list[str] = []
    # Agent 3 的回答放前面
    if "consult" in results and results["consult"].summary:
        parts.append(results["consult"].summary)
    # Agent 2 的待确认提示放后面
    if "extract_from_message" in results:
        o2 = results["extract_from_message"]
        if o2.status == "needs_info" and o2.evidence:
            parts.append(
                f"[Pending confirmation] Detected {len(o2.evidence)} change(s) "
                f"from your input. Please review and confirm."
            )
    return " ".join(parts) if parts else "No actionable output."


def _merge_pending_changes(results: dict[str, AgentOutput]) -> list[dict]:
    """从各 Agent 的 evidence 里抽出 pending 变更。"""
    merged: list[dict] = []
    for task, output in results.items():
        # 只有 Agent 2 的 Propose 分支会带 pending changes
        if task in ("extract_report", "extract_from_message", "update_profile_field"):
            for e in output.evidence:
                # 通过是否存在 pending_id 判断是否是 pending 项
                if isinstance(e, dict) and "pending_id" in e:
                    merged.append(e)
    return merged


# ============================================
# 输出补充
# ============================================
def _enrich_with_pending_summary(
    output: AgentOutput, user_id: str
) -> AgentOutput:
    """给输出补充 pending 数量摘要，方便前端渲染徽标/提示。

    - 若 Agent 本身已返回 pending（Propose 分支），不重复添加
    - 若当前用户还有其它 pending，追加到 summary
    """
    try:
        pending_count = PendingUpdateRepository().count_pending(user_id)
    except Exception:
        logger.exception("Failed to count pending for user %s", user_id)
        return output

    if pending_count <= 0:
        return output

    # 如果当前输出已经是 Propose 分支（本身就有 pending evidence），不追加
    has_pending_in_output = any(
        isinstance(e, dict) and "pending_id" in e for e in output.evidence
    )
    if has_pending_in_output:
        return output

    # 否则追加提示
    suffix = f" You currently have {pending_count} pending change(s) awaiting confirmation."
    if not output.summary.endswith(suffix.strip()):
        output.summary = (output.summary or "") + suffix

    return output


# ============================================
# 意图识别（仅 chatbox 入口需要）
# ============================================
def classify_chat_intent(
    user_message: str, has_file: bool = False
) -> list[str]:
    """判断 chatbox 消息应触发哪些 task。

    返回 task 列表：
    - ["consult"]                             ：纯咨询
    - ["extract_from_message"]                ：纯记录
    - ["extract_from_message", "consult"]     ：复合（记录 + 咨询）
    - []                                       ：无法识别

    规则优先（Demo 阶段不用 LLM）：
    - 有文件 → 一定含 extract_from_message
    - 命中症状/孕周/用药关键词 → 含 extract_from_message
    - 命中提问句式（? 结尾 / what / how / should / can） → 含 consult
    """
    tasks: set[str] = set()

    # 1. 有文件 → 一定要走 Agent 2
    if has_file:
        tasks.add("extract_from_message")

    text = (user_message or "").lower().strip()

    if text:
        # 2. 健康记录关键词
        health_keywords = [
            "headache", "dizzy", "nausea", "vomit", "swelling", "swollen",
            "bleeding", "cramp", "fever", "pain", "tired", "fatigue",
            "头晕", "恶心", "呕吐", "水肿", "出血", "抽筋", "发烧",
            "疼痛", "疲劳", "孕周", "几周", "weeks", "week",
        ]
        if any(kw in text for kw in health_keywords):
            tasks.add("extract_from_message")
        # numbers typed with a label and unit ("BP 150/95 mmHg", "fasting glucose 5.2 mmol/L") are results to record
        elif not has_file and extract_typed_values(text)["extracted_data"]:
            tasks.add("extract_from_message")

        # 3. 提问句式
        question_markers = [
            "?", "？", "what", "how", "why", "should i", "can i",
            "is it", "is this", "do i need", "is it normal",
            "正常吗", "要不要", "怎么办", "可以吗", "能不能",
        ]
        if any(m in text for m in question_markers):
            tasks.add("consult")

    # 4. 都没有，默认走咨询
    if not tasks:
        tasks.add("consult")

    return sorted(tasks)


_QUESTION_MARKERS = ("?", "？", "what ", "how ", "why ", "should i", "can i", "is it", "is this", "do i need",
                     "正常吗", "要不要", "怎么办", "可以吗", "能不能")


def is_clarification_reply(user_id: str, session_id: Optional[str], user_message: str, has_file: bool = False) -> bool:
    """True when this message answers a clarifying question Agent 3 asked earlier in the session.
    A message that is itself a new question, or carries a file, starts a fresh request instead."""
    if not session_id or has_file or not (user_message or "").strip():
        return False
    text = user_message.lower()
    if any(m in text for m in _QUESTION_MARKERS):
        return False
    try:
        from repositories.consultation_repo import ConsultationRepository
        return ConsultationRepository().get_clarification_pending(session_id, str(user_id)) is not None
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not look up a pending clarification: %s", e)
        return False


def run_chat(
    user_id: str,
    user_message: str,
    file_path: Optional[str] = None,
    session_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> dict:
    """chatbox 专用入口：自动分类意图并路由。

    前端只需要 POST /chat 一个接口，Orchestrator 内部判断。
    """
    request_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
    if is_clarification_reply(user_id, session_id, user_message, has_file=bool(file_path)):
        tasks = ["follow_up"]
    else:
        tasks = classify_chat_intent(user_message, has_file=bool(file_path))

    context: dict[str, Any] = {"session_id": session_id}
    if file_path:
        context["file_path"] = file_path

    # 风险检查先于答复生成：危险信号不依赖咨询/提取是否成功，也不等待用户确认
    risk_check = _chat_risk_check(user_id, user_message, request_id, session_id, tasks)

    steps: list[dict] = []
    if len(tasks) == 1:
        # 单任务
        output = run(
            user_id=user_id,
            task=tasks[0],
            request_id=request_id,
            user_message=user_message,
            context=context,
            requested_by="orchestrator",
        )
        steps.append(_step(tasks[0], output.agent, "failed" if output.status == "error" else "completed"))
        reply = output.model_dump()
    else:
        # 复合请求
        reply = run_composite(
            user_id=user_id,
            tasks=tasks,
            request_id=request_id,
            user_message=user_message,
            context=context,
        )
        for task_name, result in (reply.get("results") or {}).items():
            steps.append(_step(
                task_name, result.get("agent", "unknown"),
                "failed" if result.get("status") == "error" else "completed",
            ))
        if reply.get("error"):
            steps.append(_step("load_state", "orchestrator", "failed"))

    return _apply_risk_check(reply, risk_check, steps, request_id)


# ============================================
# 错误输出
# ============================================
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
