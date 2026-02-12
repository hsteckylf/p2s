from __future__ import annotations

from rich.console import Console
from rich.prompt import Confirm, IntPrompt, Prompt
from rich.table import Table

from .models import MatchConfidence, MatchResult

console = Console()


def interactive_review(results: list[MatchResult]) -> list[MatchResult]:
    """Present match results for user review. Returns updated list with approvals."""
    _display_summary(results)

    high = [r for r in results if r.confidence == MatchConfidence.HIGH]
    medium = [r for r in results if r.confidence == MatchConfidence.MEDIUM]
    low = [r for r in results if r.confidence == MatchConfidence.LOW]
    none = [r for r in results if r.confidence == MatchConfidence.NONE]

    if high:
        _review_high_confidence(high)

    if medium or low:
        _review_uncertain(medium + low)

    if none:
        _review_no_matches(none)

    approved_count = sum(1 for r in results if r.approved)
    console.print(
        f"\n[bold green]Review complete:[/bold green] "
        f"{approved_count}/{len(results)} songs approved."
    )

    return results


def _display_summary(results: list[MatchResult]) -> None:
    """Show a summary table of match confidence levels."""
    counts = {"high": 0, "medium": 0, "low": 0, "none": 0}
    for r in results:
        counts[r.confidence.value] += 1

    console.print("\n[bold]== Match Summary ==[/bold]")
    console.print(f"  [green]HIGH confidence:[/green]   {counts['high']} songs")
    console.print(f"  [yellow]MEDIUM confidence:[/yellow] {counts['medium']} songs")
    console.print(f"  [red]LOW confidence:[/red]    {counts['low']} songs")
    console.print(f"  [dim]No match:[/dim]          {counts['none']} songs")
    console.print(f"  [bold]Total:[/bold]             {len(results)} songs\n")


def _review_high_confidence(results: list[MatchResult]) -> None:
    """Review high-confidence matches — show table, allow bulk approve."""
    console.print(f"\n[bold green]--- HIGH CONFIDENCE MATCHES ({len(results)}) ---[/bold green]")

    table = Table(show_lines=True)
    table.add_column("#", style="bold", width=4)
    table.add_column("Pandora", style="cyan", max_width=35)
    table.add_column("Spotify Match", style="green", max_width=35)
    table.add_column("Album", max_width=25)
    table.add_column("Score", justify="right", width=6)

    for i, r in enumerate(results, 1):
        p = r.pandora_song
        s = r.best_match
        pandora_str = f"{p.title}\n[dim]{p.artist}[/dim]"
        if s:
            spotify_str = f"{s.title}\n[dim]{s.artist}[/dim]"
            album_str = s.album
            score_str = f"{s.score:.0f}"
        else:
            spotify_str = "[red]No match[/red]"
            album_str = ""
            score_str = ""
        table.add_row(str(i), pandora_str, spotify_str, album_str, score_str)

    console.print(table)

    choice = Prompt.ask(
        "Auto-approve all high-confidence matches?",
        choices=["y", "n", "review"],
        default="y",
    )

    if choice == "y":
        for r in results:
            r.approved = True
        console.print(f"[green]Approved all {len(results)} high-confidence matches.[/green]")
    elif choice == "review":
        for i, r in enumerate(results, 1):
            _review_single(r, i, len(results))
    # "n" -> leave all as not approved


def _review_uncertain(results: list[MatchResult]) -> None:
    """Review medium/low confidence matches one by one."""
    console.print(
        f"\n[bold yellow]--- UNCERTAIN MATCHES ({len(results)}) ---[/bold yellow]"
    )
    console.print("[dim]Review each match and select the best option.[/dim]\n")

    for i, r in enumerate(results, 1):
        _review_single_with_alternatives(r, i, len(results))


def _review_single(result: MatchResult, index: int, total: int) -> None:
    """Simple approve/reject for a single match."""
    p = result.pandora_song
    s = result.best_match

    if not s:
        return

    console.print(
        f"[dim]({index}/{total})[/dim] "
        f"[cyan]{p.title}[/cyan] by [cyan]{p.artist}[/cyan]"
    )
    console.print(
        f"  -> [green]{s.title}[/green] by {s.artist} "
        f"(Album: {s.album}) [dim]Score: {s.score:.0f}[/dim]"
    )

    approved = Confirm.ask("  Approve?", default=True)
    result.approved = approved


