import io
import json
from email.message import Message
from unittest import TestCase
from unittest.mock import Mock, patch

from harness.streaming import completion


class StreamingTests(TestCase):
    def test_visible_deltas_publish_before_stream_ends(self):
        response = io.BytesIO(
            b'data: {"choices":[{"delta":{"reasoning_content":"internal"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":" world"}}]}\n\n'
            b'data: [DONE]\n\n'
        )
        response.headers = Message()
        response.headers["Content-Type"] = "text/event-stream"
        calls = []
        with patch("harness.streaming.HTTP.open", Mock(return_value=response)):
            result = completion("http://127.0.0.1/v1/chat/completions", {}, "", 1,
                                lambda phase, text: calls.append((phase, text)))
        self.assertEqual(calls, [("thinking", ""), ("writing", "Hello"), ("writing", "Hello world")])
        self.assertEqual(result["choices"][0]["message"]["content"], "Hello world")

    def test_tool_call_is_not_displayed_as_reply(self):
        response = io.BytesIO(
            b"".join(b"data: " + json.dumps({"choices": [{"delta": {"content": fragment}}]}).encode()
                     + b"\n\n" for fragment in ("TO", 'OL {"name":"clock"}'))
            + b"data: [DONE]\n\n"
        )
        response.headers = Message()
        response.headers["Content-Type"] = "text/event-stream"
        publish = Mock()
        with patch("harness.streaming.HTTP.open", Mock(return_value=response)):
            completion("http://127.0.0.1/v1/chat/completions", {}, "", 1, publish)
        publish.assert_not_called()
