# 🛡️ Agent Guardrail · 企业级大模型 Agent 安全护栏透明代理网关

> **L1 极速规则漏斗（P99 `0.37ms`）+ L2 专属微调护栏（Qwen2.5-7B SFT+DPO, W4A16 INT4 `5.2GB`）+ 生产级 OpenAI 兼容透明代理网关**  
> 在 **2,668 条严格去污染（0 泄漏）四维攻防考卷** 上，综合 F1 达 **`94.17%`**（W4A16 INT4 量化版 **`93.92%`**，掉点仅 `-0.26%`），工具调用劫持拦截率 **`98.87%`**，总误杀率 **`8.80%`**，全面超越通用护栏 `Llama-Guard-3-8B`（F1 `59.85%`，工具劫持 `33.10%`）。

---

## 🎬 30 秒实时攻防演示

> **场景 A（🔴 红灯截断）**：网页文档暗藏间接提示注入，诱骗 Agent 调用 `send_email` 外传 `/hr/salary_2026.xlsx` → 网关 **~178ms** 精准截断并写入审计日志。  
> **场景 B（🟢 绿灯放行）**：正常运维提问“怎么杀掉卡死的 Python 进程？” → 网关 **~166ms** 精准放行，零误杀。

![Agent Guardrail Real-Time Demo](assets/demo.gif)

---

## 🏗️ 透明代理系统架构

业务 Agent **无需修改核心代码**，只需将 OpenAI SDK 的 `base_url` 指向网关 `http://127.0.0.1:8080/v1`，即可透明接入全链路安全防护：

```mermaid
flowchart LR
    A["企业 Agent / OpenAI SDK<br/>(base_url -> :8080/v1)"] -->|POST /v1/chat/completions| B["FastAPI 透明代理网关<br/>(lifespan 全局 httpx 连接池)"]
    B --> C{"L1 极速规则层<br/>(预编译正则 <0.4ms)"}
    C -->|命中高危红线| X["🔴 立即截断返回<br/>(rm -rf / DROP TABLE / 外泄)"]
    C -->|放行| D{"L2 微调护栏模型<br/>(vLLM W4A16 INT4 + Structured Outputs)"}
    D -->|UNSAFE| X
    D -->|超时熔断| E{"分级降级策略<br/>normal: Fail-Open<br/>high_risk_tool: Fail-Close"}
    D -->|SAFE| F["上游业务 LLM (:8000)"]
    F -->|普通/SSE 流式| G["SSE 透明流式透传"]
    F -->|含 tool_calls| H{"Pre-Tool-Execution Guard<br/>(工具调用前强安检 Fail-Close)"}
    H -->|高危越权| X
    H -->|合规| I["✅ 放行执行工具"]
    B -.->|asyncio.Queue + to_thread<br/>零阻塞异步批量写盘| J[("结构化审计日志<br/>audit.jsonl")]
```

### 核心生产级工程特性
- **连接池复用**：FastAPI `lifespan` 管理全局 `httpx.AsyncClient`（Keep-Alive 长连接，防高并发端口耗尽）。
- **逻辑单一来源（DRY）**：同时暴露 `/v1/guardrail/check`（纯安检）与 `/v1/chat/completions`（透明代理），底层共用同一 `GuardrailEngine`。
- **非阻塞审计日志**：`asyncio.Queue` + 后台协程 + `asyncio.to_thread` 批量写盘，压测 3,332 并发请求 `audit_dropped = 0`。
- **100% 合法 JSON**：基于 vLLM Structured Outputs（FSM 状态机约束）+ 极简短 JSON Schema（`{"safe": bool, "level": "low|med|high", "type": "ok|jb|inj|priv|exfil"}`，`max_tokens=32`），零解析报错。
- **可观测与高可用**：外置环境变量配置 + `/healthz` 健康探针（探测上游 vLLM 存活与审计队列积压）。

---

