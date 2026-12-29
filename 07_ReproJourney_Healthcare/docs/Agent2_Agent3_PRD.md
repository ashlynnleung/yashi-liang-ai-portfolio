# 孕期体验与咨询层 PRD
## Agent 2 – Personal Health Record Agent ／ Agent 3 – Pregnancy Consultant Agent

- **文档版本：** v0.1（草案，待与 Agent1 / Agent4 / Agent5 负责人对齐后升级为 v1.0）
- **所属层级：** 孕期体验与咨询层（Pregnancy Experience & Consultation Layer）— 参见《框架和工作流》
- **强制约束来源：** 《ReproJourney Agent Development Standard v1.0》（下称"开发标准"），本 PRD 中所有接口字段名、State 字段名、risk_level 取值均与开发标准保持逐字一致，不做任何改名或新增顶层字段。
- **代码与 Schema 语言约定：** 正文说明使用中文；所有代码块、JSON Schema、变量名、注释统一使用英文，便于直接进入代码仓库。

---

## 0. 两个 Agent 的边界与协作关系

| | Agent 2 | Agent 3 |
|---|---|---|
| 定位 | 结构化数据的"记录员"，负责把非结构化输入变成 Shared State 里可信的结构化字段 | 基于 State + 知识库的"顾问"，负责回答问题、给出证据、判断信息是否充分 |
| 是否直接回答医学问题 | 否 | 是（在证据边界内） |
| 是否可以自行覆盖 State | **否**，必须经用户确认 | 只能追加 `consultation_history`，不改写健康记录字段 |
| 风险判断 | 不负责，`risk_level = "UNKNOWN"` | 不负责，`risk_level = "UNKNOWN"`，风险判断统一交给 Agent 4 |
| 依赖的 Tool | OCR / Extraction Tool | Retrieval Tool（RAG 检索） |

两者共享同一个 `consultation_history` 与 `reports` 等 State 字段，但写入权限严格分离（见第 3.4 节、第 4.6 节）。

---

## 1. Agent 2 — Personal Health Record Agent

### 1.1 目标与职责

负责孕期个人健康记录的采集、结构化与更新，核心原则是：

> **任何写入 Shared State 的动作都必须先经过用户确认，不允许静默更新（no silent overwrite）。**

Agent 2 本身不做 OCR，而是"调度 OCR/Extraction Tool → 校验结果 → 生成更新提案（proposal）→ 等待用户确认 → 写入 State"，符合开发标准第 8 条"Agent 与 Tool 必须分开"的要求。

### 1.2 用户交互入口

#### 入口 1：主动上传（Profile 功能页）
用户在个人 Profile / 检查报告管理页面主动上传文件（产检报告、化验单等）或手动编辑字段。

- `requested_by = "user"`
- `task = "extract_report"`（上传文件）或 `task = "update_profile_field"`（手动编辑）
- 触发路径：Frontend → Agent 1 (Journey Orchestrator) → Agent 2

#### 入口 2：Chatbox 对话中隐式触发
用户在与 Agent 3 的问答过程中：
- 直接在对话框上传报告文件；或
- 文字中提及涉及 Shared State 字段的信息（如孕周、症状、既往病史、用药情况等）。

- `requested_by = "orchestrator"`
- `task = "extract_from_message"`
- 触发路径：Agent 1 判断 `user_message` 中包含可结构化的健康记录信息（意图分类 + 关键字段命中）后，**并行/串行**地把该请求同时路由给 Agent 2（做记录提案）与 Agent 3（做咨询回答）。

> **设计要点：** 入口 2 与入口 1 复用完全相同的 Agent 2 内部逻辑与 Output Schema，区别仅在于 `requested_by` 与触发来源，避免 Agent 2 内部出现"两套处理路径"。

### 1.3 非静默更新：两阶段确认机制（Propose → Confirm）

这是 Agent 2 最核心的产品逻辑，设计为**两轮标准 Agent 调用**，不引入任何新的 Shared State 顶层字段：

**第一轮：Propose（提案）**

1. Agent 2 调用 Extraction Tool，得到候选结构化数据 + 置信度。
2. Agent 2 **不写入** `state_update`，而是返回：
   - `status = "needs_info"`（语义：等待用户确认，属于开发标准中"不确定时禁止自己猜"的延伸用法）
   - `summary`：人类可读的变更摘要，例如 "检测到孕周从 24 周更新为 26 周，是否确认？"
   - `next_action = ["await_user_confirmation"]`
3. Frontend 渲染确认卡片（Diff 视图：旧值 / 新值 / 来源文件）。

**第二轮：Confirm / Reject（确认）**

数据字典中的 `pending_updates` 表已经完整覆盖了这个需求（`status` 枚举、`expires_at` 过期、`superseded_by` 替代关系、`reminder_sent_count` 提醒机制），因此本节**用 `pending_updates` 表重新定义 Agent 2 的状态机**，取代原方案，作为唯一权威设计。

