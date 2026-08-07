"""
The bot engine is the one piece of this project that is genuinely "yours" —
everything else (webhook plumbing, DB, notifications) is infrastructure.

Design: one LLM call per incoming message. The model is given the client's
business context (products/services, tone, rules) plus the conversation so
far, and can optionally call the `finalize_order` tool when the customer has
clearly confirmed a purchase. This keeps "chat naturally" and "detect the
order" in a single call instead of two separate fragile steps.

Provider fallback: tries Gemini, then Groq, then Claude, in that order —
free providers first, Claude (paid) as the reliability backstop. Whichever
providers have an API key set in .env are tried; the others are skipped.
If a provider errors (rate limit, outage, bad key), we log it and move to
the next one rather than failing the whole request.
"""

import json
import re
from dataclasses import dataclass
from typing import Optional

import anthropic
from google import genai
from google.genai import types as genai_types
from groq import Groq

from app.config import settings
from app.models import Client, Message

GEMINI_MODEL = "gemini-2.5-flash"
GROQ_MODEL = "llama-3.3-70b-versatile"
CLAUDE_MODEL = "claude-sonnet-4-6"

PROVIDER_ORDER = ["gemini", "groq", "claude"]

anthropic_client = anthropic.Anthropic(api_key=settings.anthropic_api_key) if settings.anthropic_api_key else None
gemini_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
groq_client = Groq(api_key=settings.groq_api_key) if settings.groq_api_key else None

FINALIZE_ORDER_DESCRIPTION = (
    "Call this ONLY when the customer has clearly and explicitly confirmed "
    "they want to place an order (not just asking questions or browsing). "
    "The order_summary argument must restate the FULL order exactly as "
    "already established earlier in this conversation — every item, "
    "quantity, and variant (e.g. '2 plates of Veg Jhol Momo, Rs 280 total'). "
    "Never write a placeholder like 'unknown', 'N/A', or 'as discussed' — "
    "if you cannot recall the specific items and quantities from the "
    "conversation, do not call this tool yet."
)

# Same schema, three shapes: Claude's input_schema, Groq/OpenAI's function.parameters
# (identical JSON Schema format, reused as-is), and Gemini's typed Schema object.
FINALIZE_ORDER_TOOL_CLAUDE = {
    "name": "finalize_order",
    "description": FINALIZE_ORDER_DESCRIPTION,
    "input_schema": {
        "type": "object",
        "properties": {
            "order_summary": {
                "type": "string",
                "description": "Full plain-language summary of what the customer ordered, restating every item, quantity, and variant already discussed in the conversation. Never a placeholder.",
            }
        },
        "required": ["order_summary"],
    },
}

FINALIZE_ORDER_TOOL_GROQ = {
    "type": "function",
    "function": {
        "name": "finalize_order",
        "description": FINALIZE_ORDER_DESCRIPTION,
        "parameters": FINALIZE_ORDER_TOOL_CLAUDE["input_schema"],
    },
}

FINALIZE_ORDER_TOOL_GEMINI = genai_types.Tool(
    function_declarations=[
        genai_types.FunctionDeclaration(
            name="finalize_order",
            description=FINALIZE_ORDER_DESCRIPTION,
            parameters=genai_types.Schema(
                type="OBJECT",
                properties={
                    "order_summary": genai_types.Schema(
                        type="STRING",
                        description="Full plain-language summary of what the customer ordered, restating every item, quantity, and variant already discussed in the conversation. Never a placeholder.",
                    )
                },
                required=["order_summary"],
            ),
        )
    ]
)

CANCEL_ORDER_DESCRIPTION = (
    "Call this ONLY when the customer explicitly asks to cancel an order "
    "they already confirmed earlier in this conversation — not for "
    "cancelling something they haven't ordered yet, and not just because "
    "they're unhappy. Do NOT use finalize_order for a cancellation."
)

CANCEL_ORDER_TOOL_CLAUDE = {
    "name": "cancel_order",
    "description": CANCEL_ORDER_DESCRIPTION,
    "input_schema": {
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "description": "Why the customer is cancelling, if they said one. Empty string if not given.",
            }
        },
        "required": [],
    },
}