def _review_single_with_alternatives(
    result: MatchResult, index: int, total: int
) -> None:
    """Review a match showing alternatives."""
    p = result.pandora_song

    console.print(
        f"\n[dim]({index}/{total})[/dim] "
        f"Pandora: [cyan]{p.title}[/cyan] by [cyan]{p.artist}[/cyan]"
    )
    if p.album:
        console.print(f"  [dim]Album: {p.album}[/dim]")

    options: list[str] = []

    if result.best_match:
        s = result.best_match
        console.print(
            f"  [bold]\\[1][/bold] [green]{s.title}[/green] by {s.artist} "
            f"(Album: {s.album}) [dim]Score: {s.score:.0f}[/dim]"
        )
        options.append("1")

        for j, alt in enumerate(result.alternatives, 2):
            console.print(
                f"  \\[{j}] {alt.title} by {alt.artist} "
                f"(Album: {alt.album}) [dim]Score: {alt.score:.0f}[/dim]"
            )
            options.append(str(j))

    num_options = [o for o in options if o.isdigit()]
    default = num_options[0] if num_options else "s"

    console.print(
        f"  Enter a number ({'/'.join(num_options)}), "
        f"[bold]s[/bold] to skip, or [bold]u[/bold] for manual Spotify URI"
    )
    choice = _prompt_with_retry("  Choice", default=default)

    if choice == "s":
        result.approved = False
    elif choice == "u":
        _handle_manual_uri(result)
    elif choice.isdigit():
        idx = int(choice)
        if idx == 1:
            result.selected_index = 0
        else:
            result.selected_index = idx - 1  # alternatives are 0-indexed
        result.approved = True
        selected = _get_selected_candidate(result)
        if selected:
            console.print(
                f"  [green]Selected: {selected.title} by {selected.artist}[/green]"
            )


def _review_no_matches(results: list[MatchResult]) -> None:
    """Handle songs with no Spotify match."""
    console.print(f"\n[bold red]--- NO MATCHES ({len(results)}) ---[/bold red]")

    for i, r in enumerate(results, 1):
        p = r.pandora_song
        console.print(
            f"\n  [dim]({i}/{len(results)})[/dim] "
            f"[cyan]{p.title}[/cyan] by [cyan]{p.artist}[/cyan]"
            f" — [red]No Spotify results found[/red]"
        )

        console.print("  Enter Spotify URI/URL, or [bold]s[/bold] to skip")
        choice = _prompt_with_retry("  Choice", default="s")

        if choice == "s":
            continue

        _handle_manual_uri(r, choice)


def _prompt_with_retry(prompt_str: str, default: str = "s") -> str:
    """Prompt the user with one retry on unrecognized input."""
    for attempt in range(2):
        choice = Prompt.ask(prompt_str, default=default).strip().lower()
        if choice:
            return choice
        if attempt == 0:
            console.print("  [yellow]Unrecognized input. Try again.[/yellow]")
    return default


def _handle_manual_uri(result: MatchResult, uri: str | None = None) -> None:
    """Prompt for or process a manual Spotify URI/URL."""
    if uri is None:
        uri = Prompt.ask("  Enter Spotify URI or URL")

    track_id = _extract_spotify_id(uri)
    if track_id:
        from .models import SpotifyCandidate
        result.best_match = SpotifyCandidate(
            spotify_id=track_id,
            title="(manually provided)",
            artist="",
            album="",
            duration_ms=0,
            popularity=0,
            uri=f"spotify:track:{track_id}",
            score=100,
        )
        result.selected_index = 0
        result.approved = True
        console.print(f"  [green]Set to track: {track_id}[/green]")
    else:
        console.print("  [yellow]Doesn't look like a Spotify URI/URL. Try again.[/yellow]")
        uri = Prompt.ask("  Enter Spotify URI or URL (or 's' to skip)")
        if uri.strip().lower() == "s":
            return
        track_id = _extract_spotify_id(uri)
        if track_id:
            from .models import SpotifyCandidate
            result.best_match = SpotifyCandidate(
                spotify_id=track_id,
                title="(manually provided)",
                artist="",
                album="",
                duration_ms=0,
                popularity=0,
                uri=f"spotify:track:{track_id}",
                score=100,
            )
            result.selected_index = 0
            result.approved = True
            console.print(f"  [green]Set to track: {track_id}[/green]")
        else:
            console.print("  [red]Invalid. Skipping.[/red]")


def _extract_spotify_id(uri_or_url: str) -> str | None:
    """Extract a Spotify track ID from a URI or URL."""
    uri_or_url = uri_or_url.strip()

    # spotify:track:1234abcd
    if uri_or_url.startswith("spotify:track:"):
        return uri_or_url.split(":")[-1]

    # https://open.spotify.com/track/1234abcd?si=...
    if "open.spotify.com/track/" in uri_or_url:
        path = uri_or_url.split("/track/")[-1]
        return path.split("?")[0].split("/")[0]

    # Bare ID (22 chars, alphanumeric)
    if len(uri_or_url) == 22 and uri_or_url.isalnum():
        return uri_or_url

    return None


def _get_selected_candidate(result: MatchResult) -> SpotifyCandidate | None:
    """Get the candidate the user selected."""
    if result.selected_index == 0:
        return result.best_match
    alt_idx = result.selected_index - 1
    if 0 <= alt_idx < len(result.alternatives):
        return result.alternatives[alt_idx]
    return result.best_match