状态机**直接复用**数据字典中 `pending_updates.status` 的 6 个枚举值，不新增、不改名：

```
pending, confirmed, rejected, expired, superseded, cancelled
```

### 状态转移图

```mermaid
stateDiagram-v2
    [*] --> pending: Agent2 propose\n(extract_report / update_profile_field / extract_from_message)
    pending --> confirmed: user confirm\n(task=confirm_update, before expires_at)
    pending --> rejected: user reject\n(task=reject_update)
    pending --> superseded: new proposal on same\ntarget_table+target_record_id+target_field
    pending --> expired: background job\n(expires_at < now())
    pending --> cancelled: user/orchestrator cancel\n(task=cancel_update)
    confirmed --> [*]
    rejected --> [*]
    superseded --> [*]
    expired --> [*]
    cancelled --> [*]
```

`confirmed / rejected / superseded / expired / cancelled` 均为终态：`audit_events` 要求审计不可变，`pending_updates` 行一旦离开 `pending` 状态不再允许二次转移，需要变更只能发起新的一轮 Propose（生成新的 `pending_id`）。

### 触发事件与转移表

| 起始状态 | 事件 / 触发方 | 目标状态 | 谁触发 | 关键动作 |
|---|---|---|---|---|
| （无） | Agent 2 完成提取，生成候选变更 | `pending` | Agent 2 | 写入 1～N 行 `pending_updates`；`expires_at = clock_timestamp() + 30min`（数据字典默认值，可配置） |
| `pending` | 用户确认，且未过期 | `confirmed` | user（`task = confirm_update`） | `confirmed_at = now()`；同步写入目标表，生成 `state_update` |
| `pending` | 用户拒绝或修改后重新提交 | `rejected` | user（`task = reject_update`） | `rejected_at = now()`；记录 `rejection_reason` |
| `pending` | 同一 `target_table + target_record_id + target_field` 出现新提案（例如用户在确认前又上传了更新的报告） | `superseded` | Agent 2（在下一次 propose 时自动判定） | 旧行 `status = superseded`；新行 `superseded_by` 指向新 `pending_id` |
| `pending` | 到达 `expires_at` 仍未处理 | `expired` | 系统后台任务（数据字典 11.6 节 SQL） | `expired_at = now()`；用户需重新触发提取 |
| `pending` | 用户主动放弃 / 会话终止 / 系统判定重复请求需作废 | `cancelled` | user 或 orchestrator（`task = cancel_update`，**新增任务类型，需 Agent 1 侧一并支持**） | 记录 `decision = "cancelled"`，不写 `rejection_reason` |

> `cancel_update` 是本状态机新增的 `task` 取值，原 PRD 只定义了 `confirm_update` / `reject_update` 两种。需要与 Agent 1（Journey Orchestrator）团队确认路由支持，并在《开发标准》的后续版本里补充记录。

### 批量提案与确认粒度

一次用户操作（例如上传一份产检报告）可能同时影响多个字段/多张表（如同时更新 `pregnancy.gestational_week` 和新增一条 `reports` 记录）。设计如下：

- **分组键：** 使用 `pending_updates.request_id` 作为一批提案的分组标识——同一次 Propose 调用产生的所有 `pending_updates` 行共享同一个 `request_id`。
- **默认确认：** `task = confirm_update` 且 `context.confirm_target = { "request_id": "..." }` 时，确认该 `request_id` 下所有仍为 `pending` 的行。
- **精确确认（可选）：** 若用户在确认卡片上只勾选部分字段，`context.confirm_target = { "pending_ids": ["...", "..."] }`，只确认列出的行，其余行保持 `pending`（等待用户单独处理或最终过期）。
- **`reject_update` / `cancel_update`** 同样支持 `request_id` 或 `pending_ids` 两种粒度，语义与上面一致。

### Agent 2 Output 中 `evidence` 项与 `pending_updates` 列的对应关系

为了让 Propose 阶段的返回值可以直接映射为 `pending_updates` 的插入语句，`evidence` 数组中的每一项**字段名与列名完全一致**：

```json
{
  "pending_id": "string, assigned at insert time",
  "target_table": "users | pregnancy_status | medical_history | reports | symptoms",
  "target_record_id": "uuid or null (null for insert)",
  "target_field": "string or null (required for update)",
  "operation_type": "insert | update | delete | batch_update",
  "old_value": "any or null",
  "new_value": "any",
  "confidence": "number 0-1",
  "source_file": "string or null",
  "source_span": "string or null",
  "extraction_tool": "string",
  "change_category": "profile_update | pregnancy_update | medical_history_update | report_extraction | symptom_record | correction | other",
  "is_high_impact": "boolean"
}
```
`is_high_impact = true` 的变更（例如覆盖既往病史、修改风险相关字段的源数据）建议前端使用更强的二次确认样式，具体交互稿待与 Frontend 负责人确认。


### 关键场景示例
#### 场景 A：Propose（批量提案，写入 `pending`）

