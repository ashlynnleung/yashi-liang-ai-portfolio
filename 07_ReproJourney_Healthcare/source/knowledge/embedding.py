# knowledge/embedding.py
"""Embedding 封装，供 ingest 和 retrieval 共用。"""
from llm.client import embed as llm_embed, embed_batch as llm_embed_batch


def embed_text(text: str) -> list[float]:
    return llm_embed(text)


def embed_batch(texts: list[str]) -> list[list[float]]:
    return llm_embed_batch(texts)