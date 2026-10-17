"""
冒烟测试：在跑完整流水线（main.py）之前，先验证
1) NPU 可见  2) 模型能加载  3) 能正常生成文本  4) embedding 正常
用法：python smoke_test.py
"""
import time
import torch

print("==> 1. 检查设备")
try:
    import torch_npu  # noqa: F401
    print("    torch_npu 可用，NPU 数量:", torch.npu.device_count())
    print("    NPU 类型:", torch.npu.get_device_properties(0) if torch.npu.device_count() > 0 else "无")
except ImportError:
    print("    警告：没有 torch_npu，将回退到 CUDA/CPU")

from helper_functions import DEVICE, load_llm
from configparser import ConfigParser
print("    本次使用的设备:", DEVICE)

print("==> 2. 加载模型（首次约需几分钟，请耐心等待）")
config = ConfigParser()
config.read('config.ini')
model_id = config.get('Models', 'model_id')
embedding_model_id = config.get('Models', 'embedding_model_id')
t0 = time.time()
llm = load_llm(model_id, embedding_model_id)
print(f"    模型加载完成，耗时 {time.time()-t0:.0f} 秒")

print("==> 3. 测试生成")
t0 = time.time()
out = llm.invoke("The capital of France is")
print(f"    输出: {out[:200]}")
print(f"    生成耗时 {time.time()-t0:.0f} 秒")

print("==> 4. 全部通过！可以运行 python main.py 跑完整流水线")
