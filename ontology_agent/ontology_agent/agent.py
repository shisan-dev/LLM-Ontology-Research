"""Closed-loop OntologyAgent: multi-step tool-calling over OntologyToolkit."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .mcp_server import OntologyToolkit


@dataclass
class AgentRunResult:
    answer: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    tool_calls_count: int = 0
    applied_actions: list[dict[str, Any]] = field(default_factory=list)
    blocked_actions: list[dict[str, Any]] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    reached_max_steps: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "steps": list(self.steps),
            "toolCallsCount": self.tool_calls_count,
            "appliedActions": list(self.applied_actions),
            "blockedActions": list(self.blocked_actions),
            "proposals": list(self.proposals),
            "reachedMaxSteps": self.reached_max_steps,
        }


class OntologyAgent:
    """Autonomous tool-using agent operating exclusively through OntologyToolkit."""

    def __init__(
        self,
        toolkit: OntologyToolkit,
        complete_messages_fn: Callable[..., dict[str, Any]],
        *,
        max_steps: int = 8,
    ):
        self.toolkit = toolkit
        self.complete_messages = complete_messages_fn
        self.max_steps = max_steps

    def run(self, user_goal: str) -> AgentRunResult:
        overview = self.toolkit.describe_ontology()
        system_prompt = (
            "你是运行在 Palantir 风格三层本体上的 OntologyAgent。\n"
            "规则：\n"
            "1. 只能通过提供的工具读取对象、沿关系导航、预检或执行 Action，绝不编造数据或跳过规则。\n"
            "2. 修改状态前先查询相关对象并用 validate_action 预检；如果被角色权限或提交条件拦截，如实向用户解释具体拦截原因。\n"
            "3. 若目标 Action 存在需要人工审批的未形式化规则（unformalizedCriteria），优先使用 propose_action 提交审批提议。\n"
            f"当前本体概览：{json.dumps(overview, ensure_ascii=False)}"
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_goal},
        ]
        tools = self.toolkit.openai_tools()
        steps: list[dict[str, Any]] = []
        applied: list[dict[str, Any]] = []
        blocked: list[dict[str, Any]] = []
        proposals: list[dict[str, Any]] = []
        tool_calls_count = 0

        for step_idx in range(1, self.max_steps + 1):
            assistant = self.complete_messages(messages, tools=tools)
            tcalls = assistant.get("tool_calls") or []
            content = assistant.get("content") or ""

            if not tcalls:
                steps.append({"step": step_idx, "assistant": content, "toolCalls": []})
                return AgentRunResult(
                    answer=content,
                    steps=steps,
                    tool_calls_count=tool_calls_count,
                    applied_actions=applied,
                    blocked_actions=blocked,
                    proposals=proposals,
                )

            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": tcalls,
            })
            step_records: list[dict[str, Any]] = []
            for tc in tcalls:
                tool_calls_count += 1
                fn = tc.get("function") or {}
                name = fn.get("name", "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    args = {}
                result = self.toolkit.dispatch(name, args)

                if name == "apply_action" and isinstance(result, dict):
                    if result.get("allowed"):
                        applied.append(result)
                    else:
                        blocked.append(result)
                elif name == "validate_action" and isinstance(result, dict) and not result.get("allowed"):
                    blocked.append(result)
                elif name == "propose_action" and isinstance(result, dict) and result.get("proposalId"):
                    proposals.append(result)

                step_records.append({"name": name, "arguments": args, "result": result})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", f"call_{tool_calls_count}"),
                    "content": json.dumps(result, ensure_ascii=False),
                })

            steps.append({"step": step_idx, "assistant": content, "toolCalls": step_records})

        return AgentRunResult(
            answer="达到最大推理步数限制，已停止执行。",
            steps=steps,
            tool_calls_count=tool_calls_count,
            applied_actions=applied,
            blocked_actions=blocked,
            proposals=proposals,
            reached_max_steps=True,
        )
