"""Gedeelde datamodellen."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class FeedItem(BaseModel):
    source: str
    weight: float = 1.0
    title: str
    url: str
    summary: str = ""
    published: datetime


class Cluster(BaseModel):
    """Eén onderwerp, mogelijk door meerdere bronnen gemeld."""

    items: list[FeedItem]
    score: float = 0.0

    @property
    def title(self) -> str:
        return self.items[0].title

    @property
    def sources(self) -> set[str]:
        return {i.source for i in self.items}

    @property
    def urls(self) -> list[str]:
        return [i.url for i in self.items]


# --- Antwoord van Claude -------------------------------------------------


class Bronlink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    naam: str = Field(description="Naam van de bron, bijv. 'Tweakers'")
    url: str = Field(description="Exacte URL uit de invoer")


class Onderwerp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kop: str
    samenvatting: str
    bronlinks: list[Bronlink]
    security: bool = Field(
        False, description="true als het onderwerp hoofdzakelijk over security of cybercrime gaat"
    )


class Samenvatting(BaseModel):
    model_config = ConfigDict(extra="forbid")

    titel: str
    inleiding: str
    onderwerpen: list[Onderwerp]
    tags: list[str]
