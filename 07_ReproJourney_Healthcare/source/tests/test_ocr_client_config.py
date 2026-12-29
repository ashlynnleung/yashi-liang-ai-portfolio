"""Regression: the OCR LLM client must read llm_* settings (it once referenced
the non-existent settings.ollama_base_url and crashed before building the client).
OCR_LLM_FALLBACK must stay off by default so no model calls are made unasked."""
from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")


class OcrClientConfigTests(unittest.TestCase):
    def test_llm_client_uses_llm_base_url(self):
        from config import settings
        from tools import ocr_extraction_tool as ocr

        with mock.patch.object(ocr, "_llm_client", None), \
                mock.patch.object(ocr, "OpenAI") as openai_cls:
            client = ocr._get_llm_client()
        openai_cls.assert_called_once()
        kwargs = openai_cls.call_args.kwargs
        self.assertEqual(kwargs["base_url"], settings.llm_base_url)
        self.assertEqual(kwargs["timeout"], settings.llm_timeout_seconds)
        self.assertIs(client, openai_cls.return_value)

    def test_llm_fallback_default_stays_off(self):
        from config import Settings

        self.assertFalse(Settings.model_fields["ocr_llm_fallback"].default)


if __name__ == "__main__":
    unittest.main()
