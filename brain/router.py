import inspect
import json
import re
import urllib.error
import urllib.request
from typing import Any, Callable
from config.settings import settings
from core.logger import jarvis_logger
from memory.memory_manager import MemoryManager
from brain.local_fallback import LocalFallbackEngine


class BrainRouter:
    """
    Multi-Tier Brain Router with Online vs. Local Purpose Routing:
    - Human-facing & analytical tasks (`chat`, `telegram`, `cli`, `handshake`, `briefing`,
      `tool_orchestration`, `coding`, etc.) strictly route to the Online LLM (`FAST_MODEL` / `DEEP_MODEL`),
      falling back to `LOCAL_MODEL` (`Ollama` at `LOCAL_LLM_BASE_URL`) ONLY if `OFFLINE_MODE=True`
      or the online request fails due to network outage / error.
    - Routine background tasks (`cognitive_heartbeat`, `nightly_review`, `memory_summarization`,
      `routine_classification`) route directly to `LOCAL_MODEL` (`LOCAL_LLM_BASE_URL`) so background
      loops consume zero online API credits.
    - If local Ollama is also unavailable, gracefully degrades to deterministic `LocalFallbackEngine`.
    """

    DEEP_KEYWORDS = (
        "code",
        "python",
        "bash",
        "script",
        "algorithm",
        "debug",
        "refactor",
        "architect",
        "architecture",
        "design",
        "plan",
        "complex",
        "analyze",
        "sql",
        "optimize",
        "implement",
        "function",
        "class",
    )

    ROUTINE_LOCAL_TASK_TYPES = {
        "cognitive_heartbeat",
        "nightly_review",
        "memory_summarization",
        "routine_classification",
        "local",
    }

    HUMAN_ONLINE_TASK_TYPES = {
        "chat",
        "telegram",
        "cli",
        "web",
        "handshake",
        "briefing",
        "tool_orchestration",
        "simple",
        "general",
        "coding",
        "code_generation",
        "planning",
        "reasoning",
        "self_correction",
        "deep",
        "debug",
        "classification",
        "status",
        "fast",
        "summary",
    }

    DEEP_TASK_TYPES = {
        "coding",
        "code_generation",
        "planning",
        "reasoning",
        "self_correction",
        "deep",
        "debug",
        "tool_orchestration",
    }

    FAST_TASK_TYPES = {
        "simple",
        "chat",
        "telegram",
        "cli",
        "web",
        "handshake",
        "briefing",
        "classification",
        "status",
        "fast",
        "summary",
        "general",
    }

    def __init__(
        self,
        memory_manager: MemoryManager | None = None,
        llm_caller: Callable[..., str] | None = None,
        local_llm_caller: Callable[..., str] | None = None,
    ):
        self.memory = memory_manager or MemoryManager()
        self.fallback = LocalFallbackEngine(memory_manager=self.memory)
        self._custom_llm_caller = llm_caller
        self._custom_local_llm_caller = local_llm_caller

    @classmethod
    def is_routine_local_task(cls, task_type: str) -> bool:
        return (task_type or "").strip().lower() in cls.ROUTINE_LOCAL_TASK_TYPES

    @staticmethod
    def _is_deterministic_offline_command(prompt: str) -> bool:
        text = prompt.strip()
        lower = text.lower()
        if re.match(r"^(?:please\s+)?(?:add|create)\s+(?:a\s+)?task(?:\s*[:\-]\s*|\s+).+$", text, flags=re.IGNORECASE):
            return True
        if any(kw in lower for kw in ("list task", "show task", "my tasks", "get tasks")):
            return True
        if re.match(r"^(?:please\s+)?(?:save\s+note|remember|note)\s*[:\-]\s*.+$", text, flags=re.IGNORECASE):
            return True
        return False

    def route_tier(
        self,
        prompt: str,
        task_type: str = "general",
        purpose: str | None = None,
    ) -> str:
        """
        Determines target tier based on task_type/purpose and prompt complexity:
        - Routine background tasks (`cognitive_heartbeat`, `nightly_review`, `memory_summarization`,
          `routine_classification`) -> `'local'` (Ollama `LOCAL_MODEL`, zero online credits).
        - Human-facing & analytical tasks (`chat`, `telegram`, `cli`, `handshake`, `briefing`,
          `tool_orchestration`, etc.):
            - If `OFFLINE_MODE=True` -> `'local_fallback'`
            - Else -> `'deep'` or `'fast'` (Online LLM exclusively).
        """
        tt = (purpose or task_type or "general").strip().lower()

        if tt in self.ROUTINE_LOCAL_TASK_TYPES:
            chosen = "local"
            jarvis_logger.bind(tier=chosen, task_type=tt, model=settings.LOCAL_MODEL).info(
                f"BrainRouter routed routine background task '{tt}' directly to local LLM"
            )
            return chosen

        if settings.OFFLINE_MODE:
            chosen = "local_fallback"
            jarvis_logger.bind(tier=chosen, task_type=tt).info(
                "BrainRouter selected 'local_fallback' tier (OFFLINE_MODE=True)"
            )
            return chosen

        prompt_lower = prompt.lower()
        if tt in self.DEEP_TASK_TYPES:
            chosen = "deep"
        elif any(kw in prompt_lower for kw in self.DEEP_KEYWORDS) or len(prompt) > 500:
            chosen = "deep"
        elif tt in self.FAST_TASK_TYPES:
            chosen = "fast"
        else:
            chosen = "fast"

        jarvis_logger.bind(tier=chosen, task_type=tt).info(
            f"BrainRouter routed human/analytical task '{tt}' to online '{chosen}' tier"
        )
        return chosen

    @staticmethod
    def _extract_message_content(body: dict[str, Any]) -> str:
        """
        Safely extracts text from an OpenAI/OpenRouter/Ollama chat completion payload.
        If `message.content` is None or empty (common with reasoning models when hitting token limits),
        falls back to `message.reasoning` or `message.reasoning_content`, or raises ValueError.
        """
        choices = body.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ValueError("Empty response content from LLM: missing choices")

        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()

        reasoning = msg.get("reasoning") or msg.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning.strip():
            return reasoning.strip()

        raise ValueError("Empty response content from LLM")

    @staticmethod
    def _invoke_custom_caller(
        caller: Callable[..., str],
        tier: str,
        model: str,
        prompt: str,
        system_prompt: str | None = None,
    ) -> str:
        sig = inspect.signature(caller)
        params = list(sig.parameters.values())
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        if has_varargs or len(params) >= 4:
            return caller(tier, model, prompt, system_prompt)
        return caller(tier, model, prompt)

    def _post_openai_compatible(
        self,
        base_url: str,
        api_key: str,
        tier: str,
        model: str,
        prompt: str,
        system_prompt: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.5,
        disable_reasoning: bool = False,
    ) -> str:
        url = f"{base_url.rstrip('/')}/chat/completions"
        messages: list[dict[str, str]] = []
        if system_prompt and system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append({"role": "user", "content": prompt})

        req_dict: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if disable_reasoning:
            req_dict["reasoning"] = {"effort": "none"}

        def _post_payload(payload_dict: dict[str, Any]) -> dict[str, Any]:
            payload_bytes = json.dumps(payload_dict).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload_bytes,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=settings.LLM_TIMEOUT_SECONDS) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            body = _post_payload(req_dict)
            return self._extract_message_content(body)
        except urllib.error.HTTPError as exc:
            # If the upstream provider rejects the "reasoning" parameter with HTTP 400/422, retry once without it
            if "reasoning" in req_dict and exc.code in {400, 422}:
                fallback_dict = {k: v for k, v in req_dict.items() if k != "reasoning"}
                try:
                    body = _post_payload(fallback_dict)
                    return self._extract_message_content(body)
                except urllib.error.URLError as retry_exc:
                    raise ConnectionError(f"LLM endpoint unreachable ({base_url}): {retry_exc}") from retry_exc
            raise ConnectionError(f"LLM HTTP error {exc.code} ({base_url}): {exc}") from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f"LLM endpoint unreachable ({base_url}): {exc}") from exc

    def _default_llm_call(
        self,
        tier: str,
        model: str,
        prompt: str,
        system_prompt: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """
        Calls the Online OpenAI-compatible chat completion endpoint (`settings.LLM_BASE_URL`)
        if `LLM_API_KEY` is configured, or returns a synthetic response when no key is set.
        """
        if not settings.LLM_API_KEY:
            return f"[{tier.upper()} ({model})] Processed: {prompt[:160]}"

        resolved_max_tokens = max_tokens if max_tokens is not None else (4096 if tier == "deep" else 1024)
        return self._post_openai_compatible(
            base_url=settings.LLM_BASE_URL,
            api_key=settings.LLM_API_KEY,
            tier=tier,
            model=model,
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=resolved_max_tokens,
            temperature=0.2 if tier == "deep" else 0.5,
            disable_reasoning=(tier == "fast"),
        )

    def _default_local_llm_call(
        self,
        tier: str,
        model: str,
        prompt: str,
        system_prompt: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """
        Calls the Local Ollama OpenAI-compatible endpoint (`settings.LOCAL_LLM_BASE_URL`,
        default `http://127.0.0.1:11434/v1` with `qwen2.5:1.5b`).
        """
        return self._post_openai_compatible(
            base_url=settings.LOCAL_LLM_BASE_URL,
            api_key=settings.LOCAL_LLM_API_KEY,
            tier=tier,
            model=model,
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens if max_tokens is not None else 512,
            temperature=0.3,
            disable_reasoning=False,
        )

    def _call_local_llm(
        self,
        tier: str,
        prompt: str,
        system_prompt: str | None = None,
        max_tokens: int | None = None,
    ) -> str:
        model = settings.LOCAL_MODEL
        if self._custom_local_llm_caller is not None:
            raw_content = self._invoke_custom_caller(
                self._custom_local_llm_caller,
                tier,
                model,
                prompt,
                system_prompt,
            )
        else:
            raw_content = self._default_local_llm_call(
                tier=tier,
                model=model,
                prompt=prompt,
                system_prompt=system_prompt,
                max_tokens=max_tokens,
            )
        if raw_content is None or not str(raw_content).strip():
            raise ValueError("Empty response content from Local LLM")
        return str(raw_content).strip()

    def _execute_local_fallback(
        self,
        user_id: int,
        prompt: str,
        task_type: str,
        reason: str,
        system_prompt: str | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """
        Fallback path when `OFFLINE_MODE=True` or Online LLM fails:
        1. Deterministic offline CRUD commands (`add task`, `list tasks`, `save note`) execute
           directly against `MemoryManager` via `LocalFallbackEngine`.
        2. Otherwise attempts `LOCAL_MODEL` (`Ollama` at `LOCAL_LLM_BASE_URL`).
        3. If Ollama is also unavailable, gracefully falls back to `LocalFallbackEngine`.
        """
        if self._is_deterministic_offline_command(prompt):
            fb = self.fallback.handle(user_id=user_id, prompt=prompt, reason=reason)
            fb["provider"] = "local_fallback_engine"
            fb["task_type"] = task_type
            fb["response"] = str(fb.get("response") or "[Offline Local Fallback] Ready.")
            fb["system_prompt"] = system_prompt
            return fb

        try:
            local_content = self._call_local_llm(
                tier="local_fallback",
                prompt=prompt,
                system_prompt=system_prompt,
                max_tokens=max_tokens,
            )
            jarvis_logger.bind(
                user_id=user_id,
                tier="local_fallback",
                model=settings.LOCAL_MODEL,
                reason=reason,
            ).info("BrainRouter completed fallback generation via Local LLM (Ollama)")
            return {
                "tier": "local_fallback",
                "provider": "local",
                "base_url": settings.LOCAL_LLM_BASE_URL,
                "model": settings.LOCAL_MODEL,
                "task_type": task_type,
                "offline": True,
                "response": local_content,
                "system_prompt": system_prompt,
            }
        except (ConnectionError, TimeoutError, urllib.error.URLError, OSError, ValueError) as local_exc:
            jarvis_logger.bind(
                user_id=user_id,
                reason=reason,
                local_error=str(local_exc),
            ).warning("Local LLM (Ollama) also unavailable; degrading to deterministic LocalFallbackEngine")
            fb = self.fallback.handle(user_id=user_id, prompt=prompt, reason=f"{reason} | local: {local_exc}")
            fb["provider"] = "local_fallback_engine"
            fb["task_type"] = task_type
            fb["response"] = str(fb.get("response") or "[Offline Local Fallback] Ready.")
            fb["system_prompt"] = system_prompt
            return fb

    def generate(
        self,
        user_id: int,
        prompt: str,
        task_type: str = "general",
        force_tier: str | None = None,
        system_prompt: str | None = None,
        purpose: str | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """
        Routes the prompt to Online LLM (`fast`/`deep`) or Local Ollama LLM (`local`)
        based on task_type/purpose.
        Guarantees `response` is always a non-empty str.
        """
        effective_task_type = (purpose or task_type or "general").strip().lower()
        tier = force_tier or self.route_tier(prompt=prompt, task_type=effective_task_type)

        # 1. Routine background tasks -> ALWAYS Local LLM (Ollama), consuming zero online API credits
        if tier == "local":
            try:
                content = self._call_local_llm(
                    tier="local",
                    prompt=prompt,
                    system_prompt=system_prompt,
                    max_tokens=max_tokens,
                )
                jarvis_logger.bind(
                    user_id=user_id,
                    tier="local",
                    model=settings.LOCAL_MODEL,
                    task_type=effective_task_type,
                ).info("BrainRouter completed routine background task on Local LLM")
                return {
                    "tier": "local",
                    "provider": "local",
                    "base_url": settings.LOCAL_LLM_BASE_URL,
                    "model": settings.LOCAL_MODEL,
                    "task_type": effective_task_type,
                    "offline": False,
                    "response": content,
                    "system_prompt": system_prompt,
                }
            except (ConnectionError, TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
                jarvis_logger.bind(
                    user_id=user_id,
                    task_type=effective_task_type,
                    error=str(exc),
                ).warning("Local LLM unavailable for routine background task; using deterministic LocalFallbackEngine")
                fb = self.fallback.handle(user_id=user_id, prompt=prompt, reason=str(exc))
                fb["provider"] = "local_fallback_engine"
                fb["task_type"] = effective_task_type
                fb["response"] = str(fb.get("response") or "[Offline Local Fallback] Ready.")
                fb["system_prompt"] = system_prompt
                return fb

        # 2. OFFLINE_MODE=True for human-facing tasks -> fallback to Local LLM / LocalFallbackEngine
        if tier == "local_fallback":
            return self._execute_local_fallback(
                user_id=user_id,
                prompt=prompt,
                task_type=effective_task_type,
                reason="offline_mode",
                system_prompt=system_prompt,
                max_tokens=max_tokens,
            )

        # 3. Human-facing & analytical tasks -> Strictly Online LLM (`FAST_MODEL` / `DEEP_MODEL`)
        model = settings.DEEP_MODEL if tier == "deep" else settings.FAST_MODEL

        try:
            if self._custom_llm_caller is not None:
                raw_content = self._invoke_custom_caller(
                    self._custom_llm_caller,
                    tier,
                    model,
                    prompt,
                    system_prompt,
                )
            else:
                raw_content = self._default_llm_call(
                    tier=tier,
                    model=model,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    max_tokens=max_tokens,
                )

            if raw_content is None or not str(raw_content).strip():
                raise ValueError("Empty response content from LLM")
            content = str(raw_content).strip()
            jarvis_logger.bind(
                user_id=user_id,
                tier=tier,
                provider="online",
                model=model,
                task_type=effective_task_type,
            ).info("BrainRouter completed human/analytical generation via Online LLM")
            return {
                "tier": tier,
                "provider": "online",
                "base_url": settings.LLM_BASE_URL,
                "model": model,
                "task_type": effective_task_type,
                "offline": False,
                "response": content,
                "system_prompt": system_prompt,
            }
        except (ConnectionError, TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
            jarvis_logger.bind(
                user_id=user_id,
                failed_tier=tier,
                task_type=effective_task_type,
                error=str(exc),
            ).warning(
                "Online LLM tier failed or returned empty content; falling back to Local LLM / LocalFallbackEngine"
            )
            return self._execute_local_fallback(
                user_id=user_id,
                prompt=prompt,
                task_type=effective_task_type,
                reason=str(exc),
                system_prompt=system_prompt,
                max_tokens=max_tokens,
            )
