"""
Turns a customer's photo (usually a screenshot of the seller's own post, or
a picture of a product) into a short text description, so it can go
through the exact same reply pipeline as a typed message — the same way
app/voice.py does for voice notes.

Describing once up front (instead of sending the image to the chat model)
means:
  * every chat provider in bot_engine's fallback chain works, including
    ones without vision (Groq's gpt-oss),
  * the description is stored in the conversation history as text, so
    later turns ("ok I'll take 2 of that one") still have context,
  * the RAG lookup can match the description against the catalog.

Gemini first (free tier, good at reading screenshots), Claude as fallback.
"""

import base64

import anthropic
from google import genai
from google.genai import types as genai_types

from app.config import settings

GEMINI_VISION_MODEL = "gemini-flash-latest"
CLAUDE_VISION_MODEL = "claude-sonnet-4-6"
SUPPORTED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

VISION_PROMPT = (
    "A customer sent this image to an online shop's chat. Describe it for the "
    "shop assistant in 2-3 short sentences of English: what product it shows "
    "(type, colour, pattern, material if visible), and copy any visible text "
    "exactly — product name, code, size, price, brand. If it's a screenshot of "
    "a social media post or chat, extract the product and price details from "
    "it. If it's not a product (e.g. a payment receipt or a location), say what "
    "it is and copy the key details. No preamble."
)

_gemini = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
_claude = anthropic.Anthropic(api_key=settings.anthropic_api_key) if settings.anthropic_api_key else None


def _normalise_mime(mime_type: str) -> str:
    mime = (mime_type or "").split(";")[0].strip().lower()
    return "image/jpeg" if mime in ("image/jpg", "") else mime


def describe_image(image_bytes: bytes, mime_type: str) -> str:
    mime = _normalise_mime(mime_type)
    if mime not in SUPPORTED_MIME_TYPES:
        raise ValueError(f"Unsupported image type {mime!r}")
    errors = []
    if _gemini is not None:
        try:
            response = _gemini.models.generate_content(
                model=GEMINI_VISION_MODEL,
                contents=[genai_types.Part.from_bytes(data=image_bytes, mime_type=mime), VISION_PROMPT],
            )
            text = (response.text or "").strip()
            if text:
                return text
            errors.append("gemini: empty description")
        except Exception as e:
            errors.append(f"gemini: {e}")
    if _claude is not None:
        try:
            response = _claude.messages.create(
                model=CLAUDE_VISION_MODEL,
                max_tokens=300,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(image_bytes).decode()}},
                        {"type": "text", "text": VISION_PROMPT},
                    ],
                }],
            )
            text = "".join(b.text for b in response.content if b.type == "text").strip()
            if text:
                return text
            errors.append("claude: empty description")
        except Exception as e:
            errors.append(f"claude: {e}")
    raise RuntimeError("Image description failed: " + ("; ".join(errors) or "no vision provider configured (set GEMINI_API_KEY or ANTHROPIC_API_KEY)"))


def photo_message_text(description: str, caption: str | None = None) -> str:
    """The text that stands in for the photo in the conversation."""
    text = f"[Customer sent a photo: {description}]"
    if caption and caption.strip():
        text += f"\n{caption.strip()}"
    return text