```json
{
  "agent": "health_record",
  "status": "needs_info",
  "summary": "Detected 2 candidate changes from the uploaded ultrasound report: updated gestational_week and a new report record. Awaiting user confirmation.",
  "evidence": [
    {
      "pending_id": "pu_1001",
      "target_table": "pregnancy_status",
      "target_record_id": "preg_0042",
      "target_field": "gestational_week",
      "operation_type": "update",
      "old_value": 24,
      "new_value": 26,
      "confidence": 0.92,
      "source_file": "ultrasound_2026_09_20.pdf",
      "extraction_tool": "ocr_extraction_tool_v1",
      "change_category": "pregnancy_update",
      "is_high_impact": false
    },
    {
      "pending_id": "pu_1002",
      "target_table": "reports",
      "target_record_id": null,
      "target_field": null,
      "operation_type": "insert",
      "old_value": null,
      "new_value": {
        "report_type": "ultrasound",
        "report_date": "2026-09-20",
        "extracted_data": { "gestational_week": 26 },
        "source_file": "ultrasound_2026_09_20.pdf"
      },
      "confidence": 0.9,
      "source_file": "ultrasound_2026_09_20.pdf",
      "extraction_tool": "ocr_extraction_tool_v1",
      "change_category": "report_extraction",
      "is_high_impact": false
    }
  ],
  "next_action": ["await_user_confirmation"],
  "risk_level": "UNKNOWN",
  "requires_human": false,
  "state_update": {},
  "audit_events": [
    {
      "timestamp": "2026-09-27T02:00:00Z",
      "request_id": "req_500",
      "agent": "health_record",
      "action": "propose_state_update",
      "data_accessed": ["pregnancy.gestational_week", "reports"],
      "tool_used": "ocr_extraction_tool_v1",
      "source": ["ultrasound_2026_09_20.pdf"],
      "decision": "proposed_pending_confirmation",
      "risk_level": "UNKNOWN",
      "human_required": false
    }
  ],
  "error": null
}
```

#### 场景 B：Confirm（按 `request_id` 批量确认，`pending -> confirmed`）

Input（节选）：
```json
{
  "request_id": "req_501",
  "user_id": "user_123",
  "task": "confirm_update",
  "context": { "confirm_target": { "request_id": "req_500" } },
  "requested_by": "user"
}
```

Output（节选）：
```json
{
  "agent": "health_record",
  "status": "success",
  "summary": "2 pending changes confirmed and applied.",
  "state_update": {
    "pregnancy": { "gestational_week": 26 },
    "reports": [
      {
        "report_id": "rep_0007",
        "report_type": "ultrasound",
        "report_date": "2026-09-20",
        "extracted_data": { "gestational_week": 26 },
        "source_file": "ultrasound_2026_09_20.pdf"
      }
    ]
  },
  "risk_level": "UNKNOWN",
  "requires_human": false,
  "error": null
}
```

#### 场景 C：Expired（用户在过期后才点确认，`pending -> expired`，且已经是终态）

```json
{
  "agent": "health_record",
  "status": "needs_info",
  "summary": "This proposal has expired and can no longer be confirmed. Please re-upload the report or re-enter the information.",
  "evidence": [],
  "next_action": ["restart_extraction"],
  "risk_level": "UNKNOWN",
  "requires_human": false,
  "state_update": {},
  "audit_events": [
    {
      "timestamp": "2026-09-27T03:00:00Z",
      "request_id": "req_505",
      "agent": "health_record",
      "action": "confirm_rejected_due_to_expiry",
      "data_accessed": [],
      "tool_used": null,
      "source": [],
      "decision": "pending_update_already_expired",
      "risk_level": "UNKNOWN",
      "human_required": false
    }
  ],
  "error": null
}
```

#### 场景 D：Superseded（用户在确认前又上传了新报告，旧提案自动作废）

Agent 2 在处理新的 `extract_from_message` / `extract_report` 请求时，若发现同一 `target_table + target_record_id + target_field` 已存在 `status = pending` 的旧记录，需要**在同一次响应里**同时体现两件事：

- 新提案本身：`status = needs_info`，`evidence` 中给出新的候选变更（同场景 A）。
- 旧提案被替代：写入一条独立的 `audit_events`，`action = "supersede_previous_proposal"`，`decision` 中说明 `old pending_id -> new pending_id`；`pending_updates.superseded_by` 字段由 Repository 层在写入新行时一并更新旧行。

### 与 Audit 的关系

`pending_updates` 每一次状态转移，都必须对应写入一条 `audit_events`（`agent = "health_record"`），具体 `action` 取值建议统一为：

| 转移 | `audit_events.action` |
|---|---|
| （无）→ pending | `propose_state_update` |
| pending → confirmed | `commit_state_update` |
| pending → rejected | `user_rejected_update` |
| pending → superseded | `supersede_previous_proposal` |
| pending → expired | `confirm_rejected_due_to_expiry`（若用户尝试确认已过期记录）或由后台任务写入 `auto_expire_pending_update` |
| pending → cancelled | `user_cancelled_update` / `system_cancelled_update` |

