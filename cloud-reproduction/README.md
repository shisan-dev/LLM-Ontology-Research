# Mixtral 原项目云端复现交接与操作方案

核对日期：2026-09-23。状态：本地部署材料已准备；未购买服务器，未登录 HF，未下载大模型，未进行 GPU 实测。

## 1. 保留当前进度与复现边界

本地仓库 `../automatic-KG-creation-with-LLM`，提交 `10e531728ca4572cf579ffffb30e496b96854264`。
现有修改：GPT4 的 dlprov.ttl、dlprov_original.ttl 和 Code/qwen/；不覆盖、不清理。
Mac ontology-llm 环境继续用于 RDFLib。云端另建 Python 3.10 环境。
只运行 CQs → 原 Prompt → Mixtral Concepts_relations_generate → 原始文本 → 原 create_ontology 函数 → Turtle。
不运行 main.py、RAG、KG、NER、Evaluation。作者 helper 会初始化一个小型 embedding 模型，这是原加载函数的副作用，并非运行 RAG。

已核对 CQs.txt 有 28 行。原 Prompt、CQs 列表转字符串的方式、温度 0.00001、max_new_tokens=25000 均保留。
原 helper 使用 NF4、double quantization、BF16 compute、device_map=auto；多卡是 Accelerate 自动分层，不是 tensor parallel，也不会自动得到双倍速度。

## 2. 显存、RAM、磁盘计算

