"""Hosted reference model through the OpenAI Responses API, shaped like a chat-completions reply for the harness.

gpt-6.2-sol rejects function tools with reasoning on /v1/chat/completions, so the agent loop's chat-format messages
are translated to Responses input items and back. Stateless (store=False); reasoning items are not carried between
turns. Eval and judging only, never training data (docs/data-provenance.md). The key is read at call time from
OPENAI_API_KEY (or MECH_OPENAI_KEY on the Colab VM) and is never logged; only token counts go to logs/api-usage.jsonl.
"""
import json, os, time, urllib.request

URL = "https://api.openai.com/v1/responses"


def _key():
    key = os.environ.get("OPENAI_API_KEY") or os.environ.get("MECH_OPENAI_KEY")
    if not key:
        raise RuntimeError("Set OPENAI_API_KEY to run the hosted reference model (gpt-6.2-sol) or the judge pass.")
    return key


def _to_input(messages):
    instructions, items = None, []
    for m in messages:
        r = m["role"]
        if r == "system":
            instructions = m["content"]
        elif r == "user":
            items.append({"role": "user", "content": m["content"]})
        elif r == "assistant":
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            for c in m.get("tool_calls") or []:
                a = c["function"]["arguments"]
                items.append({"type": "function_call", "call_id": c.get("id", "0"), "name": c["function"]["name"],
                              "arguments": a if isinstance(a, str) else json.dumps(a)})
        elif r == "tool":
            items.append({"type": "function_call_output", "call_id": m.get("tool_call_id", "0"), "output": m["content"]})
    return instructions, items


PRICE = {"in": 2.00, "out": 10.00}  # gpt-6.2-sol USD per 1M tokens, standard, <=272K context (developers.openai.com pricing, 2026-11-27)
STOP_USD = float(os.environ.get("MECH_STOP_USD", "18"))  # cap$20 total for this project; stop at $18


def spent(log_dir=None):
    """Project spend so far from the token log, priced as if no input were cached (an upper bound)."""
    p = os.path.join(log_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), "api-usage.jsonl")
    if not os.path.exists(p):
        return 0.0
    tot = 0.0
    for l in open(p, encoding="utf-8"):
        r = json.loads(l)
        tot += ((r.get("in") or r.get("input_tokens") or r.get("prompt_tokens") or 0) * PRICE["in"]
                + (r.get("out") or r.get("output_tokens") or r.get("completion_tokens") or 0) * PRICE["out"]) / 1e6
    return tot


def chat(messages, tools=None, max_tokens=700, model=None, effort=None, log_dir=None):
    if spent(log_dir) >= STOP_USD:
        raise RuntimeError(f"OpenAI spend stop: ${spent(log_dir):.2f} >= ${STOP_USD:.2f} (cap$20)")
    model = model or os.environ.get("MECH_MODEL", "gpt-6.2-sol")
    instructions, items = _to_input(messages)
    body = {"model": model, "input": items, "store": False, "max_output_tokens": max(4000, max_tokens * 4)}
    if instructions:
        body["instructions"] = instructions
    if effort or os.environ.get("MECH_EFFORT"):
        body["reasoning"] = {"effort": effort or os.environ["MECH_EFFORT"]}
    if tools:
        body["tools"] = [{"type": "function", "name": t["function"]["name"], "description": t["function"].get("description", ""),
                          "parameters": t["function"]["parameters"]} for t in tools]
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + _key()})
    t = time.time()
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                d = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < 4:
                time.sleep(5 * 2 ** attempt)
                continue
            raise RuntimeError(f"OpenAI HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}") from None
    text, calls = [], []
    for o in d.get("output", []):
        if o.get("type") == "message":
            text += [c.get("text", "") for c in o.get("content", []) if c.get("type") == "output_text"]
        elif o.get("type") == "function_call":
            calls.append({"id": o["call_id"], "type": "function", "function": {"name": o["name"], "arguments": o["arguments"]}})
    u = d.get("usage") or {}
    log_dir = log_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, "api-usage.jsonl"), "a") as f:
        f.write(json.dumps({"t": time.time(), "model": model, "label": os.environ.get("MECH_LABEL", ""),
                            "in": u.get("input_tokens"), "out": u.get("output_tokens"),
                            "reasoning": (u.get("output_tokens_details") or {}).get("reasoning_tokens")}) + "\n")
    msg = {"role": "assistant", "content": "\n".join(text).strip() or None}
    if calls:
        msg["tool_calls"] = calls
    return {"choices": [{"message": msg}], "usage": u, "_wall": time.time() - t}
