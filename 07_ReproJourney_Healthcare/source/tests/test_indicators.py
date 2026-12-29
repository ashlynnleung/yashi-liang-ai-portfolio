"""Batch 8: every indicator on the CBC and antenatal-visit samples is read, with the right unit handling."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://u:p@localhost:5432/unit_test")

from tools.ocr_extraction_tool import extract_from_file, extract_from_text, extract_typed_values

ROOT = Path(__file__).resolve().parent.parent
HS = ROOT / "test_data" / "hospital_style"

CBC_EXPECTED = {
    "wbc_k_ul": 9.22, "rbc_million_ul": 3.62, "hemoglobin_g_dl": 9.6, "hematocrit_pct": 29.5, "mcv_fl": 81.5, "mch_pg": 26.5,
    "mchc_g_dl": 32.5, "rdw_cv_pct": 12.4, "platelet_count_k_ul": 98, "plateletcrit_pct": 0.12, "mpv_fl": 8.9, "pdw_pct": 9.1,
    "neutrophil_pct": 72.1, "lymphocyte_pct": 23.3, "monocyte_pct": 3.9, "eosinophil_pct": 0.5, "basophil_pct": 0.2,
    "neutrophil_abs_k_ul": 6.64, "lymphocyte_abs_k_ul": 2.15, "monocyte_abs_k_ul": 0.36, "eosinophil_abs_k_ul": 0.05,
    "basophil_abs_k_ul": 0.02,
}


def read(text):
    return extract_from_text(text)["extracted_data"]


class IndicatorRuleTests(unittest.TestCase):
    def test_label_variants(self):
        r = read("Mean Corpuscular Volume (MCV) 81.5 L 82.0-100.0 fL\nMeanCorpuscularHaemoglobin(MCH) 26.5 27.0-34.0 pg\n"
                 "Red Cell Distribution Width (RDW-CV) 12.4 11.5-15.5 %\nPlateletcrit (PCT) 0.12 L 0.15-0.32 %\n"
                 "Mean Platelet Volume (MPV) 8.9 7.5-13.0 fL\nPlatelet Distribution Width (PDW) 9.1 L 10.0-18.0 %")
        self.assertEqual((r["mcv_fl"], r["mch_pg"], r["rdw_cv_pct"], r["plateletcrit_pct"], r["mpv_fl"], r["pdw_pct"]),
                         (81.5, 26.5, 12.4, 0.12, 8.9, 9.1))

    def test_differential_percent_and_absolute_are_kept_apart(self):
        r = read("Neutrophils % 72.1 40.0-75.0 %\nNeutrophils, absolute 6.64 H 1.80-6.30 x10^9/L\n"
                 "Absolute Lymphocyte Count 2.15 1.10-3.20\nLymphocyte percentage 23.3 %")
        self.assertEqual((r["neutrophil_pct"], r["neutrophil_abs_k_ul"]), (72.1, 6.64))
        self.assertEqual((r["lymphocyte_abs_k_ul"], r["lymphocyte_pct"]), (2.15, 23.3))

    def test_mchc_is_only_read_in_g_dl_never_converted(self):
        self.assertEqual(read("Mean Corpuscular Hb Conc. (MCHC) 32.5 31.6-35.4 g/dL")["mchc_g_dl"], 32.5)
        self.assertNotIn("mchc_g_dl", read("MCHC 334 316-354 g/L"))      # Chinese-style g/L: 334 would be 33.4, so it is not guessed

    def test_rdw_sd_and_bare_pct_are_not_mistaken_for_the_cv_or_plateletcrit(self):
        r = read("RDW-SD 42.1 fL\nPCT 0.05 ng/mL")
        self.assertNotIn("rdw_cv_pct", r)
        self.assertNotIn("plateletcrit_pct", r)

    def test_antenatal_visit_lines(self):
        r = read("Maternal Weight 68.5 kg\nFundal Height 25 24-28 cm\nFetal HeartRate 148 110-160 bpm")
        self.assertEqual((r["maternal_weight_kg"], r["fundal_height_cm"], r["fetal_heart_rate"]), (68.5, 25, 148))
        self.assertNotIn("maternal_weight_kg", read("Weight 150 lbs"))       # other units are not converted

    def test_typed_numbers_can_include_the_blood_count_but_not_weight(self):
        r = extract_typed_values("MCV 81.5 fL. Neutrophils % 72.1. Maternal Weight 68.5 kg.")["extracted_data"]
        self.assertEqual((r["mcv_fl"], r["neutrophil_pct"]), (81.5, 72.1))
        self.assertNotIn("maternal_weight_kg", r)


@unittest.skipUnless((HS / "cbc_report_sample.pdf").exists(), "run scripts/make_hospital_style_reports.py first")
class SampleReportTests(unittest.TestCase):
    def test_cbc_pdf_gives_all_22_values(self):
        r = extract_from_file(str(HS / "cbc_report_sample.pdf"))["extracted_data"]
        self.assertEqual({k: r.get(k) for k in CBC_EXPECTED}, CBC_EXPECTED)

    def test_cbc_simulated_photo_gives_all_22_values(self):
        r = extract_from_file(str(HS / "cbc_report_sample_phone_photo_simulated.jpg"))["extracted_data"]
        self.assertEqual({k: r.get(k) for k in CBC_EXPECTED}, CBC_EXPECTED)

    def test_antenatal_pdf_gives_every_line(self):
        r = extract_from_file(str(HS / "antenatal_visit_sample.pdf"))["extracted_data"]
        self.assertEqual((r["gestational_week"], r["systolic_bp"], r["diastolic_bp"], r["fasting_glucose"]), (26, 164, 108, 5.4))
        self.assertEqual((r["fetal_heart_rate"], r["maternal_weight_kg"], r["fundal_height_cm"]), (148, 68.5, 25))


if __name__ == "__main__":
    unittest.main()