来源：[官方模型配置](https://huggingface.co/mistralai/Mixtral-8x22B-Instruct-v0.1/blob/main/config.json)、[权重索引](https://huggingface.co/mistralai/Mixtral-8x22B-Instruct-v0.1/blob/main/model.safetensors.index.json)。已通过公开 resolve URL 获取 JSON 并核对。

h=6144，i=16384，L=56，专家数=8，KV heads=8，head dim=128，词表=32768，不共享 embedding/lm_head。
参数数目：
- attention = L × (2h² + 2h×1024)
- experts = L × 8 × 3hi
- router = L × h × 8
- norms = (2L+1)h
- embedding + lm_head = 2×32768×h
- 合计 **140,630,071,296**，不能用每 token 激活的两个专家来计算全部常驻权重。

原 BF16 权重：281,260,142,592 bytes = **281.26 GB / 261.94 GiB**；索引含 59 个 safetensors 分片。
纯 4-bit 理论下限：65.486 GiB。
设可量化线性层参数为 Q，双重量化按 64 参数块、256 scale 块估算：
`Q × (0.5 + 1/64 + 4/(64×256)) + 非量化参数×2` ≈ **68.12 GiB**。
此为常驻权重估算，受 router 跳过策略、dtype、对齐及版本影响，不能冒充实测峰值。

FP16/BF16 KV cache（batch=1）：
`2 × 56 × 8 × 128 × 2 = 229376 bytes/token`。
总长度 26,000 token 时约 5.55 GiB；32,768 时 7 GiB；65,536 时 14 GiB。
26,000 只是说明性长度，实际输入 token 数会由 runner 写入 manifest，再加原始 25,000 输出上限。
权重+26k KV 约 73.68 GiB；还需 CUDA context、激活、attention workspace、allocator、加载临时缓冲、小 embedding 模型。
工程预算约 **85–100 GiB 可用显存**，不是已测硬下限；推荐 >=140GB 级单卡或 2×80GB 同机。
单张 80GB 可能在短输出下跑通，但首轮不能保证原始 25k 上限；24/48GB 单卡不选。双 48GB 总量更紧且需考虑每卡分配，不作为首选。

CPU RAM：分片+Accelerate 加载不要求常驻全部 281GB 权重；建议 **256GB**，128GB 是待验证较紧配置，不承诺精确峰值。若误用全量 CPU state_dict，单副本就需 262GiB，可能超出 256GB，必须避免。
磁盘：原始权重 281.26GB + Python/CUDA/cache/项目约20–40GB + 约50–100GB余量，建议 **400–500GB 可用空间**，首选500GB。4bit 在加载时量化，并不会使原始下载变成70GB。勿同时下载 consolidated 原生权重和 HF safetensors；勿额外复制模型缓存。若另保存量化权重需再增约75GB，此阶段不保存。

## 3. 选型与费用（用户本人购买）

[Runpod 官方价格页](https://www.runpod.io/pricing) 本次公开页面显示：

| 方案 | GPU标称显存 | GPU小时价参考 | 判断 |
|---|---:|---:|---|
| 1×H200 | 141GB | $4.59/h | 首轮推荐，单卡兼容路径较简单；页面RAM 276GB |
| 2×A100 80GB | 160GB合计 | 2×$1.59=$3.18/h | 省预算备选，必须同机且核对主机RAM和多卡供给 |
| 2×H100 PCIe | 160GB合计 | 2×$2.89=$5.78/h | 更贵，首轮无必要 |

这是公开页面参考价，不是锁定报价，也不代表当前可租。用户在控制台确认地区、同机卡数、RAM、SSH、持久盘、带宽和最终订单总价。显存以 nvidia-smi 可见值为准。
只选择按需计费；不订长期承诺。首轮可先按2–4小时预算：H200 GPU部分 $9.18–18.36，双A100 $6.36–12.72，**不保证能在此时限完成**。存储、网络、税费另计。下载/装依赖通常也会计GPU费用。
281.26GB 在100MB/s下理想下载约47分钟，20MB/s约3.9小时，忽略协议开销；因此带宽会显著影响成本。停止GPU不等于停止磁盘计费；下载结果并核验后由用户本人决定释放实例/磁盘。
暂不选择 Blackwell 96GB 卡，避免在本次较旧软件栈上额外引入架构兼容变量。

## 4. 环境与可审查的适配

候选环境：Linux x86_64 / Ubuntu22.04，Python3.10，PyTorch2.5.1 cu121，Transformers4.48.2，Accelerate1.3.0，bitsandbytes0.45.2，RDFLib7.0.0。
PyTorch CUDA wheel自带运行库，无需自行编译CUDA或安装整套toolkit；宿主需NVIDIA驱动。CUDA12.x minor compatibility 基线>=525.60.13，但H200建议服务商已验证的R550或更新驱动及完整GPU透传，不把基线当所有硬件的充分条件。
来源：[PyTorch历史安装版本](https://pytorch.org/get-started/previous-versions/)、[NVIDIA兼容说明](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html)、[Transformers4.48.2量化说明](https://huggingface.co/docs/transformers/v4.48.2/quantization/bitsandbytes)。

原 requirements 混有 vLLM、RAG、图像和 CUDA 包，不能直接全装。最小清单保留实际阶段依赖，并将 langchain-core 改到与旧 LangSmith 兼容的0.1.7；升级torch/bitsandbytes为候选兼容组合。最终以Linux `pip check`、导入与真实推理为准，当前尚未验证此云端组合。

runner复制 Code/mixtral 到新结果目录，只在副本中跳过空Token的 `login(token = access_token_read)`，改用用户手动配置的HF缓存；配置文件只改绝对路径和输出目录。作者仓库文件不改。
原 create_ontology.py 默认 models 没有Mixtral，runner导入原文件的函数后传入Mixtral名称和独立输出目录，不修改默认列表。
原 `g.add((inv_prop_uri, OWL.inverseOf, inv_prop_uri))` 确实产生self-inverse。**记录但不修正**；不能仅凭名字可靠恢复所有正反关系配对。本次输出属于保留作者行为的结构复现，不等于本体语义正确。
严格响应检查拒绝额外解释、缺字段和异常标识符，不擅自补齐模型输出。格式不合格时保留raw并停止，另行审查；此检查是额外验证，不是作者算法。
原作者未明确固定随机种子/全部generation_config，依赖版本亦调整，不能承诺逐字或bitwise一致。manifest保存源码hash、仓库提交、模型commit、输入token数和显存峰值；另存pip freeze。首轮成功后再固定模型revision和完整环境锁文件。

## 5. 操作步骤

### 用户本人完成的步骤

1. 在选定云平台查看订单，确认H200141GB、RAM约256GB以上、可用盘500GB、SSH，再自行购买。
2. 通过平台配置SSH公钥，私钥留在Mac；自己核对首次连接的主机指纹。只需要提供已配置SSH别名或非敏感连接信息，不提供私钥内容。
3. 云环境装好后，自己在SSH终端运行 `huggingface-cli login`，在隐藏输入处输入只读Token，不加 `--token` 参数，不贴聊天，不开启shell trace，也不写进代码。是否需要模型访问授权由HF页面提示决定。

### Mac上传部署材料（将gpu-ontology设为本人配置的SSH别名）

```bash
scp -r /Users/a1/LLM-Ontology-Research/cloud-reproduction gpu-ontology:/workspace/
ssh gpu-ontology
```

### Linux端（用户开通后才执行）

以下假定服务商环境已有conda、git，且/workspace为所选持久盘；没有conda时先确认模板，勿在Mac执行。

```bash
cd /workspace
git clone https://github.com/fusion-jena/automatic-KG-creation-with-LLM.git
git -C automatic-KG-creation-with-LLM checkout 10e531728ca4572cf579ffffb30e496b96854264
conda create -n ontology-llm python=3.10 -y
conda activate ontology-llm
bash cloud-reproduction/setup-cloud.sh
export HF_HOME=/workspace/hf-cache
mkdir -p "$HF_HOME"
chmod 700 "$HF_HOME"
# 用户本人在此操作，后续沿用同一HF_HOME
huggingface-cli login
python -m pip freeze > /workspace/cloud-reproduction/resolved-linux.txt
nvidia-smi
free -h
df -h /workspace
python /workspace/cloud-reproduction/run_stage.py concepts \
  --repo /workspace/automatic-KG-creation-with-LLM \
  --output /workspace/results/mixtral-run-001
python /workspace/cloud-reproduction/run_stage.py ontology \
  --repo /workspace/automatic-KG-creation-with-LLM \
  --input /workspace/results/mixtral-run-001/concept_relation_data_inverse.txt \
  --output /workspace/results/mixtral-ontology-001
```

长时间运行推荐先进入已有tmux会话，SSH断开不使推理退出。新结果目录必须不存在，重跑使用新编号。不要执行作者main.py。
首次调用会下载大模型；GPU可用、空间和账户操作完成后才启动。若OOM，保存日志和峰值，不自动切换量化方法/减小输出上限或改模型。

### 回到Mac下载结果

```bash
mkdir -p /Users/a1/LLM-Ontology-Research/cloud-results
scp -r gpu-ontology:/workspace/results/mixtral-run-001 /Users/a1/LLM-Ontology-Research/cloud-results/
scp -r gpu-ontology:/workspace/results/mixtral-ontology-001 /Users/a1/LLM-Ontology-Research/cloud-results/
scp gpu-ontology:/workspace/cloud-reproduction/resolved-linux.txt /Users/a1/LLM-Ontology-Research/cloud-results/
```

下载目录不包括HF缓存或Token。结果包含raw文本、prompt、manifest以及 `Mixtral_8_22b/Ontology/dlprov.ttl` 和验证JSON。
验收：确认manifest模型/commit、28条CQs和原Prompt hash；raw内容真实来自本次GPU运行；四段格式检查通过；Turtle可解析，类与属性数非零；self-inverse被明确列出；原仓库文件未改。必要时在Mac ontology-llm环境重跑ontology命令验证。

## 6. 当前验证边界

本地只验证脚本语法、拒绝Mac运行CUDA安装、RDFLib函数衔接与self-inverse诊断；本地fixture不是本次Mixtral推理结果。云端依赖解析、GPU导入、权重加载、生成耗时/峰值及完整输出仍需真实服务器验证。
