"""Free-tier editor; never fall back to a paid endpoint."""
import requests
from config import env, env_bool
from ai_client import DeepSeekError


class FreeEditor:
    model = "gemini-3.1-flash-lite"

    def __init__(self):
        self.api_key = env("GEMINI_FREE_API_KEY")
        # This is operator attestation, not a remote billing verification.
        self.enabled = env_bool("GEMINI_FREE_PROJECT_VERIFIED", False)

    @property
    def available(self):
        return bool(self.enabled and self.api_key)

    def chat(self, system_prompt, user_prompt, *, temperature=0.7,
             max_tokens=800, timeout=90):
        if not self.available:
            raise DeepSeekError("Free Gemini project not configured")
        try:
            response = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/models/"
                + self.model + ":generateContent",
                headers={"x-goog-api-key": self.api_key},
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {
                        "temperature": temperature,
                        "maxOutputTokens": min(int(max_tokens), 2048),
                        "responseMimeType": "application/json",
                    },
                },
                timeout=(10, min(timeout, 90)),
                allow_redirects=False,
            )
            if response.status_code != 200:
                raise DeepSeekError("Gemini HTTP " + str(response.status_code))
            parts = response.json()["candidates"][0]["content"]["parts"]
            result = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            if not result:
                raise DeepSeekError("Empty Gemini response")
            return result
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
            raise DeepSeekError("Free Gemini unavailable") from None
