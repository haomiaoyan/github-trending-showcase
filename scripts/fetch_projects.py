#!/usr/bin/env python3
"""Fetch GitHub Trending projects and build structured data for the showcase site.

Stdlib only. Usage:
    python scripts/fetch_projects.py --live                 # daily mode (GitHub Actions)
    python scripts/fetch_projects.py --live --llm-key KEY   # + auto-curate new repos via LLM
    python scripts/fetch_projects.py --live --download-images
    python scripts/fetch_projects.py --date 2026-12-27      # from an Obsidian note
    python scripts/fetch_projects.py --all-vault            # scan all dated notes

Design:
  - Existing curated fields (tagline/features/use_cases/how_to_use/details/...) are
    preserved by repo id from data/projects.json.
  - Dynamic fields (rank, gain, stars, forks, language) are refreshed every run.
  - New repos get baseline fields plus `needs_curation: true`, unless an LLM key is
    supplied to generate Chinese structured content automatically.
"""

import argparse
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
TRENDING_URL = "https://github.com/trending?since=weekly"

BADGE_HOSTS = (
    "img.shields.io", "shields.io", "api.star-history.com", "star-history.com",
    "trendshift.io", "badge.fury.io", "pepy.tech", "contrib.rocks",
    "repobeats.axiom.co", "hosted.weblate.org", "readthedocs.org",
)
IMAGE_EXT = re.compile(r"\.(png|jpe?g|gif|webp|svg)(\?|$)", re.I)
CURATED_FIELDS = (
    "tagline", "features", "use_cases", "highlights", "how_to_use",
    "details", "category", "images",
)


