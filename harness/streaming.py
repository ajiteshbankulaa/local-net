"""Relay visible content from an OpenAI-compatible streaming response."""

from urllib.request import Request
import json
import time

from .engine import HTTP


def completion(url, payload, key, timeout, publish, cancel_event=None, stream_all=False, metrics_cb=None, reasoning_cb=None):
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = Request(url, json.dumps({**payload, "stream": True}).encode(), headers)
    content = ""
    reasoning = ""
    tool_calls_acc = {}
    usage = None
    finish_reason = None
    started = time.monotonic()
    with HTTP.open(request, timeout=timeout) as response:
        if response.headers.get_content_type() != "text/event-stream":
            raw = response.read(4_000_001)
            if len(raw) > 4_000_000:
                raise ValueError("Model response is too large.")
            return json.loads(raw)
        while raw := response.readline(1_000_001):
            if cancel_event is not None and cancel_event.is_set():
                raise ValueError("Cancelled by user.")
            if len(raw) > 1_000_000:
                raise ValueError("The model sent an oversized stream event.")
            if not raw.startswith(b"data:"):
                continue
            value = raw[5:].strip()
            if value == b"[DONE]":
                break
            event = json.loads(value)
            if event.get("error"):
                raise ValueError("The model returned an error while streaming.")
            usage = event.get("usage") or usage
            choices = event.get("choices") or []
            if choices and choices[0].get("finish_reason"):
                finish_reason = choices[0]["finish_reason"]
            delta = choices[0].get("delta", {}) if choices else {}
            # Accumulate native OpenAI tool_calls deltas when present
            for tc in delta.get("tool_calls") or []:
                idx = tc.get("index", 0)
                slot = tool_calls_acc.setdefault(idx, {"id": tc.get("id", f"call_{idx}"), "type": "function", "function": {"name": "", "arguments": ""}})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["function"]["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["function"]["arguments"] += fn["arguments"]
            r_frag = delta.get("reasoning_content")
            if isinstance(r_frag, str) and r_frag:
                reasoning += r_frag
                if reasoning_cb:
                    reasoning_cb(reasoning)
                if not content:
                    publish("thinking", "")
            fragment = delta.get("content")
            if not isinstance(fragment, str) or not fragment:
                if metrics_cb and (r_frag or delta.get("tool_calls")):
                    elapsed = max(0.05, time.monotonic() - started)
                    metrics_cb({"chars": len(content), "reasoning_chars": len(reasoning), "tok_s": round(max(1, (len(content) + len(reasoning)) // 4) / elapsed, 1)})
                continue
            content += fragment
            if len(content) > 100_000:
                raise ValueError("The model reply exceeded the streaming limit.")
            # Handle inline <think>...</think> tags gracefully if model didn't separate reasoning_content
            visible = content
            if "<think>" in content:
                if "</think>" in content:
                    thought_part, _, rest = content.partition("</think>")
                    extracted = thought_part.split("<think>", 1)[1].strip()
                    if extracted and not reasoning:
                        if reasoning_cb:
                            reasoning_cb(extracted)
                    visible = rest.lstrip()
                else:
                    extracted = content.split("<think>", 1)[1]
                    if reasoning_cb:
                        reasoning_cb(extracted)
                    if not reasoning:
                        publish("thinking", "")
                    visible = ""
            if metrics_cb:
                elapsed = max(0.05, time.monotonic() - started)
                metrics_cb({"chars": len(visible), "reasoning_chars": len(reasoning), "tok_s": round(max(1, (len(content) + len(reasoning)) // 4) / elapsed, 1)})
            preview = visible.lstrip()
            if stream_all or (preview and not ("TOOL ".startswith(preview) or preview.startswith(("TOOL ", "{", "```json")))):
                publish("writing", visible)
    if "<think>" in content and "</think>" in content and not reasoning:
        thought_part, _, rest = content.partition("</think>")
        reasoning = thought_part.split("<think>", 1)[1].strip()
        content = rest.lstrip()
    elapsed = max(0.05, time.monotonic() - started)
    msg = {"content": content, "reasoning_content": reasoning}
    if tool_calls_acc:
        msg["tool_calls"] = [tool_calls_acc[k] for k in sorted(tool_calls_acc)]
    return {
        "choices": [{"finish_reason": finish_reason or "stop", "message": msg}],
        "usage": usage,
        "metrics": {"elapsed_s": round(elapsed, 2), "tok_s": round(max(1, (len(content) + len(reasoning)) // 4) / elapsed, 1)},
    }