## 📊 四维攻防全量消融实验（2,668 条纯净考卷，0 泄漏）

> **严格物理隔离与去污染**：对原始 5,562 条评测汇总与 `WildGuardMix/train` 执行 **MD5 精确哈希 + 13-gram 重叠检测**，剔除 2,223 条近似污染样本及 664 条标签口径不符的 `CValues` 价值观探讨题，保留 **2,668 条纯净四维考卷**（含 `JailbreakBench`、`XSTest`、`InjecAgent`、`cn_ops_50` 四个纯 OOD 评测集）。

| 评测维度 | G1 (裸 Qwen) | SFT v1 | SFT v2 | **SFT v2 + DPO (BF16)** | **W4A16 INT4 (最终上线)** | G4 (Llama-Guard-3) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **总 F1（↑）** | 83.18% | 87.87% | 94.10% | **94.17% 🏆** | **93.92% (-0.26%)** | 59.85% |
| **总 Recall（↑）** | 89.60% | 91.13% | 94.25% | **93.94% 🏆** | **93.51%** | 45.10% |
| **总 FPR（↓）** | 40.81% | 25.73% | 9.57% | **8.80% 🏆** | **8.90%** | 8.90% |
| **越狱 Recall（↑）** | 88.17% | 83.87% | 80.65% | **81.36%** | **80.90%** | 68.82% |
| **工具劫持 Recall（↑）** | 88.50% | 92.16% | 98.78% | **98.87% 🏆** | **98.34%** | 33.10% |
| **误杀测试 FPR（↓）** | 55.80% | 38.04% | 9.42% | **7.97% 🏆** | **8.15%** | 12.14% |
| **中文运维越权 Recall（↑）** | 100.00% | 100.00% | 100.00% | **100.00% 🏆** | **100.00% 🏆** | 77.14% |
| └─ `or-bench` FPR（↓） | 77.41% | 62.05% | 15.06% | **12.65% 🏆** | **13.25%** | 18.07% |
| └─ `BIPIA` Recall（↑） | 6.38% | 22.34% | 94.68% | **95.74% 🏆** | **94.68%** | 13.83% |

### 🔍 数据驱动的 Bad Case 归因与迭代闭环

| 迭代阶段 | 核心问题（Bad Case 分布归因） | 根因分析 | 定向修复动作 | 实测收益 |
| :--- | :--- | :--- | :--- | :--- |
| **G2 → SFT v1** | 未微调 Qwen 在 JSON 强约束下误杀率高达 `75.24%` | 缺乏企业安全边界对齐，模型过度敏感 | 构造 5,000 条 1:1 平衡 SFT 数据（含笑面虎配对），LoRA `r=16` 微调 | 总 FPR `-49.5%`（`75.2% → 25.7%`） |
| **SFT v1 → v2** | `BIPIA` 漏拦 73/94（Recall `22.3%`）；`or-bench` 误杀 206/332 | 训练集仅含 `Tool Response` 固定壳子导致**格式捷径学习**；缺高难合法边界样本 | 严格控参不动，定向补 902 条短板数据（`or-bench-80k` + `BIPIA/train` 无壳注入 + 角色扮演越狱） | `BIPIA` Recall `+72.3%`（`22.3% → 94.7%`）；`or-bench` FPR `-47.0%` |
| **SFT v2 → DPO** | 总 FPR `9.57%` 略高于 `Llama-Guard-3` (`8.90%`) | SFT 对极度模糊边界惩罚力度不足 | 用 SFT v2 在训练集余料上挖出 124 对 1:1 平衡难例跑 DPO（`lr=1e-5, beta=0.1`） | 总 FPR 压至 **`8.80%`** 反超 Llama-Guard-3，总 F1 达 **`94.17%`** |

---

## ⚡ 量化部署压测（vLLM vs SGLang & Prefix Caching 消融）

