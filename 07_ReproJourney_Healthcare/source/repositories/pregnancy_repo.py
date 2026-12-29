# repositories/pregnancy_repo.py
from datetime import date, datetime
from typing import Optional

from repositories.base import BaseRepository


class PregnancyRepository(BaseRepository):
    # ============================================
    # 查询
    # ============================================
    def get_by_id(self, pregnancy_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM pregnancy_status WHERE pregnancy_id = %s",
            (pregnancy_id,),
        )

    def get_active(self, user_id: str) -> dict | None:
        return self.query_one(
            """
            SELECT * FROM pregnancy_status
            WHERE user_id = %s AND is_active = TRUE
            LIMIT 1
            """,
            (user_id,),
        )

    def get_history(self, user_id: str) -> list[dict]:
        """用户的所有孕次历史（含已结束）。"""
        return self.query_all(
            """
            SELECT * FROM pregnancy_status
            WHERE user_id = %s
            ORDER BY pregnancy_start_date DESC NULLS LAST, created_at DESC
            """,
            (user_id,),
        )

    def get_high_risk(self, user_id: str) -> list[dict]:
        """用户的高危孕次。"""
        return self.query_all(
            """
            SELECT * FROM pregnancy_status
            WHERE user_id = %s AND is_high_risk = TRUE
            ORDER BY created_at DESC
            """,
            (user_id,),
        )

    def get_for_shared_state(self, user_id: str) -> dict | None:
        """SharedUserState 需要的字段。"""
        return self.query_one(
            """
            SELECT pregnancy_id, gestational_week, gestational_day,
                   estimated_due_date, pregnancy_type, conception_method,
                   fetal_count, fetal_heart_rate, is_high_risk,
                   risk_factors, complications,
                   pre_pregnancy_weight_kg, current_weight_kg, height_cm,
                   pre_pregnancy_bmi, current_bmi, weight_gain_kg,
                   gravida, para, pregnancy_outcome, pregnancy_status,
                   is_active
            FROM pregnancy_status
            WHERE user_id = %s AND is_active = TRUE
            LIMIT 1
            """,
            (user_id,),
        )

    # ============================================
    # 写入：创建
    # ============================================
    def create(
        self,
        user_id: str,
        last_menstrual_period: Optional[date] = None,
        estimated_due_date: Optional[date] = None,
        pregnancy_type: str = "unknown",
        conception_method: str = "unknown",
        gravida: Optional[int] = None,
        para: Optional[int] = None,
        height_cm: Optional[float] = None,
        pre_pregnancy_weight_kg: Optional[float] = None,
        previous_pregnancies: int = 0,
        previous_live_births: int = 0,
        previous_miscarriages: int = 0,
        previous_preterm_births: int = 0,
        previous_c_sections: int = 0,
        data_source: str = "user_input",
    ) -> str:
        """创建新孕期。

        会校验 EDD 与 LMP 一致性（schema 约束要求）。
        若两者都提供，必须 EDD = LMP + 280 天。
        """
        # 主动校验 EDD 约束
        if last_menstrual_period and estimated_due_date:
            expected_edd = date.fromordinal(
                last_menstrual_period.toordinal() + 280
            )
            if estimated_due_date != expected_edd:
                raise ValueError(
                    f"EDD inconsistency: with LMP={last_menstrual_period}, "
                    f"expected EDD={expected_edd}, got {estimated_due_date}"
                )

        # 校验 data_source
        allowed_sources = {
            "user_input", "hospital_system", "imported",
            "demo_seed", "calculated"
        }
        if data_source not in allowed_sources:
            raise ValueError(f"Invalid data_source: {data_source}")

        row = self.execute_returning_one(
            """
            INSERT INTO pregnancy_status (
                user_id, last_menstrual_period, estimated_due_date,
                pregnancy_type, conception_method,
                gravida, para, height_cm, pre_pregnancy_weight_kg,
                previous_pregnancies, previous_live_births,
                previous_miscarriages, previous_preterm_births,
                previous_c_sections,
                data_source, is_active, pregnancy_status
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, TRUE, 'active'
            ) RETURNING pregnancy_id
            """,
            (user_id, last_menstrual_period, estimated_due_date,
             pregnancy_type, conception_method,
             gravida, para, height_cm, pre_pregnancy_weight_kg,
             previous_pregnancies, previous_live_births,
             previous_miscarriages, previous_preterm_births,
             previous_c_sections,
             data_source),
        )
        return str(row["pregnancy_id"])

    # ============================================
    # 写入：更新基本字段（白名单 + 类型校验）
    # ============================================
    def update_field(self, pregnancy_id: str, field: str, value) -> None:
        """更新单个字段。白名单 + 类型校验。"""
        allowed = {
            "gestational_week": (int, 0, 45),
            "gestational_day": (int, 0, 6),
            "estimated_due_date": (date, None, None),
            "last_menstrual_period": (date, None, None),
            "conception_date": (date, None, None),
            "pregnancy_start_date": (date, None, None),
            "pregnancy_end_date": (date, None, None),
            "gravida": (int, 0, None),
            "para": (int, 0, None),
            "pregnancy_type": (str, None, None),
            "conception_method": (str, None, None),
            "fetal_count": (int, 0, 8),
            "fetal_position": (str, None, None),
            "fetal_heart_rate": (int, 0, 300),
            "is_high_risk": (bool, None, None),
            "pre_pregnancy_weight_kg": (float, 0, 500),
            "current_weight_kg": (float, 0, 500),
            "height_cm": (float, 0, 300),
            "previous_pregnancies": (int, 0, None),
            "previous_live_births": (int, 0, None),
            "previous_miscarriages": (int, 0, None),
            "previous_preterm_births": (int, 0, None),
            "previous_c_sections": (int, 0, None),
            "obstetric_history_notes": (str, None, None),
            "pregnancy_outcome": (str, None, None),
            "verified_by_clinician": (bool, None, None),
        }
        if field not in allowed:
            raise ValueError(f"Field {field} not allowed")

        expected_type, min_val, max_val = allowed[field]
        if not isinstance(value, expected_type):
            raise TypeError(f"{field} must be {expected_type.__name__}")
        if min_val is not None and value is not None and value < min_val:
            raise ValueError(f"{field} must be >= {min_val}")
        if max_val is not None and value is not None and value > max_val:
            raise ValueError(f"{field} must be <= {max_val}")

        rc = self.execute_returning_rowcount(
            f"UPDATE pregnancy_status SET {field} = %s WHERE pregnancy_id = %s",
            (value, pregnancy_id),
        )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    # ============================================
    # 写入：更新孕周（专门方法，最常用）
    # ============================================
    def update_gestational_age(
        self,
        pregnancy_id: str,
        week: int,
        day: int,
    ) -> None:
        """更新孕周 + 孕天。"""
        if not (0 <= week <= 45):
            raise ValueError(f"gestational_week must be 0-45, got {week}")
        if not (0 <= day <= 6):
            raise ValueError(f"gestational_day must be 0-6, got {day}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE pregnancy_status
            SET gestational_week = %s, gestational_day = %s
            WHERE pregnancy_id = %s
            """,
            (week, day, pregnancy_id),
        )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    # ============================================
    # 写入：B 超提取后更新胎儿信息
    # ============================================
    def update_fetal_info(
        self,
        pregnancy_id: str,
        fetal_count: Optional[int] = None,
        fetal_position: Optional[str] = None,
        fetal_heart_rate: Optional[int] = None,
    ) -> None:
        """B 超报告提取后，更新胎儿信息。只更新传入的字段。"""
        sets = []
        params = []
        if fetal_count is not None:
            if not (0 <= fetal_count <= 8):
                raise ValueError(f"fetal_count out of range: {fetal_count}")
            sets.append("fetal_count = %s")
            params.append(fetal_count)
        if fetal_position is not None:
            sets.append("fetal_position = %s")
            params.append(fetal_position)
        if fetal_heart_rate is not None:
            if not (0 <= fetal_heart_rate <= 300):
                raise ValueError(f"fetal_heart_rate out of range: {fetal_heart_rate}")
            sets.append("fetal_heart_rate = %s")
            params.append(fetal_heart_rate)

        if not sets:
            return
        params.append(pregnancy_id)

        rc = self.execute_returning_rowcount(
            f"UPDATE pregnancy_status SET {', '.join(sets)} WHERE pregnancy_id = %s",
            tuple(params),
        )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    # ============================================
    # 写入：Agent 4 更新风险因素和并发症
    # ============================================
    def update_risk_factors(
        self,
        pregnancy_id: str,
        risk_factors: list,
        complications: Optional[list] = None,
    ) -> None:
        """Agent 4 更新风险因素和并发症。"""
        if complications is None:
            rc = self.execute_returning_rowcount(
                """
                UPDATE pregnancy_status SET risk_factors = %s
                WHERE pregnancy_id = %s
                """,
                (risk_factors, pregnancy_id),
            )
        else:
            rc = self.execute_returning_rowcount(
                """
                UPDATE pregnancy_status
                SET risk_factors = %s, complications = %s
                WHERE pregnancy_id = %s
                """,
                (risk_factors, complications, pregnancy_id),
            )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    def mark_high_risk(self, pregnancy_id: str, is_high_risk: bool = True) -> None:
        rc = self.execute_returning_rowcount(
            "UPDATE pregnancy_status SET is_high_risk = %s WHERE pregnancy_id = %s",
            (is_high_risk, pregnancy_id),
        )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    # ============================================
    # 写入：生命周期（关键）
    # ============================================
    def end_pregnancy(
        self,
        pregnancy_id: str,
        outcome: str,
        end_date: Optional[date] = None,
    ) -> None:
        """结束孕期（分娩/流产/终止）。

        会同时设：
        - pregnancy_outcome（结果）
        - pregnancy_end_date
        - is_active = FALSE
        - pregnancy_status = 'completed' 或 'ended'
        """
        allowed_outcomes = {
            "live_birth", "miscarriage", "stillbirth",
            "termination", "ectopic", "unknown"
        }
        if outcome not in allowed_outcomes:
            raise ValueError(f"Invalid outcome: {outcome}")

        # 'ongoing' 不能作为结束结果
        status = "completed" if outcome == "live_birth" else "ended"
        end_date = end_date or date.today()

        rc = self.execute_returning_rowcount(
            """
            UPDATE pregnancy_status
            SET pregnancy_outcome = %s,
                pregnancy_end_date = %s,
                is_active = FALSE,
                pregnancy_status = %s
            WHERE pregnancy_id = %s
            """,
            (outcome, end_date, status, pregnancy_id),
        )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    def deactivate(self, pregnancy_id: str) -> None:
        """仅切换 is_active=FALSE（比如用户切换孕次，但不结束）。

        注意：约束 chk_active_status_consistency 要求
        is_active=FALSE 时，pregnancy_status 可以是任何值。
        """
        rc = self.execute_returning_rowcount(
            """
            UPDATE pregnancy_status
            SET is_active = FALSE
            WHERE pregnancy_id = %s
            """,
            (pregnancy_id,),
        )
        if rc == 0:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")

    def activate(self, pregnancy_id: str) -> None:
        """切换为活跃孕次。

        注意：部分唯一索引 idx_unique_active_pregnancy 保证
        一个用户只有一个 is_active=TRUE，所以先把其他置 FALSE。
        """
        # 先查 pregnancy_id 对应的 user_id
        row = self.query_one(
            "SELECT user_id FROM pregnancy_status WHERE pregnancy_id = %s",
            (pregnancy_id,),
        )
        if row is None:
            raise ValueError(f"Pregnancy not found: {pregnancy_id}")
        user_id = row["user_id"]

        with self._cursor() as cur:
            # 1. 把该用户的其他孕次置 FALSE
            cur.execute(
                """
                UPDATE pregnancy_status
                SET is_active = FALSE
                WHERE user_id = %s AND is_active = TRUE
                """,
                (user_id,),
            )
            # 2. 把目标孕次置 TRUE，并且 pregnancy_status 必须是 'active'
            cur.execute(
                """
                UPDATE pregnancy_status
                SET is_active = TRUE, pregnancy_status = 'active'
                WHERE pregnancy_id = %s
                """,
                (pregnancy_id,),
            )