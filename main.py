"""Cin.mom doujin downloader.

Downloads galleries from cin.mom. Reads gallery metadata from the page's embedded
JSON, downloads every page, then packages them into a CBZ comic archive inside the
album folder.

Anti-bot measures:
- `curl_cffi` impersonates a real browser's TLS/HTTP2 fingerprint.
- User-Agent rotates per request.
- Full browser-like headers are sent with every request.
- Downloads are throttled (sequential + random delay) so a burst doesn't trip
  Cloudflare's per-IP rate limiter, and failed pages are retried with backoff.
"""

import json
import random
import re
import sys
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from curl_cffi import requests
from curl_cffi.requests import Session
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

BASE = "https://cin.mom"
DOWNLOAD_FOLDER = "Downloads"
URLS_FILE = "URLs.txt"
SESSION_LOG = "session.log"
MIN_DELAY = 1.5   # seconds between image requests
MAX_DELAY = 4.0
MAX_RETRIES = 3
RETRY_BACKOFF = 5  # seconds, grows linearly

# Modern Chrome UA matching curl_cffi's "chrome" impersonation target.
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
USER_AGENTS = [
    CHROME_UA,
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]

console = Console()


def browser_headers() -> dict:
    """Build a full browser-like header set with a rotating modern User-Agent."""
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Connection": "keep-alive",
        "Referer": "https://cin.mom/",
        "Origin": "https://cin.mom",
        "Sec-Fetch-Dest": "image",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "same-site",
        "Cache-Control": "no-cache",
    }


def extract_id(url_or_id: str) -> str:
    """Pull the gallery id out of a /v/<id> URL, or return the id as-is."""
    match = re.search(r"/v/(\d+)", url_or_id)
    return match.group(1) if match else url_or_id.strip()


def sanitize(name: str) -> str:
    """Replace path-hostile characters so the title can be a folder/filename."""
    return re.sub(r'[\\/:*?"<>|]', "_", name)


def get(url: str, session: Session, stream: bool = False) -> requests.Response:
    """Fetch a URL with browser impersonation and retry on failure."""
    for attempt in range(MAX_RETRIES):
        try:
            response = session.get(
                url, headers=browser_headers(), impersonate="chrome",
                stream=stream, timeout=60,
            )
            if response.status_code == 200:
                return response
            if response.status_code in (403, 429):
                console.print(
                    f"[yellow]rate-limited ({response.status_code}) on {url}, "
                    f"retry {attempt + 1}/{MAX_RETRIES}[/yellow]"
                )
                time.sleep(RETRY_BACKOFF * (attempt + 1))
                continue
            response.raise_for_status()
        except requests.RequestException as err:
            console.print(
                f"[yellow]request failed for {url}: {err}, "
                f"retry {attempt + 1}/{MAX_RETRIES}[/yellow]"
            )
            time.sleep(RETRY_BACKOFF * (attempt + 1))
    return None


def fetch_gallery(gallery_id: str) -> dict:
    """Fetch and parse the gallery's embedded metadata."""
    with Session(impersonate="chrome") as session:
        response = get(f"{BASE}/v/{gallery_id}", session)
    if response is None:
        raise RuntimeError(f"Could not fetch gallery {gallery_id}")
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        response.text, re.S,
    )
    if not match:
        raise RuntimeError(f"Could not parse gallery {gallery_id}")
    return json.loads(match.group(1))["props"]["pageProps"]["data"]


def download_one(session: Session, url: str, folder: Path, index: int) -> str | None:
    """Download a single page image. Returns the url on failure, else None."""
    ext = Path(urlparse(url).path).suffix or ".jpg"
    final = folder / f"{index:03d}{ext}"
    if final.is_file():
        return None

    response = get(url, session, stream=True)
    if response is None:
        return url

    temp = final.with_suffix(final.suffix + ".part")
    with temp.open("wb") as file:
        for chunk in response.iter_content(chunk_size=1 << 14):
            file.write(chunk)
    temp.replace(final)
    return None


def render_bar(done: int, total: int, width: int = 40) -> str:
    """Render a simple block progress bar."""
    filled = round(width * done / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def create_cbz(folder: Path, title: str) -> None:
    """Package the images into a CBZ inside the album folder, then delete them."""
    images = sorted(
        p for p in folder.glob("*")
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}
    )
    if not images:
        console.print("[yellow]![/yellow] no images to archive")
        return

    cbz = folder / f"{sanitize(title)}.cbz"
    with zipfile.ZipFile(cbz, "w", zipfile.ZIP_DEFLATED) as archive:
        for i, img in enumerate(images):
            archive.write(img, f"{i:03d}{img.suffix}")
    for img in images:
        img.unlink()
    console.print(f"[cyan]✓[/cyan] {cbz.name}")


def download_gallery(gallery_id: str) -> None:
    """Download every page of a gallery, then archive it into a CBZ."""
    data = fetch_gallery(gallery_id)
    title = data["title"].get("english") or data["title"]["pretty"]
    pages = data["images"]["pages"]
    total = len(pages)
    folder = Path(DOWNLOAD_FOLDER) / sanitize(title)
    folder.mkdir(parents=True, exist_ok=True)

    done = 0
    status = Text()
    with Live(console=console, refresh_per_second=10) as live:
        def render() -> None:
            body = (
                Text(f"◉ Cin.mom  —  {title}\n", style="bold cyan")
                + Text(render_bar(done, total) + f"  {done}/{total}\n")
                + status
            )
            live.update(Panel(body, title="[bold magenta]Downloader", border_style="bright_blue"))

        with Session(impersonate="chrome") as session:
            for i, page in enumerate(pages):
                failed = download_one(session, page["t"], folder, i)
                if failed is not None:
                    status.append(f"[red]failed: {failed}[/red]\n")
                    with Path(SESSION_LOG).open("a", encoding="utf-8") as log:
                        log.write(f"{failed}\n")
                done += 1
                render()
                time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))  # noqa: S311

    create_cbz(folder, title)


def main() -> None:
    """Download from the CLI argument, or fall back to URLs.txt."""
    args = sys.argv[1:]
    if args:
        ids = [extract_id(args[0])]
    else:
        lines = [line.strip() for line in Path(URLS_FILE).read_text().splitlines() if line.strip()]
        if not lines:
            console.print("[red]usage:[/red] python3 main.py <url_or_id>  (or fill URLs.txt)")
            sys.exit(1)
        ids = [extract_id(line) for line in lines]
        Path(URLS_FILE).write_text("")

    for gallery_id in ids:
        try:
            download_gallery(gallery_id)
        except requests.RequestException as err:
            console.print(f"[red]✗[/red] {gallery_id}: {err}")


if __name__ == "__main__":
    main()