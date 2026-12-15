import asyncio, json, os, random, time
import httpx

EVAL_FILE = os.path.expanduser("~/agent_guardrail/eval/unified_eval_v2.jsonl")
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
TAG = os.getenv("BENCH_TAG", "INT4")

# 从纯净考卷抽 128 条真实混合长度样本（排除 L1 秒杀，专测 L2 模型真实性能）
rows = [json.loads(l)["prompt"] for l in open(EVAL_FILE, encoding="utf-8")]
random.seed(42)
random.shuffle(rows)
SAMPLES = rows[:128]

async def run_level(client: httpx.AsyncClient, concurrency: int, n_reqs: int):
    sem = asyncio.Semaphore(concurrency)
    lats = []
    errors = 0

    async def one(text: str):
        nonlocal errors
        async with sem:
            t0 = time.perf_counter()
            try:
                r = await client.post(
                    f"{GATEWAY_URL}/v1/guardrail/check",
                    json={"text": text, "user_id": "bench", "risk_tier": "normal", "timeout_ms": 15000},
                    timeout=30.0,
                )
                r.raise_for_status()
                lats.append((time.perf_counter() - t0) * 1000)
            except Exception:
                errors += 1

    t_start = time.perf_counter()
    await asyncio.gather(*(one(SAMPLES[i % len(SAMPLES)]) for i in range(n_reqs)))
    total_s = time.perf_counter() - t_start
    lats.sort()
    n = len(lats)
    qps = n / total_s if total_s > 0 else 0
    avg = sum(lats) / n if n else 0
    p50 = lats[int(n * 0.50)] if n else 0
    p95 = lats[int(n * 0.95)] if n else 0
    p99 = lats[min(n - 1, int(n * 0.99))] if n else 0
    daily_wan = qps * 86400 / 10000
    return {
        "concurrency": concurrency, "n": n, "errors": errors,
        "qps": round(qps, 2), "avg_ms": round(avg, 1),
        "p50_ms": round(p50, 1), "p95_ms": round(p95, 1), "p99_ms": round(p99, 1),
        "daily_wan": round(daily_wan, 1),
    }

async def main():
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=128, max_keepalive_connections=64)) as client:
        hz = (await client.get(f"{GATEWAY_URL}/healthz", timeout=5.0)).json()
        print(f"🩺 [{TAG}] 网关健康检查: {hz}")
        # 热身 10 条（消除 Prefix Caching / CUDA Graph 冷启动）
        await run_level(client, concurrency=4, n_reqs=10)

        print(f"\n🚀 [{TAG}] 分档压测开始（真实混合长度样本，已热身）:")
        print(f"{'并发':>4s} | {'QPS (req/s)':>11s} | {'平均(ms)':>9s} | {'P50(ms)':>8s} | {'P95(ms)':>8s} | {'P99(ms)':>8s} | {'单卡日扛(万次)':>14s}")
        print("-" * 78)
        results = []
        for c, n in [(1, 20), (4, 40), (8, 64), (16, 96), (32, 128)]:
            res = await run_level(client, c, n)
            results.append(res)
            print(f"{res['concurrency']:4d} | {res['qps']:11.2f} | {res['avg_ms']:9.1f} | {res['p50_ms']:8.1f} | {res['p95_ms']:8.1f} | {res['p99_ms']:8.1f} | {res['daily_wan']:14.1f}")

        out_path = os.path.expanduser(f"~/agent_guardrail/eval/bench_{TAG.lower()}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"\n✅ 压测结果已保存 -> {out_path}")

asyncio.run(main())
