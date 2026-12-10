"""LLM wiring against a mocked HTTP API: request shape, draft hint, JSON extraction, fallback."""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import httpx
from app.compiler import llm, compile_text, _CACHE

RULE = {"when": {"fact": "event.amount", "op": "gte", "value": 5}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": False}
SEEN = []
MODE = {"reply": "good"}

def handler(req):
    body = json.loads(req.content)
    user = body["messages"][-1]["content"]
    SEEN.append(user)
    if MODE["reply"] == "invented":
        text = json.dumps(dict(RULE, when={"fact": "f.out_count_45m", "op": "gte", "value": 2}))
    else:
        text = json.dumps(RULE) if MODE["reply"] == "good" else "sorry, I cannot help with that"
    if "anthropic" in str(req.url):
        assert req.headers["x-api-key"] == "k" and body["system"] and body["temperature"] == 0
        return httpx.Response(200, json={"content": [{"type": "text", "text": "```json\n" + text + "\n```"}]})
    assert req.headers["authorization"] == "Bearer k"
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

async def main():
    llm._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    for prov in ("anthropic", "openai"):
        os.environ.update(LLM_PROVIDER=prov, LLM_API_KEY="k", COMPILER_MODE="auto")
        _CACHE.clear(); MODE["reply"] = "good"
        got = await compile_text("some unparseable desk wording xyz")
        assert got["then"] == {"decision": "HOLD", "reason": "NONE", "freeze": False}, got
        assert "Draft:" not in SEEN[-1]          # parser failed -> no draft
        _CACHE.clear()
        await compile_text("If the amount is 7000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
        assert "Draft:" in SEEN[-1] and '"event.amount"' in SEEN[-1]   # parser draft handed to the LLM
        _CACHE.clear(); MODE["reply"] = "bad"
        got = await compile_text("If the amount is 7000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
        assert got["when"] == {"fact": "event.amount", "op": "gte", "value": 7000}, got   # LLM garbage -> parser draft
        _CACHE.clear(); MODE["reply"] = "invented"
        got = await compile_text("If the amount is 7000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.")
        assert got["when"] == {"fact": "event.amount", "op": "gte", "value": 7000}, got   # invented keyword -> parser draft
        _CACHE.clear()
        got = await compile_text("some unparseable desk wording xyz")
        assert got["when"]["fact"] == "f.out_count_45m", got   # no draft -> LLM answer kept as is
        print("ok", prov)

    # slow LLM + more rules than LLM slots: the whole ruleset must still compile inside 8 s
    async def slow(req):
        await asyncio.sleep(4)
        return handler(req)
    llm._client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
    _CACHE.clear(); MODE["reply"] = "bad"
    from app.compiler import compile_ruleset
    rs = {"version": "S", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": f"R-{i:02d}", "priority": i, "enabled": True,
         "text": f"If the amount is {1000 + i} Taka or more, hold it for the analysts as mule activity, and keep checking the rest."}
        for i in range(20)]}
    t0 = asyncio.get_running_loop().time()
    out = await compile_ruleset(rs)
    took = asyncio.get_running_loop().time() - t0
    assert len(out["compiled"]) == 20 and took < 7.0, (len(out["compiled"]), took)
    print(f"ok slow-LLM 20 rules compiled in {took:.1f}s")

asyncio.run(main())
