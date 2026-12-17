"""Multi-provider free-quota LLM router with ordered intelligence fallbacks (Dec 2026)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

import httpx
from pydantic import BaseModel

DEFAULT_CHAIN: tuple[tuple[str, str], ...] = (
    ("gemini", "gemini-4-hydrogen"),
    ("gemini", "gemini-3.8-flash"),
    ("gemini", "gemini-3.5-flash"),
    ("openrouter", "z-ai/glm-5.3:free"),
    ("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    ("openrouter", "google/gemma-4-31b-it:free"),
    ("openrouter", "openrouter/free"),
    ("cloudflare", "@cf/qwen/qwen3.8-27b"),
    ("cloudflare", "@cf/openai/gpt-oss-120b"),
    ("cloudflare", "@cf/google/gemma-4-26b-a4b-it"),
    ("cloudflare", "@cf/qwen/qwen3-30b-a3b-fp8"),
)

PROVIDERS = ("gemini", "openrouter", "cloudflare")


class LLMFormatError(ValueError):
    pass


class LLMQuotaExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMResult:
    data: BaseModel
    provider: str
    model: str
    tried: tuple[str, ...]


def _provider_ready(provider: str, env: dict[str, str]) -> bool:
    if provider == "gemini":
        return bool(env.get("GEMINI_API_KEY", "").strip())
    if provider == "openrouter":
        return bool(env.get("OPENROUTER_API_KEY", "").strip())
    if provider == "cloudflare":
        return bool(env.get("AI_TOKEN", "").strip() and env.get("CF_ACCOUNT_ID", "").strip())
    return False


def _infer_provider(model: str) -> str | None:
    if model.startswith("@cf/"):
        return "cloudflare"
    if "/" in model or model.endswith(":free"):
        return "openrouter"
    if model.startswith("gemini-"):
        return "gemini"
    return None


def configured_candidates(env: dict[str, str] | None = None) -> list[tuple[str, str]]:
    values = env if env is not None else os.environ
    forced_provider = values.get("AI_PROVIDER", "").strip().lower()
    forced_model = values.get("AI_MODEL", "").strip()
    if forced_provider and forced_provider not in PROVIDERS:
        raise RuntimeError(f"Proveïdor d'IA desconegut: {forced_provider}")

    candidates: list[tuple[str, str]] = []
    if forced_model:
        inferred = _infer_provider(forced_model)
        target_providers = (
            [forced_provider]
            if forced_provider
            else ([inferred] if inferred else list(PROVIDERS))
        )
        for prov in target_providers:
            if _provider_ready(prov, values):
                candidates.append((prov, forced_model))
                break
        if not candidates:
            needed = forced_provider or inferred or "configurat"
            raise RuntimeError(
                f"El model sol·licitat {forced_model} requereix credencials del proveïdor {needed}."
            )

    for prov, model in DEFAULT_CHAIN:
        if forced_provider and prov != forced_provider:
            continue
        if _provider_ready(prov, values) and (prov, model) not in candidates:
            candidates.append((prov, model))
    return candidates


def extract_json_model[T: BaseModel](payload, model_cls: type[T]) -> T:
    result = payload.get("result", payload) if isinstance(payload, dict) else payload
    raw = None
    if isinstance(result, dict):
        choices = result.get("choices")
        if isinstance(choices, list) and choices:
            msg = choices[0].get("message") or {}
            raw = msg.get("content")
        elif "response" in result:
            raw = result["response"]
        else:
            raw = result
    else:
        raw = result

    if isinstance(raw, list):
        raw = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in raw
        )

    if isinstance(raw, str):
        cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        try:
            return model_cls.model_validate_json(cleaned)
        except ValueError:
            decoder = json.JSONDecoder()
            idx = cleaned.find("{")
            while idx != -1:
                try:
                    obj, _ = decoder.raw_decode(cleaned, idx)
                    return model_cls.model_validate(obj)
                except ValueError:
                    idx = cleaned.find("{", idx + 1)
            raise
    return model_cls.model_validate(raw)


def _call_provider(
    provider: str,
    model: str,
    system: str,
    user_content: str,
    schema: dict,
    *,
    max_tokens: int,
    temperature: float,
    env: dict[str, str],
    timeout: float,
) -> dict:
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]
    if provider == "gemini":
        response = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            headers={"Authorization": "Bearer " + env["GEMINI_API_KEY"].strip()},
            timeout=timeout,
            json={
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "response_format": {"type": "json_object"},
            },
        )
    elif provider == "openrouter":
        response = httpx.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": "Bearer " + env["OPENROUTER_API_KEY"].strip(),
                "HTTP-Referer": "https://github.com/albertolive/cardedeu-en-clar",
                "X-Title": "Cardedeu en clar",
            },
            timeout=timeout,
            json={
                "model": model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
            },
        )
    elif provider == "cloudflare":
        account = env["CF_ACCOUNT_ID"].strip()
        response = httpx.post(
            f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}",
            headers={"Authorization": "Bearer " + env["AI_TOKEN"].strip()},
            timeout=timeout,
            json={
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "response_format": {"type": "json_schema", "json_schema": schema},
            },
        )
    else:
        raise ValueError(f"Proveïdor desconegut: {provider}")
    response.raise_for_status()
    return response.json()


def _select_candidates(
    candidates: list[tuple[str, str]], max_attempts: int | None
) -> list[tuple[str, str]]:
    if max_attempts is None or len(candidates) <= max_attempts:
        return candidates
    selected: list[tuple[str, str]] = []
    seen_providers: set[str] = set()
    for item in candidates:
        if item[0] not in seen_providers:
            seen_providers.add(item[0])
            selected.append(item)
    for item in candidates:
        if item not in selected:
            selected.append(item)
    return selected[:max_attempts]


def complete_json[T: BaseModel](
    system: str,
    user_content: str,
    model_cls: type[T],
    *,
    max_tokens: int = 4000,
    temperature: float = 0.1,
    timeout: float = 90.0,
    env: dict[str, str] | None = None,
    caller=None,
    before_call=None,
    max_attempts: int | None = None,
) -> LLMResult:
    values = env if env is not None else os.environ
    candidates = configured_candidates(values)
    if not candidates:
        raise RuntimeError(
            "No hi ha cap proveïdor d'IA configurat (GEMINI_API_KEY, OPENROUTER_API_KEY o AI_TOKEN + CF_ACCOUNT_ID)."
        )
    candidates = _select_candidates(candidates, max_attempts)

    schema = model_cls.model_json_schema()
    tried: list[str] = []
    saw_transport = False
    saw_format = False
    for provider, model in candidates:
        if before_call is not None and not before_call():
            raise LLMQuotaExceeded("Quota diària d'IA exhaurida")
        try:
            if caller is not None:
                payload = caller(provider, model, system, user_content, schema)
            else:
                payload = _call_provider(
                    provider,
                    model,
                    system,
                    user_content,
                    schema,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    env=values,
                    timeout=timeout,
                )
            parsed = extract_json_model(payload, model_cls)
            return LLMResult(data=parsed, provider=provider, model=model, tried=tuple(tried))
        except httpx.HTTPStatusError as exc:
            saw_transport = True
            tried.append(f"{provider}/{model}: HTTP {exc.response.status_code}")
        except httpx.HTTPError as exc:
            saw_transport = True
            tried.append(f"{provider}/{model}: {type(exc).__name__}")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            saw_format = True
            tried.append(f"{provider}/{model}: {type(exc).__name__}")

    if saw_format and not saw_transport:
        raise LLMFormatError("Cap model no ha retornat un JSON vàlid: " + "; ".join(tried))
    raise RuntimeError("Tots els models d'IA han fallat: " + "; ".join(tried))
