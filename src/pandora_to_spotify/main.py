from __future__ import annotations

from pathlib import Path

import click
import spotipy
from rich.console import Console
from spotipy.cache_handler import CacheFileHandler
from spotipy.oauth2 import SpotifyPKCE

from . import config
from .utils import (
    match_results_from_json,
    match_results_to_dict,
    pandora_songs_from_json,
    save_json,
)

console = Console()


def get_spotify_client() -> spotipy.Spotify:
    """Create an authenticated Spotify client using PKCE flow."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)

    if not config.SPOTIFY_CLIENT_ID:
        console.print(
            "[red]SPOTIFY_CLIENT_ID not set.[/red]\n"
            "Create a Spotify app at https://developer.spotify.com/dashboard\n"
            "and set SPOTIFY_CLIENT_ID in your .env file.\n"
            "See .env.example for details."
        )
        raise SystemExit(1)

    cache_handler = CacheFileHandler(cache_path=str(config.SPOTIFY_CACHE))
    auth_manager = SpotifyPKCE(
        client_id=config.SPOTIFY_CLIENT_ID,
        redirect_uri=config.SPOTIFY_REDIRECT_URI,
        scope=config.SPOTIFY_SCOPES,
        cache_handler=cache_handler,
        open_browser=False,
    )

    console.print(
        "\n[bold cyan]Spotify authorization required.[/bold cyan]\n"
        "Open the following URL in your browser, authorize the app,\n"
        "then paste the URL you were redirected to back here.\n"
    )

    return spotipy.Spotify(auth_manager=auth_manager)


@click.group()
def cli():
    """Transfer thumbed-up Pandora songs to Spotify playlists."""
    pass


@cli.command()
@click.argument("url")
@click.option(
    "--output", "-o",
    default=str(config.SCRAPE_OUTPUT),
    help="Output JSON path for scraped songs.",
)
def scrape(url: str, output: str):
    """Scrape thumbed-up songs from a Pandora station.

    URL is the station's thumbed-up page, e.g.:
    https://www.pandora.com/station/thumbed-up/135199250433705575
    """
    from .pandora_scraper import run_scraper

    output_path = Path(output)
    songs = run_scraper(url, output_path)

    if songs:
        console.print(f"\n[bold green]Scraping complete.[/bold green] {len(songs)} songs saved.")
    else:
        console.print("[red]No songs were scraped.[/red]")
        raise SystemExit(1)


@cli.command()
@click.option(
    "--input", "-i", "input_path",
    default=str(config.SCRAPE_OUTPUT),
    help="Input JSON path (from scrape step).",
)
@click.option(
    "--output", "-o",
    default=str(config.MATCH_OUTPUT),
    help="Output JSON path for match results.",
)
def match(input_path: str, output: str):
    """Match scraped Pandora songs against the Spotify catalog."""
    from .spotify_matcher import match_all_songs

    in_path = Path(input_path)
    out_path = Path(output)

    if not in_path.exists():
        console.print(f"[red]Input file not found:[/red] {in_path}")
        console.print("Run [bold]p2s scrape[/bold] first.")
        raise SystemExit(1)

    songs = pandora_songs_from_json(in_path)
    console.print(f"Loaded {len(songs)} songs from {in_path}")

    sp = get_spotify_client()
    results = match_all_songs(songs, sp)

    data = match_results_to_dict(results)
    save_json(data, out_path)
    console.print(f"\n[green]Match results saved to:[/green] {out_path}")


@cli.command()
@click.option(
    "--input", "-i", "input_path",
    default=str(config.MATCH_OUTPUT),
    help="Input JSON path (from match step).",
)
@click.option(
    "--output", "-o",
    default=str(config.REVIEW_OUTPUT),
    help="Output JSON path for reviewed matches.",
)
@click.option(
    "--auto", is_flag=True,
    help="Auto-approve high-confidence matches, skip others.",
)
def review(input_path: str, output: str, auto: bool):
    """Review and approve/reject match results interactively."""
    from .models import MatchConfidence
    from .review import interactive_review

    in_path = Path(input_path)
    out_path = Path(output)

    if not in_path.exists():
        console.print(f"[red]Input file not found:[/red] {in_path}")
        console.print("Run [bold]p2s match[/bold] first.")
        raise SystemExit(1)

    results = match_results_from_json(in_path)
    console.print(f"Loaded {len(results)} match results from {in_path}")

    if auto:
        for r in results:
            if r.confidence == MatchConfidence.HIGH:
                r.approved = True
        approved = sum(1 for r in results if r.approved)
        console.print(
            f"[green]Auto-approved {approved} high-confidence matches.[/green]"
        )
    else:
        results = interactive_review(results)

    data = match_results_to_dict(results)
    save_json(data, out_path)
    console.print(f"\n[green]Reviewed matches saved to:[/green] {out_path}")


@cli.command("import")
@click.option(
    "--input", "-i", "input_path",
    default=str(config.REVIEW_OUTPUT),
    help="Input JSON path (from review step).",
)
@click.option(
    "--name", "-n",
    default=None,
    help="Name for a new Spotify playlist.",
)
@click.option(
    "--add-to",
    default=None,
    help="Add to an existing playlist (URL, URI, or ID).",
)
@click.option(
    "--public/--private",
    default=False,
    help="Make the playlist public or private.",
)
@click.option(
    "--description", "-d",
    default="",
    help="Playlist description.",
)
def import_cmd(input_path: str, name: str | None, add_to: str | None, public: bool, description: str):
    """Import approved matches into a Spotify playlist (new or existing)."""
    from .spotify_playlist import add_to_playlist, create_playlist, extract_playlist_id

    in_path = Path(input_path)

    if not in_path.exists():
        console.print(f"[red]Input file not found:[/red] {in_path}")
        console.print("Run [bold]p2s review[/bold] first.")
        raise SystemExit(1)

    results = match_results_from_json(in_path)
    approved = sum(1 for r in results if r.approved)

    if approved == 0:
        console.print("[red]No approved matches found.[/red] Run [bold]p2s review[/bold] first.")
        raise SystemExit(1)

    if not name and not add_to:
        console.print("[red]Provide --name for a new playlist or --add-to for an existing one.[/red]")
        raise SystemExit(1)

    sp = get_spotify_client()

    if add_to:
        playlist_id = extract_playlist_id(add_to)
        if not playlist_id:
            console.print(f"[red]Could not parse playlist ID from:[/red] {add_to}")
            raise SystemExit(1)
        console.print(f"Adding {approved} approved songs to existing playlist...")
        add_to_playlist(sp, results, playlist_id)
    else:
        console.print(f"Creating playlist with {approved} approved songs...")
        create_playlist(sp, results, name, description=description, public=public)


@cli.command()
@click.argument("url")
@click.option(
    "--name", "-n",
    default=None,
    help="Name for a new Spotify playlist.",
)
@click.option(
    "--add-to",
    default=None,
    help="Add to an existing playlist (URL, URI, or ID).",
)
def run(url: str, name: str | None, add_to: str | None):
    """Run the full pipeline: scrape -> match -> review -> import.

    URL is the station's thumbed-up page, e.g.:
    https://www.pandora.com/station/thumbed-up/135199250433705575
    """
    from .pandora_scraper import run_scraper
    from .review import interactive_review
    from .spotify_matcher import match_all_songs
    from .spotify_playlist import add_to_playlist, create_playlist, extract_playlist_id

    if not name and not add_to:
        console.print("[red]Provide --name for a new playlist or --add-to for an existing one.[/red]")
        raise SystemExit(1)

    if add_to:
        playlist_id = extract_playlist_id(add_to)
        if not playlist_id:
            console.print(f"[red]Could not parse playlist ID from:[/red] {add_to}")
            raise SystemExit(1)

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Step 1: Scrape
    console.print("\n[bold]== Step 1: Scrape Pandora ==[/bold]")
    songs = run_scraper(url, config.SCRAPE_OUTPUT)
    if not songs:
        console.print("[red]No songs scraped. Aborting.[/red]")
        raise SystemExit(1)

    # Step 2: Match
    console.print("\n[bold]== Step 2: Match on Spotify ==[/bold]")
    sp = get_spotify_client()
    results = match_all_songs(songs, sp)

    # Save intermediate results
    save_json(match_results_to_dict(results), config.MATCH_OUTPUT)

    # Step 3: Review
    console.print("\n[bold]== Step 3: Review Matches ==[/bold]")
    results = interactive_review(results)

    # Save reviewed results
    save_json(match_results_to_dict(results), config.REVIEW_OUTPUT)

    # Step 4: Import
    approved = sum(1 for r in results if r.approved)
    if approved == 0:
        console.print("[yellow]No songs approved. Skipping playlist creation.[/yellow]")
        return

    console.print(f"\n[bold]== Step 4: Import to Spotify ==[/bold]")
    if add_to:
        add_to_playlist(sp, results, playlist_id)
    else:
        create_playlist(sp, results, name)


if __name__ == "__main__":
    cli()
