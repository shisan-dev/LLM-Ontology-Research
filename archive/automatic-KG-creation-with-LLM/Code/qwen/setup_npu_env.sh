#!/bin/bash
# ============================================================
# 北理工 SCOW AI 平台（昇腾 910B）环境初始化脚本
# 用法：在「创建应用 -> VSCode」的容器终端里执行
#   bash setup_npu_env.sh
# ============================================================
set -e

echo "==> 1. 确认 NPU 可见性"
npu-smi info || echo "警告：npu-smi 不可用，检查是否申请到了 npu 资源"

echo "==> 2. 确认 torch / torch_npu 版本是否已由镜像提供"
python -c "import torch; print('torch', torch.__version__)" || true
python -c "import torch_npu; print('torch_npu OK')" || \
  echo "镜像未带 torch_npu，请自行安装与 torch 同版本的 torch-npu（见 requirements-npu.txt 注释）"

echo "==> 3. 配置 HuggingFace 国内镜像（集群内直连 HF 通常不通）"
export HF_ENDPOINT=https://hf-mirror.com
grep -q HF_ENDPOINT ~/.bashrc 2>/dev/null || echo 'export HF_ENDPOINT=https://hf-mirror.com' >> ~/.bashrc

echo "==> 4. 安装 Python 依赖"
pip install -r requirements-npu.txt

echo "==> 5. 完成。运行流水线："
echo "    python main.py"
echo ""
echo "提示："
echo "- 模型权重、输出文件都要放到挂载点目录（SCOW_AI_ALGORITHM_PATH / DATASET_PATH / MODEL_PATH），"
echo "  否则容器销毁后全部丢失。"
echo "- 首次运行会从 hf-mirror 下载 Qwen2.5-32B-Instruct（约 65GB），"
echo "  也可先在平台「模型」页查看是否有预置模型，改 config.ini 的 model_id 为本地路径。"