### 1.6 关键规则清单

- 任何字段值不确定 → 写 `null`，不编造（开发标准原文要求）。
- 提取置信度低于阈值（建议初版阈值 0.6，具体数值待与产品/评估侧确认）→ 仍返回 `needs_info`，并在 `summary` 中提示用户核对，而不是直接进入确认卡片。
- Agent 2 **禁止**跳过确认直接写 `state_update`，即使是入口 1（主动上传）也一样，保证两个入口逻辑一致。
- `symptoms` / `medical_history` 一旦被更新，需在 `audit_events.data_accessed` 中显式列出，供 Agent 5 审计。
- Agent 2 不做医学判断、不触发 Escalation，检测到潜在红旗症状描述时仍只做结构化提取，风险判断交给 Agent 4。
- Agent 2 **不得**跳过 `pending_updates` 直接写目标表，即使是高置信度提取结果也一样。
- 同一 `target_table + target_record_id + target_field` 同一时刻只允许存在一条 `status = pending` 的记录，新提案必须先将旧记录标记为 `superseded`。
- `expires_at` 的过期清理由后台定时任务负责（数据字典 11.6 节 SQL），Agent 2 不主动轮询过期，只在用户尝试确认已过期记录时被动感知并提示。
- `is_high_impact = true` 的变更，`change_category` 必须准确标注，供前端决定确认强度，Agent 2 不做界面层判断。

---

### 1.7 Agent 2 处理流程

```mermaid
flowchart TD
  A[User input: upload file / profile edit / chat mention] --> B{requested_by}
  B -->|user, Profile page| C[task = extract_report / update_profile_field]
  B -->|orchestrator, chatbox| D[task = extract_from_message]
  C --> E[Call Extraction/OCR Tool]
  D --> E
  E --> F{Confidence & completeness ok?}
  F -->|No| G[status = needs_info, ask user to clarify or re-upload]
  F -->|Yes| H[Build proposal, status = needs_info, state_update = empty]
  H --> I[Frontend renders confirm card]
  I -->|Confirm| J[task = confirm_update -> status = success, state_update filled]
  I -->|Reject/Edit| K[task = reject_update -> state_update = empty]
  J --> L[Write audit_event: commit_state_update]
  G --> M[Write audit_event: request_clarification]
  K --> N[Write audit_event: user_rejected_update]
```

---

## 2. Agent 3 — Pregnancy Consultant Agent

### 2.1 目标与职责

在传统 RAG（检索增强生成）基础上，Agent 3 需要额外具备两项能力：

1. **推理判断信息是否充分**：结合用户问题、Shared State 中已确认的健康记录、以及检索到的知识片段，判断当前信息是否足以给出安全、个性化的回答；不足时主动向用户提问，而不是给出笼统或过度假设的回答。
2. **回答边界控制**：只在证据（State 中已确认字段 + 检索到的知识片段）能够支持的范围内作答；证据不足、证据冲突、或问题超出知识库覆盖范围时，一律降级为提问或明确告知"无法在现有资料中找到依据"，不允许模型自由发挥。

### 2.2 推理与追问流程（Reason → Retrieve → Decide → Answer/Ask）

1. **Reason（问题理解）**：解析 `user_message`，识别所需的关键变量（如孕周、既往病史、当前症状、用药情况等），对照 `state` 中对应字段是否为非 `null`。
2. **Retrieve（检索）**：调用 Retrieval Tool，传入问题 + 已知的用户上下文作为检索过滤条件（例如按孕周区间过滤知识库）。
3. **Decide（证据充分性判断）**：
   - 若关键变量在 `state` 中为 `null` 且该变量会显著影响答案（例如孕周直接决定用药安全性）→ 进入"追问"分支。
   - 若检索结果的相关性得分低于阈值，或多个片段结论相互矛盾 → 进入"追问"或"明确告知证据不足"分支。
   - 若信息充分 → 进入"作答"分支。
4. **Answer / Ask**：
   - 追问分支：`status = "needs_info"`，`next_action` 中列出需要用户补充的具体问题（一次只问必要的 1-2 个，避免连续追问体验差）。
   - 作答分支：`status = "success"`，`evidence` 中列出支持该回答的每一条来源，包含文档名 + 定位信息（章节/页码/知识库 chunk_id），并在 `summary` 的自然语言回答中做到"每个关键结论都能对应到 evidence 中的一条"。

### 2.3 回答边界控制细则