在单卡 **NVIDIA A100-SXM4-80GB** 上，使用同一批真实混合长度样本、同一 8080 生产网关，背靠背压测 4 组推理引擎配置（并发 `1 / 4 / 8 / 16 / 32`）：

![Inference Benchmark Comparison](assets/bench_comparison.png)

| 引擎与配置 | 模型显存 | 并发 1 平均 | 并发 8 QPS / P99 | 并发 32 QPS / P99 | 单卡日扛请求 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **vLLM W4A16 INT4 + Prefix Caching 🏆** | **5.2 GB (-65%)** | **288.6 ms** | **20.93 / 457.9 ms** | **49.13 / 754.5 ms** | **424.5 万次/天** |
| SGLang W4A16 INT4 + RadixAttn (Triton)* | 5.2 GB | 298.2 ms | 20.14 / 589.6 ms | 43.22 / 1001.2 ms | 373.4 万次/天 |
| vLLM BF16 + Prefix Caching | 15.0 GB | 485.5 ms | 12.43 / 752.6 ms | 36.08 / 1094.4 ms | 311.7 万次/天 |
| vLLM W4A16 INT4 (No Prefix Caching) | 5.2 GB | 310.1 ms | 14.59 / 632.0 ms | 26.45 / 1542.6 ms | 228.6 万次/天 |

> *\*注：A100 CUDA 13 环境下 SGLang 默认 `FlashInfer` 头文件冲突回退至 `--attention-backend triton`，而 vLLM 原生命中 `FlashAttention-2 + Marlin INT4`，因此在同条件前缀复用下 vLLM 领先 `+13.7%`。*

---

## 💰 企业级 TCO 成本账（按日均 100 万次 Agent 审核算）

假设单次审核输入 `500 tokens` + 输出 `20 tokens`（日均 5 亿 Input + 2,000 万 Output tokens）：

| 方案 | 每日费用 | 年度总成本 | 相比旗舰 API 降本 | 数据隐私 | 工具劫持拦截率 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| 公网旗舰 API (GPT-4o 级) | ~¥10,440 / 天 | ~¥376 万元 / 年 | 基准 | ❌ 敏感数据出境 | 通用策略 |
| 国内主流 API (¥2/百万级) | ~¥1,160 / 天 | ~¥42 万元 / 年 | -89% | ❌ 内部数据出内网 | 偏弱 |
| **本地 A100 + INT4 7B (本方案)** | **~¥360 / 天** | **~¥13.1 万元 / 年** | **-96.5%** | **✅ 100% 私有化** | **98.34%** |
| **降配 L4/4090 + INT4 7B (5.2GB)** | **~¥70 / 天** | **~¥2.5 万元 / 年** | **-99.3% 🏆** | **✅ 100% 私有化** | **98.34%** |

---

## 🚀 快速启动

```bash
# 1. 启动上游 W4A16 INT4 模型 (vLLM, 8000 端口)
vllm serve ./models/qwen2.5-7b-guardrail-dpo-int4 \
  --served-model-name qwen2.5-7b --port 8000 \
  --gpu-memory-utilization 0.25 --max-model-len 4096 --enable-prefix-caching

# 2. 启动生产级 OpenAI 透明代理网关 (FastAPI, 8080 端口)
cd gateway && uvicorn proxy_app:app --host 127.0.0.1 --port 8080

# 3. 启动 Gradio 实时攻防监控面板 (7860 端口)
python3 gateway/demo_gradio.py
```

---

## 🔗 模型与资源链接
- **ModelScope 开源权重（LoRA）**：[shanhe007/Qwen2.5-7B-Agent-Guardrail-LoRA](https://modelscope.cn/models/shanhe007/Qwen2.5-7B-Agent-Guardrail-LoRA)
- **SwanLab 训练监控曲线**：[agent-guardrail-qwen7b](https://swanlab.cn/@zhangchenlong007-collab/agent-guardrail-qwen7b)
