"""Saved thinking in old chats: an update that changes SidneyBot's instructions
or tools must not break chats that were saved before it."""

import json
import unittest

import anthropic
import httpx2 as httpx  # the HTTP library the anthropic SDK uses

from app import model as model_module
from app.model import Models, without_thinking
from tests.test_app import fake_catalog

THINKING = {"type": "thinking", "thinking": "", "signature": "sig"}
HISTORY = [
    {"role": "user", "content": [{"type": "text", "text": "hi"}]},
    {"role": "assistant", "content": [THINKING, {"type": "text", "text": "Hello"}]},
    {"role": "user", "content": [{"type": "text", "text": "did that come through?"}]},
]

BOUND_ERROR = {"type": "error", "error": {
    "type": "invalid_request_error",
    "message": "messages.1.content.0: Invalid `signature` in `thinking` block. "
               "The block is bound to a different conversation."}}


def sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


REPLY = sse(
    {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "large-model",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 0}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Yes"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
     "usage": {"output_tokens": 1}},
    {"type": "message_stop"},
)


def models_answering(*responses):
    """Models whose Anthropic client gets `responses` in turn; returns the
    requests it was sent."""
    sent = []
    queue = list(responses)

    def handle(request):
        sent.append(request)
        status, body = queue.pop(0)
        if status == 200:
            return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        return httpx.Response(status, json=body)

    client = anthropic.Anthropic(api_key="test", max_retries=0,
                                 http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    return Models(fake_catalog(), clients={"anthropic": client}), sent


class ThinkingTest(unittest.TestCase):
    def test_old_thinking_is_dropped_not_refused(self):
        models, sent = models_answering((200, REPLY))
        out = list(models.stream("sys", HISTORY, [], model="large"))

        self.assertEqual(out[-1][1].content, [{"type": "text", "text": "Yes"}])
        body = json.loads(sent[0].content)
        self.assertEqual(body["thinking"], {
            "type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}})
        self.assertIn(model_module.THINKING_BINDING_BETA, sent[0].headers["anthropic-beta"])
        self.assertEqual(body["messages"][1]["content"][0]["type"], "thinking")  # still sent

    def test_refused_thinking_retries_once_without_it(self):
        models, sent = models_answering((400, BOUND_ERROR), (200, REPLY))
        out = list(models.stream("sys", HISTORY, [], model="large"))

        self.assertEqual(out[-1][1].content, [{"type": "text", "text": "Yes"}])
        retried = json.loads(sent[1].content)
        self.assertEqual(retried["messages"][1]["content"], [{"type": "text", "text": "Hello"}])

    def test_other_errors_are_not_retried(self):
        error = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad tools"}}
        models, sent = models_answering((400, error))
        with self.assertRaises(anthropic.BadRequestError):
            list(models.stream("sys", HISTORY, [], model="large"))
        self.assertEqual(len(sent), 1)

    def test_without_thinking(self):
        only_thinking = [{"role": "assistant", "content": [THINKING]}]
        self.assertEqual(without_thinking(only_thinking)[0]["content"],
                         [{"type": "text", "text": "(no reply)"}])
        self.assertEqual(without_thinking(HISTORY)[0], HISTORY[0])
        self.assertNotIn(THINKING, without_thinking(HISTORY)[1]["content"])


if __name__ == "__main__":
    unittest.main()
