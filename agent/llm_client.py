# """
# LLM client — wraps the Anthropic API with model routing and token tracking.
# """

# import json
# from typing import Any, Dict, List, Optional

# import anthropic

# from agent.config import (
#     ANTHROPIC_API_KEY,
#     MODEL_FAST, MODEL_STRONG,
#     MAX_TOKENS_FAST, MAX_TOKENS_STRONG,
#     PRICING,
#     AgentState,
# )


# class LLMClient:
#     """Thin wrapper around anthropic.Anthropic with cost tracking."""

#     def __init__(self, state: AgentState) -> None:
#         self.client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
#         self.state  = state

#     # ── Public ────────────────────────────────────────────────────────────────

#     def call(
#         self,
#         system: str,
#         messages: List[Dict[str, str]],
#         *,
#         use_strong: bool = False,
#         model: Optional[str] = None,
#         max_tokens: Optional[int] = None,
#     ) -> str:
#         """Call the API and return the text response."""
#         chosen_model     = model or (MODEL_STRONG if use_strong else MODEL_FAST)
#         chosen_max_tokens = max_tokens or (MAX_TOKENS_STRONG if use_strong else MAX_TOKENS_FAST)

#         response = self.client.messages.create(
#             model=chosen_model,
#             max_tokens=chosen_max_tokens,
#             system=system,
#             messages=messages,
#         )
#         self._track(chosen_model, response.usage)
#         return response.content[0].text

#     def call_json(
#         self,
#         system: str,
#         messages: List[Dict[str, str]],
#         *,
#         use_strong: bool = False,
#         max_tokens: Optional[int] = None,
#     ) -> Any:
#         """Call the API, strip markdown fences, and return parsed JSON."""
#         system_json = (
#             system.rstrip()
#             + "\n\nIMPORTANT: Respond with ONLY raw JSON — no markdown, "
#               "no backticks, no explanation before or after."
#         )
#         raw = self.call(system_json, messages, use_strong=use_strong, max_tokens=max_tokens)
#         cleaned = raw.strip()
#         # Strip accidental ``` fences
#         if cleaned.startswith("```"):
#             lines = cleaned.splitlines()
#             cleaned = "\n".join(lines[1:])
#             if cleaned.rstrip().endswith("```"):
#                 cleaned = cleaned.rstrip()[:-3]
#         return json.loads(cleaned.strip())

#     def cost_summary(self) -> str:
#         u = self.state.token_usage
#         return (
#             f"input={u['input_tokens']:,}  output={u['output_tokens']:,}  "
#             f"total={u['total_tokens']:,}  cost≈${u['estimated_cost_usd']:.4f}"
#         )

#     # ── Private ───────────────────────────────────────────────────────────────

#     def _track(self, model: str, usage: anthropic.types.Usage) -> None:
#         inp  = usage.input_tokens
#         out  = usage.output_tokens
#         pricing = PRICING.get(model, {"input": 3.0, "output": 15.0})
#         cost = (inp * pricing["input"] + out * pricing["output"]) / 1_000_000
#         self.state.token_usage["input_tokens"]       += inp
#         self.state.token_usage["output_tokens"]      += out
#         self.state.token_usage["total_tokens"]       += inp + out
#         self.state.token_usage["estimated_cost_usd"] += cost


"""
LLM client — supports BOTH real Anthropic API and Mock LLM for testing.
"""

import json
import os
from typing import Any, Dict, List, Optional

import anthropic

from agent.config import (
    ANTHROPIC_API_KEY,
    MODEL_FAST, MODEL_STRONG,
    MAX_TOKENS_FAST, MAX_TOKENS_STRONG,
    PRICING,
    AgentState,
)


# ✅ ---------------- MOCK LLM ----------------
class MockLLM:
    """Fake LLM to simulate responses for testing pipeline."""

    def __init__(self):
        self.step = 0  # helps simulate iterations

    def generate(self, system: str, messages: List[Dict[str, str]]) -> str:
        self.step += 1

        full_prompt = system + " " + " ".join([m["content"] for m in messages]).lower()

        # 🔍 Diagnosis simulation
        if "diagnose" in full_prompt or "error" in full_prompt:
            return "The bug is in function add(): it returns subtraction instead of addition."

        # 🔧 Patch simulation
        if "fix" in full_prompt or "patch" in full_prompt:
            return """
def add(a, b):
    return a + b
"""

        # ✅ Verification simulation
        if "verify" in full_prompt or "test" in full_prompt:
            return "The fix looks correct and should pass tests."

        return "Mock response"


# ✅ ---------------- MAIN CLIENT ----------------
class LLMClient:
    """Wrapper around Anthropic API + Mock fallback."""

    def __init__(self, state: AgentState) -> None:
        self.state = state

        # 🔑 Decide mode
        self.use_mock = os.getenv("USE_MOCK_LLM", "true").lower() == "true"

        if self.use_mock:
            print("⚠️ Using MOCK LLM (no API calls)")
            self.client = MockLLM()
        else:
            print("🚀 Using REAL Anthropic API")
            self.client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    # ── Public ────────────────────────────────────────────────────────────────

    def call(
        self,
        system: str,
        messages: List[Dict[str, str]],
        *,
        use_strong: bool = False,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> str:

        # ✅ MOCK FLOW
        if self.use_mock:
            return self.client.generate(system, messages)

        # ✅ REAL API FLOW
        chosen_model = model or (MODEL_STRONG if use_strong else MODEL_FAST)
        chosen_max_tokens = max_tokens or (
            MAX_TOKENS_STRONG if use_strong else MAX_TOKENS_FAST
        )

        response = self.client.messages.create(
            model=chosen_model,
            max_tokens=chosen_max_tokens,
            system=system,
            messages=messages,
        )

        self._track(chosen_model, response.usage)
        return response.content[0].text

    def call_json(
        self,
        system: str,
        messages: List[Dict[str, str]],
        *,
        use_strong: bool = False,
        max_tokens: Optional[int] = None,
    ) -> Any:

        raw = self.call(system, messages, use_strong=use_strong, max_tokens=max_tokens)

        cleaned = raw.strip()

        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            cleaned = "\n".join(lines[1:])
            if cleaned.rstrip().endswith("```"):
                cleaned = cleaned.rstrip()[:-3]

        try:
            return json.loads(cleaned.strip())
        except:
            # ✅ fallback for mock
            return {"mock_response": cleaned}

    def cost_summary(self) -> str:
        if self.use_mock:
            return "Mock mode — no cost"

        u = self.state.token_usage
        return (
            f"input={u['input_tokens']:,}  output={u['output_tokens']:,}  "
            f"total={u['total_tokens']:,}  cost≈${u['estimated_cost_usd']:.4f}"
        )

    # ── Private ───────────────────────────────────────────────────────────────

    def _track(self, model: str, usage: anthropic.types.Usage) -> None:
        inp = usage.input_tokens
        out = usage.output_tokens
        pricing = PRICING.get(model, {"input": 3.0, "output": 15.0})

        cost = (inp * pricing["input"] + out * pricing["output"]) / 1_000_000

        self.state.token_usage["input_tokens"] += inp
        self.state.token_usage["output_tokens"] += out
        self.state.token_usage["total_tokens"] += inp + out
        self.state.token_usage["estimated_cost_usd"] += cost