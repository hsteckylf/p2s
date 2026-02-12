from __future__ import annotations

import re

import spotipy
from rich.console import Console

from .models import MatchResult

console = Console()


def create_playlist(
    sp: spotipy.Spotify,
    results: list[MatchResult],
    playlist_name: str,
    description: str = "",
    public: bool = False,
) -> str:
    """Create a Spotify playlist from approved match results. Returns playlist URL."""
    uris = _get_approved_uris(results)

    if not uris:
        console.print("[red]No approved songs to add.[/red]")
        raise SystemExit(1)

    # Get current user
    user = sp.current_user()
    user_id = user["id"]

    # Create the playlist
    if not description:
        description = f"Imported from Pandora ({len(uris)} songs)"

    playlist = sp.user_playlist_create(
        user_id,
        playlist_name,
        public=public,
        description=description,
    )
    playlist_id = playlist["id"]
    playlist_url = playlist["external_urls"]["spotify"]

    console.print(f"[green]Created playlist:[/green] {playlist_name}")

    _add_tracks(sp, playlist_id, uris)

    console.print(
        f"\n[bold green]Done![/bold green] "
        f"{len(uris)} songs added to playlist."
        f"\n[link={playlist_url}]{playlist_url}[/link]"
    )

    return playlist_url


def add_to_playlist(
    sp: spotipy.Spotify,
    results: list[MatchResult],
    playlist_id: str,
    skip_duplicates: bool = True,
) -> str:
    """Add approved match results to an existing Spotify playlist. Returns playlist URL."""
    uris = _get_approved_uris(results)

    if not uris:
        console.print("[red]No approved songs to add.[/red]")
        raise SystemExit(1)

    # Verify playlist exists and get its info
    playlist = sp.playlist(playlist_id, fields="name,external_urls,tracks.total")
    playlist_name = playlist["name"]
    playlist_url = playlist["external_urls"]["spotify"]

    console.print(
        f"[green]Adding to existing playlist:[/green] {playlist_name} "
        f"({playlist['tracks']['total']} existing tracks)"
    )

    if skip_duplicates:
        existing_uris = _get_existing_track_uris(sp, playlist_id)
        before = len(uris)
        uris = [u for u in uris if u not in existing_uris]
        skipped = before - len(uris)
        if skipped:
            console.print(f"  [dim]Skipping {skipped} tracks already in playlist.[/dim]")

    if not uris:
        console.print("[yellow]All songs are already in the playlist.[/yellow]")
        return playlist_url

    _add_tracks(sp, playlist_id, uris)

    console.print(
        f"\n[bold green]Done![/bold green] "
        f"{len(uris)} songs added to playlist."
        f"\n[link={playlist_url}]{playlist_url}[/link]"
    )

    return playlist_url


def extract_playlist_id(url_or_id: str) -> str | None:
    """Extract a Spotify playlist ID from a URL, URI, or bare ID."""
    url_or_id = url_or_id.strip()

    # spotify:playlist:abc123
    if url_or_id.startswith("spotify:playlist:"):
        return url_or_id.split(":")[-1]

    # https://open.spotify.com/playlist/abc123?si=...
    if "open.spotify.com/playlist/" in url_or_id:
        path = url_or_id.split("/playlist/")[-1]
        return path.split("?")[0].split("/")[0]

    # Bare ID (22 chars, alphanumeric)
    if re.match(r"^[A-Za-z0-9]{22}$", url_or_id):
        return url_or_id

    return None


def _add_tracks(sp: spotipy.Spotify, playlist_id: str, uris: list[str]) -> None:
    """Add tracks in batches of 100."""
    for i in range(0, len(uris), 100):
        batch = uris[i : i + 100]
        sp.playlist_add_items(playlist_id, batch)
        console.print(f"  Added tracks {i + 1}-{min(i + 100, len(uris))}")


def _get_existing_track_uris(sp: spotipy.Spotify, playlist_id: str) -> set[str]:
    """Fetch all track URIs currently in a playlist."""
    uris: set[str] = set()
    offset = 0
    while True:
        page = sp.playlist_items(
            playlist_id, fields="items.track.uri,next", limit=100, offset=offset
        )
        for item in page["items"]:
            if item["track"] and item["track"]["uri"]:
                uris.add(item["track"]["uri"])
        if not page.get("next"):
            break
        offset += 100
    return uris


def _get_approved_uris(results: list[MatchResult]) -> list[str]:
    """Extract Spotify URIs from approved results, respecting selected_index."""
    uris: list[str] = []
    for r in results:
        if not r.approved:
            continue

        if r.selected_index == 0 and r.best_match:
            uris.append(r.best_match.uri)
        elif r.selected_index > 0:
            alt_idx = r.selected_index - 1
            if 0 <= alt_idx < len(r.alternatives):
                uris.append(r.alternatives[alt_idx].uri)
            elif r.best_match:
                uris.append(r.best_match.uri)

    return uris