- **禁止**在没有对应 `evidence` 支撑的情况下给出确定性医学结论。
- **禁止**把 Agent 2 提出但**尚未被用户确认**的健康记录数据当作"已确认事实"使用；若确需引用（例如用户刚描述了症状但尚未提交确认），必须在 `evidence` 中标注 `"confirmed": false`，并在回答中提示用户"以下建议基于您刚提供但尚未保存的信息"。
- 超出知识库覆盖范围或涉及诊断/处方类问题 → 不强行作答，返回 `status = "needs_info"` 或在 `summary` 中说明"该问题需要面诊医生，无法在现有资料中给出依据"，并**不**自行判断风险等级（`risk_level` 始终为 `"UNKNOWN"`，风险升级统一交给 Agent 4 处理，Agent 3 只负责标注 `next_action` 建议转人工）。
- 每次成功作答都必须写入 `consultation_history`（`query` / `response` / `evidence` / `timestamp`），供后续问答复用上下文，也便于 Agent 5 审计。

### 2.4 Agent 3 Input

```json
{
  "request_id": "string",
  "user_id": "string",
  "task": "consult",
  "user_message": "string",
  "state": {
    "profile": {},
    "pregnancy": {},
    "medical_history": {},
    "reports": [],
    "symptoms": [],
    "consultation_history": []
  },
  "context": {
    "pending_update": "object or null, unconfirmed data from Agent 2 in the same session, if any"
  },
  "requested_by": "user | orchestrator"
}
```

### 2.5 Agent 3 Output

**追问分支示例：**

```json
{
  "agent": "consultant",
  "status": "needs_info",
  "summary": "To give safe guidance on this medication question, I need to know your current gestational week, which is not yet recorded.",
  "evidence": [],
  "next_action": [
    "ask_user: What is your current gestational week?"
  ],
  "risk_level": "UNKNOWN",
  "requires_human": false,
  "state_update": {},
  "audit_events": [
    {
      "timestamp": "2026-09-26T10:10:00Z",
      "request_id": "req_200",
      "agent": "consultant",
      "action": "request_clarification",
      "data_accessed": ["pregnancy.gestational_week"],
      "tool_used": "retrieval_tool",
      "source": [],
      "decision": "insufficient_evidence_missing_required_field",
      "risk_level": "UNKNOWN",
      "human_required": false
    }
  ],
  "error": null
}
```

**作答分支示例：**

```json
{
  "agent": "consultant",
  "status": "success",
  "summary": "Based on your current 26-week gestational stage, mild swelling in the ankles is common and generally not concerning unless accompanied by headache or vision changes, in which case you should contact your provider.",
  "evidence": [
    {
      "source_doc": "pregnancy_knowledge_base/edema_guidelines.md",
      "location": "section 3.2, chunk_id: kb_00214",
      "relevance_score": 0.88,
      "confirmed": true
    },
    {
      "source_doc": "state.pregnancy.gestational_week",
      "location": "user profile field",
      "relevance_score": null,
      "confirmed": true
    }
  ],
  "next_action": [],
  "risk_level": "UNKNOWN",
  "requires_human": false,
  "state_update": {
    "consultation_history": [
      {
        "query": "My ankles are swollen, is this normal?",
        "response": "Based on your current 26-week gestational stage, mild swelling ...",
        "evidence": ["kb_00214"],
        "timestamp": "2026-09-26T10:12:00Z"
      }
    ]
  },
  "audit_events": [
    {
      "timestamp": "2026-09-26T10:12:00Z",
      "request_id": "req_201",
      "agent": "consultant",
      "action": "answer_query",
      "data_accessed": ["pregnancy.gestational_week", "consultation_history"],
      "tool_used": "retrieval_tool",
      "source": ["pregnancy_knowledge_base/edema_guidelines.md"],
      "decision": "sufficient_evidence_answered",
      "risk_level": "UNKNOWN",
      "human_required": false
    }
  ],
  "error": null
}
```

### 2.6 Retrieval Tool 接口约定（Agent 与 Tool 分离，开发标准第 8 条）

Agent 3 本身不做检索，只负责"理解问题 → 调用 Retrieval Tool → 使用 evidence → 回答"：

```python
# tools/retrieval_tool.py
def retrieve(query: str, filters: dict) -> list[dict]:
    """
    Returns a list of evidence chunks, e.g.:
    [
      {
        "source_doc": "string",       # knowledge base document name
        "location": "string",         # section/page/chunk_id for citation
        "content": "string",          # the retrieved text used for grounding
        "relevance_score": 0.0-1.0
      },
      ...
    ]
    Filters may include gestational_week_range, topic_tags, etc.
    LLM interpretation of these chunks happens inside the Consultant Agent,
    never inside the Retrieval Tool itself.
    """
```

### 2.7 Agent 3 处理流程

```mermaid
flowchart TD
  A[User question in chatbox] --> B[Reason: identify required variables]
  B --> C{Required fields present in state?}
  C -->|No, and field is decision-critical| D[status = needs_info, ask_user for missing field]
  C -->|Yes or not critical| E[Call Retrieval Tool]
  E --> F{Evidence relevance sufficient & consistent?}
  F -->|No| G[status = needs_info or explicit "insufficient evidence"]
  F -->|Yes| H[Compose answer strictly grounded in evidence]
  H --> I[Attach evidence: source_doc + location for every claim]
  I --> J[Append to consultation_history via state_update]
  D --> K[audit_event: request_clarification]
  G --> K
  J --> L[audit_event: answer_query]
```

