"""cq2linkml - 第 2 环自研实现：领域文本 -> CQ -> 逐条生成 TBox -> LinkML 模板。

融合方案（A+B）里的粘合层：
  A (fusion-jena) 出方法论：CQ 驱动、逐篇文献、CQ-RAG 评测
  B (ontogpt)   出工程：SPIRES 按 LinkML 模板抽取 + OAK 接地
  本包补上中间缺的一环：让 CQ -> TBox 的产物直接是 LinkML 模板。

运行环境：ontogpt conda env（需要 pydantic>=2、linkml-runtime、PyYAML）。
"""
__version__ = "0.1.0"
