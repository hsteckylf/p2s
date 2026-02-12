from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class MatchConfidence(Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


@dataclass
class PandoraSong:
    title: str
    artist: str
    station: str
    album: str | None = None
    duration_ms: int | None = None
    pandora_url: str | None = None
    artwork_url: str | None = None


@dataclass
class SpotifyCandidate:
    spotify_id: str
    title: str
    artist: str
    album: str
    duration_ms: int
    popularity: int
    uri: str
    score: float = 0.0


@dataclass
class MatchResult:
    pandora_song: PandoraSong
    confidence: MatchConfidence
    best_match: SpotifyCandidate | None = None
    alternatives: list[SpotifyCandidate] = field(default_factory=list)
    approved: bool = False
    selected_index: int = 0  # 0 = best_match, 1+ = index into alternatives
