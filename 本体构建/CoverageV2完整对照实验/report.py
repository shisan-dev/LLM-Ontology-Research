"""Archive compact E11 tables only; provider responses stay in ignored phase outputs."""

import argparse
from pathlib import Path
import shutil
import harness as h
from verify import check


def report(out, dest):
    out = Path(out)
    dest = Path(dest)
    verification = check(out, True)
    if not verification["passed"]:
        raise ValueError(
            "Cannot archive an unverified phase: " + str(verification["errors"])
        )
    if dest.exists():
        raise ValueError("Archive exists; preserve it and choose a new revision")
    dest.mkdir(parents=True)
    phase = h.read(out / "phase.json")
    h.save(dest / "phase.json", phase)
    fields = [
        "job_id",
        "model",
        "domain",
        "repeat",
        "variant",
        "representation",
        "state",
        "controller_state",
        "stop_reason",
        "score_policy",
        *h.METRICS,
    ]
    for name in ("scored.json", "strict-scored.json"):
        h.save(
            dest / name,
            [{k: r.get(k) for k in fields} for r in h.read(out / "evaluation" / name)],
        )
    for name in (
        "summary-graph_available.json",
        "summary-strict_execution.json",
        "results-graph_available.csv",
        "results-strict_execution.csv",
        "paired-name-recoveries.json",
        "draft-final-recoveries.json",
        "paired-metric-deltas.json",
        "taxonomy-reference-metrics.json",
        "exact-name-metrics.json",
        "scoring-contract.json",
    ):
        shutil.copy2(out / "evaluation" / name, dest / name)
    h.save(dest / "verification.json", verification)
    h.save(
        dest / "freeze-receipt.json",
        {
            "frozen_inputs_sha256": h.digest(out / "frozen-inputs.json"),
            "generation_inputs_sha256": h.digest(out / "generation-inputs.json"),
            "output": str(out.resolve()),
        },
    )
    summary = h.read(out / "evaluation/summary-graph_available.json")["arm_model_macro"]
    lines = [
        "# E11 固定对照实验记录",
        "",
        "本文件由软件生成。软件执行、术语匹配和语义正确性分别报告；尚未完成人工语义复核。",
        f"阶段：{phase['phase']}；固定状态：{len(phase['jobs'])}；两种显示视图来自同一图，不是独立重复。",
        "",
        "## 预测英文 ID 视图（逐状态计算后宏平均）",
        "",
        "| 模型 | 方法 | 类 P | 类 R | 类 F1 | 属性 P | 属性 R | 属性 F1 | 执行成功/部分/失败 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in summary:
        if row["representation"] != "prediction_identifier_only":
            continue
        metrics = [f"{row[m+'_mean']:.6f}" for m in h.METRICS]
        lines.append(
            "| "
            + " | ".join(
                [
                    row["model"],
                    row["variant"],
                    *metrics,
                    f"{row['success']}/{row['partial']}/{row['failed']}",
                ]
            )
            + " |"
        )
    lines += [
        "",
        "## 用量与解释边界",
        "",
        f"生成物理请求：{verification['generation_requests']}；生成计费 token：{verification['generation_tokens_charged']}；未知使用量请求：{verification['generation_unknown_usage']}。",
        f"新增嵌入请求：{verification['embedding_requests']}；嵌入计费 token：{verification['embedding_tokens_charged']}。",
        "",
        "主表对所有方法统一计入最后有效图；严格表仅保留共同执行成功状态。V2 原生 controller_state 与共同执行 state 分开保存；正常有限停止时仍可有未满足的自定义需求。LinkML 不支持状态单列，不独自改变共同 RDF 执行判定。",
        "",
        "四组最大预算是权利上限，不宣称实际计算量相同。类分数提高而属性分数下降时必须并列解释。两领域两轮只提供开发数据上的描述性结果。",
        "",
        "参考未匹配的新增名称只是命名不一致，不能自动称为语义错误。参考直接命名父子边另表评估，匿名表达式和无法唯一映射的端点有排除记录。未运行完整 SPIRES、本体推理或独立事实准确性验收。",
        "",
        "人工案例候选见 paired-name-recoveries.json 与 draft-final-recoveries.json；引用原始图、CQ、需求和补丁证据后才可作有限语义判断。",
    ]
    (dest / "结果解读.md").write_text("\n".join(lines) + "\n")
    h.save(
        dest / "SHA256.json",
        {p.name: h.digest(p) for p in dest.iterdir() if p.is_file()},
    )
    return {
        "archive": str(dest),
        "states": len(phase["jobs"]),
        "raw_responses_copied": False,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--dest", required=True)
    a = p.parse_args()
    print(__import__("json").dumps(report(a.out, a.dest), ensure_ascii=False))
