"""A model API on loopback for the real CLIs to talk to, so their real output can be read without a model.

It speaks just enough of the Anthropic Messages and OpenAI Responses protocols: the first answer calls the tool that
the test chose, and the answer after the tool's result is "All done.".
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class StandIn:
    """What the API answers and what it was asked. The server threads only append to `requests`."""

    tool_name: str = "Bash"
    tool_input: Mapping[str, object] = field(default_factory=dict)
    requests: list[Mapping[str, object]] = field(default_factory=list)
    url: str = ""

    def efforts(self, model: str) -> set[str]:
        """The effort of every request for `model`, wherever that protocol puts it."""
        found: set[str] = set()
        for request in self.requests:
            if request.get("model") == model:
                for key in ("output_config", "reasoning"):
                    part: object = request.get(key)
                    if isinstance(part, dict) and "effort" in part:
                        found.add(str(part["effort"]))
        return found


@contextmanager
def serving(stand_in: StandIn) -> Iterator[None]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            self._send_json(200, {"object": "list", "data": []})

        def do_POST(self) -> None:
            size: int = int(self.headers.get("content-length") or 0)
            body: dict[str, object] = json.loads(self.rfile.read(size) or b"{}")
            stand_in.requests.append(body)
            if self.path.split("?")[0].endswith("/messages"):
                self._send_events(_messages_answer(stand_in, body))
            elif self.path.endswith("/responses"):
                self._send_events(_responses_answer(stand_in, body))
            else:
                self._send_json(404, {"error": {"message": f"no route {self.path}"}})

        def _send_json(self, status: int, value: Mapping[str, object]) -> None:
            data: bytes = json.dumps(value).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_events(self, events: Sequence[Mapping[str, object]]) -> None:
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for event in events:
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    server: ThreadingHTTPServer = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread: threading.Thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stand_in.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _messages_answer(stand_in: StandIn, body: Mapping[str, object]) -> list[Mapping[str, object]]:
    number: int = len(stand_in.requests)
    is_last: bool = not body.get("tools") or '"tool_result"' in json.dumps(body.get("messages"))
    usage: dict[str, object] = {
        "input_tokens": 100,
        "cache_read_input_tokens": 30,
        "output_tokens": 1,
    }
    message: dict[str, object] = {
        "id": f"msg_{number}",
        "type": "message",
        "role": "assistant",
        "model": body.get("model"),
        "content": [],
        "stop_reason": None,
        "usage": usage,
    }
    block: dict[str, object] = {"type": "text", "text": ""}
    delta: dict[str, object] = {"type": "text_delta", "text": "All done."}
    if not is_last:
        block = {
            "type": "tool_use",
            "id": f"toolu_{number}",
            "name": stand_in.tool_name,
            "input": {},
        }
        delta = {
            "type": "input_json_delta",
            "partial_json": json.dumps(stand_in.tool_input),
        }
    stop: dict[str, object] = {
        "stop_reason": "end_turn" if is_last else "tool_use",
        "stop_sequence": None,
    }
    return [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": stop, "usage": {"output_tokens": 42}},
        {"type": "message_stop"},
    ]


def _responses_answer(stand_in: StandIn, body: Mapping[str, object]) -> list[Mapping[str, object]]:
    number: int = len(stand_in.requests)
    is_last: bool = "function_call_output" in json.dumps(body.get("input"))
    item: dict[str, object] = {
        "type": "message",
        "id": f"msg_{number}",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "All done.", "annotations": []}],
    }
    if not is_last:
        item = {
            "type": "function_call",
            "id": f"fc_{number}",
            "call_id": f"call_{number}",
            "name": stand_in.tool_name,
            "arguments": json.dumps(stand_in.tool_input),
            "status": "completed",
        }
    response: dict[str, object] = {
        "id": f"resp_{number}",
        "object": "response",
        "model": body.get("model"),
    }
    usage: dict[str, object] = {
        "input_tokens": 200,
        "input_tokens_details": {"cached_tokens": 50},
        "output_tokens": 30,
        "output_tokens_details": {"reasoning_tokens": 10},
        "total_tokens": 230,
    }
    return [
        {
            "type": "response.created",
            "response": {**response, "status": "in_progress", "output": []},
        },
        {"type": "response.output_item.done", "output_index": 0, "item": item},
        {
            "type": "response.completed",
            "response": {
                **response,
                "status": "completed",
                "output": [item],
                "usage": usage,
            },
        },
    ]
