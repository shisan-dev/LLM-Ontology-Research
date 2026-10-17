# web-ontogpt 抽取测试文本

用途：验证 web-ontogpt（SPIRES + DeepSeek）从「输入文本 → LLM 抽取 → 可视化结果页」整条链路。
每段文本都标好了建议搭配的 Schema，按顺序跑（先短后长）。

访问地址：http://127.0.0.1:8000
模型统一保持：`openai/deepseek-v4-pro`

---

## 用例 1｜最短，先跑通链路

**Schema**：`biomed_terminology`（生物医学术语模板，最简单）

**文本**：

阿司匹林是一种非甾体抗炎药，通过抑制环氧化酶发挥作用，临床上广泛用于解热镇痛和抗血小板治疗。长期大剂量使用可能引起胃黏膜损伤。

**看点**：能不能从中文里识别出「阿司匹林」「环氧化酶」「胃黏膜损伤」这类术语实体，并落到模板定义的字段里。跑通了就说明链路没问题。

---

## 用例 2｜带关系的抽取（推荐重点看这个）

**Schema**：`ctd`（化学品 → 疾病关联）

**文本**：

流行病学研究显示，长期暴露于高浓度细颗粒物与慢性阻塞性肺疾病和肺癌的发病风险升高显著相关。动物实验表明，细颗粒物中的多环芳烃可通过诱导氧化应激和炎症反应损伤肺泡上皮细胞。

**看点**：`ctd` 模板要的是「化学品—疾病—关联方向」这种结构化关系。注意看结果里两侧实体是否对上、关联方向（增加风险 / 降低风险）有没有判反。

---

## 用例 3｜药物—疾病关系

**Schema**：`drug`（药物与疾病的关系）

**文本**：

二甲双胍是治疗 2 型糖尿病的一线口服降糖药，主要通过抑制肝糖异生、改善外周胰岛素敏感性降低血糖。常见不良反应为胃肠道不适。近年研究发现，二甲双胍还可降低某些肿瘤的发生风险。

**看点**：同一条文本里既有治疗关系又有不良反应，看模型会不会把「胃肠道不适」错当成治疗对象。这一步能看出模型对语义角色的分辨能力。

---

## 用例 4｜英文对照（想跟原项目对比时用）

**Schema**：`biomed_terminology`

**文本**：

Aspirin is a nonsteroidal anti-inflammatory drug that irreversibly inhibits cyclooxygenase, thereby reducing prostaglandin synthesis and producing analgesic, antipyretic, and antiplatelet effects.

**看点**：原项目的示例都是英文的。用英文跑一遍，可以判断中文效果差是「模型对中文不熟」还是「模板本身抽不出来」。

---

## ⚠️ 起手别选这几个 Schema（会白跑一趟）

实测过 `adverse_outcome_pathway`（不良结局通路 AOP）**不适合**起手，也不适合上面这几段文本：

它要求的是「分子起始事件 → 一系列关键事件 → 不良结局」这种**机制链条**。你那段阿司匹林文本是药物说明，不是机制描述，所以 DeepSeek 会直接回一句拒绝：

> The provided text does not describe a biological event, so the requested fields cannot be filled.

然后 ontogpt 解析不出字段 → 结果页是空的（`aop_pathways=None`）。这不是链路坏了，是**文本和模板对不上**。

同理，凡是"多字段嵌套 + 需要触发子抽取"的复杂模板（AOP 这类）都不适合第一次跑。**先用 `biomed_terminology` 把链路跑通**，再上 `ctd` / `drug`。

判断方法：结果页空白 + 终端日志里出现 `does not contain a colon; ignoring` 或 `Cannot find slot for ...`，基本就是模型没按模板格式作答（多半是文本不适合这个模板），换 schema 即可。

---

## 观察清单（每次提交后记录）

| 观察项 | 怎么看 |
|---|---|
| 是否返回结果页 | 返回 500 或一直转圈 → 看启动服务的终端日志 |
| 鉴权是否通过 | 报 401 / authentication → 密钥有问题（长度不是 35？） |
| 结果页空白 | 模型答了但没按模板格式 → 多半是 schema 与文本不匹配，换模板 |
| 抽到几个实体 | 少了 → 文本太短或 schema 字段没匹配上 |
| 关系方向对不对 | 重点看 `ctd` / `drug` 的因果关系 |
| 耗时 | 一次提交通常几十秒，长文本更久，别中途刷新 |

## 注意

- 每次提交都会真实调用 DeepSeek，消耗额度。先用用例 1 跑通。
- 提交后页面会卡住一段时间是正常的（模型要多次往返），不要刷新。
- ontogpt 默认开了 litellm 磁盘缓存（`./.litellm_cache`）。**同一个 schema + 同一段文本再跑一次不会再花额度**，会直接命中缓存。这也意味着"第一次正常、第二次报错"的怪现象要优先怀疑缓存路径（历史上 `soundfile` 缺失就是这样暴露的，已在 `scripts/fix-ontogpt-webapp.sh` 里修掉）。
