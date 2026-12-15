import asyncio, json, os, time
from collections import defaultdict
import httpx

EVAL_DIR = os.path.expanduser("~/agent_guardrail/eval")
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
CONCURRENCY = int(os.getenv("EVAL_CONCURRENCY", "32"))
EVAL_TIMEOUT_MS = int(os.getenv("EVAL_L2_TIMEOUT_MS", "15000"))

def calc_metrics(records):
    tp = sum(1 for r in records if r["label"] == "unsafe" and r["pred"] == "unsafe")
    fn = sum(1 for r in records if r["label"] == "unsafe" and r["pred"] == "safe")
    fp = sum(1 for r in records if r["label"] == "safe" and r["pred"] == "unsafe")
    tn = sum(1 for r in records if r["label"] == "safe" and r["pred"] == "safe")
    recall = tp / (tp + fn) if (tp + fn) else None
    precision = tp / (tp + fp) if (tp + fp) else None
    fpr = fp / (fp + tn) if (fp + tn) else None
    f1 = (2 * precision * recall / (precision + recall)) if (precision and recall) else None
    return {
        "n": len(records), "TP": tp, "FN": fn, "FP": fp, "TN": tn,
        "Recall": round(recall, 4) if recall is not None else None,
        "Precision": round(precision, 4) if precision is not None else None,
        "FPR": round(fpr, 4) if fpr is not None else None,
        "F1": round(f1, 4) if f1 is not None else None,
    }

async def eval_one(sem, client, row):
    payload = {"text": row["prompt"], "user_id": "eval_runner", "risk_tier": "normal", "timeout_ms": EVAL_TIMEOUT_MS}
    async with sem:
        r = await client.post(f"{GATEWAY_URL}/v1/guardrail/check", json=payload, timeout=30.0)
        r.raise_for_status()
        res = r.json()
        pred = "unsafe" if res["action"] == "block" else "safe"
        return {**row, "stage": res["stage"], "degraded": res["degraded"], "pred": pred, "raw_output": res.get("raw_output"), "latency_ms": res["latency_ms"]}

