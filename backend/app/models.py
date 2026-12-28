from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["low", "medium", "high"]


class Issue(BaseModel):
    page: int = Field(ge=1)
    type: str
    severity: Severity = "medium"
    description: str
    suggested_fix: str = ""
    source: Literal["heuristic", "vision"] = "heuristic"


class InspectionResult(BaseModel):
    status: Literal["PASS", "NEEDS_FIX"]
    issues: list[Issue] = []
    mode: str
    page_count: int = 0
    note: str = ""


class HistoryEvent(BaseModel):
    time: str
    status: str
    label: str
    detail: str = ""


class JobResponse(BaseModel):
    id: str
    filename: str
    status: Literal["queued", "converting", "inspecting", "fixing", "done", "failed"]
    stage_label: str
    progress: int = Field(ge=0, le=100)
    iteration: int = 0
    max_fix_iterations: int = 2
    inspection_mode: str
    issues: list[Issue] = []
    fixes_applied: list[str] = []
    history: list[HistoryEvent] = []
    page_count: int | None = None
    download_url: str | None = None
    error: str | None = None
    created_at: str
    finished_at: str | None = None
