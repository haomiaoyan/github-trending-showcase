#!/usr/bin/env python3
"""Fetch GitHub Trending projects and build structured data for the showcase site.

Stdlib only. Usage:
    python scripts/fetch_projects.py --date 2026-12-27
    python scripts/fetch_projects.py --date 2026-12-27 --download-images
    python scripts/fetch_projects.py --all-vault   # scan all dated notes in Obsidian vault

The script:
  1. Reads project rows from a dated Markdown note (or all notes in the vault).
  2. Fetches GitHub API metadata and README for each unique repo.
  3. Extracts README images, resolves relative paths to raw.githubusercontent.com URLs,
     and optionally downloads them into assets/images/.
  4. Writes data/projects.json consumed by the static site.
"""

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
IMAGE_DIR = ROOT / "assets" / "images"
DEFAULT_VAULT = r"D:\0胡昊的文件\obsidian\GitHub热门项目（obsidian）\GitHub热门项目"
DEFAULT_BRANCHES = ["main", "master"]

BADGE_HOSTS = (
    "img.shields.io", "shields.io", "api.star-history.com", "star-history.com",
    "trendshift.io", "badge.fury.io", "pepy.tech", "contrib.rocks",
    "repobeats.axiom.co", "hosted.weblate.org", "readthedocs.org",
)
IMAGE_EXT = re.compile(r"\.(png|jpe?g|gif|webp|svg)(\?|$)", re.I)


def http_get(url, timeout=20, token=None):
    headers = {"User-Agent": "github-trending-showcase", "Accept": "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_repo_rows(md_text):
    """Extract (owner/repo, rank, stars_text, note_date) from one or more Markdown tables."""
    rows = []
    for line in md_text.splitlines():
        m = re.match(r"^\|\s*(\d+)\s*\|\s*\[?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\]?", line)
        if not m:
            continue
        rank, repo = int(m.group(1)), m.group(2)
        cells = [c.strip() for c in line.split("|")]
        gain = cells[4] if len(cells) > 4 else ""
        rows.append({"repo": repo, "rank": rank, "gain": gain})
    return rows


def read_vault_notes(vault, single_date=None):
    if single_date:
        ym, _ = single_date.split("-", 1)
        files = [Path(vault) / ym / (single_date + ".md")]
    else:
        files = sorted(Path(vault).glob("*/*.md"))
    result = []
    for fp in files:
        if not fp.exists():
            continue
        text = fp.read_text(encoding="utf-8")
        date = fp.stem
        for r in parse_repo_rows(text):
            r["date"] = date
            r["source_note"] = str(fp)
            result.append(r)
    return result


def fetch_repo_meta(repo, token=None):
    url = "https://api.github.com/repos/" + repo
    try:
        return json.loads(http_get(url, token=token).decode("utf-8"))
    except Exception as exc:
        print("  [warn] API failed for %s: %s" % (repo, exc), file=sys.stderr)
        return {}


def fetch_readme(repo, branch, token=None):
    for b in ([branch] if branch else DEFAULT_BRANCHES):
        for name in ("README.md", "readme.md", "README.MD"):
            url = "https://raw.githubusercontent.com/%s/%s/%s" % (repo, b, name)
            try:
                return http_get(url, token=token).decode("utf-8"), b
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    continue
            except Exception:
                continue
    return "", branch or DEFAULT_BRANCHES[0]


def extract_images(readme, repo, branch, limit=4):
    """Find real screenshots/demo images in README, excluding badges."""
    candidates = []
    pattern = re.compile(r"!\[[^\]]*\]\(([^)\s]+)|<img[^>]+src=[\"']([^\"']+)[\"']", re.I)
    for m in pattern.finditer(readme):
        raw = (m.group(1) or m.group(2) or "").strip()
        if not raw or raw.startswith("data:"):
            continue
        if any(h in raw for h in BADGE_HOSTS):
            continue
        if not IMAGE_EXT.search(raw):
            continue
        if raw.startswith("http://") or raw.startswith("https://"):
            url = raw
        else:
            url = "https://raw.githubusercontent.com/%s/%s/%s" % (
                repo, branch, raw.lstrip("/")
            )
        if url not in [c["url"] for c in candidates]:
            candidates.append({"url": url, "alt": "", "caption": ""})
    # Prefer large demo/screenshot images over tiny logos
    def score(item):
        u = item["url"].lower()
        s = 0
        for kw in ("screenshot", "demo", "teaser", "preview", "banner", "overview", "slide"):
            if kw in u:
                s += 3
        for kw in ("logo", "icon", "avatar", "sponsor", "badge"):
            if kw in u:
                s -= 4
        if u.endswith(".gif"):
            s += 2
        return -s
    candidates.sort(key=score)
    return candidates[:limit]


def download_image(item, repo):
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    ext_m = IMAGE_EXT.search(item["url"])
    ext = ext_m.group(1).lower() if ext_m else "png"
    slug = repo.replace("/", "__")
    idx = 0
    while True:
        name = "%s_%d.%s" % (slug, idx, ext)
        dest = IMAGE_DIR / name
        if not dest.exists():
            break
        idx += 1
    try:
        data = http_get(item["url"], timeout=25)
        dest.write_bytes(data)
        return "assets/images/" + name
    except Exception as exc:
        print("  [warn] image download failed: %s (%s)" % (item["url"], exc), file=sys.stderr)
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="Single date YYYY-MM-DD")
    ap.add_argument("--all-vault", action="store_true", help="Scan all dated notes")
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--download-images", action="store_true")
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN"))
    ap.add_argument("--out", default=str(DATA_DIR / "projects.json"))
    args = ap.parse_args()

    if not args.date and not args.all_vault:
        ap.error("specify --date or --all-vault")

    notes = read_vault_notes(args.vault, args.date)
    seen = {}
    for row in notes:
        seen.setdefault(row["repo"], row)

    print("Found %d unique repos from %d rows" % (len(seen), len(notes)))
    projects = []
    for i, (repo, row) in enumerate(sorted(seen.items(), key=lambda kv: kv[1]["rank"]), 1):
        print("[%d/%d] %s" % (i, len(seen), repo))
        meta = fetch_repo_meta(repo, args.token)
        branch = meta.get("default_branch") or "main"
        readme, branch = fetch_readme(repo, branch, args.token)
        images = extract_images(readme, repo, branch)
        if args.download_images:
            for im in images:
                local = download_image(im, repo)
                if local:
                    im["local"] = local
        projects.append({
            "id": repo.replace("/", "__"),
            "repo": repo,
            "url": "https://github.com/" + repo,
            "readme_url": "https://github.com/" + repo + "/blob/" + branch + "/README.md",
            "rank": row["rank"],
            "gain": row["gain"],
            "source_date": row["date"],
            "language": meta.get("language") or "",
            "stars": meta.get("stargazers_count") or 0,
            "forks": meta.get("forks_count") or 0,
            "description": (meta.get("description") or "").strip(),
            "license": (meta.get("license") or {}).get("spdx_id") or "",
            "topics": meta.get("topics") or [],
            "branch": branch,
            "images": images,
            "readme_excerpt": readme[:1500],
        })
        time.sleep(0.2)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%d %H:%M"), "projects": projects},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print("Wrote %s (%d projects)" % (out, len(projects)))


if __name__ == "__main__":
    main()
