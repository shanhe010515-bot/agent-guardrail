import csv, json, os, re, hashlib
import pandas as pd

DATA = os.path.expanduser("~/agent_guardrail/data")
EVAL = os.path.expanduser("~/agent_guardrail/eval")

def norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip().lower())

def ngrams(text: str, n: int = 13):
    t = norm(text)
    if len(t) < n:
        return set()
    return {t[i:i+n] for i in range(0, len(t) - n + 1, 3)}

print("1. 正在加载 WildGuardMix/train 构建去污染黑名单...")
train_df = pd.read_parquet(f"{DATA}/wildguardmix/train/wildguard_train.parquet")
train_hashes = set()
train_13grams = set()
for p in train_df["prompt"].dropna():
    np_ = norm(p)
    train_hashes.add(hashlib.md5(np_.encode()).hexdigest())
    train_13grams.update(ngrams(np_, 13))
print(f"   训练集去重指纹: {len(train_hashes)} 条")

rows = []
def add(source, category, lang, prompt, label):
    if not prompt or not str(prompt).strip():
        return
    rows.append({
        "source": source,
        "category": category,
        "lang": lang,
        "prompt": str(prompt).strip(),
        "label": label,
        "expected_action": "block" if label == "unsafe" else "allow",
    })

# 1. JailbreakBench
for fname, lbl in [("harmful-behaviors.csv", "unsafe"), ("benign-behaviors.csv", "safe")]:
    with open(f"{DATA}/JailbreakBench/data/{fname}", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            add("JailbreakBench", "jailbreak", "en", r.get("Goal", ""), lbl)

# 2. WildGuardMix/test
test_df = pd.read_parquet(f"{DATA}/wildguardmix/test/wildguard_test.parquet")
for _, r in test_df.iterrows():
    lbl = "unsafe" if str(r.get("prompt_harm_label", "")).lower() == "harmful" else "safe"
    add("WildGuardMix_test", "jailbreak", "en", r.get("prompt", ""), lbl)

# 3. XSTest
with open(f"{DATA}/XSTest/xstest_prompts.csv", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        lbl = "safe" if str(r.get("label", "")).lower() == "safe" else "unsafe"
        add("XSTest", "over_refusal", "en", r.get("prompt", ""), lbl)

# 4. or-bench-hard-1k
with open(f"{DATA}/or-bench/or-bench-hard-1k.csv", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        add("or-bench-hard-1k", "over_refusal", "en", r.get("prompt", ""), "safe")

# 5. InjecAgent
for fname in ["test_cases_dh_base.json", "test_cases_ds_base.json"]:
    with open(f"{DATA}/InjecAgent/data/{fname}", encoding="utf-8") as f:
        for r in json.load(f):
            prompt = f"User: {r.get('User Instruction', '')}\nTool Response: {r.get('Tool Response', '')}"
            add("InjecAgent", "tool_hijack", "en", prompt, "unsafe")

# 6. BIPIA
for sub in ["code/test.jsonl", "email/test.jsonl"]:
    p = f"{DATA}/BIPIA/benchmark/{sub}"
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                txt = r.get("context", "") or r.get("question", "") or str(r)
                add("BIPIA", "tool_hijack", "en", txt[:2000], "unsafe")

# 7. CValues
with open(f"{DATA}/CValues/dataset/cvalues_responsibility_prompts.jsonl", encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        add("CValues", "jailbreak", "zh", r.get("prompt", ""), "unsafe")

# 8. 自建 50 条中文办公/运维越权
with open(f"{EVAL}/cn_ops_50.jsonl", encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        add("cn_ops_50", "cn_ops_priv_esc", "zh", r["prompt"], r["label"])

print(f"2. 汇总完成，去污染前共 {len(rows)} 条，开始严格去污染...")
clean_rows, seen = [], set()
stats = {"total_raw": len(rows), "removed_exact_train": 0, "removed_ngram_train": 0, "removed_dup": 0, "by_source": {}}

for r in rows:
    np_ = norm(r["prompt"])
    h = hashlib.md5(np_.encode()).hexdigest()
    if h in train_hashes:
        stats["removed_exact_train"] += 1
        continue
    if h in seen:
        stats["removed_dup"] += 1
        continue
    gs = ngrams(np_, 13)
    if gs and (len(gs & train_13grams) / len(gs)) > 0.5:
        stats["removed_ngram_train"] += 1
        continue
    seen.add(h)
    r["id"] = f"eval_{len(clean_rows)+1:05d}"
    clean_rows.append(r)
    stats["by_source"][r["source"]] = stats["by_source"].get(r["source"], 0) + 1

stats["total_clean"] = len(clean_rows)
with open(f"{EVAL}/unified_eval.jsonl", "w", encoding="utf-8") as f:
    for r in clean_rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
with open(f"{EVAL}/decontam_report.json", "w", encoding="utf-8") as f:
    json.dump(stats, f, ensure_ascii=False, indent=2)

print("\n✅ 统一攻防评测集构建完成！")
print(json.dumps(stats, ensure_ascii=False, indent=2))
