#!/usr/bin/env python3
"""Fetch GitHub Trending projects and build structured data for the showcase site.

Stdlib only. Usage:
    python scripts/fetch_projects.py --live                 # daily mode (GitHub Actions)
    python scripts/fetch_projects.py --live --llm-key KEY   # + auto-curate new repos via LLM
    python scripts/fetch_projects.py --live --download-images
    python scripts/fetch_projects.py --date 2026-12-27      # from an Obsidian note
    python scripts/fetch_projects.py --all-vault            # scan all dated notes
    python scripts/fetch_projects.py --backfill             # build historical snapshots from Obsidian notes
    python scripts/fetch_projects.py --backfill-excerpts    # fill missing README excerpts/images in snapshots
    python scripts/fetch_projects.py --clean-excerpts       # clean existing excerpts into readable prose (offline)

History is stored as immutable per-date JSON files under data/snapshots/, indexed by
data/index.json. No backend is needed: the Git repository itself is the archive.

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
from datetime import datetime, timedelta, timezone
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SNAPSHOT_DIR = DATA_DIR / "snapshots"
INDEX_FILE = DATA_DIR / "index.json"
IMAGE_DIR = ROOT / "assets" / "images"
DEFAULT_VAULT = r"D:\0胡昊的文件\obsidian\GitHub热门项目（obsidian）\GitHub热门项目"
DEFAULT_BRANCHES = ["main", "master"]
ZH_READMES = (
    "README.zh-CN.md", "README_zh-CN.md", "README.zh_CN.md", "README.zh.md",
    "README_zh.md", "README.cn.md", "README_CN.md",
)
EN_READMES = ("README.md", "readme.md", "README.MD")
TRENDING_URL = "https://github.com/trending?since=weekly"

BJT = timezone(timedelta(hours=8))


def bjt_now():
    return datetime.now(BJT)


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
        r["date"] = bjt_now().strftime("%Y-%m-%d")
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


def parse_note_table(text):
    """Parse full weekly rows (rank, repo, language, gain, stars, tagline) from a note."""
    # If the note has both daily and weekly sections, keep only the weekly section.
    weekly = re.split(r"(?m)^# GitHub 本周热门", text, maxsplit=1)
    if len(weekly) > 1:
        text = "# GitHub 本周热门" + weekly[1]
    rows = []
    for line in text.splitlines():
        m = re.match(r"^\|\s*(\d+)\s*\|\s*\[?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\]?", line)
        if not m:
            continue
        cells = [c.strip() for c in line.split("|")]
        def cell(i):
            return cells[i].replace("**", "").strip() if len(cells) > i else ""
        lang = cell(3)
        if lang in ("—", "-", ""):
            lang = ""
        # Notes vary: some have a "较上次" delta column, so locate gain/stars/tagline dynamically.
        tail = [cell(i) for i in range(4, len(cells))]
        gain, stars, tagline = "", "", ""
        gi = next((i for i, v in enumerate(tail) if v and re.search(r"[+\-\u2212]\s*[\d,]+", v)), -1)
        if gi >= 0:
            gain = tail[gi]
            rest = tail[gi + 1:]
            si = next((i for i, v in enumerate(rest) if re.match(r"^[\d,.]+[kKmM]?$", v)), -1)
            if si >= 0:
                stars = rest[si]
                tagline = rest[si + 1] if len(rest) > si + 1 else ""
            else:
                tagline = rest[0] if rest else ""
        rows.append({
            "rank": int(m.group(1)),
            "repo": m.group(2),
            "language": lang,
            "gain": gain,
            "stars": stars,
            "tagline": tagline,
        })
    return rows


def write_snapshot(payload):
    """Persist one dated snapshot and rebuild the date index."""
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    date = payload["source_date"]
    (SNAPSHOT_DIR / (date + ".json")).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    rebuild_index()
    print("Wrote snapshot %s (%d projects)" % (date, len(payload.get("projects", []))))


def rebuild_index():
    if not SNAPSHOT_DIR.exists():
        return
    entries = []
    for fp in SNAPSHOT_DIR.glob("*.json"):
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
            projs = d.get("projects", [])
            entries.append({
                "date": d.get("source_date") or fp.stem,
                "period": d.get("source_period", "weekly"),
                "count": len(projs),
                "top": projs[0]["repo"] if projs else "",
                "generated_at": d.get("generated_at", ""),
            })
        except Exception:
            continue
    entries.sort(key=lambda e: e["date"], reverse=True)
    INDEX_FILE.write_text(json.dumps({"snapshots": entries}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Indexed %d snapshots" % len(entries))


def guess_category(text):
    """Lightweight keyword category for historical rows without curated metadata."""
    t = (text or "").lower()
    rules = [
        ("AI 安全", ("安全", "黑客", "渗透", "红队", "漏洞", "攻防", "pentest", "garak")),
        ("AI 基础设施", ("大模型", "推理", "llm", "训练", "模型", "文件系统", "kvcache", "gpu", "分布式", "3fs")),
        ("Agent 生态", ("agent", "技能", "skill", "bot", "工作流", "编排", "claude", "codex", "openworker")),
        ("创意与动效", ("动效", "视频", "图像", "画图", "设计", "ui", "3d", "人体模型", "电影", "直播")),
        ("自托管", ("自托管", "相册", "crm", "nas", "私有")),
        ("系统工具", ("任务管理器", "系统", "windows", "桌面", "终端", "shell")),
        ("开发工具", ("代码", "编程", "api", "数据库", "编译器", "开发", "编辑器", "框架", "git")),
    ]
    for cat, kws in rules:
        if any(k in t for k in kws):
            return cat
    return "其他"


def backfill_from_vault(vault, curated_by_repo):
    """Generate historical snapshots from Obsidian dated notes, no network needed."""
    root = Path(vault)
    files = sorted(root.glob("*/*.md"))
    for fp in files:
        date = fp.stem
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            continue
        rows = parse_note_table(fp.read_text(encoding="utf-8"))
        if not rows:
            continue
        projects = []
        for r in rows:
            repo = r["repo"]
            curated = curated_by_repo.get(repo, {})
            full = bool(curated.get("features") or curated.get("how_to_use"))
            p = {
                "id": repo.replace("/", "__"),
                "repo": repo,
                "url": "https://github.com/" + repo,
                "readme_url": "https://github.com/" + repo,
                "rank": r["rank"],
                "gain": r["gain"],
                "source_date": date,
                "language": curated.get("language") or r["language"],
                "stars": curated.get("stars") or r["stars"] or 0,
                "category": curated.get("category") or guess_category(r["tagline"]),
                "tagline": curated.get("tagline") or r["tagline"] or "",
                "features": curated.get("features", []),
                "use_cases": curated.get("use_cases", []),
                "highlights": curated.get("highlights", []),
                "how_to_use": curated.get("how_to_use", []),
                "details": curated.get("details") or r["tagline"] or "该期项目暂无详细中文解读。",
                "images": curated.get("images", []),
                "needs_curation": not full,
            }
            projects.append(p)
        payload = {
            "generated_at": "backfilled from Obsidian vault",
            "source_date": date,
            "source_period": "weekly",
            "source_metric": "本周真实新增 star",
            "projects": projects,
        }
        write_snapshot(payload)


def backfill_excerpts(token=None):
    """Fetch current README text/images for historical projects that lack them."""
    if not SNAPSHOT_DIR.exists():
        return
    files = sorted(SNAPSHOT_DIR.glob("*.json"))
    missing = set()
    for fp in files:
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        for p in d.get("projects", []):
            excerpt = (p.get("readme_excerpt") or "").strip()
            raw_markdown = "[!" in excerpt or "](" in excerpt or "<img" in excerpt or excerpt.startswith("# ")
            if p.get("needs_curation") or not excerpt or raw_markdown or len(excerpt) < 80 or not p.get("images"):
                missing.add(p["repo"])
    print("Backfilling README excerpts/images for %d unique repos" % len(missing))
    cache = {}
    for i, repo in enumerate(sorted(missing), 1):
        print("[%d/%d] %s" % (i, len(missing), repo))
        meta = fetch_repo_meta(repo, token)
        branch = meta.get("default_branch") or "main"
        readme, branch, _ = fetch_readme(repo, branch, token)
        cache[repo] = {
            "excerpt": clean_readme_text(readme),
            "images": extract_images(readme, repo, branch) if readme else [],
        }
        time.sleep(0.15)
    for fp in files:
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        changed = False
        for p in d.get("projects", []):
            c = cache.get(p["repo"])
            if not c:
                continue
            excerpt = (p.get("readme_excerpt") or "").strip()
            raw_markdown = "[!" in excerpt or "](" in excerpt or "<img" in excerpt or excerpt.startswith("# ")
            if (p.get("needs_curation") or not excerpt or raw_markdown) and c["excerpt"]:
                p["readme_excerpt"] = c["excerpt"]
                changed = True
            if not p.get("images") and c["images"]:
                p["images"] = c["images"]
                changed = True
        if changed:
            fp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            print("Updated", fp.name)
    rebuild_index()


def clean_existing_excerpts():
    """Offline: clean raw markdown excerpts already stored in snapshots."""
    if not SNAPSHOT_DIR.exists():
        return
    cleaned = 0
    for fp in sorted(SNAPSHOT_DIR.glob("*.json")):
        d = json.loads(fp.read_text(encoding="utf-8"))
        changed = False
        for p in d.get("projects", []):
            e = p.get("readme_excerpt") or ""
            if not e:
                continue
            new = clean_readme_text(e)
            if new != e:
                p["readme_excerpt"] = new
                cleaned += 1
                changed = True
        if changed:
            fp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Cleaned %d excerpts" % cleaned)


def fetch_repo_meta(repo, token=None):
    url = "https://api.github.com/repos/" + repo
    try:
        return json.loads(http_get(url, token=token).decode("utf-8"))
    except Exception as exc:
        print("  [warn] API failed for %s: %s" % (repo, exc), file=sys.stderr)
        return {}


def fetch_readme(repo, branch, token=None):
    """Prefer Chinese README variants; return (text, branch, filename)."""
    branches = [branch] if branch else DEFAULT_BRANCHES
    for b in branches:
        for name in ZH_READMES + EN_READMES:
            url = "https://raw.githubusercontent.com/%s/%s/%s" % (repo, b, name)
            try:
                return http_get(url, token=token).decode("utf-8"), b, name
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    continue
            except Exception:
                continue
    return "", branch or DEFAULT_BRANCHES[0], "README.md"


BADGE_HOSTS_TEXT = re.compile(
    r"shields\.io|badge|star-history|trendshift|contrib\.rocks|pepy\.tech|"
    r"repobeats|weblate|readthedocs|discord\.gg|img\.shields", re.I)
LANG_SWITCH_LINE = re.compile(
    r"^\[(?:中文|简体中文|English|日本語|한국어|Français|Deutsch|Español|Русский|"
    r"Português|Italiano|Türkçe|中文文档|English Docs)[^\]]*\]\(", re.I)


def clean_readme_text(readme, limit=1200):
    """Turn raw README markdown into clean, readable prose (no badges / syntax / code)."""
    text = re.sub(r"<!--.*?-->", "", readme or "", flags=re.S)
    text = re.sub(r"<(img|source|picture|br|hr|svg|script|style|iframe)\b[^>]*>", "", text, flags=re.I)
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    text = re.sub(r"</?[a-zA-Z][^>]*$", "", text)  # trailing truncated tag from sliced excerpts
    lines, in_code = [], False
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code or not stripped:
            continue
        # Drop badge-only lines, keep any real text alongside badges
        if BADGE_HOSTS_TEXT.search(stripped) and ("![" in stripped or "<img" in stripped):
            residual = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", stripped)
            residual = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", residual)
            residual = re.sub(r"<[^>]+>", "", residual).strip(" []()·|-:,")
            if not residual or BADGE_HOSTS_TEXT.search(residual) or "![" in residual:
                continue
            stripped = residual
        if LANG_SWITCH_LINE.match(stripped):
            continue
        if ("·" in stripped and stripped.count("·") >= 2 and len(stripped) < 160 and
                re.search(r"中文|English|日本語|한국어|Français|Español|Türkçe|Русский", stripped, re.I)):
            continue
        # Naked links and truncated markdown syntax (common in sliced excerpts)
        stripped = re.sub(r"\[\]\(https?://[^)]*\)?", "", stripped)
        stripped = re.sub(r"!\[[^\]]*\]\(https?://\S*$", "", stripped)
        stripped = re.sub(r"\]\(https?://\S*$", "", stripped)
        # Remove markdown images and unwrap links to their visible label
        stripped = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", stripped)
        stripped = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", stripped)
        stripped = re.sub(r"(\*\*|__|\*|_|`|~~)", "", stripped)
        stripped = re.sub(r"^#{1,6}\s*", "", stripped)
        stripped = re.sub(r"^>\s*", "", stripped)
        stripped = re.sub(r"^\s*[-*+]\s+", "• ", stripped)
        stripped = re.sub(r"^[\|\s:-]+$", "", stripped)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if len(stripped) < 2 or re.match(r"^https?://\S+$", stripped):
            continue
        if not lines or lines[-1] != stripped:
            lines.append(stripped)
    out = "\n\n".join(lines)
    if len(out) > limit:
        cut = out[:limit]
        stop = max(cut.rfind("。"), cut.rfind("."), cut.rfind("\n\n"))
        out = cut[:stop + 1] if stop > limit * 0.6 else cut + "…"
    return out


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
    mode.add_argument("--backfill", action="store_true", help="Build historical snapshots from Obsidian notes")
    mode.add_argument("--backfill-excerpts", action="store_true",
                      help="Fill missing README excerpts and images in historical snapshots")
    mode.add_argument("--clean-excerpts", action="store_true",
                      help="Clean existing raw markdown excerpts into readable prose offline")
    ap.add_argument("--vault", default=DEFAULT_VAULT)
    ap.add_argument("--download-images", action="store_true")
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN"))
    ap.add_argument("--llm-key", default=os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY"))
    ap.add_argument("--llm-base", default=os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"))
    ap.add_argument("--llm-model", default=os.environ.get("LLM_MODEL", "gpt-4o-mini"))
    ap.add_argument("--out", default=str(DATA_DIR / "projects.json"))
    ap.add_argument("--expected-date", default=os.environ.get("EXPECTED_DATE"),
                    help="Abort without writing if today's Beijing date differs (guards delayed CI runs)")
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

    if args.backfill:
        backfill_from_vault(args.vault, existing)
        return
    if args.backfill_excerpts:
        backfill_excerpts(args.token)
        return
    if args.clean_excerpts:
        clean_existing_excerpts()
        return

    if args.live:
        print("Fetching " + TRENDING_URL)
        rows = parse_live_trending(http_get(TRENDING_URL, timeout=30).decode("utf-8"))
        source_date = bjt_now().strftime("%Y-%m-%d")
        source_period = "weekly"
        source_metric = "本周真实新增 star"
    else:
        rows = read_vault_notes(args.vault, args.date)
        source_date = args.date or (rows[-1]["date"] if rows else bjt_now().strftime("%Y-%m-%d"))
        source_period = "weekly"
        source_metric = "本周真实新增 star"

    if args.expected_date and source_date != args.expected_date:
        print("Skip: Beijing date %s != expected %s (delayed scheduled run); no files written." %
              (source_date, args.expected_date))
        return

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
        readme, branch, readme_file = fetch_readme(repo, branch, args.token)

        project = {
            "id": repo.replace("/", "__"),
            "repo": repo,
            "url": "https://github.com/" + repo,
            "readme_url": "https://github.com/" + repo + "/blob/" + branch + "/" + readme_file,
            "rank": row["rank"],
            "gain": row["gain"],
            "source_date": row.get("date") or source_date,
            "language": meta.get("language") or old.get("language") or "",
            "stars": meta.get("stargazers_count") or old.get("stars") or 0,
            "forks": meta.get("forks_count") or old.get("forks") or 0,
            "readme_excerpt": clean_readme_text(readme),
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
        "generated_at": bjt_now().strftime("%Y-%m-%d %H:%M"),
        "source_date": source_date,
        "source_period": source_period,
        "source_metric": source_metric,
        "projects": projects,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pending = sum(1 for p in projects if p.get("needs_curation"))
    print("Wrote %s (%d projects, %d pending curation)" % (out, len(projects), pending))
    write_snapshot(payload)


if __name__ == "__main__":
    main()
