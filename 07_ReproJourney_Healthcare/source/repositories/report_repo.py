# repositories/report_repo.py
from datetime import date, datetime
from typing import Optional

from repositories.base import BaseRepository, as_jsonb

class ReportRepository(BaseRepository):
    # ============================================
    # 查询：单条 / 列表
    # ============================================
    def get_by_id(self, report_id: str) -> dict | None:
        return self.query_one(
            "SELECT * FROM reports WHERE report_id = %s", (report_id,)
        )

    def get_by_user(self, user_id: str) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s
            ORDER BY report_date DESC
            """,
            (user_id,),
        )

    def get_recent(self, user_id: str, limit: int = 20) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s
            ORDER BY report_date DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_by_pregnancy(self, pregnancy_id: str) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE pregnancy_id = %s
            ORDER BY report_date DESC
            """,
            (pregnancy_id,),
        )

    def get_by_type(self, user_id: str, report_type: str) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s AND report_type = %s
            ORDER BY report_date DESC
            """,
            (user_id, report_type),
        )

    def get_by_date_range(
        self, user_id: str, start: date, end: date
    ) -> list[dict]:
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s AND report_date >= %s AND report_date < %s
            ORDER BY report_date DESC
            """,
            (user_id, start, end),
        )

    # ============================================
    # 查询：去重
    # ============================================
    def get_by_file_hash(self, user_id: str, file_hash: str) -> dict | None:
        """按文件哈希查，用于上传去重。"""
        return self.query_one(
            """
            SELECT * FROM reports
            WHERE user_id = %s AND file_hash = %s
            LIMIT 1
            """,
            (user_id, file_hash),
        )

    # ============================================
    # 查询：处理状态
    # ============================================
    def get_pending_ocr(self, limit: int = 50) -> list[dict]:
        """待 OCR 处理的报告。后台任务用。"""
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE ocr_status = 'pending'
            ORDER BY created_at ASC
            LIMIT %s
            """,
            (limit,),
        )

    def get_pending_confirmation(self, user_id: str) -> list[dict]:
        """待用户确认的报告。"""
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s AND user_confirmation_status = 'pending'
            ORDER BY report_date DESC
            """,
            (user_id,),
        )

    def get_abnormal(self, user_id: str, limit: int = 20) -> list[dict]:
        """有异常发现的报告。Agent 4 用。"""
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s AND has_abnormal_findings = TRUE
            ORDER BY report_date DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    def get_by_gestational_week(
        self, user_id: str, week: int, tolerance: int = 1
    ) -> list[dict]:
        """按孕周查报告（用于对比同一孕周的多次检查）。"""
        return self.query_all(
            """
            SELECT * FROM reports
            WHERE user_id = %s
              AND gestational_week_at_report BETWEEN %s AND %s
            ORDER BY report_date DESC
            """,
            (user_id, week - tolerance, week + tolerance),
        )

    # ============================================
    # 查询：给 state_loader 用
    # ============================================
    def get_for_shared_state(self, user_id: str, limit: int = 20) -> list[dict]:
        """返回 SharedUserState 需要的字段。

        含结构化指标 extracted_data 与 OCR 可信度/确认状态（Agent 4 依赖），
        但不含 ocr_raw_text 这类大段原文。
        """
        return self.query_all(
            """
            SELECT report_id, report_type, report_date,
                   report_title, hospital_name, department,
                   extracted_data,
                   ocr_status, ocr_confidence,
                   gestational_week_at_report, fetal_count,
                   fetal_heart_rate, estimated_fetal_weight_g,
                   has_abnormal_findings, abnormal_findings,
                   source_file, verified_by_clinician,
                   user_confirmation_status, user_confirmed_at
            FROM reports
            WHERE user_id = %s AND withdrawn_at IS NULL
            ORDER BY report_date DESC
            LIMIT %s
            """,
            (user_id, limit),
        )

    # ============================================
    # 写入：插入
    # ============================================
    def insert(self, report: dict) -> str:
        """插入报告。必填：user_id, report_type, report_date。"""
        # 校验必填
        for required in ("user_id", "report_type", "report_date"):
            if required not in report or report[required] is None:
                raise ValueError(f"Missing required field: {required}")

        defaults = {
            "pregnancy_id": None,
            "report_time": None,
            "report_title": None,
            "hospital_name": None,
            "department": None,
            "ordering_physician": None,
            "performing_physician": None,
            "lab_reference_number": None,
            "source_file": None,
            "file_format": None,
            "file_size_bytes": None,
            "file_hash": None,
            "file_storage_url": None,
            "page_count": None,
            "data_source": "user_upload",
            "ocr_status": "pending",
            "ocr_completed_at": None,
            "ocr_confidence": None,
            "ocr_engine": None,
            "ocr_raw_text": None,
            "extraction_version": None,
            "extracted_data": {},
            "extracted_data_schema_version": None,
            "gestational_week_at_report": None,
            "fetal_count": None,
            "fetal_heart_rate": None,
            "estimated_fetal_weight_g": None,
            "has_abnormal_findings": False,
            "abnormal_findings": [],
            "verified_by_clinician": False,
            "verified_at": None,
            "verified_by": None,
            "clinician_notes": None,
            "user_confirmation_status": "pending",
            "user_confirmed_at": None,
            "retention_until": None,
        }
        params = {**defaults, **report}

        # JSONB 列必须显式适配，否则 psycopg 无法绑定 dict、会把 list 当数组
        for f in ("extracted_data", "abnormal_findings"):
            params[f] = as_jsonb(params.get(f))

        sql = """
        INSERT INTO reports (
            user_id, pregnancy_id,
            report_type, report_date, report_time, report_title,
            hospital_name, department,
            ordering_physician, performing_physician, lab_reference_number,
            source_file, file_format, file_size_bytes, file_hash,
            file_storage_url, page_count, data_source,
            ocr_status, ocr_completed_at, ocr_confidence,
            ocr_engine, ocr_raw_text, extraction_version,
            extracted_data, extracted_data_schema_version,
            gestational_week_at_report, fetal_count,
            fetal_heart_rate, estimated_fetal_weight_g,
            has_abnormal_findings, abnormal_findings,
            verified_by_clinician, verified_at, verified_by, clinician_notes,
            user_confirmation_status, user_confirmed_at,
            retention_until
        ) VALUES (
            %(user_id)s, %(pregnancy_id)s,
            %(report_type)s, %(report_date)s, %(report_time)s, %(report_title)s,
            %(hospital_name)s, %(department)s,
            %(ordering_physician)s, %(performing_physician)s, %(lab_reference_number)s,
            %(source_file)s, %(file_format)s, %(file_size_bytes)s, %(file_hash)s,
            %(file_storage_url)s, %(page_count)s, %(data_source)s,
            %(ocr_status)s, %(ocr_completed_at)s, %(ocr_confidence)s,
            %(ocr_engine)s, %(ocr_raw_text)s, %(extraction_version)s,
            %(extracted_data)s, %(extracted_data_schema_version)s,
            %(gestational_week_at_report)s, %(fetal_count)s,
            %(fetal_heart_rate)s, %(estimated_fetal_weight_g)s,
            %(has_abnormal_findings)s, %(abnormal_findings)s,
            %(verified_by_clinician)s, %(verified_at)s, %(verified_by)s, %(clinician_notes)s,
            %(user_confirmation_status)s, %(user_confirmed_at)s,
            %(retention_until)s
        ) RETURNING report_id
        """
        row = self.execute_returning_one(sql, params)
        return str(row["report_id"])

    # ============================================
    # 写入：OCR 结果
    # ============================================
    def update_ocr_result(
        self,
        report_id: str,
        ocr_status: str,
        ocr_raw_text: Optional[str] = None,
        ocr_confidence: Optional[float] = None,
        ocr_engine: Optional[str] = None,
        extraction_version: Optional[str] = None,
    ) -> None:
        """OCR 完成后更新。"""
        allowed = {"pending", "processing", "completed", "failed",
                   "manual_review", "not_applicable"}
        if ocr_status not in allowed:
            raise ValueError(f"Invalid ocr_status: {ocr_status}")

        rc = self.execute_returning_rowcount(
            """
            UPDATE reports
            SET ocr_status = %s,
                ocr_completed_at = CASE WHEN %s = 'completed' THEN NOW() ELSE ocr_completed_at END,
                ocr_raw_text = COALESCE(%s, ocr_raw_text),
                ocr_confidence = COALESCE(%s, ocr_confidence),
                ocr_engine = COALESCE(%s, ocr_engine),
                extraction_version = COALESCE(%s, extraction_version)
            WHERE report_id = %s
            """,
            (ocr_status, ocr_status, ocr_raw_text, ocr_confidence,
             ocr_engine, extraction_version, report_id),
        )
        if rc == 0:
            raise ValueError(f"Report not found: {report_id}")

    # ============================================
    # 写入：结构化提取
    # ============================================
    def update_extraction(
        self,
        report_id: str,
        extracted_data: dict,
        schema_version: Optional[str] = None,
        gestational_week_at_report: Optional[int] = None,
        fetal_count: Optional[int] = None,
        fetal_heart_rate: Optional[int] = None,
        estimated_fetal_weight_g: Optional[int] = None,
        has_abnormal_findings: bool = False,
        abnormal_findings: Optional[list] = None,
    ) -> None:
        """Agent 2 提取完成后写入结构化数据。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE reports
            SET extracted_data = %s,
                extracted_data_schema_version = %s,
                gestational_week_at_report = %s,
                fetal_count = %s,
                fetal_heart_rate = %s,
                estimated_fetal_weight_g = %s,
                has_abnormal_findings = %s,
                abnormal_findings = %s
            WHERE report_id = %s
            """,
            (as_jsonb(extracted_data), schema_version,
             gestational_week_at_report, fetal_count,
             fetal_heart_rate, estimated_fetal_weight_g,
             has_abnormal_findings, as_jsonb(abnormal_findings or []),
             report_id),
        )
        if rc == 0:
            raise ValueError(f"Report not found: {report_id}")

    # ============================================
    # 写入：医生确认
    # ============================================
    def mark_verified(
        self,
        report_id: str,
        verified_by: str,
        notes: Optional[str] = None,
    ) -> None:
        """医生确认。会同时设 verified_at（约束要求）。"""
        rc = self.execute_returning_rowcount(
            """
            UPDATE reports
            SET verified_by_clinician = TRUE,
                verified_at = NOW(),
                verified_by = %s,
                clinician_notes = COALESCE(%s, clinician_notes)
            WHERE report_id = %s
            """,
            (verified_by, notes, report_id),
        )
        if rc == 0:
            raise ValueError(f"Report not found: {report_id}")

    # ============================================
    # 写入：用户确认
    # ============================================
    def confirm_by_user(self, report_id: str, edited: bool = False) -> None:
        """用户确认。edited=True 表示用户修改后确认。
        约束要求：confirmed/edited 都必须有 user_confirmed_at。"""
        status = "edited" if edited else "confirmed"
        rc = self.execute_returning_rowcount(
            """
            UPDATE reports
            SET user_confirmation_status = %s,
                user_confirmed_at = NOW()
            WHERE report_id = %s
            """,
            (status, report_id),
        )
        if rc == 0:
            raise ValueError(f"Report not found: {report_id}")

    def reject_by_user(self, report_id: str) -> None:
        rc = self.execute_returning_rowcount(
            """
            UPDATE reports
            SET user_confirmation_status = 'rejected'
            WHERE report_id = %s
            """,
            (report_id,),
        )
        if rc == 0:
            raise ValueError(f"Report not found: {report_id}")