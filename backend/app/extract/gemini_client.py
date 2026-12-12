"""Async Gemini REST client supporting multimodal files, fallback models, and embeddings."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import re
from pathlib import Path
from typing import Any

import httpx

from backend.app.comms.mail_client import load_env

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return "application/pdf"
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _strip_json_fences(raw: str) -> str:
    cleaned = raw.strip()
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _extract_candidate_text(data: dict[str, Any]) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError(f"No candidates in Gemini response: {str(data)[:300]}")
    parts = candidates[0].get("content", {}).get("parts", [])
    texts = [
        p.get("text", "")
        for p in parts
        if isinstance(p, dict) and not p.get("thought") and p.get("text") is not None
    ]
    if not texts:
        # Fallback in case all parts had text without thought flag
        texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
    return "".join(texts).strip()


class GeminiClient:
    """Async REST client for Gemini Developer API (compatible with AQ.* keys)."""

    def __init__(
        self,
        api_key: str | None = None,
        fast_model: str | None = None,
        reasoning_model: str | None = None,
        fallback_model: str | None = None,
        embed_model: str | None = None,
        timeout_seconds: float = 45.0,
    ) -> None:
        load_env()
        self.api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is required in .env")
        self.fast_model = fast_model or os.getenv("GEMINI_FAST_MODEL", "gemini-3.1-flash-lite")
        self.reasoning_model = reasoning_model or os.getenv("GEMINI_REASONING_MODEL", "gemini-3-flash-preview")
        self.fallback_model = fallback_model or os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
        self.embed_model = embed_model or os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
        self.timeout_seconds = timeout_seconds

    def _model_chain(self, reasoning: bool) -> list[str]:
        raw = (
            [self.reasoning_model, self.fast_model, self.fallback_model]
            if reasoning
            else [self.fast_model, self.fallback_model, "gemini-flash-lite-latest"]
        )
        deduped: list[str] = []
        for m in raw:
            if m and m not in deduped:
                deduped.append(m)
        return deduped

    def _build_parts(self, prompt: str, files: list[str | Path] | None = None) -> list[dict[str, Any]]:
        parts: list[dict[str, Any]] = []
        for f in files or []:
            p = Path(f)
            raw_bytes = p.read_bytes()
            parts.append(
                {
                    "inlineData": {
                        "mimeType": _guess_mime(p),
                        "data": base64.b64encode(raw_bytes).decode("ascii"),
                    }
                }
            )
        parts.append({"text": prompt})
        return parts

    async def _post_generate(
        self,
        model: str,
        payload: dict[str, Any],
        client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        url = f"{GEMINI_BASE_URL}/models/{model}:generateContent"
        resp = await client.post(url, headers={"x-goog-api-key": self.api_key}, json=payload)
        resp.raise_for_status()
        return resp.json()

    async def generate_json(
        self,
        prompt: str,
        files: list[str | Path] | None = None,
        reasoning: bool = False,
        max_output_tokens: int = 4096,
        temperature: float = 0.0,
    ) -> tuple[dict[str, Any], str]:
        """Run multimodal or text generation enforcing JSON output with automatic fallback."""
        parts = self._build_parts(prompt, files)
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "maxOutputTokens": max(2048, max_output_tokens),
                "temperature": temperature,
            },
        }
        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            for model in self._model_chain(reasoning):
                for attempt in range(3):
                    try:
                        data = await self._post_generate(model, payload, client)
                        txt = _strip_json_fences(_extract_candidate_text(data))
                        parsed = json.loads(txt)
                        if isinstance(parsed, list):
                            parsed = {"items": parsed}
                        if not isinstance(parsed, dict):
                            raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
                        return parsed, model
                    except httpx.HTTPStatusError as exc:
                        last_err = exc
                        status = exc.response.status_code
                        if status == 429:
                            await asyncio.sleep(2.5 * (attempt + 1))
                            continue
                        if status in (500, 502, 503, 504):
                            await asyncio.sleep(0.8 * (attempt + 1))
                            continue
                        break
                    except (httpx.TimeoutException, httpx.TransportError, ValueError, json.JSONDecodeError) as exc:
                        last_err = exc
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
        raise RuntimeError(f"Gemini generate_json failed across all models: {last_err}")

    async def generate_text(
        self,
        prompt: str,
        files: list[str | Path] | None = None,
        reasoning: bool = True,
        max_output_tokens: int = 2048,
        temperature: float = 0.2,
    ) -> tuple[str, str]:
        """Generate plain text with automatic fallback."""
        parts = self._build_parts(prompt, files)
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "maxOutputTokens": max(2048, max_output_tokens),
                "temperature": temperature,
            },
        }
        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            for model in self._model_chain(reasoning):
                for attempt in range(3):
                    try:
                        data = await self._post_generate(model, payload, client)
                        txt = _extract_candidate_text(data)
                        if not txt:
                            raise ValueError("Empty text response from Gemini")
                        return txt, model
                    except httpx.HTTPStatusError as exc:
                        last_err = exc
                        status = exc.response.status_code
                        if status == 429:
                            await asyncio.sleep(2.5 * (attempt + 1))
                            continue
                        if status in (500, 502, 503, 504):
                            await asyncio.sleep(0.8 * (attempt + 1))
                            continue
                        break
                    except (httpx.TimeoutException, httpx.TransportError, ValueError) as exc:
                        last_err = exc
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
        raise RuntimeError(f"Gemini generate_text failed across all models: {last_err}")

    async def embed_text(self, text: str, output_dimensionality: int = 768) -> list[float]:
        """Generate a dense embedding vector using GEMINI_EMBED_MODEL."""
        cleaned = text.strip()
        if not cleaned:
            return []
        url = f"{GEMINI_BASE_URL}/models/{self.embed_model}:embedContent"
        payload = {
            "model": f"models/{self.embed_model}",
            "content": {"parts": [{"text": cleaned[:8000]}]},
            "outputDimensionality": output_dimensionality,
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            for attempt in range(3):
                try:
                    resp = await client.post(url, headers={"x-goog-api-key": self.api_key}, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                    return [float(x) for x in data["embedding"]["values"]]
                except (httpx.HTTPError, KeyError):
                    if attempt == 2:
                        return []
                    await asyncio.sleep(0.5 * (attempt + 1))
        return []
