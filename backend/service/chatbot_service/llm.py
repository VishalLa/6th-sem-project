from __future__ import annotations

from typing import Any

import httpx

from config import getSettings


class OllamaChatClient:
    """Small synchronous client for a local Ollama chat model."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        settings = getSettings()
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.timeout_seconds = timeout_seconds or settings.OLLAMA_TIMEOUT_SECONDS

    def chat(self, messages: list[dict[str, str]]) -> str:
        """Return one non-streaming assistant response from Ollama."""
        try:
            response = httpx.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"Could not get a response from Ollama at {self.base_url}: {exc}"
            ) from exc

        payload: dict[str, Any] = response.json()
        content = payload.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Ollama returned an empty chat response")
        return content.strip()
