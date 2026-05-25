"""Conversational agent wrapping OpenAI gpt-4o-mini for one phone call.

The agent qualifies the lead via a short Gujarati questionnaire and recommends
the best-fit property from the loaded catalog.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Optional

from openai import AsyncOpenAI

from prompts import build_system_prompt


# Phrases that strongly suggest the caller is wrapping up.
_GOODBYE_PATTERNS = [
    r"\bbye\b", r"\bbaay\b", r"\bbaai\b",
    "આભાર", "ધન્યવાદ", "બાય", "બાય બાય",
    "રાખું છું", "ફોન મૂકું", "મૂકું છું",
    "વાત પછી", "પછી વાત", "પછી કરીશ",
    "નથી જોઈતું", "રસ નથી", "નથી રસ",
]


def _strip_for_tts(text: str) -> str:
    """Remove characters that Sarvam TTS would literally vocalize."""
    text = re.sub(r"\*+", "", text)             # ** markdown bold
    text = re.sub(r"[\r\n]+", " ", text)        # newlines -> space
    text = re.sub(r"[#`_>|]", "", text)         # other markdown chars
    # Sarvam reads "/" as "by", so swap to a natural Gujarati separator.
    text = text.replace("/", " કે ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def looks_like_goodbye(text: str) -> bool:
    t = text.lower()
    return any(re.search(p, t) for p in _GOODBYE_PATTERNS)


@dataclass
class Agent:
    leads: list[dict]
    history: list[dict] = field(default_factory=list)
    client: Optional[AsyncOpenAI] = None
    model: str = ""
    ended: bool = False

    def __post_init__(self) -> None:
        self.client = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.history.append(
            {"role": "system", "content": build_system_prompt(self.leads)}
        )

    def seed_assistant(self, text: str) -> None:
        """Record the opening line we already spoke so the model has context."""
        self.history.append({"role": "assistant", "content": text})

    async def respond(self, user_text: str) -> str:
        if not user_text.strip():
            return ""
        self.history.append({"role": "user", "content": user_text})

        resp = await self.client.chat.completions.create(
            model=self.model,
            messages=self.history,
            temperature=0.4,
            max_tokens=110,
        )
        reply = (resp.choices[0].message.content or "").strip()

        if "[END_CALL]" in reply:
            self.ended = True
            reply = reply.replace("[END_CALL]", "").strip()
        elif looks_like_goodbye(user_text):
            self.ended = True

        reply = _strip_for_tts(reply)
        self.history.append({"role": "assistant", "content": reply})
        return reply