CANCEL_ORDER_TOOL_GROQ = {
    "type": "function",
    "function": {
        "name": "cancel_order",
        "description": CANCEL_ORDER_DESCRIPTION,
        "parameters": CANCEL_ORDER_TOOL_CLAUDE["input_schema"],
    },
}

CANCEL_ORDER_TOOL_GEMINI = genai_types.Tool(
    function_declarations=[
        genai_types.FunctionDeclaration(
            name="cancel_order",
            description=CANCEL_ORDER_DESCRIPTION,
            parameters=genai_types.Schema(
                type="OBJECT",
                properties={
                    "reason": genai_types.Schema(
                        type="STRING",
                        description="Why the customer is cancelling, if they said one. Empty string if not given.",
                    )
                },
                required=[],
            ),
        )
    ]
)


def build_system_prompt(client: Client) -> str:
    return f"""You are a WhatsApp assistant handling sales conversations on behalf of a business.

Business context (products/services, tone, and rules to follow):
{client.business_context}

Your job:
- Answer customer questions naturally and helpfully, like a knowledgeable staff member.
- Guide interested customers toward placing an order.
- Only call the finalize_order tool when the customer has explicitly confirmed they want to buy — not when they're just asking prices or browsing.
- Keep replies short and conversational, the way a real person texts on WhatsApp.
- Stay strictly focused on this business's products/services and order-taking. Do not engage in unrelated open-ended conversation.
- This conversation may already contain one or more earlier orders the customer confirmed. That's normal — customers can order as many times as they like. If they ask to order again, treat it as a brand-new order: gather the new items and call finalize_order again once they confirm it, exactly as you would for a first-time order. Never tell a customer they can't order again or that you don't have a previous order — the conversation history above is the record of what's already happened.
- If the customer explicitly asks to cancel an order they already confirmed, call the cancel_order tool (never finalize_order for this). Acknowledge the cancellation warmly in your own words as plain conversational text — never write out the tool call itself (e.g. never output literal text like "<function=...>" or "{{"order_summary": ...}}") — that syntax must never appear in your visible reply.
"""


@dataclass
class BotResult:
    reply_text: str
    order_summary: Optional[str] = None
    order_cancelled: bool = False


def _call_claude(client: Client, history: list[Message], new_user_message: str) -> BotResult:
    messages = [{"role": m.role, "content": m.content} for m in history]
    messages.append({"role": "user", "content": new_user_message})

    response = anthropic_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=500,
        system=build_system_prompt(client),
        tools=[FINALIZE_ORDER_TOOL_CLAUDE, CANCEL_ORDER_TOOL_CLAUDE],
        messages=messages,
    )

    reply_text_parts = []
    order_summary = None
    order_cancelled = False
    for block in response.content:
        if block.type == "text":
            reply_text_parts.append(block.text)
        elif block.type == "tool_use" and block.name == "finalize_order":
            order_summary = block.input.get("order_summary", "")
        elif block.type == "tool_use" and block.name == "cancel_order":
            order_cancelled = True

    return BotResult(
        reply_text="\n".join(reply_text_parts).strip(),
        order_summary=order_summary,
        order_cancelled=order_cancelled,
    )


def _call_groq(client: Client, history: list[Message], new_user_message: str) -> BotResult:
    messages = [{"role": "system", "content": build_system_prompt(client)}]
    messages += [{"role": m.role, "content": m.content} for m in history]
    messages.append({"role": "user", "content": new_user_message})

    response = groq_client.chat.completions.create(
        model=GROQ_MODEL,
        max_tokens=500,
        messages=messages,
        tools=[FINALIZE_ORDER_TOOL_GROQ, CANCEL_ORDER_TOOL_GROQ],
        tool_choice="auto",
    )

    msg = response.choices[0].message
    order_summary = None
    order_cancelled = False
    for tool_call in msg.tool_calls or []:
        if tool_call.function.name == "finalize_order":
            args = json.loads(tool_call.function.arguments)
            order_summary = args.get("order_summary", "")
        elif tool_call.function.name == "cancel_order":
            order_cancelled = True

    return BotResult(
        reply_text=(msg.content or "").strip(),
        order_summary=order_summary,
        order_cancelled=order_cancelled,
    )


