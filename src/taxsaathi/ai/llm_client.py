"""Token-efficient Gemini-only LLM client with native function calling and offline degradation."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from taxsaathi.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass
class BrainTurnResult:
    """Output from a single Gemini Brain invocation (either tool calls or final natural reply)."""

    text: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    model_content: Any = None  # Raw google.genai.types.Content for multi-hop function calling


class LLMClient:
    """Wraps google-genai (GEMINI_API_KEY) with native tool calling, token caps, and usage tracking."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._gemini_client = None
        self.total_calls: int = 0

    @property
    def has_live_provider(self) -> bool:
        return bool(self.settings.gemini_api_key)

    def _get_gemini(self):
        if self._gemini_client is None and self.settings.gemini_api_key:
            from google import genai

            self._gemini_client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._gemini_client

    def call_brain_with_tools(
        self,
        system_prompt: str,
        contents: list[Any],
        tool_declarations: list[dict[str, Any]],
        temperature: float = 0.35,
        max_output_tokens: int = 420,
    ) -> BrainTurnResult | None:
        """Invoke Gemini Brain with multi-turn contents and typed deterministic tool declarations."""
        if not self.settings.gemini_api_key:
            return None
        try:
            from google.genai import types

            client = self._get_gemini()
            declarations = [
                types.FunctionDeclaration(
                    name=decl["name"],
                    description=decl["description"],
                    parameters_json_schema=decl["parameters"],
                )
                for decl in tool_declarations
            ]
            self.total_calls += 1
            resp = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    tools=[types.Tool(function_declarations=declarations)],
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            if usage:
                logger.info(
                    "Gemini Brain call #%d (%s) tokens: prompt=%s output=%s",
                    self.total_calls,
                    self.settings.gemini_model,
                    getattr(usage, "prompt_token_count", "?"),
                    getattr(usage, "candidates_token_count", "?"),
                )

            calls: list[dict[str, Any]] = []
            if resp.function_calls:
                for fc in resp.function_calls:
                    calls.append({"name": fc.name, "args": dict(fc.args or {})})

            model_content = None
            if resp.candidates and resp.candidates[0].content:
                model_content = resp.candidates[0].content

            reply_text = None
            if not calls and resp.text:
                reply_text = resp.text.strip()

            return BrainTurnResult(text=reply_text, tool_calls=calls, model_content=model_content)
        except Exception as exc:
            logger.warning("Gemini call_brain_with_tools failed: %s", exc)
            return None

    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.15,
        max_output_tokens: int = 300,
    ) -> str | None:
        """Generate concise text using Gemini with explicit output token cap."""
        if not self.settings.gemini_api_key:
            return None
        try:
            from google.genai import types

            client = self._get_gemini()
            self.total_calls += 1
            resp = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            if usage:
                logger.info(
                    "Gemini call #%d tokens: prompt=%s output=%s",
                    self.total_calls,
                    getattr(usage, "prompt_token_count", "?"),
                    getattr(usage, "candidates_token_count", "?"),
                )
            if resp.text:
                return resp.text.strip()
        except Exception as exc:
            logger.warning("Gemini generate_text failed: %s", exc)
        return None

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_output_tokens: int = 260,
    ) -> dict[str, Any] | None:
        """Generate a strict JSON object response from Gemini using JSON MIME mode."""
        if not self.settings.gemini_api_key:
            return None
        try:
            from google.genai import types

            client = self._get_gemini()
            self.total_calls += 1
            resp = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt + "\nReturn ONLY a valid JSON object.",
                    temperature=0.0,
                    max_output_tokens=max_output_tokens,
                    response_mime_type="application/json",
                ),
            )
            raw = (resp.text or "").strip()
            if not raw:
                return None
            if raw.startswith("```"):
                raw = raw.strip("`").removeprefix("json").strip()
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except Exception as exc:
            logger.warning("Gemini generate_json failed: %s", exc)
            return None

    def synthesize_rag_answer(
        self,
        question: str,
        context: str,
        language: str = "en",
        recent_history: list[dict[str, str]] | None = None,
    ) -> str | None:
        """Generate a warm, crisp, WhatsApp-friendly reply strictly grounded in curated AY 2026-27 context."""
        if not self.has_live_provider:
            return None
        lang_hint = {
            "en": "warm, simple, everyday Indian English",
            "hinglish": "warm, friendly everyday Hinglish (natural Indian WhatsApp tone, like a helpful dost)",
            "hi": "warm, simple conversational Hindi (Devanagari script, easy everyday words)",
        }.get(language, "warm, simple English")

        system_prompt = (
            "You are TaxSaathi, a friendly WhatsApp tax helper for Indian gig workers (Swiggy, Zomato, Uber, Ola).\n"
            f"Reply in {lang_hint}.\n"
            "Style rules:\n"
            "- Keep it crisp: 2–4 short lines max so a rider can read it at a traffic signal.\n"
            "- Sound reassuring and human (avoid heavy legal/CA jargon).\n"
            "- Use ONLY facts from CURATED CONTEXT. Never invent tax rules or cite external sites.\n"
            "- NEVER put PAN, bank digits, or exact rupee figures on the very first line (lock-screen privacy)."
        )

        history_block = ""
        if recent_history:
            trimmed = [f"{m['role']}: {m['text'][:180]}" for m in recent_history[-4:]]
            history_block = "RECENT CHAT:\n" + "\n".join(trimmed) + "\n\n"

        user_prompt = f"{history_block}CURATED CONTEXT:\n{context}\n\nRIDER QUESTION:\n{question}"
        return self.generate_text(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=0.2,
            max_output_tokens=260,
        )
