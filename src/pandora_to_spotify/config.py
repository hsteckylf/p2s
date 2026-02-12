from pathlib import Path
import os

from dotenv import load_dotenv

load_dotenv()

# Project root is detected by walking up from this file to find pyproject.toml
_THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = _THIS_DIR.parent.parent  # src/pandora_to_spotify/../../ = project root
TEMP_DIR = PROJECT_ROOT / ".temp"

DATA_DIR = Path.home() / ".pandora-to-spotify"
SCRAPE_OUTPUT = TEMP_DIR / "pandora_songs.json"
MATCH_OUTPUT = TEMP_DIR / "match_results.json"
REVIEW_OUTPUT = TEMP_DIR / "reviewed_matches.json"
SPOTIFY_CACHE = DATA_DIR / ".spotify_cache"

SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "")
SPOTIFY_REDIRECT_URI = os.getenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8080")
SPOTIFY_SCOPES = "playlist-modify-public playlist-modify-private"

# Matching thresholds
ALBUM_FUZZY_THRESHOLD = 75
DURATION_TOLERANCE_MS = 3000
HIGH_CONFIDENCE_SCORE = 80
MEDIUM_CONFIDENCE_SCORE = 55
NEGATIVE_KEYWORDS = {
    "acoustic", "live", "remix", "cover", "karaoke",
    "instrumental", "demo", "radio edit",
}
MAX_SEARCH_RESULTS = 10
RATE_LIMIT_DELAY = 0.1  # seconds between Spotify API calls
