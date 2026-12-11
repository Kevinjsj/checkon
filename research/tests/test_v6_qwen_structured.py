"""Exercise the optional Ollama response schema without a live service."""

import json

import httpx

from checkon.ai.qwen_adapter import QwenAdapter


def test_qwen_passes_schema_to_ollama():
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}

    def reply(request):
        payload = json.loads(request.content)
        assert payload["format"] == schema
        assert payload["options"]["temperature"] == 0
        return httpx.Response(200, json={"message": {"content": '{"answer":"ok"}'}})

    adapter = QwenAdapter(response_schema=schema, max_calls=1, transport=httpx.MockTransport(reply))
    result = adapter.generate_json(purpose="structured_probe", system_prompt="Respond in JSON", user_prompt="probe")
    assert result.parsed_json == {"answer": "ok"}

