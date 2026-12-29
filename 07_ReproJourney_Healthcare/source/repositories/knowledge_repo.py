# repositories/knowledge_repo.py
import json
from typing import Optional

from repositories.base import BaseRepository


class KnowledgeRepository(BaseRepository):
    # ============================================
    # 查询：语义检索
    # ============================================
    def search_similar(
        self,
        embedding: list[float],
        top_k: int = 5,
        min_similarity: Optional[float] = None,
    ) -> list[dict]:
        """pgvector 余弦相似度检索。

        Args:
            embedding: 查询向量（768 维，与 knowledge_chunks.embedding 一致）
            top_k: 返回条数
            min_similarity: 最低相似度阈值（0-1），低于此值的不返回

        返回：[{chunk_id, source_doc, section, page, content, similarity}]
        """
        if min_similarity is not None:
            sql = """
            SELECT chunk_id, source_doc, section, page, content,
                   1 - (embedding <=> %s::vector) AS similarity
            FROM knowledge_chunks
            WHERE 1 - (embedding <=> %s::vector) >= %s
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """
            return self.query_all(
                sql, (embedding, embedding, min_similarity, embedding, top_k)
            )
        else:
            sql = """
            SELECT chunk_id, source_doc, section, page, content,
                   1 - (embedding <=> %s::vector) AS similarity
            FROM knowledge_chunks
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """
            return self.query_all(sql, (embedding, embedding, top_k))

    # ============================================
    # 查询：按 ID / 来源
    # ============================================
    def get_by_id(self, chunk_id: str) -> dict | None:
        return self.query_one(
            """
            SELECT chunk_id, source_doc, section, page, content,
                   token_count, metadata, created_at
            FROM knowledge_chunks
            WHERE chunk_id = %s
            """,
            (chunk_id,),
        )

    def get_by_chunk_ids(self, chunk_ids: list[str]) -> list[dict]:
        """按 chunk_id 批量查，用于 evidence 补全。"""
        if not chunk_ids:
            return []
        return self.query_all(
            """
            SELECT chunk_id, source_doc, section, page, content,
                   token_count, metadata
            FROM knowledge_chunks
            WHERE chunk_id = ANY(%s)
            """,
            (chunk_ids,),
        )

    def get_by_source_doc(self, source_doc: str) -> list[dict]:
        """按来源文档查所有 chunk。"""
        return self.query_all(
            """
            SELECT chunk_id, section, page, content, token_count
            FROM knowledge_chunks
            WHERE source_doc = %s
            ORDER BY page NULLS LAST, section NULLS LAST, chunk_id
            """,
            (source_doc,),
        )

    def count(self) -> int:
        return self.query_scalar("SELECT COUNT(*) FROM knowledge_chunks") or 0

    def list_sources(self) -> list[dict]:
        """列出所有来源文档及其 chunk 数。"""
        return self.query_all(
            """
            SELECT source_doc,
                   COUNT(*) AS chunk_count,
                   MAX(created_at) AS last_ingested_at
            FROM knowledge_chunks
            GROUP BY source_doc
            ORDER BY source_doc
            """
        )

    # ============================================
    # 查询：全文检索（备用/混合检索用）
    # ============================================
    def search_by_fts(self, query: str, top_k: int = 5) -> list[dict]:
        """全文检索。用于混合检索的第二路召回。"""
        return self.query_all(
            """
            SELECT chunk_id, source_doc, section, page, content,
                   ts_rank(to_tsvector('english', content),
                           plainto_tsquery('english', %s)) AS rank
            FROM knowledge_chunks
            WHERE to_tsvector('english', content) @@ plainto_tsquery('english', %s)
            ORDER BY rank DESC
            LIMIT %s
            """,
            (query, query, top_k),
        )

    # ============================================
    # 写入：ingest 用
    # ============================================
    def insert_chunk(
        self,
        chunk_id: str,
        source_doc: str,
        content: str,
        embedding: list[float],
        section: Optional[str] = None,
        page: Optional[int] = None,
        token_count: Optional[int] = None,
        metadata: Optional[dict] = None,
    ) -> None:
        """插入一个 chunk。"""
        self.execute_returning_rowcount(
            """
            INSERT INTO knowledge_chunks (
                chunk_id, source_doc, section, page, content,
                embedding, token_count, metadata
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (chunk_id, source_doc, section, page, content,
             embedding, token_count, json.dumps(metadata or {})),
        )

    def upsert_chunk(
        self,
        chunk_id: str,
        source_doc: str,
        content: str,
        embedding: list[float],
        section: Optional[str] = None,
        page: Optional[int] = None,
        token_count: Optional[int] = None,
        metadata: Optional[dict] = None,
    ) -> None:
        """插入或更新 chunk（按 chunk_id）。

        ingest 重跑时用，避免重复插入。
        """
        self.execute_returning_rowcount(
            """
            INSERT INTO knowledge_chunks (
                chunk_id, source_doc, section, page, content,
                embedding, token_count, metadata
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (chunk_id) DO UPDATE SET
                source_doc = EXCLUDED.source_doc,
                section = EXCLUDED.section,
                page = EXCLUDED.page,
                content = EXCLUDED.content,
                embedding = EXCLUDED.embedding,
                token_count = EXCLUDED.token_count,
                metadata = EXCLUDED.metadata,
                updated_at = NOW()
            """,
            (chunk_id, source_doc, section, page, content,
             embedding, token_count, json.dumps(metadata or {})),
        )


    def bulk_upsert_chunks(self, chunks: list[dict]) -> int:
        if not chunks:
            return 0

        sql = """
        INSERT INTO knowledge_chunks (
            chunk_id, source_doc, section, page, content,
            embedding, token_count, metadata
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (chunk_id) DO UPDATE SET
            source_doc = EXCLUDED.source_doc,
            section = EXCLUDED.section,
            page = EXCLUDED.page,
            content = EXCLUDED.content,
            embedding = EXCLUDED.embedding,
            token_count = EXCLUDED.token_count,
            metadata = EXCLUDED.metadata,
            updated_at = NOW()
        """

        params_list = []
        for c in chunks:
            embedding = c["embedding"]
            if isinstance(embedding, list):
                embedding = "[" + ",".join(str(float(x)) for x in embedding) + "]"

            metadata = c.get("metadata") or {}
            if isinstance(metadata, dict):
                metadata = json.dumps(metadata)

            params_list.append((
                c["chunk_id"],
                c["source_doc"],
                c.get("section"),
                c.get("page"),
                c["content"],
                embedding,
                c.get("token_count"),
                metadata,
            ))

        with self._cursor() as cur:
            cur.executemany(sql, params_list)
            return len(params_list)

    def delete_by_source_doc(self, source_doc: str) -> int:
        """删除某来源文档的所有 chunk。ingest 重跑前清理用。"""
        return self.execute_returning_rowcount(
            "DELETE FROM knowledge_chunks WHERE source_doc = %s",
            (source_doc,),
        )

    def delete_by_chunk_id(self, chunk_id: str) -> int:
        return self.execute_returning_rowcount(
            "DELETE FROM knowledge_chunks WHERE chunk_id = %s",
            (chunk_id,),
        )
