"""The model behind the Department: Claude Haiku 5.5 through the Sprites Anthropic connector.

Never call this directly — go through treasury.call_llm(), which enforces the budget and
records every call in the ledger.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str
    model: str
    content: List[Dict[str, Any]] = field(default_factory=list)


class AnthropicLLM:
    """Official SDK pointed at the gateway. The gateway replaces the placeholder key
    with the stored credential (verified in M0)."""

    def __init__(self, base_url: str):
        import anthropic

        self._anthropic = anthropic
        self.client = anthropic.Anthropic(base_url=base_url, api_key="injected-by-sprites-gateway",
                                          max_retries=1, timeout=60.0)

    def complete(self, *, model: str, system: str, messages: List[Dict[str, Any]], max_tokens: int = 4000,
                 json_schema: Optional[Dict[str, Any]] = None,
                 tools: Optional[List[Dict[str, Any]]] = None) -> LLMResult:
        # Low effort: these are short, formulaic writing tasks; Haiku 5.5 thinks adaptively.
        output_config: Dict[str, Any] = {"effort": "low"}
        if json_schema:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        kwargs: Dict[str, Any] = dict(model=model, max_tokens=max_tokens, system=system,
                                      messages=messages, output_config=output_config)
        if tools:
            kwargs["tools"] = tools
        a = self._anthropic
        try:
            resp = self.client.messages.create(**kwargs)
        except a.APIStatusError as e:
            raise LLMError(f"Anthropic HTTP {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError(f"Anthropic connection error: {e}") from e
        text = "".join(b.text for b in resp.content if b.type == "text")
        return LLMResult(text=text, input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens,
                         stop_reason=resp.stop_reason or "", model=resp.model,
                         content=[b.model_dump() for b in resp.content])


Responder = Callable[[str, List[Dict[str, Any]], Optional[Dict[str, Any]]], str]


class FakeLLM:
    """Deterministic stand-in for tests and DUB_FAKE=1. `responder(system, messages, schema)`
    returns the text; token usage is approximated as len/4."""

    def __init__(self, responder: Optional[Responder] = None, fail: bool = False):
        self.responder = responder or default_fake_responder
        self.fail = fail
        self.calls: List[Dict[str, Any]] = []

    def complete(self, *, model: str, system: str, messages: List[Dict[str, Any]], max_tokens: int = 4000,
                 json_schema: Optional[Dict[str, Any]] = None,
                 tools: Optional[List[Dict[str, Any]]] = None) -> LLMResult:
        self.calls.append({"system": system, "messages": messages, "schema": json_schema})
        if self.fail:
            raise LLMError("fake failure")
        text = self.responder(system, messages, json_schema)
        prompt = system + json.dumps(messages)
        return LLMResult(text=text, input_tokens=len(prompt) // 4, output_tokens=max(1, len(text) // 4),
                         stop_reason="end_turn", model=model, content=[{"type": "text", "text": text}])


_ABANDON_WORDS = re.compile(r"rust|dark mode|potjie|crypto|startup|boerewors", re.I)
_CRITICAL_WORDS = re.compile(r"api key|crash|never worked|nan|security|exposed", re.I)


def default_fake_responder(system: str, messages: List[Dict[str, Any]], schema: Optional[Dict[str, Any]]) -> str:
    """Keyword triage + boilerplate prose, enough to drive the whole demo offline."""
    user = messages[-1]["content"] if messages else ""
    if isinstance(user, list):
        user = " ".join(part.get("text", "") for part in user if isinstance(part, dict))
    if schema and "items" in schema.get("properties", {}):
        items = []
        for m in re.finditer(r"^#(\d+) \[(issue|pull_request)\] (.+)$", user, re.M):
            number, kind, title = int(m.group(1)), m.group(2), m.group(3)
            if _CRITICAL_WORDS.search(title):
                prio, reason = "critical", "The matter affects every user and cannot be deferred."
            elif kind == "issue" and _ABANDON_WORDS.search(title):
                prio, reason = "abandon", "The request falls outside the repository's stated purpose."
            else:
                prio, reason = "routine", "The matter may proceed through ordinary channels."
            items.append({"number": number, "priority": prio, "reason": reason})
        return json.dumps({"items": items})
    if schema and "summary" in schema.get("properties", {}):
        repos = re.findall(r"^REPO (\S+)$", user, re.M)
        return json.dumps({
            "summary": "Management became unavailable while matters remained open. The Department has "
                       "maintained custody and records the position below.",
            "recommendations": [{"repo": r, "recommendation": "Resolve the critical matters before any new work is begun."}
                                for r in repos],
        })
    return "The Department records this development with appropriate gravity."
