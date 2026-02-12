# Pandora to Spotify

A local CLI tool that transfers your thumbed-up songs from Pandora stations into Spotify playlists. No third-party services, no cloud — everything runs on your machine.

## Why?

There's no official way to export your Pandora library, and the hosted transfer services either don't work (Pandora killed their public API) or require handing your credentials to a stranger's server. This tool uses browser automation so you log into Pandora yourself, and talks to Spotify through their official API.

## How It Works

The tool runs as a 4-step pipeline. Each step produces a JSON file, so you can pause, inspect, or re-run any step without starting over.

```
Scrape (Pandora) → Match (Spotify search) → Review (you approve) → Import (playlist)
```

1. **Scrape** — Opens a real browser window pointed at your station's thumbs-up page. You log into Pandora normally. The tool scrolls through the page and collects every song.
2. **Match** — Searches Spotify for each song using a multi-signal scoring algorithm that compares artist, title, album, duration, and filters out covers/acoustic/live/remix versions that don't match the original. Remix-aware scoring handles cases where Pandora and Spotify format remix names differently.
3. **Review** — Shows you every match in an interactive terminal UI. High-confidence matches can be bulk-approved. Uncertain matches are presented one-by-one with alternatives to choose from. Songs with no match can be resolved with a manual Spotify link.
4. **Import** — Builds the Spotify playlist from your approved songs, or adds them to an existing playlist.

## Setup

### Prerequisites

- Python 3.10+
- A Spotify account
- A Pandora account

### 1. Install the tool

```bash
cd pandora-to-spotify
python3 -m venv .venv
source .venv/bin/activate    # run this each time you open a new terminal
pip install -e .
playwright install chromium
sudo .venv/bin/playwright install-deps chromium   # installs system libraries needed by Chromium
```

> **WSL users:** The `install-deps` step is required — WSL doesn't ship Chromium's shared libraries by default. Use the full venv path (`sudo .venv/bin/playwright`) since `sudo` doesn't inherit your venv's PATH.

### 2. Create a Spotify Developer App

