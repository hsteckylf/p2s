from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from playwright.async_api import Page, async_playwright
from rich.console import Console
from rich.prompt import Confirm

from . import config
from .models import PandoraSong
from .utils import save_json

console = Console()

# Browser profile persists between runs so you stay logged in
BROWSER_PROFILE_DIR = config.DATA_DIR / "browser_profile"


async def scrape_pandora_thumbs(
    station_url: str, output_path: Path
) -> list[PandoraSong]:
    """Launch browser, wait for login, scrape thumbed-up songs, save JSON.

    Args:
        station_url: URL like https://www.pandora.com/station/thumbed-up/135199250433705575
        output_path: Where to save the JSON output.
    """
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(BROWSER_PROFILE_DIR),
            headless=False,
            viewport={"width": 1280, "height": 900},
            args=[
                "--disable-blink-features=AutomationControlled",
            ],
            ignore_default_args=["--enable-automation"],
        )
        page = context.pages[0] if context.pages else await context.new_page()

        await page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        """)

        # Navigate to the station thumbs page directly
        await page.goto(station_url)
        console.print(
            "\n[bold cyan]A browser window has opened.[/bold cyan]\n"
            "If you're not already logged in, please log in to Pandora now.\n"
        )

        # Wait for the user to confirm the page is loaded and they're logged in
        await _wait_for_ready()

        console.print("[cyan]Scrolling and collecting songs...[/cyan]")

        # Extract station name from page if possible
        station_name = await _get_station_name(page, station_url)

        # Scroll and collect all songs
        all_songs = await _scroll_and_collect(page, station_name)
        console.print(f"\n[green]Scraped {len(all_songs)} songs.[/green]")

        if not all_songs:
            console.print(
                "[red]No songs found.[/red] The page structure may have changed.\n"
                "Try inspecting the page in the browser's DevTools (F12) to check\n"
                "what CSS classes or data attributes the song elements use."
            )
            # Dump page HTML snippet for debugging
            await _dump_debug_html(page, config.TEMP_DIR / "debug_page.html")
            await context.close()
            return []

        # Save to JSON
        data = {
            "station": station_name,
            "station_url": station_url,
            "scraped_at": datetime.now(timezone.utc).isoformat(),
            "total_songs": len(all_songs),
            "songs": [asdict(s) for s in all_songs],
        }
        save_json(data, output_path)
        console.print(f"[green]Saved to:[/green] {output_path}")

        await context.close()
        return all_songs


async def _wait_for_ready() -> None:
    """Wait for the user to confirm the thumbs page is loaded.

    Instead of trying to auto-detect login state (fragile), we let the user
    tell us when the page is showing the song list. This avoids racing with
    the browser and handles any login/captcha/2FA scenarios.
    """
    console.print(
        "[yellow]Once you can see the list of thumbed-up songs in the browser,[/yellow]"
    )
    # Run the prompt in a thread so asyncio isn't blocked and the browser stays responsive.
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(
        None,
        lambda: Confirm.ask(
            "[yellow]press Enter here to start scraping[/yellow]",
            default=True,
        ),
    )


async def _get_station_name(page: Page, url: str) -> str:
    """Try to extract the station name from the page title or heading."""
    try:
        # Try the page <title> — usually "Station Name | Pandora"
        title = await page.title()
        if title and "|" in title:
            name = title.split("|")[0].strip()
            if name:
                return name

        # Try to get just the station name heading (not the stats container)
        name = await page.evaluate("""
            () => {
                // Look for the station name in the backstage header
                const el = document.querySelector(
                    '[class*="BackstageHeader"] h1, ' +
                    '[class*="StationHeader"] h1, ' +
                    '[class*="StationName"]'
                );
                if (el) {
                    // Get just the first text node, not child elements
                    for (const node of el.childNodes) {
                        if (node.nodeType === Node.TEXT_NODE && node.textContent.trim()) {
                            return node.textContent.trim();
                        }
                    }
                    return el.firstChild?.textContent?.trim() || null;
                }
                return null;
            }
        """)
        if name:
            return name
    except Exception:
        pass

    # Fallback: use the station ID from URL
    station_id = url.rstrip("/").split("/")[-1]
    return f"Station {station_id}"


async def _scroll_and_collect(
    page: Page, station_name: str
) -> list[PandoraSong]:
    """Scroll the thumbs page top-to-bottom, collecting songs as they enter the DOM.

    Pandora uses virtual scrolling — only items near the viewport exist in the DOM.
    We must scroll incrementally to force all items to render.
    """
    songs: list[PandoraSong] = []
    seen: set[tuple[str, str]] = set()  # (title, artist) dedup
    stale_count = 0
    max_stale = 8  # more tolerance since virtual scroll can have gaps

    # Scroll to top first — the user may have scrolled down before confirming
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)

    while stale_count < max_stale:
        prev_count = len(songs)

        new_songs = await _extract_visible_songs(page, station_name)
        for song in new_songs:
            key = (song.title.lower(), song.artist.lower())
            if key not in seen:
                seen.add(key)
                songs.append(song)

        if len(songs) > prev_count:
            stale_count = 0
            console.print(
                f"  [dim]Collected {len(songs)} songs so far...[/dim]",
                end="\r",
            )
        else:
            stale_count += 1

        # Scroll down by a smaller increment to catch all virtual items
        await page.evaluate("window.scrollBy(0, 400)")
        await page.wait_for_timeout(400)

    console.print()  # clear the \r line
    return songs


async def _extract_visible_songs(
    page: Page, station_name: str
) -> list[PandoraSong]:
    """Extract song data from currently visible DOM elements via JS."""
    song_data = await page.evaluate("""
        () => {
            const songs = [];

            // Pandora's actual DOM structure (as of Feb 2026):
            //   .RowItem  (container per song)
            //     .RowItemCenterColumn__mainText > a.RowItemText  (title link)
            //     .RowItemCenterColumn__secondText  (artist)
            //     .RowItemCenterColumn__thirdText   (duration like "4:43")
            //     .RowItemImage img                  (artwork)

            const containers = document.querySelectorAll(
                '[class*="RowItem"]:not([class*="RowItemText"]):not([class*="RowItemImage"]):not([class*="RowItemCenter"]):not([class*="RowItemLeft"]):not([class*="RowItemRight"]):not([class*="RowItemPlay"]):not([class*="RowItemEllipsis"]):not([class*="RowItemBadge"])'
            );

            for (const el of containers) {
                const titleEl = el.querySelector(
                    '[class*="RowItemCenterColumn__mainText"] a.RowItemText, ' +
                    '[class*="RowItemCenterColumn__mainText"] a'
                );
                const artistEl = el.querySelector(
                    '[class*="RowItemCenterColumn__secondText"]'
                );
                const durationEl = el.querySelector(
                    '[class*="RowItemCenterColumn__thirdText"]'
                );
                const imgEl = el.querySelector(
                    '[class*="RowItemImage"] img, img'
                );

                if (titleEl && artistEl) {
                    const title = titleEl.textContent?.trim() || '';
                    const artist = artistEl.textContent?.trim() || '';
                    const duration = durationEl?.textContent?.trim() || null;
                    const artwork = imgEl?.src || null;
                    const url = titleEl.href || null;

                    if (title && artist) {
                        songs.push({title, artist, duration, artwork_url: artwork, pandora_url: url});
                    }
                }
            }

            return songs;
        }
    """)

    songs: list[PandoraSong] = []
    for d in song_data:
        duration_ms = _parse_duration(d.get("duration"))
        songs.append(PandoraSong(
            title=d["title"],
            artist=d["artist"],
            station=station_name,
            duration_ms=duration_ms,
            artwork_url=d.get("artwork_url"),
            pandora_url=d.get("pandora_url"),
        ))

    return songs


def _parse_duration(duration_str: str | None) -> int | None:
    """Parse a duration string like '4:43' into milliseconds."""
    if not duration_str:
        return None
    parts = duration_str.strip().split(":")
    try:
        if len(parts) == 2:
            minutes, seconds = int(parts[0]), int(parts[1])
            return (minutes * 60 + seconds) * 1000
        elif len(parts) == 3:
            hours, minutes, seconds = int(parts[0]), int(parts[1]), int(parts[2])
            return (hours * 3600 + minutes * 60 + seconds) * 1000
    except ValueError:
        pass
    return None


async def _dump_debug_html(page: Page, path: Path) -> None:
    """Save the page's outer HTML for debugging selector issues."""
    try:
        html = await page.content()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        console.print(f"[dim]Debug HTML saved to: {path}[/dim]")
    except Exception:
        pass


def run_scraper(station_url: str, output_path: Path) -> list[PandoraSong]:
    """Sync wrapper to run the async scraper."""
    return asyncio.run(scrape_pandora_thumbs(station_url, output_path))
