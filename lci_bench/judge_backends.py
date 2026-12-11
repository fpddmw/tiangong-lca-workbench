"""Real tool-augmented LLM Judge backends (OpenAI-compatible & Anthropic APIs, stdlib-only)."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from .scientific_judge import (
    JUDGE_SYSTEM_PROMPT,
    JudgeToolbox,
    build_consistency_clarification_prompt,
    build_stage_a_prompt,
    build_stage_b_prompt,
    build_stage_c_prompt,
)

HttpTransport = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"

PROVIDER_DEFAULT_BASE_URLS: dict[str, str] = {
    "openai_compatible": DEFAULT_OPENAI_BASE_URL,
    "anthropic": DEFAULT_ANTHROPIC_BASE_URL,
    "gemini": DEFAULT_GEMINI_BASE_URL,
    "deepseek": DEFAULT_DEEPSEEK_BASE_URL,
}

PROVIDER_DEFAULT_KEY_ENVS: dict[str, str] = {
    "openai_compatible": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}


def _extract_json_object(text: str) -> dict[str, Any] | None:
    stripped = (text or "").strip()
    if not stripped:
        return None
    try:
        loaded = json.loads(stripped)
        if isinstance(loaded, dict):
            return loaded
    except ValueError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, re.DOTALL | re.IGNORECASE)
    if fenced:
        try:
            loaded = json.loads(fenced.group(1))
            if isinstance(loaded, dict):
                return loaded
        except ValueError:
            pass
    first = stripped.find("{")
    last = stripped.rfind("}")
    if first != -1 and last > first:
        try:
            loaded = json.loads(stripped[first : last + 1])
            if isinstance(loaded, dict):
                return loaded
        except ValueError:
            pass
    return None


def _default_http_post_json(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    *,
    timeout: int = 120,
) -> dict[str, Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"LLM Judge HTTP {exc.code} from {url}: {err_body}") from exc


def _anthropic_tool_schemas(openai_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for item in openai_tools:
        fn = item.get("function") or {}
        converted.append(
            {
                "name": fn["name"],
                "description": fn.get("description") or "",
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return converted


class ToolCallingLLMJudgeBackend:
    """Method-blinded tool-augmented LLM Judge backend supporting OpenAI & Anthropic tool loops."""

    def __init__(
        self,
        *,
        judge_id: str,
        judge_family: str,
        model: str,
        provider: str = "openai_compatible",
        base_url: str | None = None,
        api_key_env: str | None = None,
        max_tool_turns: int = 16,
        max_tokens: int = 4096,
        timeout_seconds: int = 120,
        temperature: float = 0.0,
        http_transport: HttpTransport | None = None,
    ) -> None:
        if provider not in PROVIDER_DEFAULT_BASE_URLS:
            raise ValueError(
                f"Unsupported Judge provider {provider!r}; expected one of {sorted(PROVIDER_DEFAULT_BASE_URLS)}."
            )
        self.judge_id = judge_id
        self.judge_family = judge_family
        self.model = model
        self.provider = provider
        self.api_key_env = api_key_env or PROVIDER_DEFAULT_KEY_ENVS[provider]
        self.max_tool_turns = max(1, int(max_tool_turns))
        self.max_tokens = int(max_tokens)
        self.timeout_seconds = int(timeout_seconds)
        self.temperature = float(temperature)
        self._http_transport = http_transport
        if base_url:
            self.base_url = base_url.rstrip("/")
        else:
            self.base_url = PROVIDER_DEFAULT_BASE_URLS[provider]

        self.usage_ledger: dict[str, Any] = {
            "calls": 0,
            "tool_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "wall_time_seconds": 0.0,
        }

    def telemetry_summary(self) -> dict[str, Any]:
        return {
            "judge_id": self.judge_id,
            "judge_family": self.judge_family,
            "model": self.model,
            "provider": self.provider,
            **self.usage_ledger,
            "total_tokens": self.usage_ledger["input_tokens"] + self.usage_ledger["output_tokens"],
        }

    def _resolve_api_key(self) -> str:
        val = os.environ.get(self.api_key_env, "").strip()
        if not val:
            if self._http_transport is not None:
                return "mock-transport-token"
            raise RuntimeError(
                f"Missing required Judge API key environment variable {self.api_key_env!r} for {self.judge_id}."
            )
        return val

    def _post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        if self._http_transport is not None:
            resp = self._http_transport(url, headers, payload)
        else:
            resp = _default_http_post_json(url, headers, payload, timeout=self.timeout_seconds)
        self.usage_ledger["wall_time_seconds"] += time.perf_counter() - t0
        self.usage_ledger["calls"] += 1
        usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
        self.usage_ledger["input_tokens"] += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        self.usage_ledger["output_tokens"] += int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        return resp

    def _run_openai_loop(self, user_prompt: str, toolbox: JudgeToolbox) -> dict[str, Any]:
        api_key = self._resolve_api_key()
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        tools = toolbox.tool_schemas()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        repaired_json_once = False
        for _turn in range(self.max_tool_turns):
            body = {
                "model": self.model,
                "temperature": self.temperature,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
            }
            resp = self._post(url, headers, body)
            choices = resp.get("choices") or []
            if not choices:
                raise RuntimeError(f"OpenAI-compatible response missing choices: {resp}")
            msg = choices[0].get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or "",
                        "tool_calls": tool_calls,
                    }
                )
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    tname = str(fn.get("name") or "")
                    raw_args = fn.get("arguments")
                    if isinstance(raw_args, dict):
                        parsed_args = raw_args
                    elif isinstance(raw_args, str) and raw_args.strip():
                        try:
                            parsed_args = json.loads(raw_args)
                        except ValueError:
                            parsed_args = {}
                    else:
                        parsed_args = {}
                    self.usage_ledger["tool_calls"] += 1
                    tool_out = toolbox.dispatch_tool(tname, parsed_args)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.get("id") or tname,
                            "content": json.dumps(tool_out, ensure_ascii=False),
                        }
                    )
                continue

            content = str(msg.get("content") or "")
            parsed = _extract_json_object(content)
            if parsed is not None:
                return parsed
            if not repaired_json_once:
                repaired_json_once = True
                messages.append({"role": "assistant", "content": content})
                messages.append(
                    {
                        "role": "user",
                        "content": "Your response was not valid JSON. Return ONLY a single valid JSON object matching the schema.",
                    }
                )
                continue
            raise RuntimeError(f"Judge {self.judge_id} returned non-JSON output after format repair: {content[:300]}")

        raise RuntimeError(f"Judge {self.judge_id} exceeded max_tool_turns={self.max_tool_turns} without final JSON.")

    def _run_anthropic_loop(self, user_prompt: str, toolbox: JudgeToolbox) -> dict[str, Any]:
        api_key = self._resolve_api_key()
        url = f"{self.base_url}/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        tools = _anthropic_tool_schemas(toolbox.tool_schemas())
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": user_prompt},
        ]

        repaired_json_once = False
        for _turn in range(self.max_tool_turns):
            body = {
                "model": self.model,
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
                "system": JUDGE_SYSTEM_PROMPT,
                "messages": messages,
                "tools": tools,
            }
            resp = self._post(url, headers, body)
            blocks = resp.get("content") or []
            if not isinstance(blocks, list) or not blocks:
                raise RuntimeError(f"Anthropic response missing content blocks: {resp}")
            tool_uses = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
            if tool_uses:
                messages.append({"role": "assistant", "content": blocks})
                tool_results: list[dict[str, Any]] = []
                for tu in tool_uses:
                    tname = str(tu.get("name") or "")
                    targs = tu.get("input") if isinstance(tu.get("input"), dict) else {}
                    self.usage_ledger["tool_calls"] += 1
                    tool_out = toolbox.dispatch_tool(tname, targs)
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": tu.get("id") or tname,
                            "content": json.dumps(tool_out, ensure_ascii=False),
                        }
                    )
                messages.append({"role": "user", "content": tool_results})
                continue

            text_parts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
            content = "\n".join(text_parts)
            parsed = _extract_json_object(content)
            if parsed is not None:
                return parsed
            if not repaired_json_once:
                repaired_json_once = True
                messages.append({"role": "assistant", "content": blocks})
                messages.append(
                    {
                        "role": "user",
                        "content": "Your response was not valid JSON. Return ONLY a single valid JSON object matching the schema.",
                    }
                )
                continue
            raise RuntimeError(f"Judge {self.judge_id} returned non-JSON output after format repair: {content[:300]}")

        raise RuntimeError(f"Judge {self.judge_id} exceeded max_tool_turns={self.max_tool_turns} without final JSON.")

    def _invoke(self, user_prompt: str, toolbox: JudgeToolbox) -> dict[str, Any]:
        if self.provider == "anthropic":
            return self._run_anthropic_loop(user_prompt, toolbox)
        return self._run_openai_loop(user_prompt, toolbox)

    def review_stage_a(self, stage_a_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        target_id = str(stage_a_payload.get("target_id") or "")
        return self._invoke(build_stage_a_prompt(stage_a_payload, target_id), toolbox)

    def review_stage_b(
        self,
        stage_a_draft: dict[str, Any],
        independent_reference_payload: dict[str, Any],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        target_id = str(independent_reference_payload.get("target_id") or stage_a_draft.get("target_id") or "")
        return self._invoke(build_stage_b_prompt(stage_a_draft, independent_reference_payload, target_id), toolbox)

    def verify_dispute_stage_c(self, stage_c_payload: dict[str, Any], toolbox: JudgeToolbox) -> dict[str, Any]:
        target_id = str(stage_c_payload.get("target_id") or "")
        return self._invoke(build_stage_c_prompt(stage_c_payload, target_id), toolbox)

    def clarify_consistency(
        self,
        draft_report: dict[str, Any],
        consistency_issues: list[dict[str, Any]],
        toolbox: JudgeToolbox,
    ) -> dict[str, Any]:
        return self._invoke(build_consistency_clarification_prompt(draft_report, consistency_issues), toolbox)


__all__ = [
    "HttpTransport",
    "PROVIDER_DEFAULT_BASE_URLS",
    "PROVIDER_DEFAULT_KEY_ENVS",
    "ToolCallingLLMJudgeBackend",
]
