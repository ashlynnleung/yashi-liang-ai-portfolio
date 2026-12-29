"""
Base Agent definition for the Financial Advisor Agent system.
Uses local Ollama as the LLM backend.
"""

import json
import requests
from typing import Optional

import os
from dotenv import load_dotenv

load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "gemma3:1b")

# Alpha Vantage configuration
ALPHA_VANTAGE_API_KEY = os.getenv('ALPHAVANTAGE_API_KEY', '')
ALPHA_VANTAGE_BASE_URL = "https://www.alphavantage.co/query"


class OllamaLLM:
    """
    Lightweight wrapper around the local Ollama REST API.
    Supports plain chat completions and optional JSON-mode output.
    """

    def __init__(self, model: str = DEFAULT_MODEL, base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._chat_url = f"{self.base_url}/api/chat"

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.3,
        json_mode: bool = False,
    ) -> str:
        """
        Send a list of OpenAI-style message dicts to Ollama and return the
        assistant's reply as a plain string.

        Args:
            messages:    [{"role": "system"|"user"|"assistant", "content": "..."}]
            temperature: Sampling temperature (0 = deterministic).
            json_mode:   When True, instructs the model to reply with valid JSON.

        Returns:
            The assistant's reply text.

        Raises:
            RuntimeError: If Ollama is unreachable or returns a non-200 status.
        """
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        if json_mode:
            payload["format"] = "json"

        try:
            response = requests.post(self._chat_url, json=payload, timeout=120)
            response.raise_for_status()
        except requests.exceptions.ConnectionError as exc:
            raise RuntimeError(
                f"Cannot reach Ollama at {self.base_url}. "
                "Make sure `ollama serve` is running."
            ) from exc
        except requests.exceptions.HTTPError as exc:
            raise RuntimeError(
                f"Ollama returned HTTP {response.status_code}: {response.text}"
            ) from exc

        data = response.json()
        return data["message"]["content"]

    def complete(self, prompt: str, **kwargs) -> str:
        """
        Convenience wrapper: send a single user message and return the reply.

        Args:
            prompt: The user prompt string.
            **kwargs: Forwarded to `chat()`.

        Returns:
            The assistant's reply text.
        """
        return self.chat([{"role": "user", "content": prompt}], **kwargs)

    def complete_json(self, prompt: str, system: Optional[str] = None) -> dict:
        """
        Ask the model for a JSON reply and parse it automatically.

        Args:
            prompt: The user prompt.
            system: Optional system message to prepend.

        Returns:
            Parsed Python dict from the model's JSON output.

        Raises:
            ValueError: If the model's reply cannot be parsed as JSON.
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        raw = self.chat(messages, json_mode=True)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Model returned invalid JSON:\n{raw}"
            ) from exc


# ---------------------------------------------------------------------------
# Base Agent
# ---------------------------------------------------------------------------

class BaseAgent:
    """
    Abstract base class for all specialist agents in the financial advisor system.

    Each concrete agent must implement `analyze()`.  The optional `llm` parameter
    defaults to a local Ollama instance so every agent can call the LLM without
    extra setup.

    Attributes:
        name (str):      Human-readable identifier used in logs and reports.
        llm  (OllamaLLM): LLM backend.  Swap out for a different wrapper if needed.
    """

    def __init__(self, name: str, llm: Optional[OllamaLLM] = None):
        self.name = name
        self.llm: OllamaLLM = llm if llm is not None else OllamaLLM()

    # ------------------------------------------------------------------
    # Core interface — subclasses must override
    # ------------------------------------------------------------------

    def analyze(self, context: dict) -> dict:
        """
        Execute analysis on the provided context.

        Args:
            context: Arbitrary key-value pairs assembled by the orchestrator.
                     Typical keys: "ticker", "price_history", "news", "portfolio".

        Returns:
            A dict with at minimum:
                {
                    "agent":   self.name,
                    "status":  "ok" | "error",
                    "result":  <agent-specific payload>,
                }

        Raises:
            NotImplementedError: If the subclass does not implement this method.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement `analyze(context)`."
        )

    # ------------------------------------------------------------------
    # Optional helpers subclasses can override
    # ------------------------------------------------------------------

    def get_tools(self) -> list:
        """
        Return a list of tool descriptors (dicts) available to this agent.

        Override in subclasses that need external tool access (e.g. web search,
        database queries, calculator).  The orchestrator can inspect these to
        decide whether to route a task here.

        Returns:
            List of tool descriptor dicts.  Empty list by default.
        """
        return []

    # ------------------------------------------------------------------
    # Shared utilities available to all subclasses
    # ------------------------------------------------------------------

    def _build_result(self, status: str, result: object, error: str = "") -> dict:
        """
        Standardise the dict every agent returns from `analyze()`.

        Args:
            status: "ok" or "error".
            result: The analysis payload.
            error:  Human-readable error message (only used when status="error").

        Returns:
            Standardised result dict.
        """
        payload = {
            "agent": self.name,
            "status": status,
            "result": result,
        }
        if error:
            payload["error"] = error
        return payload

    def _llm_analyze(
        self,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = True,
    ) -> dict | str:
        """
        Convenience method: call the LLM with a system + user prompt.

        Args:
            system_prompt: The agent's persona / instruction set.
            user_prompt:   The analysis request with injected data.
            json_mode:     If True, parse and return a dict; else return raw text.

        Returns:
            Parsed dict (json_mode=True) or raw string (json_mode=False).
        """
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt},
        ]
        if json_mode:
            raw = self.llm.chat(messages, json_mode=True)
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                # Graceful fallback: return raw text wrapped in a dict
                return {"raw_response": raw}
        return self.llm.chat(messages, json_mode=False)

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} name={self.name!r} model={self.llm.model!r}>"