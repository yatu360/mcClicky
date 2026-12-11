"""Profile model: a complete, reusable monitoring configuration."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.keyword import KeywordRule, MatchMode

PROFILE_SCHEMA_VERSION = 2


class MonitorMode(StrEnum):
    SCREEN = "screen"
    WINDOW = "window"
    REGION = "region"

    @property
    def label(self) -> str:
        return {
            MonitorMode.SCREEN: "Entire display",
            MonitorMode.WINDOW: "Application window",
            MonitorMode.REGION: "Custom region",
        }[self]


class OcrEngineName(StrEnum):
    AUTO = "auto"
    APPLE_VISION = "apple_vision"
    TESSERACT = "tesseract"

    @property
    def label(self) -> str:
        return {
            OcrEngineName.AUTO: "Automatic (best available)",
            OcrEngineName.APPLE_VISION: "Apple Vision (macOS native)",
            OcrEngineName.TESSERACT: "Tesseract",
        }[self]


class BackgroundMode(StrEnum):
    AUTO = "auto"
    LIGHT = "light"
    DARK = "dark"


class CaptureResolution(StrEnum):
    NATIVE = "native"  # full Retina resolution on macOS (sharper OCR)
    NOMINAL = "nominal"  # one pixel per desktop unit (faster)


class RegionModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    x: int
    y: int
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    def to_rect(self) -> Rect:
        return Rect(self.x, self.y, self.width, self.height)

    @classmethod
    def from_rect(cls, rect: Rect) -> "RegionModel":
        x, y, w, h = rect.as_int_tuple()
        return cls(x=x, y=y, width=max(1, w), height=max(1, h))


class WindowTarget(BaseModel):
    """Identifies an application window across restarts (ids are only a hint)."""

    model_config = ConfigDict(extra="ignore")

    app_name: str
    title: str = ""
    window_id: int | None = None
    match_title: bool = True

    @property
    def label(self) -> str:
        return f"{self.app_name} — {self.title}" if self.title else self.app_name


class MonitorTarget(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    mode: MonitorMode = MonitorMode.SCREEN
    display_index: int = Field(default=1, ge=1)
    window: WindowTarget | None = None
    region: RegionModel | None = None


class PreprocessingSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    grayscale: bool = True
    contrast: bool = False
    upscale: float = Field(default=1.0, ge=1.0, le=4.0)
    adaptive_threshold: bool = False
    denoise: bool = False
    background: BackgroundMode = BackgroundMode.AUTO

    @property
    def is_noop(self) -> bool:
        return (
            not self.grayscale
            and not self.contrast
            and self.upscale == 1.0
            and not self.adaptive_threshold
            and not self.denoise
            and self.background is BackgroundMode.LIGHT
        )


class OcrSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    engine: OcrEngineName = OcrEngineName.AUTO
    language: str = "eng"
    min_confidence: float = Field(default=50.0, ge=0.0, le=100.0)
    tesseract_path: str | None = None
    tesseract_psm: int = Field(default=11, ge=3, le=13)
    vision_accurate: bool = True
    vision_language_correction: bool = False
    preprocessing: PreprocessingSettings = Field(default_factory=PreprocessingSettings)

    @field_validator("language")
    @classmethod
    def _language(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("language must not be empty")
        return value


class ClickSettings(BaseModel):
    """Profile-wide click and safety configuration."""

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    dry_run: bool = True
    max_clicks_per_second: float = Field(default=4.0, gt=0.0, le=50.0)
    max_clicks_per_session: int = Field(default=500, ge=0, le=1_000_000)  # 0 = unlimited
    corner_failsafe: bool = True
    confine_to_target: bool = True
    revalidate_after_ms: int = Field(default=400, ge=0, le=10_000)
    default_cooldown_ms: int = Field(default=1000, ge=50, le=3_600_000)


class PerformanceSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    scan_interval_ms: int = Field(default=250, ge=20, le=60_000)
    capture_resolution: CaptureResolution = CaptureResolution.NATIVE
    change_detection: bool = True
    change_sensitivity_percent: float = Field(default=0.0, ge=0.0, le=50.0)
    roi_ocr: bool = True
    full_refresh_ms: int = Field(default=5000, ge=0, le=600_000)  # 0 = never force
    appear_frames: int = Field(default=1, ge=1, le=20)
    disappear_frames: int = Field(default=3, ge=1, le=50)


class Profile(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    schema_version: int = PROFILE_SCHEMA_VERSION
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    name: str = Field(min_length=1, max_length=120)
    target: MonitorTarget = Field(default_factory=MonitorTarget)
    rules: list[KeywordRule] = Field(default_factory=list)
    ocr: OcrSettings = Field(default_factory=OcrSettings)
    clicks: ClickSettings = Field(default_factory=ClickSettings)
    performance: PerformanceSettings = Field(default_factory=PerformanceSettings)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("profile name must not be blank")
        return value

    @model_validator(mode="after")
    def _normalise(self) -> Self:
        ids = [rule.id for rule in self.rules]
        if len(set(ids)) != len(ids):
            raise ValueError("keyword rule ids must be unique")
        target = self.target
        if target.mode is MonitorMode.REGION and target.region is None:
            raise ValueError("custom region mode requires a region")
        if target.mode is MonitorMode.WINDOW and target.window is None:
            raise ValueError("application window mode requires a window")
        # Priority is defined by order; normalise to 1..n without re-triggering validation.
        ordered = sorted(enumerate(self.rules), key=lambda pair: (pair[1].priority, pair[0]))
        rules = [rule for _, rule in ordered]
        for position, rule in enumerate(rules, start=1):
            if rule.priority != position:
                object.__setattr__(rule, "priority", position)
        object.__setattr__(self, "rules", rules)
        return self

    def enabled_rules(self) -> list[KeywordRule]:
        return [rule for rule in self.rules if rule.enabled]

    def has_text_rules(self) -> bool:
        return any(rule.match_mode is not MatchMode.TEMPLATE for rule in self.enabled_rules())

    def reordered(self, rules: list[KeywordRule]) -> "Profile":
        """Return a copy whose priorities follow the order of ``rules``."""
        data = self.model_dump()
        data["rules"] = [dict(rule.model_dump(), priority=i) for i, rule in enumerate(rules, start=1)]
        return Profile.model_validate(data)

    def touched(self) -> "Profile":
        return self.model_copy(update={"updated_at": datetime.now(UTC)})

    def copy_as(self, name: str) -> "Profile":
        data = self.model_dump()
        data.update(id=uuid.uuid4().hex, name=name)
        now = datetime.now(UTC)
        data.update(created_at=now, updated_at=now)
        return Profile.model_validate(data)

    @classmethod
    def new(cls, name: str) -> "Profile":
        """A fresh profile. Dry-run is on by default so nothing is clicked until the user opts in."""
        return cls(name=name)