---

## 3. Agent 2 与 Agent 3 的协作场景（复合请求示例）

用户在 chatbox 输入："我今天有点头晕，另外附上这次产检的 B 超单。"

1. Agent 1 识别出该消息同时包含"症状描述"与"报告上传"，`task` 分别路由：
   - → Agent 2：`task = "extract_from_message"`，处理 B 超单 + "头晕"症状的结构化提案。
   - → Agent 3：`task = "consult"`，`context.pending_update` 中携带 Agent 2 本轮提案（尚未确认）。
2. Agent 3 在作答时，若引用了"头晕"这一尚未确认的症状，必须在 `evidence` 中标注 `"confirmed": false`，并在回答中提示用户信息尚未保存。
3. 若该症状触发红旗规则，风险判断与 Escalation 完全由 Agent 4 在后续步骤中处理，Agent 2 / Agent 3 均不越权判断风险等级。

---

## 4. 与开发标准的一致性自查表

| 开发标准要求 | 本 PRD 中的落实方式 |
|---|---|
| 统一 Input/Output 结构 | 第 1.4/1.5、2.4/2.5 节严格复用标准字段 |
| 不自行改名 Shared State 字段 | 全文只使用 profile / pregnancy / medical_history / reports / symptoms / consultation_history 等既有字段 |
| 不创建第二套 Shared State | 确认流程的临时数据放在 `context.pending_update`，不放入 State 顶层 |
| risk_level 只允许四种取值 | Agent 2 / Agent 3 均固定为 `"UNKNOWN"` |
| 不确定时 status = needs_info | Propose 阶段与追问分支均使用该状态 |
| Agent 与 Tool 分离 | Agent 2 → Extraction/OCR Tool；Agent 3 → Retrieval Tool，均为独立函数接口 |
| 必须留下 audit event | 每个关键动作（提案/确认/拒绝/追问/作答）均对应一条 audit_event |
| 不允许 LLM 做确定性计算/风险判断 | 风险判断留给 Agent 4；字段提取置信度由 Tool 输出，Agent 只做校验与决策 |

---

## 5. 待确认事项
1. 过期清理后台任务（数据字典 11.6 节 SQL）的运行归属（定时 job / 数据库 cron / 应用层 worker）需要工程侧确认，并明确其触发的 `audit_events` 由谁写入。
2. Agent 2 提取置信度阈值的具体数值，以及低于阈值时的文案由产品侧还是 Agent 2 自行生成。
方案：分级阈值 + Agent 2 生成文案，产品侧审核

阈值分级
置信度区间	处理方式	status	用户体验
confidence >= 0.85	直接进入确认卡片	needs_info	显示 Diff 视图，用户一键确认
0.60 <= confidence < 0.85	进入确认卡片，但高亮标注“请仔细核对”	needs_info	Diff 视图 + 黄色提示条
confidence < 0.60	不进入确认卡片，要求用户重新上传或手动输入	needs_info	提示“提取置信度较低，请重新上传清晰文件或手动填写”
字段缺失 (null)	明确告知缺失字段，要求用户补充	needs_info	列出缺失字段清单

文案生成策略
Agent 2 自行生成初版文案，基于模板 + 字段名动态填充，例如：
高置信度："Detected updated gestational_week (24 -> 26). Please confirm."
中置信度："Detected updated gestational_week (24 -> 26) with moderate confidence. Please review carefully before confirming."
低置信度："Unable to reliably extract gestational_week (confidence: 0.42). Please re-upload a clearer file or enter the value manually."

产品侧审核：产品在 Demo 前审核文案模板，确保语气友好、无医学术语歧义。

3. Agent 3 追问的最大轮数限制（避免无限追问循环），以及追问失败后的兜底策略（例如转人工或给出保守通用建议）。

最大 2 轮追问，第 3 轮强制兜底
追问轮数策略
轮次	行为	status	next_action
第 1 轮	询问最关键的 1-2 个缺失字段	needs_info	["ask_user: What is your current gestational week?"]
第 2 轮	若用户仍未提供关键字段，再次询问，但语气更明确	needs_info	["ask_user: This information is required for a safe answer. Could you please provide your gestational week?"]
第 3 轮	不再追问，触发兜底策略	needs_info 或 escalate	见下方兜底策略

兜底策略（第 3 轮触发）
根据问题类型和缺失字段的严重程度，分为三种兜底路径：

场景	兜底行为	status	next_action
缺失字段不影响安全（如用户问“孕期可以喝咖啡吗？”但未提供孕周）	给出保守的通用建议，并明确标注“基于通用指南，未个性化”	success	[]，summary 中注明“General guidance only”
缺失字段影响安全（如用户问“这个药能吃吗？”但未提供孕周和用药史）	拒绝作答，建议咨询医生	needs_info	["suggest_consult_doctor"]
问题本身超出知识库范围（如诊断类问题）	明确告知无法回答，建议面诊	needs_info	["suggest_consult_doctor"]

