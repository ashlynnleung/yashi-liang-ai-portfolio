# llm/client.py
"""
统一 LLM / Embedding 客户端。直连 HTTP，走 OpenAI 兼容协议。

支持：
- Ollama        http://localhost:11434/v1
- OpenAI        https://api.openai.com/v1
- DeepSeek      https://api.deepseek.com/v1
- 智谱 GLM      https://open.bigmodel.cn/api/paas/v4
- 通义千问      https://dashscope.aliyuncs.com/compatible-mode/v1

切换：改 .env 里 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import httpx

from config import settings


logger = logging.getLogger(__name__)


_http_client: Optional[httpx.Client] = None


def _get_http() -> httpx.Client:
    global _http_client
    if _http_client is None:
        _http_client = httpx.Client(
            timeout=settings.llm_timeout_seconds,
            headers={"Content-Type": "application/json"},
        )
    return _http_client


def close_http() -> None:
    global _http_client
    if _http_client is not None:
        _http_client.close()
        _http_client = None


def _auth_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


# ============================================
# Chat
# ============================================
def chat(
    messages: list[dict],
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    json_mode: bool = False,
) -> str:
    model = model or settings.llm_model
    temperature = (
        temperature if temperature is not None else settings.llm_temperature
    )
    max_tokens = max_tokens or settings.llm_max_tokens

    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    resp = _get_http().post(
        url, json=payload, headers=_auth_headers(settings.llm_api_key)
    )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


# ============================================
# Embedding
# ============================================
def embed(text: str, model: Optional[str] = None) -> list[float]:
    """单条文本 → 向量。"""
    model = model or settings.embedding_model
    url = f"{settings.effective_embedding_base_url.rstrip('/')}/embeddings"
    payload = {"model": model, "input": text}

    resp = _get_http().post(
        url, json=payload,
        headers=_auth_headers(settings.effective_embedding_api_key),
    )
    resp.raise_for_status()
    data = resp.json()
    return data["data"][0]["embedding"]


def embed_batch(texts: list[str], model: Optional[str] = None) -> list[list[float]]:
    """批量文本 → 向量。

    优先用数组 input（一次请求）；失败或数量不对时降级为逐条调。
    """
    if not texts:
        return []
    model = model or settings.embedding_model

    try:
        url = f"{settings.effective_embedding_base_url.rstrip('/')}/embeddings"
        payload = {"model": model, "input": texts}
        resp = _get_http().post(
            url, json=payload,
            headers=_auth_headers(settings.effective_embedding_api_key),
        )
        resp.raise_for_status()
        data = resp.json()
        items = sorted(data["data"], key=lambda x: x["index"])
        result = [item["embedding"] for item in items]
        if len(result) == len(texts):
            return result
        logger.warning(
            "embed_batch: expected %d, got %d; fallback to per-text",
            len(texts), len(result),
        )
    except Exception as e:
        logger.warning("embed_batch batch failed: %s; fallback", e)

    # 降级逐条
    return [embed(t, model=model) for t in texts]

# ============================================
# JSON 便捷
# ============================================
def chat_json(
    messages: list[dict],
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
) -> dict:
    content = chat(
        messages,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        json_mode=True,
    )
    return _parse_json(content)


def _parse_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].rstrip()
    return json.loads(text)