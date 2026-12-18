"""Real AI providers, called over plain HTTPS so no vendor SDKs are needed."""
import httpx

from app.config import Settings, get_settings
from app.services.ai.base import AIError, AIProvider


class _HTTPProvider(AIProvider):
    def __init__(self, settings: Settings, api_key: str, model: str):
        if not api_key:
            raise AIError(f"{self.name} is selected but its API key is not set. Add it to .env or use AI_PROVIDER=mock.")
        self.api_key = api_key
        self.model = model
        self.timeout = settings.ai_timeout_seconds

    def _post(self, url: str, json: dict, headers: dict | None = None) -> dict:
        try:
            resp = httpx.post(url, json=json, headers=headers, timeout=self.timeout)
        except httpx.TimeoutException:
            raise AIError(f"{self.name} took too long to answer. Please try again.") from None
        except httpx.HTTPError as exc:
            raise AIError(f"Couldn't reach {self.name}: {exc.__class__.__name__}.") from None
        if resp.status_code in (401, 403):
            raise AIError(f"{self.name} rejected the API key. Check it in .env.")
        if resp.status_code == 429:
            raise AIError(f"{self.name} rate limit reached. Wait a minute and try again.")
        if resp.status_code >= 400:
            raise AIError(f"{self.name} returned an error ({resp.status_code}).")
        return resp.json()


class AnthropicProvider(_HTTPProvider):
    name = "Anthropic"

    def complete(self, system: str, user: str) -> str:
        data = self._post(
            "https://api.anthropic.com/v1/messages",
            json={
                "model": self.model,
                "max_tokens": 8000,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            },
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
        )
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class OpenAIProvider(_HTTPProvider):
    name = "OpenAI"

    def complete(self, system: str, user: str) -> str:
        data = self._post(
            "https://api.openai.com/v1/chat/completions",
            json={
                "model": self.model,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        return data["choices"][0]["message"]["content"] or ""


class GeminiProvider(_HTTPProvider):
    name = "Gemini"

    def complete(self, system: str, user: str) -> str:
        data = self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            headers={"x-goog-api-key": self.api_key},
        )
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            raise AIError("Gemini returned an empty answer (it may have been blocked).") from None


def get_provider(settings: Settings | None = None) -> AIProvider:
    s = settings or get_settings()
    match s.ai_provider.lower():
        case "mock":
            from app.services.ai.mock import MockProvider
            return MockProvider()
        case "anthropic":
            return AnthropicProvider(s, s.anthropic_api_key, s.anthropic_model)
        case "openai":
            return OpenAIProvider(s, s.openai_api_key, s.openai_model)
        case "gemini":
            return GeminiProvider(s, s.gemini_api_key, s.gemini_model)
    raise AIError(f"Unknown AI_PROVIDER '{s.ai_provider}'. Use mock, gemini, anthropic or openai.")