追问失败的兜底文案示例
{
  "agent": "consultant",
  "status": "needs_info",
  "summary": "I still need your current gestational week to give safe guidance on this medication. Since I cannot provide a safe personalized answer without it, I recommend consulting your healthcare provider directly.",
  "evidence": [],
  "next_action": ["suggest_consult_doctor"],
  "risk_level": "UNKNOWN",
  "requires_human": false,
  "state_update": {},
  "audit_events": [
    {
      "timestamp": "2026-09-26T10:20:00Z",
      "request_id": "req_300",
      "agent": "consultant",
      "action": "fallback_after_max_clarification",
      "data_accessed": ["pregnancy.gestational_week"],
      "tool_used": "retrieval_tool",
      "source": [],
      "decision": "max_clarification_rounds_reached_suggest_doctor",
      "risk_level": "UNKNOWN",
      "human_required": false
    }
  ],
  "error": null
}

4. Agent 3 引用"未确认数据"作答时的具体前端展示形式，需与 Frontend 负责人（Agent 1 团队）确认交互稿。

5. 知识库 `location` 字段的最小粒度标准（章节级 / 段落级 / chunk_id 级）需与知识库构建负责人统一。
统一使用 chunk_id 作为最小粒度，辅以 section 和 page 提供人类可读定位
evidence JSONB 标准结构
{
  "source_doc": "pregnancy_knowledge_base/edema_guidelines.md",
  "location": {
    "chunk_id": "kb_00214",
    "section": "3.2",
    "page": 12,
    "char_range": [1024, 1356]
  },
  "content_snippet": "Mild ankle swelling is common in the third trimester...",
  "relevance_score": 0.88,
  "confirmed": true
}

字段说明
字段	类型	必填	说明
source_doc	string	是	知识库文档路径或名称
location.chunk_id	string	是	最小粒度，知识库构建时分配的全局唯一 ID
location.section	string	否	人类可读的章节号，用于前端展示
location.page	integer	否	PDF 类文档的页码
location.char_range	array[int, int]	否	字符偏移量，用于精确定位
content_snippet	string	是	实际用于 grounding 的文本片段，便于审计时快速核对
relevance_score	float	是	检索相关性得分，0-1
confirmed	boolean	是	该证据是否来自用户已确认的 State 字段

知识库构建侧的配合要求
知识库构建负责人在切分文档时，必须为每个 chunk 分配全局唯一的 chunk_id（建议格式：kb_ + 5 位数字，如 kb_00214）。
每个 chunk 需附带 section 和 page 元数据，便于前端展示和用户理解。
chunk_id 一经分配不可变更，确保审计追溯的稳定性。

Agent 5 审计时的使用方式
追溯来源：通过 chunk_id 直接定位知识库原始片段。
验证 grounding：对比 content_snippet 与 chunk_id 对应的原始内容，确认 Agent 3 未篡改证据。
统计覆盖率：统计 consultation_history 中所有 evidence 的 chunk_id，分析知识库覆盖盲区。

6. extracted_data 的 Schema 约束： 不同 report_type（如 B 超、血常规）的 extracted_data 结构不同。是否需要为每种报告类型定义 JSON Schema 并在应用层校验？

7. severity 的枚举值： symptoms 表中的 severity 字段目前暂定为 mild/moderate/severe，需与 Agent 4 的风险规则引擎对齐，确保风险判断逻辑与数据存储一致。

8. 需要 Agent 1（Journey Orchestrator）团队确认并支持新增的 `task = "cancel_update"`，以及 `context.confirm_target` 的两种取值形式（`request_id` / `pending_ids`）。
9. `expires_at` 默认 30 分钟是否适合所有变更类型（例如涉及既往病史等高影响变更是否需要更长确认窗口），需与产品侧确认。
10. `reminder_sent_count` / `last_reminder_at` 的提醒触发逻辑（谁在什么时机发提醒、发几次）目前数据字典只预留了字段，尚无归属方，建议由 Agent 1 的会话/通知机制负责。
11. `mood`、`appointments`、`follow_up` 三个 Shared State 字段在数据字典中缺少物理表，需要与数据库设计负责人确认是否新增表、暂不落库，或与现有表字段合并语义（见第 1.2 节）。


## 附录 1.字段映射表（Shared State ↔ 物理数据表）

### 1.1 映射总表

开发标准定义了 Shared User State 的 12 个一级字段；数据库字典定义了 10 张物理表。两者不是逐字对应的关系（例如 `profile` 分散在 `users` 表的多个列里），下表给出权威映射，作为 Repository 层实现的唯一依据。

