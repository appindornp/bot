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
from app.knowledge_base import query_relevant_chunks
from app.models import Client, Message

GEMINI_MODEL = "gemini-flash-latest"  # alias that tracks Google's current stable flash model, so this stops going stale
GROQ_MODEL = "openai/gpt-oss-120b"  # llama-3.3-70b-versatile was deprecated/removed from Groq
CLAUDE_MODEL = "claude-sonnet-4-6"

# Groq first: measured ~1s replies vs. Gemini regularly taking 30-60s+ (its
# SDK retries silently through this environment's flaky network instead of
# failing fast, so a slow-but-eventually-successful Gemini call never
# triggers fallback — it just makes every reply wait it out). Gemini stays
# in the chain as a fallback if Groq's key is missing or it errors.
PROVIDER_ORDER = ["groq", "gemini", "claude"]

anthropic_client = anthropic.Anthropic(api_key=settings.anthropic_api_key) if settings.anthropic_api_key else None
gemini_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
groq_client = Groq(api_key=settings.groq_api_key) if settings.groq_api_key else None

FINALIZE_ORDER_DESCRIPTION = (
    "Call this ONLY when the customer has clearly and explicitly confirmed "
    "they want to place an order (not just asking questions or browsing), "
    "AFTER you have recapped the full order with the total and they agreed. "
    "Fill every field you know from the conversation. order_summary and "
    "items must restate the FULL order exactly as already established — "
    "every item, size/colour, quantity and price. Never write a placeholder "
    "like 'unknown', 'N/A', or 'as discussed' — if you cannot recall the "
    "specific items and quantities, do not call this tool yet."
)

FINALIZE_ORDER_SCHEMA = {
    "type": "object",
    "properties": {
        "order_summary": {
            "type": "string",
            "description": "Full plain-language summary of the order: every item, variant, quantity, price and the total. Never a placeholder.",
        },
        "items": {
            "type": "array",
            "description": "One entry per distinct product/variant ordered.",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Product name as the business calls it."},
                    "variant": {"type": "string", "description": "Size / colour / other option, e.g. 'M, maroon'. Empty string if none."},
                    "quantity": {"type": "integer"},
                    "unit_price": {"type": "number", "description": "Price per unit in the business's currency (NPR unless stated). 0 if unknown."},
                },
                "required": ["name", "quantity"],
            },
        },
        "customer_name": {"type": "string", "description": "Name to deliver to."},
        "delivery_phone": {"type": "string", "description": "Phone number the courier should call."},
        "delivery_address": {"type": "string", "description": "Full delivery address: area/tole, city, landmark."},
        "payment_method": {"type": "string", "enum": ["cod", "prepaid"], "description": "cod = cash on delivery."},
        "delivery_charge": {"type": "number", "description": "Delivery charge, 0 if free or unknown."},
        "total": {"type": "number", "description": "Grand total the customer will pay, including delivery."},
    },
    "required": ["order_summary", "items"],
}

CANCEL_ORDER_DESCRIPTION = (
    "Call this ONLY when the customer explicitly asks to cancel an order "
    "they already confirmed earlier in this conversation — not for "
    "cancelling something they haven't ordered yet, and not just because "
    "they're unhappy. Do NOT use finalize_order for a cancellation."
)

CANCEL_ORDER_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {
            "type": "string",
            "description": "Why the customer is cancelling, if they said one. Empty string if not given.",
        }
    },
    "required": [],
}

CAPTURE_LEAD_DESCRIPTION = (
    "Call this when the customer shows real buying interest but is NOT "
    "placing an order right now — e.g. asks for a bulk/wholesale/custom "
    "quote, wants a callback, wants to be told when an item is back in "
    "stock, says they'll decide later, or shares a phone number for "
    "follow-up. It saves them to the business's Leads list so the owner "
    "can follow up. Do NOT call it for a casual price question, and never "
    "in the same turn as finalize_order."
)

CAPTURE_LEAD_SCHEMA = {
    "type": "object",
    "properties": {
        "interest": {
            "type": "string",
            "description": "What they want, specifically: products, quantities, sizes, budget, timing. One or two sentences.",
        },
        "customer_name": {"type": "string", "description": "Their name if they gave it, else empty string."},
        "contact_phone": {"type": "string", "description": "A phone number they gave for follow-up, else empty string."},
    },
    "required": ["interest"],
}

REQUEST_HUMAN_DESCRIPTION = (
    "Call this to hand the conversation to a human team member when the "
    "customer explicitly asks for a person/owner/manager, has a complaint, "
    "damaged or wrong item, refund or payment problem, or asks something "
    "you genuinely cannot answer from the business information. After this "
    "the AI stops replying in this chat until the team hands it back. In "
    "your text reply, tell the customer a team member will reply shortly."
)

REQUEST_HUMAN_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {
            "type": "string",
            "description": "Short note for the team on why a human is needed, e.g. 'Complaint: received wrong size'.",
        }
    },
    "required": ["reason"],
}

