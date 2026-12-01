"""
Transcribes incoming WhatsApp voice notes so the bot can reply to them
through the exact same pipeline as typed messages (app/bot_engine.py never
needs to know a message started as audio).

Uses Groq's Whisper API — GROQ_API_KEY is already required for chat
fallback in bot_engine.py, and Groq's free tier is fast enough that
transcription doesn't add noticeable latency before the reply.
"""

from groq import Groq

from app.config import settings

TRANSCRIPTION_MODEL = "whisper-large-v3-turbo"

_client = Groq(api_key=settings.groq_api_key) if settings.groq_api_key else None


def transcribe_audio(audio_bytes: bytes, filename: str = "voice.ogg") -> str:
    if _client is None:
        raise RuntimeError("GROQ_API_KEY is not set — required for voice transcription (app/voice.py).")
    response = _client.audio.transcriptions.create(
        model=TRANSCRIPTION_MODEL,
        file=(filename, audio_bytes),
    )
    return response.text.strip()