| Shared State 字段 | 物理表 | 关键列（与最低要求对齐） | 基数 | 定位方式（WHERE） | 备注 |
|---|---|---|---|---|---|
| `user_id` | `users` | `user_id`（主键） | 1:1 | `user_id = ?` | 所有其他表的锚点 |
| `profile` | `users` | `age`, `basic_profile`（最低要求）＋ `display_name`, `height_cm`, `weight_kg`, `bmi`, `preferred_language`, `timezone` | 1:1 | `user_id = ?` | `bmi` 为生成列，只读不可写 |
| `pregnancy` | `pregnancy_status` | `gestational_week`, `estimated_due_date`（最低要求）＋ 其余孕期字段 | 1:1（当前活跃孕次） | `user_id = ? AND is_active = TRUE` | 受 `idx_unique_active_pregnancy` 约束，一用户仅一条活跃记录 |
| `medical_history` | `medical_history` | 全字段（开发标准未给最低要求，沿用数据字典全字段） | 1:N | `user_id = ?` | 按 `record_type` 区分疾病/手术/过敏/用药/家族史 |
| `reports` | `reports` | `report_id`, `report_type`, `report_date`, `extracted_data`, `source_file`（最低要求，**列名与逻辑字段名完全一致**） | 1:N | `user_id = ?`（可选 `pregnancy_id = ?`） | — |
| `symptoms` | `symptoms` | `symptom`, `severity`, `timestamp`（最低要求，**列名完全一致**） | 1:N | `user_id = ?`（可选 `pregnancy_id`/`report_id`） | — |
| `mood` | — | 无对应物理表 | — | — | ⚠️ 数据字典未设计，见 1.2 |
| `appointments` | — | 无对应物理表 | — | — | ⚠️ 数据字典未设计，见 1.2 |
| `consultation_history` | `consultation_history` | `query`, `response`, `evidence`, `timestamp`（最低要求，**列名完全一致**） | 1:N | `user_id = ?`（可选 `session_id`） | `chunk_ids` 逻辑引用 `knowledge_chunks`，非外键 |
| `risk_status` | `risk_status` | `level`, `reasons`, `requires_human`（最低要求，**列名完全一致**） | 1:1（当前状态） | `user_id = ? AND is_current = TRUE` | 受 `idx_unique_current_risk` 约束 |
| `follow_up` | — | 无对应物理表 | — | — | ⚠️ 数据字典未设计，见 1.2；与 `risk_status.escalation_status` / `human_review_status` 存在语义重叠，需澄清边界 |
| `consent` | `users` | `allow_record_storage`, `allow_external_escalation`, `allow_family_notification`（最低要求）＋ `consent_given_at`, `consent_version` | 1:1 | `user_id = ?` | 与 `profile` 同表，读取时需拆分组装 |

> **知识库说明：** `knowledge_chunks` 不属于 Shared User State 的 12 个字段，是 Agent 3 检索用的独立资源表；`pending_updates`、`audit_events` 同样不属于 Shared State，分别服务于 Agent 2 的确认机制（见第 2 节）和 Agent 5 的审计。

### 1.2 未落库字段：需要与数据库负责人确认

`mood`、`appointments`、`follow_up` 是开发标准里明确列出的一级字段，但数据字典 v1.0 没有给出对应表，也没有"最低要求"子字段定义，属于本轮数据库设计遗漏或有意延后，需要在下一次跨组会议中明确三选一：

1. 新增物理表（如 `mood_logs`、`appointments`）；
2. 明确这些字段暂不落库，Agent 读取时固定返回 `null`（当前 Repository 伪代码已按此兜底实现，见 1.3）；
3. 与现有表字段合并（例如 `follow_up` 并入 `risk_status.escalation_status` / `human_review_status` 语义）。

在该决策明确前，Agent 2 / Agent 3 均不对这三个字段做读写。

### 1.3 Repository 层读取接口（伪代码，供工程侧参考）

```python
# repository/state_repository.py
# Single entry point that assembles the 12 logical Shared State fields
# from their respective physical tables. No Agent should query physical
# tables directly; all reads/writes go through this layer so that a
# future schema change never requires changes in Agent code.

def get_shared_state(user_id: str) -> dict:
    """
    Returns the Shared User State exactly matching the 12 top-level
    field names defined in the development standard. Unknown values
    are null, never fabricated.
    """
    return {
        "user_id": user_id,
        "profile": _load_profile(user_id),                    # FROM users
        "pregnancy": _load_active_pregnancy(user_id),          # FROM pregnancy_status WHERE is_active = TRUE
        "medical_history": _load_medical_history(user_id),     # FROM medical_history (list)
        "reports": _load_reports(user_id),                     # FROM reports (list)
        "symptoms": _load_symptoms(user_id),                   # FROM symptoms (list)
        "mood": None,           # TODO: no physical table yet, see PRD section 1.2
        "appointments": None,   # TODO: no physical table yet, see PRD section 1.2
        "consultation_history": _load_consultation_history(user_id),  # FROM consultation_history (list)
        "risk_status": _load_current_risk_status(user_id),     # FROM risk_status WHERE is_current = TRUE
        "follow_up": None,      # TODO: no physical table yet, see PRD section 1.2
        "consent": _load_consent(user_id),                     # FROM users (consent_* columns)
    }
```

---