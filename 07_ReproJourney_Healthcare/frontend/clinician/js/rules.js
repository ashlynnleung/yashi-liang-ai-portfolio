// Plain descriptions of rule ids, copied from agents/agent4/risk/rules/risk_rules.yaml (rule table v1).
// A Python test checks every id here exists in that file, so the two cannot drift silently.
export const RULES = {
  'R-RP-06': { level: 'HIGH', text: 'Blood pressure in the severe range (systolic ≥ 160 or diastolic ≥ 110 mmHg)' },
  'R-RP-05': { level: 'MODERATE', text: 'Blood pressure in the range that needs attention (systolic ≥ 140 or diastolic ≥ 90 mmHg)' },
  'R-RP-07': { level: 'MODERATE', text: 'Fasting glucose at the gestational diabetes screening cut-off (≥ 5.1 mmol/L)' },
  'R-RP-01': { level: 'HIGH', text: 'High-risk report marker (positive urine protein, abnormal fetal heart rate monitoring or abnormal amniotic fluid index)' },
  'R-RP-02': { level: 'MODERATE', text: 'Report marker needing attention (low hemoglobin, low platelets, abnormal thyroid, GBS positive or high BMI)' },
  'R-RP-13': { level: 'MODERATE', text: 'Hemoglobin below 11.0 g/dL (anaemia in pregnancy)' },
  'R-RP-14': { level: 'HIGH', text: 'Hemoglobin below 7.0 g/dL (severe anaemia)' },
  'R-RP-15': { level: 'MODERATE', text: 'Platelet count below 150 ×10⁹/L' },
  'R-RP-16': { level: 'HIGH', text: 'Platelet count below 100 ×10⁹/L' },
  'R-RP-17': { level: 'MODERATE', text: 'Fetal heart rate outside 110–160 bpm' },
  'R-RP-12': { level: 'MODERATE', text: 'An earlier severe reading, superseded by a newer reading of the same indicator; recheck advised' },
  'R-SY-01': { level: 'HIGH', text: 'High-risk symptom present (vaginal bleeding, rupture of membranes, severe headache, blurred vision or reduced fetal movement)' },
  'R-SYM-01': { level: 'HIGH', text: 'Persistent abdominal pain with vaginal bleeding in late pregnancy (28 weeks or more)' },
  'R-SY-05': { level: 'HIGH', text: 'A symptom flagged as a red flag upstream that the rule table has no rule for (escalated for safety)' },
  'R-SY-02': { level: 'MODERATE', text: 'Symptom to watch (abdominal pain, dizziness or regular contractions)' },
  'R-GA-01': { level: 'HIGH', text: 'Post-term: gestational week above 42' },
  'R-GA-02': { level: 'MODERATE', text: 'Preterm-related signs before 37 weeks' },
  'R-HX-01': { level: 'MODERATE', text: 'Relevant history (for example preeclampsia, uterine scar, preterm birth or gestational diabetes)' },
};
export const describeRule = (id) => RULES[id] || { level: null, text: 'Rule from the rule table (see risk_rules.yaml)' };
