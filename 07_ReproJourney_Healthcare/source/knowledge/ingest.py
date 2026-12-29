# knowledge/ingest.py
"""
知识库离线导入。

流程：
1. 读取 sources/ 下的 markdown
2. 切片
3. 批量 embedding
4. 写入 knowledge_chunks 表

运行：
    python -m knowledge.ingest               # 导入所有
    python -m knowledge.ingest --file x.md   # 导入单个
    python -m knowledge.ingest --clear       # 清空后导入
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from config import settings
from knowledge.chunking import chunk_file, Chunk
from knowledge.embedding import embed_batch
from repositories.knowledge_repo import KnowledgeRepository


logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


SOURCES_DIR = Path(settings.knowledge_sources_dir)


def ingest_file(path: Path, replace: bool = True) -> int:
    """导入单个文件，返回写入的 chunk 数。

    Args:
        path: markdown / txt 文件路径
        replace: True 时先删同 source_doc 的旧 chunk（幂等）
    """
    path = path.resolve()
    # source_doc 用相对路径，便于跨机器一致
    try:
        source_doc = str(path.relative_to(SOURCES_DIR.resolve()))
    except ValueError:
        source_doc = path.name

    logger.info("Ingesting: %s", source_doc)

    # 1. 切片
    chunks: list[Chunk] = chunk_file(str(path))
    if not chunks:
        logger.warning("No chunks from %s", path)
        return 0
    logger.info("  %d chunks", len(chunks))

    # 2. 批量 embedding（分批，避免请求过大）
    texts = [c.content for c in chunks]
    embeddings: list[list[float]] = []
    BATCH = 20
    for i in range(0, len(texts), BATCH):
        batch = texts[i:i + BATCH]
        embeddings.extend(embed_batch(batch))
    logger.info("  %d embeddings", len(embeddings))

    # 3. 写入（先删后写，幂等）
    repo = KnowledgeRepository()
    if replace:
        deleted = repo.delete_by_source_doc(source_doc)
        if deleted:
            logger.info("  deleted %d old chunks", deleted)

    chunk_id_prefix = path.stem  # 如 "edema_guidelines"
    records = []
    for idx, (c, emb) in enumerate(zip(chunks, embeddings)):
        records.append({
            "chunk_id": f"{chunk_id_prefix}_{idx:05d}",
            "source_doc": source_doc,
            "section": c.section,
            "page": c.page,
            "content": c.content,
            "embedding": emb,
            "token_count": len(c.content) // 4,   # 粗略估计
            "metadata": c.metadata or {},
        })

    n = repo.bulk_upsert_chunks(records)
    logger.info("  wrote %d chunks", n)
    return n


def ingest_all(replace: bool = True) -> int:
    """导入 sources/ 下所有 .md / .txt。"""
    if not SOURCES_DIR.exists():
        logger.error("Sources dir not found: %s", SOURCES_DIR)
        return 0

    total = 0
    for path in sorted(SOURCES_DIR.rglob("*")):
        if path.suffix.lower() not in {".md", ".txt"}:
            continue
        try:
            total += ingest_file(path, replace=replace)
        except Exception:
            logger.exception("Failed to ingest %s", path)

    logger.info("Done. Total chunks: %d", total)
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=str, help="只导入单个文件")
    parser.add_argument("--no-replace", action="store_true",
                        help="不删旧 chunk（默认会删）")
    args = parser.parse_args()

    replace = not args.no_replace

    if args.file:
        n = ingest_file(Path(args.file), replace=replace)
        logger.info("Ingested: %d chunks", n)
    else:
        ingest_all(replace=replace)


if __name__ == "__main__":
    main()