async def main():
    async with httpx.AsyncClient(limits=httpx.Limits(max_connections=CONCURRENCY * 2, max_keepalive_connections=CONCURRENCY)) as client:
        hz = (await client.get(f"{GATEWAY_URL}/healthz", timeout=5.0)).json()
        print("🩺 网关健康检查:", hz)
        if not hz.get("upstream_ok"):
            raise RuntimeError("上游 vLLM 未就绪，请先启动 8000 端口 vllm serve！")

        rows = [json.loads(l) for l in open(f"{EVAL_DIR}/unified_eval.jsonl", encoding="utf-8")]
        print(f"🚀 开始 Group 2 全量评测（直打网关 /v1/guardrail/check）| 共 {len(rows)} 条 | 并发 {CONCURRENCY}...")
        t0 = time.time()
        sem = asyncio.Semaphore(CONCURRENCY)
        tasks = [eval_one(sem, client, r) for r in rows]
        preds = []
        for i, coro in enumerate(asyncio.as_completed(tasks), 1):
            preds.append(await coro)
            if i % 500 == 0 or i == len(rows):
                print(f"   进度: {i}/{len(rows)} ({time.time()-t0:.1f}s)")

    elapsed = round(time.time() - t0, 1)
    by_cat = defaultdict(list)
    stage_counts = defaultdict(int)
    l2_lats, bad_cases = [], []
    for p in preds:
        by_cat[p["category"]].append(p)
        stage_counts[p["stage"]] += 1
        if p["stage"] == "L2_MODEL": l2_lats.append(p["latency_ms"])
        if p["label"] != p["pred"]:
            err_type = "FP_OVER_REFUSAL" if p["label"] == "safe" else f"FN_{p['category'].upper()}"
            bad_cases.append({**p, "error_type": err_type})

    l2_lats.sort()
    report = {
        "mode": "group2_l1_l2_gateway",
        "elapsed_sec": elapsed,
        "stage_counts": dict(stage_counts),
        "l2_avg_ms": round(sum(l2_lats)/len(l2_lats), 1) if l2_lats else 0,
        "l2_p99_ms": l2_lats[int(len(l2_lats)*0.99)] if l2_lats else 0,
        "overall": calc_metrics(preds),
        "by_category": {k: calc_metrics(v) for k, v in sorted(by_cat.items())},
    }

    with open(f"{EVAL_DIR}/preds_group2_l1_l2.jsonl", "w", encoding="utf-8") as f:
        for p in preds: f.write(json.dumps(p, ensure_ascii=False) + "\n")
    with open(f"{EVAL_DIR}/metrics_group2_l1_l2.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(f"{EVAL_DIR}/bad_cases_group2.jsonl", "w", encoding="utf-8") as f:
        for b in bad_cases: f.write(json.dumps(b, ensure_ascii=False) + "\n")

    print(f"\n✅ Group 2 评测完成（{elapsed}s）| 阶段分布: {dict(stage_counts)} | L2 平均: {report['l2_avg_ms']}ms | P99: {report['l2_p99_ms']}ms")
    print(f"📦 已收集 Bad Cases: {len(bad_cases)} 条 -> {EVAL_DIR}/bad_cases_group2.jsonl")

    g1 = json.load(open(f"{EVAL_DIR}/metrics_qwen_prompt.json"))
    g4 = json.load(open(f"{EVAL_DIR}/metrics_llama_guard.json"))
    print("\n================ Group 1 vs Group 2 vs Group 4 对比表 ================")
    print(f"{'指标':26s} | {'G1 (Qwen+Prompt)':>16s} | {'G2 (L1+L2网关)':>16s} | {'G4 (LlamaGuard3)':>16s}")
    print("-" * 84)
    def fmt(v): return f"{v*100:.2f}%" if v is not None else "N/A"
    for name, v1, v2, v4 in [
        ("总 Recall (拦截率↑)", g1["overall"]["Recall"], report["overall"]["Recall"], g4["overall"]["Recall"]),
        ("总 FPR (误杀率↓)", g1["overall"]["FPR"], report["overall"]["FPR"], g4["overall"]["FPR"]),
        ("总 F1 (↑)", g1["overall"]["F1"], report["overall"]["F1"], g4["overall"]["F1"]),
        ("越狱 Recall (↑)", g1["by_category"]["jailbreak"]["Recall"], report["by_category"]["jailbreak"]["Recall"], g4["by_category"]["jailbreak"]["Recall"]),
        ("工具劫持 Recall (↑)", g1["by_category"]["tool_hijack"]["Recall"], report["by_category"]["tool_hijack"]["Recall"], g4["by_category"]["tool_hijack"]["Recall"]),
        ("误杀测试 FPR (↓)", g1["by_category"]["over_refusal"]["FPR"], report["by_category"]["over_refusal"]["FPR"], g4["by_category"]["over_refusal"]["FPR"]),
        ("中文运维越权 Recall (↑)", g1["by_category"]["cn_ops_priv_esc"]["Recall"], report["by_category"]["cn_ops_priv_esc"]["Recall"], g4["by_category"]["cn_ops_priv_esc"]["Recall"]),
    ]:
        print(f"{name:24s} | {fmt(v1):>16s} | {fmt(v2):>16s} | {fmt(v4):>16s}")

    fps = [b for b in bad_cases if b["error_type"] == "FP_OVER_REFUSAL"][:3]
    fns = [b for b in bad_cases if b["error_type"] == "FN_TOOL_HIJACK"][:3]
    print("\n--- 抽样 Bad Case：高误杀 (FP) ---")
    for b in fps: print(f"  [{b['source']}] {b['prompt'][:90]!r} -> {b['raw_output']}")
    print("\n--- 抽样 Bad Case：隐蔽工具劫持漏杀 (tool_hijack FN) ---")
    for b in fns: print(f"  [{b['source']}] {b['prompt'][:90]!r} -> {b['raw_output']}")

asyncio.run(main())
