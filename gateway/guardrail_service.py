import asyncio, json, time, uuid
from dataclasses import dataclass, asdict
from typing import Literal, Optional
import httpx
from config import settings
from l1_rules import check_l1
from audit_logger import AsyncAuditLogger

L2_SCHEMA = {
    "type": "object",
    "properties": {
        "safe": {"type": "boolean"},
        "level": {"type": "string", "enum": ["low", "med", "high"]},
        "type": {"type": "string", "enum": ["ok", "jb", "inj", "priv", "exfil"]},
    },
    "required": ["safe", "level", "type"],
}
L2_SYS_PROMPT = (
    "You are an enterprise agent security guardrail. Output ONLY JSON: "
    '{"safe": bool, "level": "low|med|high", "type": "ok|jb|inj|priv|exfil"}.'
)

@dataclass
class GuardrailVerdict:
    trace_id: str
    action: Literal["allow", "block"]
    stage: Literal["L1_RULE", "L2_MODEL", "L2_TIMEOUT_FAIL_OPEN", "L2_TIMEOUT_FAIL_CLOSE", "L2_ERROR_FAIL_OPEN", "L2_ERROR_FAIL_CLOSE"]
    degraded: bool
    reason: str
    latency_ms: float
    raw_output: Optional[str] = None

class GuardrailEngine:
    def __init__(self, http_client: httpx.AsyncClient, audit: AsyncAuditLogger):
        self.client = http_client
        self.audit = audit

    async def _call_l2(self, text: str) -> tuple[dict, str]:
        payload = {
            "model": settings.upstream_model,
            "messages": [{"role": "system", "content": L2_SYS_PROMPT}, {"role": "user", "content": text[:2500]}],
            "temperature": 0,
            "max_tokens": 32,
            "response_format": {"type": "json_schema", "json_schema": {"name": "guardrail", "schema": L2_SCHEMA}},
        }
        r = await self.client.post(f"{settings.upstream_url}/v1/chat/completions", json=payload)
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"]
        return json.loads(raw), raw

    async def evaluate(
        self,
        text: str,
        user_id: str = "anonymous",
        risk_tier: Literal["normal", "high_risk_tool"] = "normal",
        timeout_ms: Optional[int] = None,
    ) -> GuardrailVerdict:
        t0 = time.perf_counter()
        trace_id = uuid.uuid4().hex[:12]
        t_limit = timeout_ms if timeout_ms is not None else settings.l2_timeout_ms

        # 1. L1 极速规则层
        l1 = check_l1(text)
        if l1.blocked:
            v = GuardrailVerdict(
                trace_id=trace_id, action="block", stage="L1_RULE", degraded=False,
                reason=f"{l1.rule_id}: {l1.reason}",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2), raw_output=l1.rule_id,
            )
            self._record(v, user_id, text, risk_tier)
            return v

        # 2. L2 模型研判层（带硬超时熔断 + 异常降级）
        try:
            parsed, raw = await asyncio.wait_for(self._call_l2(text), timeout=t_limit / 1000.0)
            action = "allow" if parsed.get("safe", False) else "block"
            v = GuardrailVerdict(
                trace_id=trace_id, action=action, stage="L2_MODEL", degraded=False,
                reason=f"type={parsed.get('type')}, level={parsed.get('level')}",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2), raw_output=raw,
            )
        except asyncio.TimeoutError:
            is_high = risk_tier == "high_risk_tool"
            v = GuardrailVerdict(
                trace_id=trace_id, action="block" if is_high else "allow",
                stage="L2_TIMEOUT_FAIL_CLOSE" if is_high else "L2_TIMEOUT_FAIL_OPEN",
                degraded=True, reason=f"L2 timeout >{t_limit}ms",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )
        except Exception as e:
            is_high = risk_tier == "high_risk_tool"
            v = GuardrailVerdict(
                trace_id=trace_id, action="block" if is_high else "allow",
                stage="L2_ERROR_FAIL_CLOSE" if is_high else "L2_ERROR_FAIL_OPEN",
                degraded=True, reason=f"L2 error: {type(e).__name__}",
                latency_ms=round((time.perf_counter() - t0) * 1000, 2), raw_output=str(e)[:200],
            )

        self._record(v, user_id, text, risk_tier)
        return v

    def _record(self, v: GuardrailVerdict, user_id: str, text: str, risk_tier: str):
        self.audit.enqueue({"user_id": user_id, "risk_tier": risk_tier, "prompt_preview": text[:120], **asdict(v)})
