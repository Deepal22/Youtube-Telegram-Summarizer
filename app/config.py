import os
from dataclasses import dataclass
from typing import Dict, Tuple

from dotenv import load_dotenv, find_dotenv


_dotenv_path = find_dotenv(usecwd=True)
load_dotenv(_dotenv_path or None)


@dataclass
class LanguageConfig:
    default_code: str = "en"
    default_name: str = "English"
    secondary_code: str = os.getenv("SECONDARY_LANG_CODE", "hi")
    secondary_name: str = os.getenv("SECONDARY_LANG_NAME", "Hindi")

    @property
    def supported_names(self) -> Dict[str, Tuple[str, str]]:
        """
        Map normalized language name -> (code, display_name).

        Example:
        - "english" -> ("en", "English")
        - "hindi" -> ("hi", "Hindi")
        """
        names = {
            self.default_name.lower(): (self.default_code, self.default_name),
            self.secondary_name.lower(): (self.secondary_code, self.secondary_name),
        }

        # Common aliases for Indian languages
        aliases = {
            "hin": "hindi",
            "hi": "hindi",
            "eng": "english",
            "en": "english",
        }
        out: Dict[str, Tuple[str, str]] = {}
        for key, value in names.items():
            out[key] = value
        for alias, target in aliases.items():
            if target in names:
                out[alias] = names[target]
        return out


def get_telegram_token() -> str:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set. Put it in .env or environment.")
    return token


def get_llm_settings() -> dict:
    """
    Settings for connecting to OpenClaw's OpenAI-compatible Chat Completions endpoint.

    Expected env vars:
    - OPENAI_API_KEY: OpenClaw gateway token (or actual OpenAI key)
    - OPENAI_BASE_URL: e.g. http://127.0.0.1:18789/v1
    - OPENCLAW_AGENT_ID: agent id (default: main)
    - LLM_MODEL: model name (default: "openclaw")
    """
    api_key = os.getenv("OPENAI_API_KEY")
    base_url = os.getenv("OPENAI_BASE_URL")
    agent_id = os.getenv("OPENCLAW_AGENT_ID", "main")
    model = os.getenv("LLM_MODEL", "openclaw")

    if not api_key or not base_url:
        raise RuntimeError(
            "OPENAI_API_KEY and OPENAI_BASE_URL must be set to talk to OpenClaw's Chat Completions endpoint."
        )

    return {
        "api_key": api_key,
        "base_url": base_url.rstrip("/"),
        "agent_id": agent_id,
        "model": model,
    }


LANG_CONFIG = LanguageConfig()

