"""Sanity-check vector retrieval against the imported knowledge base (needs Ollama).

Embeds a few questions with the configured model and prints the top hits, so
the backup's embedding space can be compared with the configured embedding model.
"""
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run from any folder, without PYTHONPATH

import psycopg  # noqa: E402

from config import settings  # noqa: E402
from knowledge.embedding import embed_text  # noqa: E402

QUESTIONS = [
    "What blood pressure level in pregnancy needs urgent attention?",
    "How is gestational diabetes screened with a glucose tolerance test?",
    "Which medicines are unsafe to take during pregnancy?",
]

with psycopg.connect(settings.database_url) as conn:
    print("sources:", conn.execute(
        "select count(distinct source_doc), count(*) from knowledge_chunks").fetchone())
    for q in QUESTIONS:
        t = time.time()
        vec = "[" + ",".join(f"{x:.6f}" for x in embed_text(q)) + "]"
        rows = conn.execute(
            "select source_doc, section, 1 - (embedding <=> %s::vector) as sim, left(content, 90) "
            "from knowledge_chunks order by embedding <=> %s::vector limit 3", (vec, vec)).fetchall()
        print(f"\nQ: {q}  ({time.time() - t:.1f}s)")
        for src, sec, sim, text in rows:
            print(f"  {sim:.3f} | {src[:40]} | {(sec or '')[:30]} | {text!r}")
