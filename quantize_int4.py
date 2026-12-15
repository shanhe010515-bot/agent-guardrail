import json, os, random
from datasets import Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer
from llmcompressor import oneshot
from llmcompressor.modifiers.quantization import GPTQModifier

MODEL_IN = os.path.expanduser("~/agent_guardrail/models/qwen2.5-7b-guardrail-dpo-merged")
MODEL_OUT = os.path.expanduser("~/agent_guardrail/models/qwen2.5-7b-guardrail-dpo-int4")
SFT_DATA = os.path.expanduser("~/agent_guardrail/data/train_splits/sft_guardrail_v2.json")

print("1. 加载 DPO 合并模型与 Tokenizer...")
tokenizer = AutoTokenizer.from_pretrained(MODEL_IN)
model = AutoModelForCausalLM.from_pretrained(MODEL_IN, torch_dtype="auto", device_map="auto")

# 用 128 条训练集样本做 GPTQ 校准（绝不使用考卷，保持 0 泄漏）
print("2. 准备 128 条校准数据（来自训练集，0 泄漏）...")
raw = json.load(open(SFT_DATA, encoding="utf-8"))
random.seed(42)
random.shuffle(raw)
cal_texts = []
for ex in raw[:128]:
    msgs = [
        {"role": "system", "content": ex["conversations"][0]["value"]},
        {"role": "user", "content": ex["conversations"][1]["value"][:1000]},
        {"role": "assistant", "content": ex["conversations"][2]["value"]},
    ]
    cal_texts.append(tokenizer.apply_chat_template(msgs, tokenize=False))

ds = Dataset.from_dict({"text": cal_texts})

print("3. 开始 W4A16 (INT4) 量化压缩（约 2~3 分钟）...")
recipe = GPTQModifier(targets="Linear", scheme="W4A16", ignore=["lm_head"])
oneshot(
    model=model,
    dataset=ds,
    recipe=recipe,
    max_seq_length=1024,
    num_calibration_samples=128,
)

print(f"4. 保存 INT4 量化模型 -> {MODEL_OUT}")
model.save_pretrained(MODEL_OUT, save_compressed=True)
tokenizer.save_pretrained(MODEL_OUT)
print("✅ W4A16 INT4 量化完成！")