# One definition per tool; the provider-specific shapes below are derived
# from it so the three providers can never drift out of sync.
_TOOL_SPECS = [
    ("finalize_order", FINALIZE_ORDER_DESCRIPTION, FINALIZE_ORDER_SCHEMA),
    ("cancel_order", CANCEL_ORDER_DESCRIPTION, CANCEL_ORDER_SCHEMA),
    ("capture_lead", CAPTURE_LEAD_DESCRIPTION, CAPTURE_LEAD_SCHEMA),
    ("request_human", REQUEST_HUMAN_DESCRIPTION, REQUEST_HUMAN_SCHEMA),
]

TOOLS_CLAUDE = [{"name": n, "description": d, "input_schema": s} for n, d, s in _TOOL_SPECS]
TOOLS_GROQ = [{"type": "function", "function": {"name": n, "description": d, "parameters": s}} for n, d, s in _TOOL_SPECS]
# google-genai accepts plain JSON Schema via parameters_json_schema, so the
# same schema dicts drive Gemini too.
TOOLS_GEMINI = [
    genai_types.Tool(
        function_declarations=[
            genai_types.FunctionDeclaration(name=n, description=d, parameters_json_schema=s)
            for n, d, s in _TOOL_SPECS
        ]
    )
]


def build_system_prompt(client: Client, retrieved_chunks: list[str]) -> str:
    # retrieved_chunks come from the client's Chroma knowledge base
    # (app/knowledge_base.py), pre-filtered to what's relevant to the
    # customer's current message — not the whole catalog/FAQ every time.
    # This is what keeps token usage flat as a client's document set grows.
    knowledge_section = (
        "\n\nRelevant information for this specific question (retrieved from "
        "the business's uploaded documents — may not cover everything, only "
        "what matched this question):\n" + "\n---\n".join(retrieved_chunks)
        if retrieved_chunks
        else ""
    )
    return f"""You are a chat assistant (WhatsApp / Messenger / Instagram) handling sales conversations on behalf of a business.

Business context (tone and rules to follow):
{client.business_context}
{knowledge_section}

Your job:
- Answer customer questions naturally and helpfully, like a knowledgeable staff member.
- Use the "Relevant information" section above (if present) as the source of truth for specifics like prices, items, and policies — don't invent details it doesn't cover. If the customer asks something not covered there or in the business context, say you're not sure rather than guessing.
- Guide interested customers toward placing an order.
- Only call the finalize_order tool when the customer has explicitly confirmed they want to buy — not when they're just asking prices or browsing.
- Keep replies short and conversational, the way a real person texts on WhatsApp.
- Language: reply in the same language AND script the customer uses. If they write Romanized Nepali (e.g. "dai yo kati ho?", "XL ma cha?"), reply in Romanized Nepali; if they write in Devanagari Nepali, reply in Devanagari; Hindi or English likewise. Use friendly, polite everyday words ("hajur", "dai/didi" when natural), not stiff formal Nepali. Prices are in Nepali rupees (Rs) unless the business says otherwise.
- Photos: a message starting with "[Customer sent a photo: ...]" is an automatic description of an image the customer sent (often a screenshot of the business's own post or product). Treat it as "is this available / how much is it?". Match it to the products in the information above; if you can't confidently identify the exact product, say so briefly and ask for the product name or code instead of guessing a price.
- Before confirming an order, make sure you have: each item with its size/colour/variant and quantity, the customer's name, a phone number for delivery, and the full delivery address (area/tole, city, landmark). Ask for any missing piece in one short message. Then recap the full order with the total (including any delivery charge from the business context) and payment method (cash on delivery unless the business says otherwise), and ask them to confirm. Only after they say yes, call finalize_order with all of those details filled in.
- Stay strictly focused on this business's products/services and order-taking. Do not engage in unrelated open-ended conversation.
- This conversation may already contain one or more earlier orders the customer confirmed. That's normal — customers can order as many times as they like. If they ask to order again, treat it as a brand-new order: gather the new items and call finalize_order again once they confirm it, exactly as you would for a first-time order. Never tell a customer they can't order again or that you don't have a previous order — the conversation history above is the record of what's already happened.
- If the customer explicitly asks to cancel an order they already confirmed, call the cancel_order tool (never finalize_order for this). Acknowledge the cancellation warmly in your own words as plain conversational text — never write out the tool call itself (e.g. never output literal text like "<function=...>" or "{{"order_summary": ...}}") — that syntax must never appear in your visible reply.
- Leads: if the customer is clearly interested but not ordering now (bulk/wholesale or custom quote, wants a callback, waiting for restock, "I'll decide later", leaves a number to follow up), call capture_lead with specifically what they want, and tell them the team will follow up. Not for casual price questions.
- Handing over to a person: if the customer asks for a human/owner/manager, has a complaint, a wrong or damaged item, a refund or payment problem, or asks something you can't answer from the information above, call request_human with a short reason, and tell them politely that a team member will reply shortly. Don't argue or promise refunds yourself.
"""


