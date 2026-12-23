"""Pydantic schemas for API requests and LLM output contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


Intent = Literal[
    "diagnose",
    "policy_query",
    "business_query",
    "create_work_order",
    "smalltalk",
    "out_of_scope",
]
Priority = Literal["normal", "high", "urgent"]
Decision = Literal["approve", "reject"]


class LoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=120)


class TurnRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    client_turn_id: str | None = Field(default=None, max_length=80)

    @field_validator("message")
    @classmethod
    def message_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("消息不能为空")
        return value


class DecisionRequest(BaseModel):
    decision: Decision
    comment: str | None = Field(default=None, max_length=500)


class Slots(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str | None = None
    serial_no: str | None = None
    work_order_no: str | None = None
    symptom: str | None = None
    store_code: str | None = None


class Analysis(BaseModel):
    model_config = ConfigDict(extra="ignore")

    intent: Intent
    slots: Slots = Field(default_factory=Slots)
    write_requested: bool = False
    confidence: float = Field(default=0.8, ge=0, le=1)


class Claim(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1, max_length=900)
    evidence_ids: list[str] = Field(default_factory=list)


class BusinessFact(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1, max_length=900)
    source: str = Field(default="tool", max_length=80)
    tool_call_id: str | None = None
    status: str = "ok"


class WorkOrderProposal(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=4, max_length=120)
    issue_summary: str = Field(min_length=8, max_length=900)
    priority: Priority = "normal"


class AnswerDraft(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = Field(min_length=1, max_length=1200)
    findings: list[Claim] = Field(default_factory=list)
    steps: list[Claim] = Field(default_factory=list)
    business_facts: list[BusinessFact] = Field(default_factory=list)
    limitations: str = Field(default="", max_length=800)
    next_action: str = Field(default="", max_length=600)
    proposed_work_order: WorkOrderProposal | None = None


class ToolCallSpec(BaseModel):
    name: Literal["lookup_device", "get_work_order"]
    arguments: dict[str, str] = Field(default_factory=dict)


class ReviewResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    passed: bool
    issues: list[str] = Field(default_factory=list)
    unsupported_claim_count: int = 0


INTENT_LABELS: dict[str, str] = {
    "diagnose": "故障诊断",
    "policy_query": "政策咨询",
    "business_query": "业务查询",
    "create_work_order": "建单申请",
    "smalltalk": "问候",
    "out_of_scope": "超出范围",
}

STATUS_LABELS: dict[str, str] = {
    "draft": "草稿",
    "pending_acceptance": "待受理",
    "in_progress": "处理中",
    "waiting_parts": "等待配件",
    "completed": "已完成",
    "closed": "已关闭",
    "cancelled": "已取消",
}

PRIORITY_LABELS: dict[str, str] = {"normal": "普通", "high": "高", "urgent": "紧急"}
