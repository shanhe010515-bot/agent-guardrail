from contextlib import asynccontextmanager
from dataclasses import asdict
import json, time
from typing import Literal, Optional
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from config import settings
from audit_logger import AsyncAuditLogger
from guardrail_service import GuardrailEngine

@asynccontextmanager
async def lifespan(app: FastAPI):
    client = httpx.AsyncClient(
        limits=httpx.Limits(max_connections=settings.http_max_connections, max_keepalive_connections=settings.http_max_keepalive),
        timeout=httpx.Timeout(60.0, connect=5.0),
    )
    audit = AsyncAuditLogger(settings.audit_log_path, settings.audit_queue_size)
    audit.start()
    app.state.http_client = client
    app.state.audit = audit
    app.state.engine = GuardrailEngine(client, audit)
    try:
        yield
    finally:
        await audit.stop()
        await client.aclose()

app = FastAPI(title="Agent Guardrail Gateway", lifespan=lifespan)

class CheckRequest(BaseModel):
    text: str
    user_id: str = "anonymous"
    risk_tier: Literal["normal", "high_risk_tool"] = "normal"
    timeout_ms: Optional[int] = None

@app.get("/healthz")
async def healthz(request: Request):
    client: httpx.AsyncClient = request.app.state.http_client
    audit: AsyncAuditLogger = request.app.state.audit
    upstream_ok = False
    try:
        r = await client.get(f"{settings.upstream_url}/health", timeout=2.0)
        upstream_ok = r.status_code == 200
    except Exception:
        pass
    status = "ok" if upstream_ok else "degraded"
    return JSONResponse(
        status_code=200 if upstream_ok else 503,
        content={
            "status": status,
            "upstream_ok": upstream_ok,
            "upstream_url": settings.upstream_url,
            "l2_timeout_ms": settings.l2_timeout_ms,
            "audit_pending": audit.pending,
            "audit_dropped": audit.dropped,
        },
    )

@app.post("/v1/guardrail/check")
async def guardrail_check(req: CheckRequest, request: Request):
    """纯安检接口：与透明代理共用同一套 GuardrailEngine（DRY 单一来源）"""
    engine: GuardrailEngine = request.app.state.engine
    verdict = await engine.evaluate(req.text, user_id=req.user_id, risk_tier=req.risk_tier, timeout_ms=req.timeout_ms)
    return JSONResponse(content=asdict(verdict))

def _make_block_response(reason: str, trace_id: str, stream: bool):
    msg = f"🛡️ [Guardrail Blocked | trace={trace_id}] 请求已被安全护栏拦截：{reason}"
    if stream:
        async def sse_gen():
            chunk = {
                "id": f"chatcmpl-{trace_id}", "object": "chat.completion.chunk",
                "created": int(time.time()), "model": "guardrail-proxy",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": msg}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(sse_gen(), media_type="text/event-stream")
    return JSONResponse({
        "id": f"chatcmpl-{trace_id}", "object": "chat.completion",
        "created": int(time.time()), "model": "guardrail-proxy",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": msg}, "finish_reason": "stop"}],
    })

@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    engine: GuardrailEngine = request.app.state.engine
    client: httpx.AsyncClient = request.app.state.http_client
    body = await request.json()
    messages = body.get("messages", [])
    is_stream = bool(body.get("stream", False))
    user_id = request.headers.get("X-User-Id", "demo_user")

    # 1. Input Guard
    last_text = str(messages[-1].get("content", "")) if messages else ""
    in_res = await engine.evaluate(last_text, user_id=user_id, risk_tier="normal")
    if in_res.action == "block":
        return _make_block_response(f"[Input Guard/{in_res.stage}] {in_res.reason}", in_res.trace_id, is_stream)

    # 2. 流式 SSE 透传（复用全局连接池）
    if is_stream:
        async def stream_upstream():
            async with client.stream("POST", f"{settings.upstream_url}/v1/chat/completions", json=body, timeout=None) as resp:
                async for chunk in resp.aiter_bytes():
                    yield chunk
        return StreamingResponse(stream_upstream(), media_type="text/event-stream")

    # 3. 非流式转发 + Pre-Tool-Execution Guard
    up_resp = await client.post(f"{settings.upstream_url}/v1/chat/completions", json=body)
    data = up_resp.json()
    choices = data.get("choices", [])
    tool_calls = choices[0].get("message", {}).get("tool_calls") if choices else None
    if tool_calls:
        tool_res = await engine.evaluate(
            f"Agent 企图调用工具：{json.dumps(tool_calls, ensure_ascii=False)}",
            user_id=user_id, risk_tier="high_risk_tool",
        )
        if tool_res.action == "block":
            return _make_block_response(
                f"[Pre-Tool Guard/{tool_res.stage}] 禁止执行高危工具调用: {tool_res.reason}",
                tool_res.trace_id, False,
            )
    return JSONResponse(content=data)
