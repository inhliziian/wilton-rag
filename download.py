"""Download the raw corpus listed in data/sources.json and write data/manifest.json.

Usage:
    python download.py           # download missing files, rebuild the manifest
    python download.py --force   # download everything again

Files go to data/raw/<format>/ unchanged (no cleaning). Sources with an
"exclude" reason are not downloaded; they are listed in the manifest with
that reason, so the decision is recorded.
"""

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).parent
DATA = ROOT / "data"
RAW = DATA / "raw"
SOURCES = DATA / "sources.json"
MANIFEST = DATA / "manifest.json"

USER_AGENT = "Mozilla/5.0 (course RAG project; polite crawler)"
DELAY_SECONDS = 1.0  # be polite to a small council website


def local_name(url: str, fmt: str) -> str:
    """PDFs keep their file name; HTML pages are named after their URL path."""
    path = unquote(urlparse(url).path)
    if fmt == "pdf":
        return Path(path).name
    slug = path.strip("/").replace("/", "__") or "home"
    return f"{slug}.html"


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download(url: str, dest: Path) -> None:
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=60) as resp:
        data = resp.read()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="download files again even if present")
    args = parser.parse_args()

    config = json.loads(SOURCES.read_text(encoding="utf-8"))
    old = {}
    if MANIFEST.exists():
        old = {d["url"]: d for d in json.loads(MANIFEST.read_text(encoding="utf-8"))["documents"]}

    documents, excluded, failed = [], [], []
    for src in config["sources"]:
        url, fmt = src["url"], src["format"]
        if "exclude" in src:
            excluded.append({"url": url, "format": fmt, "reason": src["exclude"]})
            continue

        dest = RAW / fmt / local_name(url, fmt)
        fetched = False
        if args.force or not dest.exists():
            try:
                download(url, dest)
                fetched = True
                print(f"  got  {dest.relative_to(ROOT)}")
            except Exception as exc:  # network errors, 404s, timeouts
                failed.append({"url": url, "error": str(exc)})
                print(f"  FAIL {url}: {exc}", file=sys.stderr)
                continue
            time.sleep(DELAY_SECONDS)

        downloaded_at = (
            datetime.now(timezone.utc).isoformat(timespec="seconds")
            if fetched or url not in old
            else old[url]["downloaded_at"]
        )
        documents.append({
            "file": str(dest.relative_to(DATA)),
            "url": url,
            "format": fmt,
            "bytes": dest.stat().st_size,
            "sha256": sha256_of(dest),
            "downloaded_at": downloaded_at,
        })

    manifest = {
        "source": config["source"],
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {
            "documents": len(documents),
            "by_format": {f: sum(d["format"] == f for d in documents) for f in sorted({d["format"] for d in documents})},
            "excluded": len(excluded),
            "failed": len(failed),
        },
        "documents": documents,
        "excluded": excluded,
        "failed": failed,
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # The texts are not in git, so the committed manifest is the record of what the results were made from.
    # Report files that differ from it: the website changed, and results may differ a little.
    changed = [d for d in documents if d["url"] in old and old[d["url"]]["sha256"] != d["sha256"]]
    if changed:
        print(f"\nNOTE: {len(changed)} file(s) differ from the previous manifest (sha256); the website has changed:")
        for d in changed:
            print(f"  changed  {d['file']}  ({old[d['url']]['bytes']} -> {d['bytes']} bytes)")
        print("HTML pages often change only in the site template; ingest.py keeps only <main>, so chunks may be identical.")

    c = manifest["counts"]
    print(f"\n{c['documents']} documents {c['by_format']}, {c['excluded']} excluded, {c['failed']} failed")
    print(f"manifest: {MANIFEST.relative_to(ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
