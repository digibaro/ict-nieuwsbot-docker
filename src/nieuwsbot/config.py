"""Instellingen laden uit config/*.yaml en geheimen uit .env."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, HttpUrl, SecretStr, ValidationError

Frequency = Literal["daily", "weekly"]


class ConfigError(Exception):
    """Fout in configuratie of ontbrekende sleutel."""


class Source(BaseModel):
    name: str
    url: str
    weight: float = 1.0


class SelectionSettings(BaseModel):
    similarity_threshold: int = Field(80, ge=0, le=100)
    extra_source_bonus: float = 0.5
    candidate_factor: float = Field(2.0, ge=1.0)
    max_security_share: float = Field(0.5, ge=0.0, le=1.0)
    max_copied_words: int = Field(20, ge=5)


class FetchSettings(BaseModel):
    timeout_seconds: float = 20
    user_agent: str = "ict-nieuwsbot/0.1"


class ClaudeSettings(BaseModel):
    model: str = "claude-opus-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_tokens: int = 16000
    fallbacks: bool = True


class GroupingSettings(BaseModel):
    """Dubbel nieuws herkennen met Claude op basis van titels."""

    enabled: bool = True
    model: str | None = None          # None = claude.model
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    max_tokens: int = 16000


class LinkCheckSettings(BaseModel):
    enabled: bool = True
    timeout_seconds: float = 10


class LayoutSettings(BaseModel):
    toc: bool = True                 # inhoudsopgave bovenaan
    toc_min_topics: int = 4          # alleen bij minstens zoveel onderwerpen
    weekly_highlights: int = Field(5, ge=1)  # weekly: zoveel uitgebreid, rest kort
    # Titel: "<label> <datum>: <tekst van Claude>"
    title_labels: dict[Literal["daily", "weekly"], str] = {
        "daily": "Dagoverzicht", "weekly": "Weekoverzicht"}
    title_date_format: str = "%d/%m"


class WordPressSettings(BaseModel):
    status: Literal["draft", "publish", "pending", "private"] = "draft"
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    timeout_seconds: float = 30
    slug_prefix: str = "ict-nieuws"
    excerpt: bool = True
    featured_media: int | None = None   # media-id van de uitgelichte afbeelding


class Paths(BaseModel):
    database: Path = Path("data/nieuwsbot.db")
    logs: Path = Path("logs")
    output: Path = Path("output")
    prompt: Path = Path("prompts/samenvatting.md")
    group_prompt: Path = Path("prompts/groeperen.md")


class Settings(BaseModel):
    frequency: Frequency = "daily"
    lookback_hours: dict[Frequency, int] = {"daily": 24, "weekly": 168}
    max_items: dict[Frequency, int] = {"daily": 8, "weekly": 12}
    selection: SelectionSettings = SelectionSettings()
    fetch: FetchSettings = FetchSettings()
    claude: ClaudeSettings = ClaudeSettings()
    grouping: GroupingSettings = GroupingSettings()
    layout: LayoutSettings = LayoutSettings()
    linkcheck: LinkCheckSettings = LinkCheckSettings()
    wordpress: WordPressSettings = WordPressSettings()
    keep_english_terms: list[str] = Field(default_factory=list)
    allowed_tags: list[str] = Field(default_factory=list)
    retention_days: int = Field(30, ge=1)
    paths: Paths = Paths()
    sources: list[Source] = Field(default_factory=list)

    @property
    def current_lookback_hours(self) -> int:
        return self.lookback_hours[self.frequency]

    @property
    def current_max_items(self) -> int:
        return self.max_items[self.frequency]

    @property
    def current_max_security(self) -> int:
        """Maximaal aantal security-onderwerpen per bericht (minstens 1)."""
        return max(1, int(self.current_max_items * self.selection.max_security_share))

    @property
    def current_candidates(self) -> int:
        """Aantal kandidaat-onderwerpen dat naar Claude gaat."""
        return max(self.current_max_items,
                   round(self.current_max_items * self.selection.candidate_factor))


class Secrets(BaseModel):
    anthropic_api_key: SecretStr | None = None
    wp_url: HttpUrl | None = None
    wp_user: str | None = None
    wp_app_password: SecretStr | None = None

    def require(self, *names: str) -> None:
        """Gooi ConfigError met alle ontbrekende sleutels."""
        missing = [n.upper() for n in names if not _filled(getattr(self, n))]
        if missing:
            raise ConfigError(
                "Ontbrekende sleutel(s) in .env: "
                + ", ".join(missing)
                + ". Kopieer .env.example naar .env en vul ze in."
            )


def _filled(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, SecretStr):
        return bool(value.get_secret_value().strip())
    return bool(str(value).strip())


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ConfigError(f"Configuratiebestand niet gevonden: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Ongeldige YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} moet een YAML-mapping bevatten")
    return data


def load_settings(
    config_dir: Path = Path("config"), frequency: Frequency | None = None
) -> Settings:
    data = _read_yaml(config_dir / "config.yaml")
    data["sources"] = _read_yaml(config_dir / "sources.yaml").get("sources", [])
    if frequency:
        data["frequency"] = frequency
    try:
        settings = Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Ongeldige configuratie: {exc}") from exc
    # Relatieve paden gelden ten opzichte van de projectmap (ouder van config/).
    root = config_dir.resolve().parent
    for name in Paths.model_fields:
        p = getattr(settings.paths, name)
        if not p.is_absolute():
            setattr(settings.paths, name, root / p)
    return settings


def load_secrets(env_file: Path | None = Path(".env")) -> Secrets:
    if env_file is not None and env_file.exists():
        load_dotenv(env_file, override=False)
    raw = {
        "anthropic_api_key": os.getenv("ANTHROPIC_API_KEY") or None,
        "wp_url": os.getenv("WP_URL") or None,
        "wp_user": os.getenv("WP_USER") or None,
        "wp_app_password": os.getenv("WP_APP_PASSWORD") or None,
    }
    try:
        return Secrets.model_validate(raw)
    except ValidationError as exc:
        # Geen waarden tonen: alleen welke velden fout zijn.
        fields = ", ".join(str(e["loc"][0]).upper() for e in exc.errors())
        raise ConfigError(f"Ongeldige waarde in .env voor: {fields}") from None
