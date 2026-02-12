from __future__ import annotations

import time
from typing import Callable

import spotipy
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from thefuzz import fuzz

from . import config
from .models import MatchConfidence, MatchResult, PandoraSong, SpotifyCandidate
from .utils import (
    extract_remix_tag,
    normalize_artist,
    normalize_title,
    normalize_title_for_search,
    strip_feat_from_title,
)

console = Console()


def match_all_songs(
    songs: list[PandoraSong],
    sp: spotipy.Spotify,
    progress_callback: Callable[[int, int], None] | None = None,
) -> list[MatchResult]:
    """Match a list of Pandora songs against Spotify. Returns MatchResults."""
    results: list[MatchResult] = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        console=console,
    ) as progress:
        task = progress.add_task("Matching songs...", total=len(songs))

        for i, song in enumerate(songs):
            result = match_single_song(song, sp)
            results.append(result)
            progress.advance(task)

            if progress_callback:
                progress_callback(i + 1, len(songs))

    # Print summary
    summary = {"high": 0, "medium": 0, "low": 0, "none": 0}
    for r in results:
        summary[r.confidence.value] += 1

    console.print(f"\n[bold]Match Summary:[/bold]")
    console.print(f"  [green]HIGH:[/green]   {summary['high']}")
    console.print(f"  [yellow]MEDIUM:[/yellow] {summary['medium']}")
    console.print(f"  [red]LOW:[/red]    {summary['low']}")
    console.print(f"  [dim]NONE:[/dim]   {summary['none']}")

    return results


def match_single_song(song: PandoraSong, sp: spotipy.Spotify) -> MatchResult:
    """Search Spotify for a single song, score candidates, return best match."""
    queries = _build_search_queries(song)

    # Aggregate candidates from ALL queries (dedup by spotify_id).
    # Earlier queries are more specific so we try them first, but we don't
    # stop — broader queries may surface the correct remix/version.
    seen_ids: set[str] = set()
    all_tracks: list[dict] = []

    for query in queries:
        results = _rate_limited_search(sp, query)
        if results and results["tracks"]["items"]:
            for track in results["tracks"]["items"]:
                if track["id"] not in seen_ids:
                    seen_ids.add(track["id"])
                    all_tracks.append(track)
            # Once we have a good pool of candidates, stop searching
            if len(all_tracks) >= config.MAX_SEARCH_RESULTS * 2:
                break

    if not all_tracks:
        return MatchResult(
            pandora_song=song,
            confidence=MatchConfidence.NONE,
        )

    # Convert to SpotifyCandidates and score them
    candidates: list[SpotifyCandidate] = []
    for track in all_tracks:
        candidate = SpotifyCandidate(
            spotify_id=track["id"],
            title=track["name"],
            artist=", ".join(a["name"] for a in track["artists"]),
            album=track["album"]["name"],
            duration_ms=track["duration_ms"],
            popularity=track["popularity"],
            uri=track["uri"],
        )
        candidate.score = _score_candidate(candidate, song)
        candidates.append(candidate)

    # Sort by score descending
    candidates.sort(key=lambda c: c.score, reverse=True)

    # Filter out candidates with very low artist match (likely wrong artist)
    candidates = [c for c in candidates if c.score > 0]

    if not candidates:
        return MatchResult(
            pandora_song=song,
            confidence=MatchConfidence.NONE,
        )

    best = candidates[0]
    alternatives = candidates[1:5]  # up to 4 alternatives

    # Determine confidence
    if best.score >= config.HIGH_CONFIDENCE_SCORE:
        confidence = MatchConfidence.HIGH
    elif best.score >= config.MEDIUM_CONFIDENCE_SCORE:
        confidence = MatchConfidence.MEDIUM
    else:
        confidence = MatchConfidence.LOW

    return MatchResult(
        pandora_song=song,
        confidence=confidence,
        best_match=best,
        alternatives=alternatives,
    )


def _build_search_queries(song: PandoraSong) -> list[str]:
    """Build multiple search queries from most specific to broadest.

    Spotify's field filters (artist:, track:) are strict and break on
    special characters like &, parentheses, feat., etc. We try several
    strategies to maximize the chance of finding the song.
    """
    title = song.title
    artist = song.artist

    # Clean versions for filtered queries — strip problematic characters
    clean_title = normalize_title(title)
    clean_artist = normalize_artist(artist)

    # Aggressively cleaned title: strips feat., remix tags, all parens
    search_title = normalize_title_for_search(title)

    # Title with feat. stripped but remix info kept
    title_no_feat = strip_feat_from_title(title)

    queries = []
    seen = set()

    def _add(q: str) -> None:
        q_lower = q.strip().lower()
        if q_lower and q_lower not in seen:
            seen.add(q_lower)
            queries.append(q.strip())

    # 1. Field-filtered query with clean names
    if clean_artist and clean_title:
        _add(f'artist:"{clean_artist}" track:"{clean_title}"')

    # 2. Title with feat. stripped (keeps remix info) + clean artist
    if title_no_feat.lower() != title.lower():
        _add(f"{clean_artist} {normalize_title(title_no_feat)}")

    # 3. Simple combined query (no field filters)
    _add(f"{artist} {title}")

    # 4. Cleaned combined query
    _add(f"{clean_artist} {clean_title}")

    # 5. Aggressively cleaned (base title only, no feat/remix/parens)
    if search_title != clean_title:
        _add(f"{clean_artist} {search_title}")

    # 6. First artist only (for "Excision & Space Laces", "X feat. Y")
    if "&" in artist or "feat" in artist.lower() or "," in artist:
        first_artist = artist.split("&")[0].split(",")[0].split(" feat")[0].strip()
        _add(f"{first_artist} {title_no_feat}")
        _add(f"{first_artist} {search_title}")

    return queries


