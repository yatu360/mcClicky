"""Keyword rule model: what to look for and what to do when it appears."""

import re
import uuid
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class MatchMode(StrEnum):
    EXACT = "exact"
    CONTAINS = "contains"
    REGEX = "regex"
    TEMPLATE = "template"

    @property
    def label(self) -> str:
        return {
            MatchMode.EXACT: "Exact word/phrase",
            MatchMode.CONTAINS: "Contains",
            MatchMode.REGEX: "Regular expression",
            MatchMode.TEMPLATE: "Image template",
        }[self]


class TriggerMode(StrEnum):
    ONCE_PER_APPEARANCE = "once_per_appearance"
    CONTINUOUS = "continuous"
    ONCE_PER_SESSION = "once_per_session"
    DETECTION_ONLY = "detection_only"

    @property
    def label(self) -> str:
        return {
            TriggerMode.ONCE_PER_APPEARANCE: "Once per appearance",
            TriggerMode.CONTINUOUS: "Continuous",
            TriggerMode.ONCE_PER_SESSION: "Once per session",
            TriggerMode.DETECTION_ONLY: "Detection only",
        }[self]


class ClickType(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    DOUBLE = "double"

    @property
    def label(self) -> str:
        return {
            ClickType.LEFT: "Left click",
            ClickType.RIGHT: "Right click",
            ClickType.DOUBLE: "Double click",
        }[self]


Percentage = Annotated[float, Field(ge=0.0, le=100.0)]


class ClickAction(BaseModel):
    """Per-rule click behaviour. Offsets are in desktop units (points on macOS, pixels on Windows)."""

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    click_type: ClickType = ClickType.LEFT
    offset_x: int = Field(default=0, ge=-5000, le=5000)
    offset_y: int = Field(default=0, ge=-5000, le=5000)
    delay_ms: int = Field(default=0, ge=0, le=60_000)
    cooldown_ms: int = Field(default=1000, ge=50, le=3_600_000)
    restore_mouse: bool = True


class KeywordRule(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    name: str = ""
    pattern: str = Field(min_length=1, max_length=1000)
    match_mode: MatchMode = MatchMode.CONTAINS
    case_sensitive: bool = False
    ignore_punctuation: bool = True
    fuzzy: bool = False
    fuzzy_threshold: float = Field(default=0.8, ge=0.5, le=1.0)
    min_confidence: Percentage | None = None
    enabled: bool = True
    priority: int = Field(default=1, ge=1)
    trigger: TriggerMode = TriggerMode.ONCE_PER_APPEARANCE
    action: ClickAction = Field(default_factory=ClickAction)
    # Template matching (match_mode == TEMPLATE)
    template_path: str | None = None
    template_threshold: float = Field(default=0.85, ge=0.3, le=1.0)
    template_reference_scale: float | None = Field(default=None, gt=0.0, le=8.0)
    template_multi_scale: bool = False

    @field_validator("pattern")
    @classmethod
    def _strip_pattern(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("pattern must not be blank")
        return value

    @model_validator(mode="after")
    def _validate_mode(self) -> Self:
        if self.match_mode is MatchMode.REGEX:
            flags = 0 if self.case_sensitive else re.IGNORECASE
            try:
                re.compile(self.pattern, flags)
            except re.error as exc:
                raise ValueError(f"invalid regular expression: {exc}") from exc
        if self.match_mode is MatchMode.TEMPLATE and not self.template_path:
            raise ValueError("template rules need a template image")
        return self

    @property
    def display_name(self) -> str:
        return self.name.strip() or self.pattern

    def duplicate(self) -> "KeywordRule":
        data = self.model_dump()
        data["id"] = uuid.uuid4().hex
        data["name"] = f"{self.display_name} (copy)"
        return KeywordRule.model_validate(data)