def http_get(url, timeout=20, token=None, json_body=None, content_type=None):
    headers = {"User-Agent": "github-trending-showcase", "Accept": "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = content_type or "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_live_trending(html):
    """Parse GitHub trending weekly HTML into ranked repo rows by real star gain."""
    articles = re.split(r"<article class=\"Box-row\"", html)[1:]
    rows = []
    for art in articles:
        m_repo = re.search(r"<h2[^>]*>\s*<a[^>]*href=\"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\"", art)
        if not m_repo:
            continue
        repo = m_repo.group(1)
        m_gain = re.search(r"([\d,]+)\s+stars this week", art)
        gain = int(m_gain.group(1).replace(",", "")) if m_gain else 0
        rows.append({"repo": repo, "gain": gain})
    rows.sort(key=lambda r: -r["gain"])
    for idx, r in enumerate(rows, 1):
        r["rank"] = idx
        r["gain"] = "+" + format(r["gain"], ",")
        r["date"] = time.strftime("%Y-%m-%d")
    return rows


def parse_repo_rows(md_text):
    """Extract repo rows from an Obsidian Markdown table."""
    rows = []
    for line in md_text.splitlines():
        m = re.match(r"^\|\s*(\d+)\s*\|\s*\[?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\]?", line)
        if not m:
            continue
        rank, repo = int(m.group(1)), m.group(2)
        cells = [c.strip() for c in line.split("|")]
        gain = ""
        for c in cells[3:6]:
            if re.search(r"[+-]\s*[\d,]+", c) or c.startswith("+"):
                gain = c.replace("**", "").strip()
                break
        rows.append({"repo": repo, "rank": rank, "gain": gain})
    return rows


def read_vault_notes(vault, single_date=None):
    if single_date:
        ym = single_date.split("-", 1)[0]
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
            url = "https://raw.githubusercontent.com/%s/%s/%s" % (repo, branch, raw.lstrip("/"))
        if url not in [c["url"] for c in candidates]:
            candidates.append({"url": url, "alt": "", "caption": ""})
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


def llm_curate(repo, meta, readme, api_key, base_url, model):
    """Optional: generate Chinese structured fields with an OpenAI-compatible endpoint."""
    excerpt = readme[:5000]
    system = ("You are a technical editor. Return ONLY a valid JSON object with keys: "
              "tagline (string, one Chinese sentence), category (short Chinese label), "
              "features (array of 3-4 Chinese strings), use_cases (array of 2-3 Chinese strings), "
              "highlights (array of 2-3 Chinese strings), how_to_use (array of 2-3 Chinese steps), "
              "details (one Chinese paragraph). Base everything strictly on the given metadata and README.")
    user = "Repo: %s\nDescription: %s\nLanguage: %s\nREADME:\n%s" % (
        repo, meta.get("description") or "", meta.get("language") or "", excerpt)
    body = {"model": model, "temperature": 0.2, "messages": [
        {"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        raw = http_get(base_url.rstrip("/") + "/chat/completions", timeout=60,
                       token=api_key, json_body=body).decode("utf-8")
        content = json.loads(raw)["choices"][0]["message"]["content"].strip()
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content)
        obj = json.loads(content)
        for key in ("tagline", "category", "details"):
            if not isinstance(obj.get(key), str):
                obj[key] = ""
        for key in ("features", "use_cases", "highlights", "how_to_use"):
            if not isinstance(obj.get(key), list):
                obj[key] = []
        return obj
    except Exception as exc:
        print("  [warn] LLM curation failed for %s: %s" % (repo, exc), file=sys.stderr)
        return {}


def main():
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="Fetch current GitHub trending weekly page")
    mode.add_argument("--date", help="Single date YYYY-MM-DD from Obsidian vault")
    mode.add_argument("--all-vault", action="store_true", help="Scan all dated notes in Obsidian vault")
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--download-images", action="store_true")
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN"))
    ap.add_argument("--llm-key", default=os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    ap.add_argument("--llm-base", default=os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"))
    ap.add_argument("--llm-model", default=os.environ.get("LLM_MODEL", "gpt-4o-mini"))
    ap.add_argument("--out", default=str(DATA_DIR / "projects.json"))
    args = ap.parse_args()

    out = Path(args.out)
    existing = {}
    if out.exists():
        try:
            old = json.loads(out.read_text(encoding="utf-8"))
            for p in old.get("projects", []):
                existing[p["repo"]] = p
        except Exception:
            pass

    if args.live:
        print("Fetching " + TRENDING_URL)
        rows = parse_live_trending(http_get(TRENDING_URL, timeout=30).decode("utf-8"))
        source_date = time.strftime("%Y-%m-%d")
        source_period = "weekly"
        source_metric = "本周真实新增 star"
    else:
        rows = read_vault_notes(args.vault, args.date)
        source_date = args.date or (rows[-1]["date"] if rows else time.strftime("%Y-%m-%d"))
        source_period = "weekly"
        source_metric = "本周真实新增 star"

    seen = {}
    for r in rows:
        seen.setdefault(r["repo"], r)
    print("Found %d unique repos from %d rows" % (len(seen), len(rows)))

    projects = []
    for i, (repo, row) in enumerate(sorted(seen.items(), key=lambda kv: kv[1]["rank"]), 1):
        print("[%d/%d] %s" % (i, len(seen), repo))
        old = existing.get(repo, {})
        meta = fetch_repo_meta(repo, args.token)
        branch = meta.get("default_branch") or old.get("branch") or "main"
        readme, branch = fetch_readme(repo, branch, args.token)

        project = {
            "id": repo.replace("/", "__"),
            "repo": repo,
            "url": "https://github.com/" + repo,
            "readme_url": "https://github.com/" + repo + "/blob/" + branch + "/README.md",
            "rank": row["rank"],
            "gain": row["gain"],
            "source_date": row.get("date") or source_date,
            "language": meta.get("language") or old.get("language") or "",
            "stars": meta.get("stargazers_count") or old.get("stars") or 0,
            "forks": meta.get("forks_count") or old.get("forks") or 0,
            "readme_excerpt": readme[:1500],
        }
        if isinstance(project["stars"], int) and project["stars"] >= 1000:
            project["stars"] = "%.1fk" % (project["stars"] / 1000.0)

        curated = {k: old.get(k) for k in CURATED_FIELDS if old.get(k)}
        if curated:
            project.update(curated)
            project["needs_curation"] = False
        else:
            desc = (meta.get("description") or "").strip()
            images = extract_images(readme, repo, branch)
            if args.download_images:
                for im in images:
                    local = download_image(im, repo)
                    if local:
                        im["local"] = local
            project.update({
                "tagline": desc or "暂无中文解读，点击查看 README。",
                "category": old.get("category") or "未分类",
                "features": [], "use_cases": [], "highlights": [], "how_to_use": [],
                "details": desc or "该条目尚未补充中文结构化解读。",
                "images": images,
                "needs_curation": True,
            })
            if args.llm_key and readme:
                gen = llm_curate(repo, meta, readme, args.llm_key, args.llm_base, args.llm_model)
                if gen.get("tagline"):
                    project.update(gen)
                    project["needs_curation"] = False
        project["branch"] = branch
        projects.append(project)
        time.sleep(0.15)

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "source_date": source_date,
        "source_period": source_period,
        "source_metric": source_metric,
        "projects": projects,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pending = sum(1 for p in projects if p.get("needs_curation"))
    print("Wrote %s (%d projects, %d pending curation)" % (out, len(projects), pending))


if __name__ == "__main__":
    main()