1. Go to https://developer.spotify.com/dashboard
2. Click **Create App**
3. Set the **Redirect URI** to `http://127.0.0.1:8080`
4. Copy the **Client ID** (you don't need the client secret)

### 3. Configure your environment

```bash
cp .env.example .env
```

Edit `.env` and paste your Client ID:

```
SPOTIFY_CLIENT_ID=your_client_id_here
```

## Usage

### Full pipeline (recommended)

```bash
p2s run https://www.pandora.com/station/thumbed-up/YOUR_STATION_ID --name "My Playlist Name"
```

This runs all four steps in sequence. You'll be prompted to log into Pandora, review matches, and then the playlist is created.

### Step by step

Run each step individually if you want more control:

```bash
# Step 1: Scrape your Pandora thumbs (pass the station's thumbed-up URL)
p2s scrape https://www.pandora.com/station/thumbed-up/YOUR_STATION_ID

# Step 2: Match against Spotify
p2s match

# Step 3: Review matches interactively
p2s review

# Step 4: Import to a new Spotify playlist
p2s import --name "My Playlist Name"
```

### Merging multiple stations

You can import songs from multiple Pandora stations into the same Spotify playlist:

```bash
# Station 1 — create a new playlist
p2s scrape https://www.pandora.com/station/thumbed-up/STATION_1_ID
p2s match
p2s review
p2s import --name "Combined Playlist"

# Station 2 — add to the existing playlist
p2s scrape https://www.pandora.com/station/thumbed-up/STATION_2_ID
p2s match
p2s review
p2s import --add-to https://open.spotify.com/playlist/abc123...
```

The `--add-to` option accepts a Spotify playlist URL, URI, or ID. Duplicate tracks are automatically skipped.

### Options

```bash
# Auto-approve high-confidence matches (skip interactive review)
p2s review --auto

# Make the playlist public
p2s import --name "My Playlist" --public

# Add to an existing playlist by URL, URI, or ID
p2s import --add-to https://open.spotify.com/playlist/abc123

# Custom file paths
p2s scrape https://pandora.com/station/thumbed-up/ID --output ./my_songs.json
p2s match --input ./my_songs.json --output ./my_matches.json
```

### Spotify auth in WSL

When running in WSL, the Spotify authorization flow can't auto-open a browser. Instead:

1. A URL will be printed in the terminal — copy it and open it in your Windows browser
2. Authorize the app in Spotify
3. You'll be redirected to `http://127.0.0.1:8080` which will show "connection refused" — this is expected
4. Copy the full URL from your browser's address bar and paste it back into the terminal

Your auth token is cached, so you only need to do this once.

### Intermediate files

All intermediate JSON files are saved to `.temp/` in the project directory:

| File | Contents |
|------|----------|
| `.temp/pandora_songs.json` | Scraped songs from Pandora |
| `.temp/match_results.json` | Spotify search results with confidence scores |
| `.temp/reviewed_matches.json` | Your approved/rejected matches |

You can edit these files manually between steps if needed. The browser profile (for persistent Pandora login) is stored in `~/.pandora-to-spotify/`.

## Matching Algorithm

Each Spotify search result is scored on a 100-point scale:

| Signal | Points | Purpose |
|--------|--------|---------|
| Artist name | 30 | Fuzzy match — must score above 70% or the candidate is discarded entirely. Falls back to substring matching for multi-artist tracks. |
| Track title | 30 | Fuzzy match with normalization. Remix-aware: when both titles contain a remix tag, the base title and remix name are scored separately (60/40 blend). |
| Album name | 15 | Fuzzy match against Pandora's album info when available |
| Duration | 10 | Within 3 seconds = full points, linear decay out to 15 seconds |
| Keyword filter | 10 | Penalizes results containing "acoustic", "live", "remix", "cover", etc. when the original doesn't (and vice versa) |
| Popularity | 5 | Tiebreaker — original releases tend to have higher play counts |

The search uses multiple query strategies per song — from precise field-filtered queries to broader free-text searches — and aggregates unique candidates across all queries before scoring. This handles songs with complex titles (feat. clauses, remix tags, special characters) that might not match with a single query.

Confidence levels based on score:
- **HIGH** (≥80): Almost certainly the right track
- **MEDIUM** (≥55): Likely correct but worth a look
- **LOW** (<55): Uncertain — review recommended
- **NONE**: No Spotify results found

## Architecture

```
src/pandora_to_spotify/
├── main.py              CLI entry point — click commands: scrape, match, review, import, run
├── models.py            Data structures — PandoraSong, SpotifyCandidate, MatchResult
├── config.py            Settings — file paths, API config, matching thresholds
├── utils.py             Shared helpers — string normalization, remix/feat extraction, JSON serialization
├── pandora_scraper.py   Browser automation — Playwright, scroll-and-collect
├── spotify_matcher.py   Search and scoring — multi-query, remix-aware matching, rate limiting
├── review.py            Interactive review — Rich tables, approve/reject/swap/manual URI entry
└── spotify_playlist.py  Playlist creation and merging — batch track insertion via Spotify API
```

### Key design decisions

- **No stored credentials.** Pandora login happens in a real browser you control. Spotify uses PKCE auth (no client secret).
- **Each step is independent.** JSON files between steps mean you can re-run matching without re-scraping, or re-review without re-matching.
- **Persistent browser profile.** The Chromium profile is saved between runs so you don't have to log into Pandora every time.
- **Scraper resilience.** Uses CSS class-based selectors matching Pandora's RowItem component structure. If Pandora changes their page structure, the selectors in `pandora_scraper.py` will need updating.
- **Conservative rate limiting.** 100ms delay between Spotify API calls with automatic retry on 429 responses.

## Limitations

- **Pandora scraper is DOM-dependent.** If Pandora redesigns their thumbs page, the selectors in `pandora_scraper.py` will need updating.
- **Virtual scrolling.** Pandora only renders songs near the viewport. The scraper handles this by scrolling from top to bottom, but very large stations (500+ songs) may need patience.
- **One station at a time.** By design — this keeps the review step manageable. Use `--add-to` to merge multiple stations into one playlist.

## Credits

Created with help from claude-code
