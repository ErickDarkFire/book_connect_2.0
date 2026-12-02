from ..config import get_settings


class LLMNotConfigured(RuntimeError):
    pass


class AnthropicLLM:
    def __init__(self, api_key=None, model=None):
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.anthropic_api_key
        self.model = model or settings.llm_model

    @property
    def configured(self):
        return bool(self.api_key)

    def generate(self, system, prompt, max_tokens=600):
        if not self.api_key:
            raise LLMNotConfigured("ANTHROPIC_API_KEY is not set")
        import anthropic

        client = anthropic.Anthropic(api_key=self.api_key)
        message = client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(block.text for block in message.content if getattr(block, "type", "") == "text").strip()