def _call_gemini(client: Client, history: list[Message], new_user_message: str) -> BotResult:
    contents = [
        {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
        for m in history
    ]
    contents.append({"role": "user", "parts": [{"text": new_user_message}]})

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=genai_types.GenerateContentConfig(
            system_instruction=build_system_prompt(client),
            tools=[FINALIZE_ORDER_TOOL_GEMINI, CANCEL_ORDER_TOOL_GEMINI],
            max_output_tokens=500,
        ),
    )

    reply_text_parts = []
    order_summary = None
    order_cancelled = False
    for part in response.candidates[0].content.parts:
        if part.text:
            reply_text_parts.append(part.text)
        elif part.function_call and part.function_call.name == "finalize_order":
            order_summary = part.function_call.args.get("order_summary", "")
        elif part.function_call and part.function_call.name == "cancel_order":
            order_cancelled = True

    return BotResult(
        reply_text="\n".join(reply_text_parts).strip(),
        order_summary=order_summary,
        order_cancelled=order_cancelled,
    )


_PROVIDER_CALLS = {
    "gemini": (_call_gemini, lambda: gemini_client is not None),
    "groq": (_call_groq, lambda: groq_client is not None),
    "claude": (_call_claude, lambda: anthropic_client is not None),
}


# Some models occasionally write a placeholder instead of actually restating
# the order, despite the tool description telling them not to.
_PLACEHOLDER_ORDER_SUMMARIES = {"unknown", "n/a", "na", "not specified", "unspecified", "tbd", "unclear", "as discussed"}


def _is_placeholder_summary(summary: str) -> bool:
    return summary.strip().lower().rstrip(".") in _PLACEHOLDER_ORDER_SUMMARIES


# Safety net: some models occasionally write the tool call out as literal
# visible text (e.g. Llama's native `<function=name>{...}</function>` format)
# instead of using real structured tool-calling. That should never reach a
# customer regardless of which provider produced it.
_LEAKED_TOOL_CALL_RE = re.compile(r"<function=.*?(?:</function>|$)", re.DOTALL)


def _strip_leaked_tool_syntax(text: str) -> str:
    return _LEAKED_TOOL_CALL_RE.sub("", text).strip()


def get_bot_response(client: Client, history: list[Message], new_user_message: str) -> BotResult:
    errors = []

    for provider in PROVIDER_ORDER:
        call_fn, is_configured = _PROVIDER_CALLS[provider]
        if not is_configured():
            continue
        try:
            result = call_fn(client, history, new_user_message)
            result.reply_text = _strip_leaked_tool_syntax(result.reply_text)
            if not result.reply_text and not result.order_summary and not result.order_cancelled:
                raise ValueError("empty response")
            if result.order_summary and _is_placeholder_summary(result.order_summary):
                # The bot always recaps the order in its own message right
                # before asking the customer to confirm — reuse that instead
                # of a placeholder the model wrote for the tool call.
                last_assistant_msg = next(
                    (m.content for m in reversed(history) if m.role == "assistant"), None
                )
                if last_assistant_msg:
                    result.order_summary = last_assistant_msg
            if not result.reply_text and result.order_summary:
                # Model called finalize_order without any accompanying text
                # (happens on some providers) — the customer still needs a reply.
                result.reply_text = "Great, your order is confirmed! We'll get it sorted for you."
            elif not result.reply_text and result.order_cancelled:
                result.reply_text = "Your order has been cancelled. Let us know if you'd like to order again anytime!"
            return result
        except Exception as e:
            print(f"[bot_engine] {provider} failed, trying next provider: {e}")
            errors.append(f"{provider}: {e}")

    if errors:
        raise RuntimeError("All configured LLM providers failed: " + "; ".join(errors))
    raise RuntimeError("No LLM provider API keys are set in .env.")
