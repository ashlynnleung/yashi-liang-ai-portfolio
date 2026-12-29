# Merged Agent 4/5 and manual smoke scripts

Automated Agent 4/5 unit and contract tests:

```powershell
python -m unittest discover -s tests -p 'test*.py' -v
```

Run the labelled evaluation (writes its report and results beside the script):

```powershell
python tests/agent4_agent5/evaluation/run_evaluation.py
```

Database/LLM demonstrations are kept under `tests/manual` so test discovery does not trigger writes or model calls. They expect the demo seed user; the Agent 2 confirmation demo writes and confirms a demo symptom, and the follow-up demo may create the no-pregnancy demo user. Run them only against a development database, after configuring `.env`, PostgreSQL, and any required local LLM:

```powershell
python tests/manual/run_orchestrator_demo.py
python tests/manual/run_agent2_confirmation_demo.py
python tests/manual/run_agent3_consult_demo.py
python tests/manual/run_agent3_followup_demo.py
python tests/manual/run_reranking_demo.py
```
