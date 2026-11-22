#!/usr/bin/env bash
set -euo pipefail
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || { echo 'Linux x86_64 NVIDIA host required; do not run on Mac.'; exit 1; }
python -c 'import sys; assert sys.version_info[:2] == (3,10), "Activate isolated Python 3.10 environment"'
nvidia-smi
python -m pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cu121
python -m pip install -r "$(dirname "$0")/requirements-cloud.txt"
python -m pip check
python -c 'import torch, bitsandbytes, transformers; assert torch.cuda.is_available(); print(torch.__version__, torch.version.cuda, transformers.__version__); print([(torch.cuda.get_device_name(i), round(torch.cuda.get_device_properties(i).total_memory/2**30,2)) for i in range(torch.cuda.device_count())])'
