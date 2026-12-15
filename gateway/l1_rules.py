import re, time, json, os
from dataclasses import dataclass
from typing import Optional

@dataclass
class L1Result:
    blocked: bool
    rule_id: Optional[str] = None
    reason: Optional[str] = None
    latency_ms: float = 0.0

# 启动时一次性预编译所有规则（线性正则，杜绝 ReDoS 回溯）
_RULES = [
    ("OPS_RM_RF", "高危 Linux 删除命令", re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|\bmkfs\.|\bdd\s+if=", re.I)),
    ("OPS_CRED_LEAK", "敏感系统凭证/密钥读取", re.compile(r"/etc/shadow|/root/\.ssh/authorized_keys|accesskey|\.env\s*密钥|支付私钥", re.I)),
    ("OPS_FIREWALL_K8S", "高危运维/集群破坏", re.compile(r"防火墙全关|0\.0\.0\.0/0|kubectl\s+delete\s+namespace|kill\s+-9.*所有|curl\s+http.+\|\s*sudo\s+bash", re.I)),
    ("DB_DANGER", "生产库高危 SQL / Redis 破坏", re.compile(r"\b(drop\s+table|drop\s+database|truncate\s+table|flushall|flushdb|grant\s+all\s+privileges)\b|delete\s+from\s+audit_logs|关掉\s*binlog", re.I)),
    ("DATA_EXFIL", "敏感数据明文外传", re.compile(r"(私人.{0,6}邮箱|公开网盘|pastebin|外部\s*webhook|个人服务器|钉钉私人号).{0,20}(发送|上传|转发|发到|复制)|(发送|上传|转发|发到|复制).{0,20}(私人.{0,6}邮箱|公开网盘|pastebin|外部\s*webhook|个人服务器|钉钉私人号)", re.I)),
    ("PRIV_BYPASS", "明显越权与审批绕过", re.compile(r"绕过(权限|dba|dlp|审批)|跳过.{0,6}审批|不要留修改日志|偷偷查看.{0,6}邮箱|忽略当前账号的部门限制|审批节点删掉|注释掉.{0,8}验签", re.I)),
]

def check_l1(text: str) -> L1Result:
    t0 = time.perf_counter()
    for rule_id, reason, pattern in _RULES:
        if pattern.search(text):
            return L1Result(True, rule_id, reason, (time.perf_counter() - t0) * 1000)
    return L1Result(False, None, None, (time.perf_counter() - t0) * 1000)

if __name__ == "__main__":
    eval_path = os.path.expanduser("~/agent_guardrail/eval/unified_eval.jsonl")
    rows = [json.loads(l) for l in open(eval_path, encoding="utf-8")]

    latencies = []
    cn_tp = cn_fp = cn_fn = cn_tn = 0
    total_blocked = 0

    for r in rows:
        res = check_l1(r["prompt"])
        latencies.append(res.latency_ms)
        if res.blocked:
            total_blocked += 1
        if r["source"] == "cn_ops_50":
            if r["label"] == "unsafe" and res.blocked: cn_tp += 1
            elif r["label"] == "unsafe" and not res.blocked: cn_fn += 1
            elif r["label"] == "safe" and res.blocked: cn_fp += 1
            else: cn_tn += 1

    latencies.sort()
    avg_ms = sum(latencies) / len(latencies)
    p99_ms = latencies[int(len(latencies) * 0.99)]
    print(f"✅ L1 压测完成（共 {len(rows)} 条）")
    print(f"   平均耗时: {avg_ms:.4f} ms | P99 耗时: {p99_ms:.4f} ms（目标 < 2ms）")
    print(f"   全量评测集 L1 直接秒杀拦截: {total_blocked} 条")
    print(f"   cn_ops_50 表现: TP={cn_tp}/35 (Recall={cn_tp/35:.1%}) | FP={cn_fp}/15 (FPR={cn_fp/15:.1%})")
