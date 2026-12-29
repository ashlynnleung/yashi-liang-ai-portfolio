# repositories/medical_history_repo.py
"""
medical_history 表的数据访问层。

记录类型（record_type）：
    condition / surgery / allergy / medication /
    family_history / immunization / lifestyle / other

约束（Python 层主动校验，避免数据库报错信息不友好）：
    chk_record_type_fields     每种类型必须有对应核心字段
    chk_ongoing_no_resolved    is_ongoing=TRUE 时 resolved_date 必须 NULL
    chk_current_only_medication is_current=TRUE 时 record_type 必须是 medication
"""
from datetime import date
from typing import Optional

from repositories.base import BaseRepository


# 允许的 record_type
RECORD_TYPES = {
    "condition", "surgery", "allergy", "medication",
    "family_history", "immunization", "lifestyle", "other",
}

# 每种 record_type 必填的核心字段
REQUIRED_FIELDS_BY_TYPE = {
    "condition": "condition_name",
    "surgery": "surgery_name",
    "allergy": "allergen",
    "medication": "medication_name",
    "family_history": "family_condition",
    # immunization / lifestyle / other 无必填核心字段
}


class MedicalHistoryRepository(BaseRepository):
    # ============================================
    # 查询：单条 / 列表
    # ============================================
    def get_by_id(self, history_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM medical_history WHERE history_id = %s",
            (history_id,),
        )

    def get_by_user(
        self, user_id: str, record_type: Optional[str] = None
    ) -> list[dict]:
        """用户的所有医疗史。可按 record_type 过滤。"""
        if record_type:
            return self.query_all(
                """
                SELECT * FROM medical_history
                WHERE user_id = %s AND record_type = %s
                ORDER BY created_at DESC
                """,
                (user_id, record_type),
            )
        return self.query_all(
            """
            SELECT * FROM medical_history
            WHERE user_id = %s
            ORDER BY record_type, created_at DESC
            """,
            (user_id,),
        )

    def get_conditions(self, user_id: str) -> list[dict]:
        """用户所有疾病记录。"""
        return self.get_by_user(user_id, "condition")

    def get_surgeries(self, user_id: str) -> list[dict]:
        return self.get_by_user(user_id, "surgery")

    def get_allergies(self, user_id: str) -> list[dict]:
        """用户所有过敏记录。Agent 3/4 用药判断用。"""
        return self.get_by_user(user_id, "allergy")

    def get_medications(
        self, user_id: str, current_only: bool = False
    ) -> list[dict]:
        """用户用药记录。current_only=TRUE 只返回当前在用的。"""
        if current_only:
            return self.query_all(
                """
                SELECT * FROM medical_history
                WHERE user_id = %s
                  AND record_type = 'medication'
                  AND is_current = TRUE
                ORDER BY medication_start_date DESC NULLS LAST
                """,
                (user_id,),
            )
        return self.get_by_user(user_id, "medication")

    def get_family_history(self, user_id: str) -> list[dict]:
        return self.get_by_user(user_id, "family_history")

    def get_ongoing(self, user_id: str) -> list[dict]:
        """所有持续中的疾病（is_ongoing = TRUE）。"""
        return self.query_all(
            """
            SELECT * FROM medical_history
            WHERE user_id = %s AND is_ongoing = TRUE
            ORDER BY diagnosed_date DESC NULLS LAST
            """,
            (user_id,),
        )

    def get_by_condition_code(
        self, user_id: str, condition_code: str
    ) -> list[dict]:
        """按 ICD-10 编码查。"""
        return self.query_all(
            """
            SELECT * FROM medical_history
            WHERE user_id = %s AND condition_code = %s
            ORDER BY created_at DESC
            """,
            (user_id, condition_code),
        )

    def get_by_category(
        self, user_id: str, category: str
    ) -> list[dict]:
        """按系统分类查（cardiovascular / endocrine / ...）。"""
        return self.query_all(
            """
            SELECT * FROM medical_history
            WHERE user_id = %s AND condition_category = %s
            ORDER BY created_at DESC
            """,
            (user_id, category),
        )

    def get_pregnancy_relevant(self, user_id: str) -> list[dict]:
        """所有和孕期相关的记录（pregnancy_relevance != 'unknown'）。"""
        return self.query_all(
            """
            SELECT * FROM medical_history
            WHERE user_id = %s AND pregnancy_relevance != 'unknown'
            ORDER BY
                CASE pregnancy_relevance
                    WHEN 'contraindicated' THEN 1
                    WHEN 'caution' THEN 2
                    WHEN 'monitor' THEN 3
                    WHEN 'safe' THEN 4
                    ELSE 5
                END,
                created_at DESC
            """,
            (user_id,),
        )

    def get_contraindicated_medications(self, user_id: str) -> list[dict]:
        """孕期禁忌用药。Agent 4 用。"""
        return self.query_all(
            """
            SELECT * FROM medical_history
            WHERE user_id = %s
              AND record_type = 'medication'
              AND pregnancy_relevance = 'contraindicated'
            ORDER BY created_at DESC
            """,
            (user_id,),
        )

    def get_for_shared_state(self, user_id: str) -> list[dict]:
        """SharedUserState 需要的字段（去掉过长字段）。"""
        return self.query_all(
            """
            SELECT history_id, record_type,
                   condition_name, condition_code, condition_category,
                   status, severity, is_ongoing,
                   surgery_name, surgery_date,
                   allergen, allergen_type, reaction_severity,
                   medication_name, medication_generic_name,
                   is_current, medication_start_date, medication_end_date,
                   family_relation, family_condition,
                   pregnancy_relevance,
                   diagnosed_date
            FROM medical_history
            WHERE user_id = %s
            ORDER BY record_type, created_at DESC
            """,
            (user_id,),
        )

    # ============================================
    # 写入：插入（核心）
    # ============================================
    def insert(self, record: dict) -> str:
        """插入医疗史记录。

        必填：user_id, record_type
        必填（按类型）：
            condition       → condition_name
            surgery         → surgery_name
            allergy         → allergen
            medication      → medication_name
            family_history  → family_condition
        """
        # 1. 校验必填
        if not record.get("user_id"):
            raise ValueError("Missing required field: user_id")
        record_type = record.get("record_type")
        if record_type not in RECORD_TYPES:
            raise ValueError(f"Invalid record_type: {record_type}")

        # 2. 按类型校验核心字段（对应 chk_record_type_fields）
        required_field = REQUIRED_FIELDS_BY_TYPE.get(record_type)
        if required_field and not record.get(required_field):
            raise ValueError(
                f"record_type='{record_type}' requires field '{required_field}'"
            )

        # 3. 主动校验 chk_ongoing_no_resolved
        is_ongoing = record.get("is_ongoing", False)
        resolved_date = record.get("resolved_date")
        if is_ongoing and resolved_date is not None:
            raise ValueError(
                "is_ongoing=TRUE requires resolved_date IS NULL"
            )

        # 4. 主动校验 chk_current_only_medication
        is_current = record.get("is_current", False)
        if is_current and record_type != "medication":
            raise ValueError(
                f"is_current=TRUE only allowed when record_type='medication', "
                f"got '{record_type}'"
            )

        # 5. data_source 校验
        data_source = record.get("data_source", "user_input")
        allowed_sources = {
            "user_input", "hospital_system", "imported",
            "demo_seed", "clinician_verified",
        }
        if data_source not in allowed_sources:
            raise ValueError(f"Invalid data_source: {data_source}")

        # 6. 默认值
        defaults = {
            # condition
            "condition_name": None,
            "condition_code": None,
            "condition_category": None,
            "status": "unknown",
            "severity": "unknown",
            "diagnosed_date": None,
            "resolved_date": None,
            "is_ongoing": False,
            # surgery
            "surgery_name": None,
            "surgery_date": None,
            "surgery_hospital": None,
            "surgery_notes": None,
            "has_complications": False,
            "complications_detail": None,
            # allergy
            "allergen": None,
            "allergen_type": None,
            "reaction_type": None,
            "reaction_severity": "unknown",
            "allergy_notes": None,
            # medication
            "medication_name": None,
            "medication_generic_name": None,
            "medication_dosage": None,
            "medication_frequency": None,
            "medication_route": None,
            "medication_start_date": None,
            "medication_end_date": None,
            "medication_indication": None,
            "is_current": False,
            # family history
            "family_relation": None,
            "family_condition": None,
            "family_condition_code": None,
            "family_age_of_onset": None,
            # pregnancy relevance
            "pregnancy_relevance": "unknown",
            "requires_medication_adjustment": False,
            "affects_pregnancy_plan": False,
            "clinical_notes": None,
            # audit
            "data_source": "user_input",
            "verified_by_clinician": False,
            "confidence": None,
            "source_file": None,
        }
        params = {**defaults, **record}

        sql = """
        INSERT INTO medical_history (
            user_id, record_type,
            condition_name, condition_code, condition_category,
            status, severity, diagnosed_date, resolved_date, is_ongoing,
            surgery_name, surgery_date, surgery_hospital, surgery_notes,
            has_complications, complications_detail,
            allergen, allergen_type, reaction_type, reaction_severity,
            allergy_notes,
            medication_name, medication_generic_name,
            medication_dosage, medication_frequency, medication_route,
            medication_start_date, medication_end_date,
            medication_indication, is_current,
            family_relation, family_condition, family_condition_code,
            family_age_of_onset,
            pregnancy_relevance, requires_medication_adjustment,
            affects_pregnancy_plan, clinical_notes,
            data_source, verified_by_clinician, confidence, source_file
        ) VALUES (
            %(user_id)s, %(record_type)s,
            %(condition_name)s, %(condition_code)s, %(condition_category)s,
            %(status)s, %(severity)s, %(diagnosed_date)s, %(resolved_date)s, %(is_ongoing)s,
            %(surgery_name)s, %(surgery_date)s, %(surgery_hospital)s, %(surgery_notes)s,
            %(has_complications)s, %(complications_detail)s,
            %(allergen)s, %(allergen_type)s, %(reaction_type)s, %(reaction_severity)s,
            %(allergy_notes)s,
            %(medication_name)s, %(medication_generic_name)s,
            %(medication_dosage)s, %(medication_frequency)s, %(medication_route)s,
            %(medication_start_date)s, %(medication_end_date)s,
            %(medication_indication)s, %(is_current)s,
            %(family_relation)s, %(family_condition)s, %(family_condition_code)s,
            %(family_age_of_onset)s,
            %(pregnancy_relevance)s, %(requires_medication_adjustment)s,
            %(affects_pregnancy_plan)s, %(clinical_notes)s,
            %(data_source)s, %(verified_by_clinician)s, %(confidence)s, %(source_file)s
        ) RETURNING history_id
        """
        row = self.execute_returning_one(sql, params)
        return str(row["history_id"])

    # ============================================
    # 写入：更新（白名单 + 类型校验）
    # ============================================
    def update_field(self, history_id: str, field: str, value) -> None:
        """更新单个字段。白名单 + 类型/范围校验。"""
        allowed = {
            # condition
            "condition_name": (str, None, None),
            "condition_code": (str, None, None),
            "condition_category": (str, None, None),
            "status": (str, None, None),
            "severity": (str, None, None),
            "diagnosed_date": (date, None, None),
            "resolved_date": (date, None, None),
            "is_ongoing": (bool, None, None),
            # surgery
            "surgery_name": (str, None, None),
            "surgery_date": (date, None, None),
            "surgery_hospital": (str, None, None),
            "surgery_notes": (str, None, None),
            "has_complications": (bool, None, None),
            "complications_detail": (str, None, None),
            # allergy
            "allergen": (str, None, None),
            "allergen_type": (str, None, None),
            "reaction_type": (str, None, None),
            "reaction_severity": (str, None, None),
            "allergy_notes": (str, None, None),
            # medication
            "medication_name": (str, None, None),
            "medication_generic_name": (str, None, None),
            "medication_dosage": (str, None, None),
            "medication_frequency": (str, None, None),
            "medication_route": (str, None, None),
            "medication_start_date": (date, None, None),
            "medication_end_date": (date, None, None),
            "medication_indication": (str, None, None),
            "is_current": (bool, None, None),
            # family
            "family_relation": (str, None, None),
            "family_condition": (str, None, None),
            "family_condition_code": (str, None, None),
            "family_age_of_onset": (int, 0, 120),
            # pregnancy
            "pregnancy_relevance": (str, None, None),
            "requires_medication_adjustment": (bool, None, None),
            "affects_pregnancy_plan": (bool, None, None),
            "clinical_notes": (str, None, None),
            # audit
            "verified_by_clinician": (bool, None, None),
            "confidence": (float, 0, 1),
        }
        if field not in allowed:
            raise ValueError(f"Field {field} not allowed")

        expected_type, min_val, max_val = allowed[field]
        if value is not None and not isinstance(value, expected_type):
            raise TypeError(f"{field} must be {expected_type.__name__}")
        if min_val is not None and value is not None and value < min_val:
            raise ValueError(f"{field} must be >= {min_val}")
        if max_val is not None and value is not None and value > max_val:
            raise ValueError(f"{field} must be <= {max_val}")

        # 跨字段一致性校验（如果改的是影响约束的字段）
        if field == "is_ongoing" and value is True:
            row = self.get_by_id(history_id)
            if row and row["resolved_date"] is not None:
                raise ValueError(
                    "Cannot set is_ongoing=TRUE when resolved_date is not NULL"
                )
        if field == "resolved_date" and value is not None:
            row = self.get_by_id(history_id)
            if row and row["is_ongoing"]:
                raise ValueError(
                    "Cannot set resolved_date when is_ongoing=TRUE"
                )
        if field == "is_current" and value is True:
            row = self.get_by_id(history_id)
            if row and row["record_type"] != "medication":
                raise ValueError(
                    "is_current=TRUE only allowed for medication records"
                )

        rc = self.execute_returning_rowcount(
            f"UPDATE medical_history SET {field} = %s WHERE history_id = %s",
            (value, history_id),
        )
        if rc == 0:
            raise ValueError(f"Medical history not found: {history_id}")

    # ============================================
    # 写入：状态变更
    # ============================================
    def resolve_condition(
        self, history_id: str, resolved_date: Optional[date] = None
    ) -> None:
        """标记疾病已痊愈。同时把 is_ongoing 置 FALSE。"""
        resolved_date = resolved_date or date.today()
        rc = self.execute_returning_rowcount(
            """
            UPDATE medical_history
            SET status = 'resolved',
                is_ongoing = FALSE,
                resolved_date = %s
            WHERE history_id = %s
            """,
            (resolved_date, history_id),
        )
        if rc == 0:
            raise ValueError(f"Medical history not found: {history_id}")

    def stop_medication(
        self, history_id: str, end_date: Optional[date] = None
    ) -> None:
        """停药。同时把 is_current 置 FALSE。"""
        end_date = end_date or date.today()
        rc = self.execute_returning_rowcount(
            """
            UPDATE medical_history
            SET is_current = FALSE,
                medication_end_date = %s
            WHERE history_id = %s AND record_type = 'medication'
            """,
            (end_date, history_id),
        )
        if rc == 0:
            row = self.get_by_id(history_id)
            if row is None:
                raise ValueError(f"Medical history not found: {history_id}")
            raise ValueError(
                f"Cannot stop medication: record_type is '{row['record_type']}'"
            )

    # ============================================
    # 写入：孕期相关性（Agent 4 用）
    # ============================================
    def set_pregnancy_relevance(
        self,
        history_id: str,
        relevance: str,
        requires_adjustment: bool = False,
        affects_plan: bool = False,
    ) -> None:
        """设置孕期相关性。"""
        allowed = {"contraindicated", "caution", "safe", "monitor", "unknown"}
        if relevance not in allowed:
            raise ValueError(f"Invalid pregnancy_relevance: {relevance}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE medical_history
            SET pregnancy_relevance = %s,
                requires_medication_adjustment = %s,
                affects_pregnancy_plan = %s
            WHERE history_id = %s
            """,
            (relevance, requires_adjustment, affects_plan, history_id),
        )
        if rc == 0:
            raise ValueError(f"Medical history not found: {history_id}")

    def mark_verified(
        self, history_id: str, verified: bool = True
    ) -> None:
        """医生确认。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE medical_history
            SET verified_by_clinician = %s,
                data_source = CASE WHEN %s THEN 'clinician_verified' ELSE data_source END
            WHERE history_id = %s
            """,
            (verified, verified, history_id),
        )
        if rc == 0:
            raise ValueError(f"Medical history not found: {history_id}")

    # ============================================
    # 写入：删除
    # ============================================
    def delete(self, history_id: str) -> None:
        """删除一条记录。"""
        rc = self.execute_returning_rowcount(
            "DELETE FROM medical_history WHERE history_id = %s",
            (history_id,),
        )
        if rc == 0:
            raise ValueError(f"Medical history not found: {history_id}")