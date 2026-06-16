# Agent Firewall — Pydantic models

from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Optional, List


class AgentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, description="Agent name")
    provider: str = Field(..., pattern="^(openai|anthropic|google)$", description="Provider")
    provider_api_key: str = Field(..., min_length=1, description="Your real API key for the provider")
    model: str = Field(default="", description="Model name (e.g., gpt-4o)")
    budget_total: float = Field(default=0, ge=0, description="Budget in USD (0 = unlimited)")
    budget_period: str = Field(default="forever", pattern="^(daily|weekly|monthly|forever)$")


class AgentUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    budget_total: Optional[float] = Field(None, ge=0)
    budget_period: Optional[str] = Field(None, pattern="^(daily|weekly|monthly|forever)$")


class AgentResponse(BaseModel):
    id: str
    name: str
    provider: str
    model: str
    budget_total: float
    budget_spent: float
    budget_period: str
    budget_resets_at: Optional[str]
    status: str
    created_at: str


class AgentWithKey(AgentResponse):
    api_key: str


class SpendEvent(BaseModel):
    id: str
    agent_id: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    timestamp: str


class UsageResponse(BaseModel):
    agent_id: str
    budget_total: float
    budget_spent: float
    budget_remaining: float
    budget_period: str
    budget_resets_at: Optional[str]
    status: str


class DailySpend(BaseModel):
    day: str
    total: float
    requests: int


class AlertCreate(BaseModel):
    agent_id: str
    channel: str = Field(..., pattern="^(webhook|email)$")
    channel_config: dict = Field(default_factory=dict)


class OpenAIChatRequest(BaseModel):
    model: str
    messages: List[dict]
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    stream: Optional[bool] = False
    top_p: Optional[float] = None
    frequency_penalty: Optional[float] = None
    presence_penalty: Optional[float] = None
    stop: Optional[List[str]] = None


class HealthResponse(BaseModel):
    status: str
    version: str
    agents_count: int
    total_spend: float


