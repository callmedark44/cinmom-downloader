# Cin.mom Downloader

A Python CLI downloader for [cin.mom](https://cin.mom/) doujin galleries. Fetches a
gallery's page list, downloads every page with browser-like requests, and packages
them into a `.cbz` comic archive inside the album's folder.

## Features

- **Single or batch download**: pass a gallery URL as an argument, or list URLs in
  `URLs.txt` for batch mode.
- **CBZ archives**: every completed album is packaged into a `.cbz` (zero-padded for
  correct page order) inside its own folder; the extracted images are removed after.
- **Resume support**: already-downloaded images are skipped, and downloads write to
  `.part` temp files so an interrupted run never leaves a fake-complete image.
- **Live CLI progress**: a real-time panel shows per-album download progress.
- **Anti-bot measures**:
  - `curl_cffi` impersonates a real Chrome TLS/HTTP2 fingerprint.
  - Rotating modern Chrome user agents and full browser headers (including the
    `Origin` header the image CDN requires).
  - Polite throttling: sequential downloads with a random delay between pages.
  - Retry with backoff on failure; failed pages are logged to `session.log`.

## Installation

```bash
git clone https://github.com/callmedark44/cinmom-downloader.git
cd cinmom-downloader
pip install -r requirements.txt
```

## Usage

Download a single gallery:

```bash
python3 main.py https://cin.mom/v/671952
```

Or just the gallery ID:

```bash
python3 main.py 671952
```

Batch download: put one URL or ID per line in `URLs.txt`, then run:

```bash
python3 main.py
```

Downloads are saved to `Downloads/<gallery title>/<gallery title>.cbz`.

## Requirements

- Python 3
- `curl_cffi`
- `rich`

## Disclaimer

Only download content you have the right to. Respect the site's terms of service and
the work of the artists whose content you download.