def _score_candidate(candidate: SpotifyCandidate, pandora: PandoraSong) -> float:
    """Score a Spotify candidate against a Pandora song (0-100)."""
    score = 0.0

    norm_p_artist = normalize_artist(pandora.artist)
    norm_s_artist = normalize_artist(candidate.artist)
    norm_p_title = normalize_title(pandora.title)
    norm_s_title = normalize_title(candidate.title)

    # --- Artist match (30 pts) ---
    # Also check if the artist appears as a secondary artist / featured
    artist_ratio = fuzz.token_sort_ratio(norm_p_artist, norm_s_artist)
    if artist_ratio < 70:
        # Check if the primary Pandora artist is a substring match
        # (handles "Skrillex" matching "Skrillex, Foreign Beggars, Bare Noize")
        p_first = normalize_artist(
            pandora.artist.split("&")[0].split(",")[0].split(" feat")[0].strip()
        )
        if p_first and p_first in norm_s_artist:
            artist_ratio = 75  # partial credit
        else:
            return 0.0
    score += (artist_ratio / 100) * 30

    # --- Title match (30 pts) ---
    # Compare base titles (without remix/feat tags)
    base_title_ratio = fuzz.token_sort_ratio(norm_p_title, norm_s_title)

    # Remix-aware scoring: if both have remix tags, compare them separately
    p_remix = extract_remix_tag(pandora.title)
    s_remix = extract_remix_tag(candidate.title)

    if p_remix and s_remix:
        # Both are remixes — score base title + remix name match
        remix_ratio = fuzz.token_sort_ratio(p_remix.lower(), s_remix.lower())
        # Blend: 60% base title, 40% remix name
        title_ratio = base_title_ratio * 0.6 + remix_ratio * 0.4
    elif p_remix and not s_remix:
        # Pandora is a remix but Spotify is the original — penalize
        title_ratio = base_title_ratio * 0.5
    elif not p_remix and s_remix:
        # Spotify is a remix but Pandora is not — penalize
        title_ratio = base_title_ratio * 0.5
    else:
        title_ratio = base_title_ratio

    score += (title_ratio / 100) * 30

    # --- Album match (15 pts) ---
    if pandora.album:
        norm_p_album = normalize_title(pandora.album)
        norm_s_album = normalize_title(candidate.album)
        album_ratio = fuzz.ratio(norm_p_album, norm_s_album)
        score += (album_ratio / 100) * 15
    else:
        score += 8  # neutral score when album unknown

    # --- Duration match (10 pts) ---
    if pandora.duration_ms is not None:
        diff = abs(candidate.duration_ms - pandora.duration_ms)
        if diff <= config.DURATION_TOLERANCE_MS:
            score += 10
        elif diff <= 15000:
            # Linear decay from 10 to 0 between 3s and 15s difference
            score += 10 * (1 - (diff - config.DURATION_TOLERANCE_MS) / 12000)
    else:
        score += 5  # neutral score when duration unknown

    # --- Negative keyword check (10 pts) ---
    if _has_negative_keyword_mismatch(pandora.title, candidate.title):
        score += 0
    else:
        score += 10

    # --- Popularity tiebreaker (5 pts) ---
    score += (candidate.popularity / 100) * 5

    return round(score, 1)


def _has_negative_keyword_mismatch(pandora_title: str, spotify_title: str) -> bool:
    """Return True if Spotify title contains a keyword not in the Pandora title."""
    p_lower = pandora_title.lower()
    s_lower = spotify_title.lower()

    for keyword in config.NEGATIVE_KEYWORDS:
        in_spotify = keyword in s_lower
        in_pandora = keyword in p_lower
        # Mismatch: keyword in one but not the other
        if in_spotify != in_pandora:
            return True

    return False


def _rate_limited_search(
    sp: spotipy.Spotify, query: str, retries: int = 3
) -> dict | None:
    """Execute a Spotify search with rate limiting and retry logic."""
    for attempt in range(retries):
        try:
            time.sleep(config.RATE_LIMIT_DELAY)
            return sp.search(q=query, type="track", limit=config.MAX_SEARCH_RESULTS)
        except spotipy.SpotifyException as e:
            if e.http_status == 429:
                retry_after = 5
                if hasattr(e, "headers") and e.headers:
                    retry_after = int(e.headers.get("Retry-After", 5))
                console.print(
                    f"[yellow]Rate limited. Waiting {retry_after + 1}s...[/yellow]"
                )
                time.sleep(retry_after + 1)
            else:
                raise
    console.print(f"[red]Failed after {retries} retries for:[/red] {query}")
    return None
