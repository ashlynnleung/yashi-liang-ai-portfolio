from repositories.base import BaseRepository, as_jsonb
from typing import Optional


class UserRepository(BaseRepository):
    # ============================================
    # 查询：身份入口
    # ============================================
    def get_by_id(self, user_id: str) -> dict | None:
        """注意：返回所有字段，含 PII。仅内部使用，不要传给 Agent。"""
        return self.query_one(
            "SELECT * FROM users WHERE user_id = %s", (user_id,)
        )

    def get_by_external_id(self, external_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM users WHERE external_id = %s", (external_id,)
        )

    def get_by_anonymous_id(self, anonymous_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM users WHERE anonymous_id = %s", (anonymous_id,)
        )

    def get_by_email(self, email: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM users WHERE email = %s", (email,)
        )

    # ============================================
    # 查询：Profile（不含 PII）
    # ============================================
    def get_profile(self, user_id: str) -> dict | None:
        """返回 Profile 相关字段，不含 email/phone。"""
        return self.query_one("""
            SELECT user_id, age, date_of_birth, display_name,
                   basic_profile, height_cm, weight_kg, bmi,
                   preferred_language, timezone
            FROM users WHERE user_id = %s
        """, (user_id,))

    # ============================================
    # 查询：Consent
    # ============================================
    def get_consent(self, user_id: str) -> dict | None:
        return self.query_one("""
            SELECT allow_record_storage, allow_external_escalation,
                   allow_family_notification, consent_given_at, consent_version
            FROM users WHERE user_id = %s
        """, (user_id,))

    # ============================================
    # 查询：账户状态
    # ============================================
    def get_account_status(self, user_id: str) -> str | None:
        row = self.query_one(
            "SELECT account_status FROM users WHERE user_id = %s", (user_id,)
        )
        return row["account_status"] if row else None

    # ============================================
    # 查询：给 state_loader 用
    # ============================================
    def get_for_shared_state(self, user_id: str) -> dict | None:
        """返回 SharedUserState 需要的字段（无 PII）。"""
        return self.query_one("""
            SELECT user_id,
                   age, date_of_birth, display_name, basic_profile,
                   height_cm, weight_kg, bmi,
                   preferred_language, timezone,
                   allow_record_storage, allow_external_escalation,
                   allow_family_notification, consent_given_at, consent_version
            FROM users WHERE user_id = %s
        """, (user_id,))

    # ============================================
    # 写入：创建
    # ============================================
    def create_user(
        self,
        user_id: Optional[str] = None,
        email: Optional[str] = None,
        external_id: Optional[str] = None,
        anonymous_id: Optional[str] = None,
        preferred_language: str = "en",
        timezone: str = "Asia/Singapore",
        data_source: str = "user_input",
    ) -> str:
        allowed_sources = {"user_input", "hospital_system", "imported", "demo_seed"}
        if data_source not in allowed_sources:
            raise ValueError(f"Invalid data_source: {data_source}")

        row = self.query_one("""
            INSERT INTO users
                (user_id, email, external_id, anonymous_id,
                 preferred_language, timezone, data_source)
            VALUES
                (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s, %s, %s, %s)
            RETURNING user_id
        """, (user_id, email, external_id, anonymous_id,
              preferred_language, timezone, data_source))
        return str(row["user_id"])

    # ============================================
    # 写入：Profile
    # ============================================
    def update_profile_field(self, user_id: str, field: str, value) -> None:
        allowed = {
            "age": (int, 0, 120),
            "date_of_birth": (str, None, None),
            "display_name": (str, None, 100),
            "basic_profile": (dict, None, None),
            "height_cm": (float, 0, 300),
            "weight_kg": (float, 0, 500),
            "preferred_language": (str, None, 10),
            "timezone": (str, None, 50),
        }
        if field not in allowed:
            raise ValueError(f"Field {field} not allowed")

        expected_type, min_val, max_val = allowed[field]
        if not isinstance(value, expected_type):
            raise TypeError(f"{field} must be {expected_type.__name__}")
        if min_val is not None and value < min_val:
            raise ValueError(f"{field} must be >= {min_val}")
        if max_val is not None and value > max_val:
            raise ValueError(f"{field} must be <= {max_val}")

        affected = self.execute_returning_rowcount(
            f"UPDATE users SET {field} = %s WHERE user_id = %s",
            (as_jsonb(value), user_id),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")

    # ============================================
    # 写入：Consent
    # ============================================
    def update_consent(
        self,
        user_id: str,
        allow_record_storage: Optional[bool] = None,
        allow_external_escalation: Optional[bool] = None,
        allow_family_notification: Optional[bool] = None,
        consent_version: Optional[str] = None,
    ) -> None:
        sets = []
        params = []
        if allow_record_storage is not None:
            sets.append("allow_record_storage = %s")
            params.append(allow_record_storage)
        if allow_external_escalation is not None:
            sets.append("allow_external_escalation = %s")
            params.append(allow_external_escalation)
        if allow_family_notification is not None:
            sets.append("allow_family_notification = %s")
            params.append(allow_family_notification)
        if consent_version is not None:
            sets.append("consent_version = %s")
            params.append(consent_version)

        if not sets:
            return

        sets.append("consent_given_at = NOW()")
        params.append(user_id)

        affected = self.execute_returning_rowcount(
            f"UPDATE users SET {', '.join(sets)} WHERE user_id = %s",
            tuple(params),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")

    # ============================================
    # 写入：账户状态
    # ============================================
    def update_account_status(self, user_id: str, status: str) -> None:
        allowed = {"active", "inactive", "suspended", "deleted"}
        if status not in allowed:
            raise ValueError(f"Invalid account_status: {status}")
        affected = self.execute_returning_rowcount(
            "UPDATE users SET account_status = %s WHERE user_id = %s",
            (status, user_id),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")

    def set_email_verified(self, user_id: str, verified: bool = True) -> None:
        affected = self.execute_returning_rowcount(
            "UPDATE users SET email_verified = %s WHERE user_id = %s",
            (verified, user_id),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")

    def set_phone_verified(self, user_id: str, verified: bool = True) -> None:
        affected = self.execute_returning_rowcount(
            "UPDATE users SET phone_verified = %s WHERE user_id = %s",
            (verified, user_id),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")

    def record_login(self, user_id: str) -> None:
        affected = self.execute_returning_rowcount(
            "UPDATE users SET last_login_at = NOW() WHERE user_id = %s",
            (user_id,),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")

    def request_deletion(self, user_id: str) -> None:
        affected = self.execute_returning_rowcount(
            "UPDATE users SET deletion_requested_at = NOW() WHERE user_id = %s",
            (user_id,),
        )
        if affected == 0:
            raise ValueError(f"User not found: {user_id}")