from __future__ import annotations

from typing import List, Dict, Any, Optional

import httpx
from openai import OpenAI

from .config import get_llm_settings


class LLMClient:
    """
    Thin wrapper around OpenAI-compatible Chat Completions endpoint exposed by OpenClaw.
    """

    def __init__(self) -> None:
        settings = get_llm_settings()
        self.model = settings["model"]
        self.agent_id = settings["agent_id"]

        # Reuse an httpx client for connection pooling
        http_client = httpx.Client(timeout=40.0)
        self._client = OpenAI(
            api_key=settings["api_key"],
            base_url=settings["base_url"],
            http_client=http_client,
        )

    def chat(
        self,
        messages: List[Dict[str, Any]],
        user: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
    ) -> str:
        """
        Send a chat completion request and return the response text.

        `messages` uses the standard OpenAI format:
        - [{"role": "system"|"user"|"assistant", "content": "..."}]
        """
        extra_headers = {"x-openclaw-agent-id": self.agent_id}

        response = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            user=user,
            extra_headers=extra_headers,
        )
        choice = response.choices[0]
        content = choice.message.content or ""
        return content.strip()