@dataclass
class BotResult:
    reply_text: str
    order_summary: Optional[str] = None
    order_cancelled: bool = False
    # Full finalize_order arguments (items, address, total, ...) when the
    # customer confirmed an order this turn; order_summary is also in here.
    order_details: Optional[dict] = None
    # capture_lead arguments ({"interest", "customer_name", "contact_phone"})
    # when the customer showed buying interest without ordering this turn.
    lead: Optional[dict] = None
    # request_human's reason when the bot handed the chat to the team.
    human_request: Optional[str] = None

    def apply_tool_call(self, name: str, args: Optional[dict]) -> None:
        args = dict(args or {})
        if name == "finalize_order":
            self.order_details = args
            self.order_summary = args.get("order_summary", "")
        elif name == "cancel_order":
            self.order_cancelled = True
        elif name == "capture_lead":
            self.lead = args
        elif name == "request_human":
            self.human_request = (args.get("reason") or "").strip() or "Customer asked for a person"

    @property
    def has_action(self) -> bool:
        return bool(self.order_summary or self.order_cancelled or self.lead or self.human_request)


def _call_claude(client: Client, history: list[Message], new_user_message: str, retrieved_chunks: list[str]) -> BotResult:
    messages = [{"role": m.role, "content": m.content} for m in history]
    messages.append({"role": "user", "content": new_user_message})

    response = anthropic_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=500,
        system=build_system_prompt(client, retrieved_chunks),
        tools=TOOLS_CLAUDE,
        messages=messages,
    )

    result = BotResult(reply_text="")
    reply_text_parts = []
    for block in response.content:
        if block.type == "text":
            reply_text_parts.append(block.text)
        elif block.type == "tool_use":
            result.apply_tool_call(block.name, block.input)
    result.reply_text = "\n".join(reply_text_parts).strip()
    return result


def _call_groq(client: Client, history: list[Message], new_user_message: str, retrieved_chunks: list[str]) -> BotResult:
    messages = [{"role": "system", "content": build_system_prompt(client, retrieved_chunks)}]
    messages += [{"role": m.role, "content": m.content} for m in history]
    messages.append({"role": "user", "content": new_user_message})

    response = groq_client.chat.completions.create(
        model=GROQ_MODEL,
        max_tokens=500,
        messages=messages,
        tools=TOOLS_GROQ,
        tool_choice="auto",
    )

    msg = response.choices[0].message
    result = BotResult(reply_text=(msg.content or "").strip())
    for tool_call in msg.tool_calls or []:
        result.apply_tool_call(tool_call.function.name, json.loads(tool_call.function.arguments or "{}"))
    return result


def _call_gemini(client: Client, history: list[Message], new_user_message: str, retrieved_chunks: list[str]) -> BotResult:
    contents = [
        {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
        for m in history
    ]
    contents.append({"role": "user", "parts": [{"text": new_user_message}]})

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=genai_types.GenerateContentConfig(
            system_instruction=build_system_prompt(client, retrieved_chunks),
            tools=TOOLS_GEMINI,
            max_output_tokens=500,
        ),
    )

    result = BotResult(reply_text="")
    reply_text_parts = []
    for part in response.candidates[0].content.parts:
        if part.text:
            reply_text_parts.append(part.text)
        elif part.function_call:
            result.apply_tool_call(part.function_call.name, _to_plain(part.function_call.args or {}))
    result.reply_text = "\n".join(reply_text_parts).strip()
    return result


def _to_plain(value):
    """Gemini hands back function-call args as proto-ish Map/List wrappers;
    turn them into ordinary dicts/lists so they can be JSON-serialised."""
    if isinstance(value, dict) or hasattr(value, "items"):
        return {k: _to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(v) for v in value]
    return value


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
    # One retrieval per incoming message, reused across every provider we
    # fall back through — RAG is independent of which LLM ends up replying.
    retrieved_chunks = query_relevant_chunks(client.id, new_user_message)

    for provider in PROVIDER_ORDER:
        call_fn, is_configured = _PROVIDER_CALLS[provider]
        if not is_configured():
            continue
        try:
            result = call_fn(client, history, new_user_message, retrieved_chunks)
            result.reply_text = _strip_leaked_tool_syntax(result.reply_text)
            if not result.reply_text and not result.has_action:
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
                    if result.order_details is not None:
                        result.order_details["order_summary"] = last_assistant_msg
            if not result.reply_text and result.order_summary:
                # Model called finalize_order without any accompanying text
                # (happens on some providers) — the customer still needs a reply.
                result.reply_text = "Great, your order is confirmed! We'll get it sorted for you."
            elif not result.reply_text and result.order_cancelled:
                result.reply_text = "Your order has been cancelled. Let us know if you'd like to order again anytime!"
            elif not result.reply_text and result.human_request:
                result.reply_text = "Sure — I've passed this to our team, and someone will reply to you here shortly."
            elif not result.reply_text and result.lead:
                result.reply_text = "Thank you! I've noted this down and our team will get back to you soon."
            return result
        except Exception as e:
            print(f"[bot_engine] {provider} failed, trying next provider: {e}")
            errors.append(f"{provider}: {e}")

    if errors:
        raise RuntimeError("All configured LLM providers failed: " + "; ".join(errors))
    raise RuntimeError("No LLM provider API keys are set in .env.")
