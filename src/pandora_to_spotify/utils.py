from __future__ import annotations

import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import MatchConfidence, MatchResult, PandoraSong, SpotifyCandidate


# ---------------------------------------------------------------------------
# String normalization
# ---------------------------------------------------------------------------

_PAREN_RE = re.compile(r"\(.*?\)")
_BRACKET_RE = re.compile(r"\[.*?\]")
_SUFFIX_RE = re.compile(r"\s*-\s*(single|ep)\s*$", re.IGNORECASE)
_PUNCT_RE = re.compile(r"[^\w\s']", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")

_FEAT_RE = re.compile(
    r"\s*(feat\.?|ft\.?|featuring)\s+.*", re.IGNORECASE
)

# For extracting structured info from titles
_REMIX_PAREN_RE = re.compile(
    r"\(([^)]*(?:remix|mix|edit|vip|flip|bootleg)[^)]*)\)", re.IGNORECASE
)
_REMIX_DASH_RE = re.compile(
    r"\s+-\s+(.+(?:remix|mix|edit|vip|flip|bootleg).*)", re.IGNORECASE
)
_FEAT_TITLE_RE = re.compile(
    r"\s*[\(\[](feat\.?|ft\.?|featuring)\s+[^\)\]]*[\)\]]", re.IGNORECASE
)


def normalize_title(title: str) -> str:
    """Lowercase, strip parenthetical/bracket content, suffixes, punctuation."""
    t = title.lower()
    t = _PAREN_RE.sub("", t)
    t = _BRACKET_RE.sub("", t)
    t = _SUFFIX_RE.sub("", t)
    t = _PUNCT_RE.sub("", t)
    t = _WHITESPACE_RE.sub(" ", t).strip()
    return t


def normalize_artist(artist: str) -> str:
    """Lowercase, strip feat. clauses, punctuation."""
    a = artist.lower()
    a = _FEAT_RE.sub("", a)
    a = _PUNCT_RE.sub("", a)
    a = _WHITESPACE_RE.sub(" ", a).strip()
    return a


def strip_feat_from_title(title: str) -> str:
    """Remove (feat. ...) or [feat. ...] from a title, keeping other parentheticals."""
    return _FEAT_TITLE_RE.sub("", title).strip()


def extract_remix_tag(title: str) -> str | None:
    """Extract remix/mix/edit tag from a title.

    Handles both 'Title (X Remix)' and 'Title - X Remix' formats.
    Returns the remix tag text (e.g. 'Skrillex Remix') or None.
    """
    m = _REMIX_PAREN_RE.search(title)
    if m:
        return m.group(1).strip()
    m = _REMIX_DASH_RE.search(title)
    if m:
        return m.group(1).strip()
    return None


def normalize_title_for_search(title: str) -> str:
    """Aggressively clean a title for use in search queries.

    Strips feat. clauses, parentheticals, brackets, and punctuation.
    More aggressive than normalize_title — designed for query building.
    """
    t = title
    t = _FEAT_TITLE_RE.sub("", t)  # strip (feat. ...) first
    t = t.lower()
    t = _PAREN_RE.sub("", t)
    t = _BRACKET_RE.sub("", t)
    t = _SUFFIX_RE.sub("", t)
    # Also strip " - Remix Name" suffixes for base title search
    t = re.sub(r"\s*-\s+.*(?:remix|mix|edit|vip|flip|bootleg).*", "", t, flags=re.IGNORECASE)
    t = _PUNCT_RE.sub("", t)
    t = _WHITESPACE_RE.sub(" ", t).strip()
    return t


# ---------------------------------------------------------------------------
# JSON serialization
# ---------------------------------------------------------------------------

class _Encoder(json.JSONEncoder):
    def default(self, o: Any) -> Any:
        if isinstance(o, MatchConfidence):
            return o.value
        if isinstance(o, datetime):
            return o.isoformat()
        return super().default(o)


def save_json(data: Any, path: Path) -> None:
    """Serialize to JSON. Handles dataclasses, enums, datetimes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, cls=_Encoder, indent=2, ensure_ascii=False)


def load_json(path: Path) -> Any:
    """Load raw JSON from path."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def pandora_songs_from_json(path: Path) -> list[PandoraSong]:
    """Load a list of PandoraSong from a scrape output file."""
    data = load_json(path)
    return [PandoraSong(**s) for s in data["songs"]]


def match_results_from_json(path: Path) -> list[MatchResult]:
    """Load a list of MatchResult from a match/review output file."""
    data = load_json(path)
    results: list[MatchResult] = []
    for r in data["results"]:
        pandora_song = PandoraSong(**r["pandora_song"])
        best = SpotifyCandidate(**r["best_match"]) if r.get("best_match") else None
        alts = [SpotifyCandidate(**a) for a in r.get("alternatives", [])]
        results.append(MatchResult(
            pandora_song=pandora_song,
            confidence=MatchConfidence(r["confidence"]),
            best_match=best,
            alternatives=alts,
            approved=r.get("approved", False),
            selected_index=r.get("selected_index", 0),
        ))
    return results


def match_results_to_dict(results: list[MatchResult]) -> dict:
    """Convert match results to a JSON-serializable dict."""
    summary = {"high": 0, "medium": 0, "low": 0, "none": 0}
    for r in results:
        summary[r.confidence.value] += 1

    return {
        "matched_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "results": [
            {
                "pandora_song": asdict(r.pandora_song),
                "confidence": r.confidence.value,
                "best_match": asdict(r.best_match) if r.best_match else None,
                "alternatives": [asdict(a) for a in r.alternatives],
                "approved": r.approved,
                "selected_index": r.selected_index,
            }
            for r in results
        ],
    }
