User:
research if I can use the API History (PRAW) for reddit to extract a couple of years of a subreddit that's professional and not very busy (r/InventoryManagement), and if yes, how would I go about it (considering that I'm using python)

AI:
Yes - with a big caveat: **PRAW can pull subreddit history via Reddit’s Data API, but any single “listing” (like `subreddit.new()`) tops out at ~1000 items**. If r/InventoryManagement has fewer than 1000 posts over the last couple of years (likely, if it’s not busy), you can fetch everything you need with PRAW. ([PRAW Documentation][1])

Also note Reddit’s current Data API guidance: use OAuth, set a unique User-Agent, and stay within rate limits (they list **100 queries per minute per OAuth client id** for free access). ([Reddit Help][2])

## How to do it in Python (PRAW)

1. Create a Reddit “script” app and grab `client_id` + `client_secret` (plus your Reddit username for User-Agent).
2. Install PRAW: `pip install praw`
3. Iterate `subreddit.new(limit=None)` and stop once you pass your cutoff date.

PRAW’s listing generator pulls results 100 at a time and will auto-paginate, but will not go past the listing cap. ([PRAW Documentation][1])

```python
import os, json
from datetime import datetime, timezone, timedelta

import praw

SUBREDDIT = "InventoryManagement"
YEARS = 2

reddit = praw.Reddit(
    client_id=os.environ["REDDIT_CLIENT_ID"],
    client_secret=os.environ["REDDIT_CLIENT_SECRET"],
    user_agent="script:inventory-research:v0.1 (by u/YOUR_REDDIT_USERNAME)",
)

sub = reddit.subreddit(SUBREDDIT)

cutoff = datetime.now(timezone.utc) - timedelta(days=365 * YEARS)
cutoff_ts = cutoff.timestamp()

out_path = f"{SUBREDDIT}_last_{YEARS}_years.jsonl"
count = 0
oldest_seen = None

with open(out_path, "w", encoding="utf-8") as f:
    for s in sub.new(limit=None):  # will fetch up to ~1000 from the listing
        oldest_seen = s.created_utc if oldest_seen is None else min(oldest_seen, s.created_utc)

        if s.created_utc < cutoff_ts:
            break

        row = {
            "id": s.id,
            "created_utc": s.created_utc,
            "created_iso": datetime.fromtimestamp(s.created_utc, tz=timezone.utc).isoformat(),
            "title": s.title,
            "selftext": s.selftext,
            "author": str(s.author) if s.author else None,
            "score": s.score,
            "num_comments": s.num_comments,
            "permalink": s.permalink,
            "url": s.url,
        }
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        count += 1

print(f"Wrote {count} posts to {out_path}")
if oldest_seen is not None:
    print("Oldest post returned by the listing:",
          datetime.fromtimestamp(oldest_seen, tz=timezone.utc).isoformat())
    print("Cutoff:", cutoff.isoformat())
```

### How to tell if you got the full 2 years

* If the “oldest post returned by the listing” is **older than your cutoff**, you successfully covered the whole window.
* If it’s **newer than your cutoff**, you likely hit the ~1000 listing ceiling and need another data source or approach. ([PRAW Documentation][1])

## If you need more than ~1000 posts

* Reddit “search” endpoints are typically capped (commonly reported around ~250 results), so they’re not a reliable way to backfill everything. ([Reddit][3])
* Older workarounds using `syntax=cloudsearch` with timestamp ranges have been reported as broken/removed for time-based searches in past Reddit changes, so treat that as unreliable. ([Reddit][4])
* Practically, people use third-party archives/datasets when they truly need full history beyond API listing limits (but you’ll want to ensure whatever you use complies with Reddit’s Data API Terms). ([Reddit Help][2])

## A couple of compliance gotchas (worth not missing)

Reddit’s Data API guidance also says you must authenticate, use a descriptive User-Agent, and remove stored content that was deleted from Reddit (they even recommend routinely deleting stored user data within 48 hours). ([Reddit Help][2])

If you tell me whether you want **posts only** or **posts + all comments**, I’ll give you a drop-in script for the exact output format you want (CSV, JSONL, SQLite).

[1]: https://praw.readthedocs.io/en/latest/code_overview/other/listinggenerator.html "ListingGenerator - PRAW 7.8.2.dev0 documentation"
[2]: https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki "Reddit Data API Wiki – Reddit Help"
[3]: https://www.reddit.com/r/redditdev/comments/aem6r3/getting_more_than_250_search_results_searchapipraw/?utm_source=chatgpt.com "Getting more than 250 search results (search-api/praw)"
[4]: https://www.reddit.com/r/help/comments/6pyxoq/cloudsearch_no_longer_working_for_time_based/?utm_source=chatgpt.com "Cloudsearch no longer working for time based searches."


User:
are there any limits on the pulling comments per listing? Or can I actually reliably get the last 1000 items including all the comments inside?

AI:
Yep, there are limits - and “1000 posts including all comments” is doable with PRAW, but not in one shot.

### 1) Posts: the 1000-item ceiling still applies

With PRAW, `subreddit.new(limit=None)` will fetch as many as the underlying Reddit listing provides. **Most Reddit listings top out at ~1000 items**. ([PRAW Documentation][1])

### 2) Comments: you do NOT get “all comments” in the initial response

Reddit’s “comment tree” endpoint supports `limit` and `depth`, and it explicitly points you to `/api/morechildren` for the rest. ([Reddit][2])

In practice, a single comment-tree fetch is commonly done with something like `limit=500`, and you’ll still see `MoreComments` stubs for what didn’t come back yet. ([Reddit][3])

To fetch everything beyond that, you have to follow those stubs via `/api/morechildren` (the docs call out that it returns additional comments represented by those stubs, **up to 100 at a time**). ([Reddit][3])

### 3) What this means in PRAW: `replace_more()` is the key, and it can be expensive

PRAW’s `submission.comments.replace_more(...)` is what walks the “MoreComments” stubs and makes extra API calls.

Two important gotchas from PRAW’s docs:

* **Each replacement is a network request.**
* By default, `replace_more()` only replaces **up to 32** `MoreComments` instances, and removes the rest unless you raise the limit. ([PRAW Documentation][4])
* Setting `limit=None` tells PRAW to replace all `MoreComments` until none remain (subject to any thresholds). ([PRAW Documentation][5])

### 4) Reliability: mostly yes, but rate limits become the real constraint

If you try to pull 1000 submissions *and* fully expand comments for each one, you can easily end up making a lot of API requests. Reddit’s current free Data API limit is **100 queries per minute per OAuth client id**. ([Reddit Help][6])

PRAW will sometimes sleep and retry when it hits ratelimits, but depending on config it can also raise if the wait time is too long. ([PRAW Documentation][7])

### Practical takeaway

* **You can reliably get the last ~1000 posts.** ([PRAW Documentation][1])
* **You can also get all comments for each post**, but it requires additional calls (`replace_more(limit=None)`), and reliability depends on thread sizes plus staying under rate limits. ([Reddit][2])

If you want, I can give you a “safe scraper loop” pattern that:

* skips comment expansion for posts above a comment-count threshold,
* backs off cleanly on 429s,
* stores partial progress so you can resume without re-pulling.

[1]: https://praw.readthedocs.io/en/stable/code_overview/other/listinggenerator.html?utm_source=chatgpt.com "ListingGenerator - PRAW 7.7.1 documentation"
[2]: https://www.reddit.com/dev/api/ "reddit.com: api documentation"
[3]: https://www.reddit.com/r/redditdev/comments/6pr973/how_does_apimorechildren_is_supposed_to_work/ "How does /api/morechildren is supposed to work? : r/redditdev"
[4]: https://praw.readthedocs.io/en/latest/tutorials/comments.html "Comment Extraction and Parsing - PRAW 7.8.2.dev0 documentation"
[5]: https://praw.readthedocs.io/en/stable/tutorials/comments.html?utm_source=chatgpt.com "Comment Extraction and Parsing - PRAW 7.7.1 documentation"
[6]: https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki "Reddit Data API Wiki – Reddit Help"
[7]: https://praw.readthedocs.io/en/stable/getting_started/ratelimits.html?utm_source=chatgpt.com "Ratelimits - PRAW 7.7.1 documentation"


User:
design a script, or multiple scripts for me that pull the last 1000 posts (or passed N value) including all the comments, also the scripts should take into account rate limiting factor, gracefully handle rate limiting errors and pace themselves. The output - json file or files with pulled information. The scripts should take the subreddit name as an input (and the N posts to extract capped at 1000).

AI:
Below is a “pull last N posts + all comments” setup that’s designed to be resilient:

* **N is hard capped at 1000** because Reddit listings (and thus PRAW’s listing generators) generally only expose up to ~1000 items per listing. ([PRAW Documentation][1])
* **All comments are fetched** by expanding `MoreComments` via `replace_more(limit=None)`. By default PRAW only replaces up to 32 `MoreComments`, and each replacement costs an API request, so you must set `limit=None` for full expansion. ([PRAW Documentation][2])
* **Rate limiting**: PRAW already performs dynamic rate limiting based on Reddit’s response headers, but you can still get occasional `429 Too Many Requests`. The script below catches those and sleeps using the HTTP `Retry-After` header when available. ([PRAW Documentation][3])
* Reddit’s Data API documentation currently states **100 queries per minute per OAuth client id**, so the script includes conservative pacing knobs as well. ([Reddit Help][4])
* It also sets `ratelimit_seconds` higher than the default so PRAW is willing to automatically sleep longer when it encounters API ratelimit responses in JSON. ([PRAW Documentation][5])

## Script 1: dump_subreddit_threads.py

This writes:

* `out/<subreddit>_<timestamp>/submissions.jsonl` (one line per post, metadata only)
* `out/<subreddit>_<timestamp>/threads/<post_id>.json` (one JSON object per post, including **all comments**)
* `out/<subreddit>_<timestamp>/errors.jsonl` (anything that failed, without killing the run)
* `out/<subreddit>_<timestamp>/manifest.json` (run info)

```python
#!/usr/bin/env python3
"""
Dump the last N submissions (capped at 1000) from a subreddit and include ALL comments.

Outputs:
  - submissions.jsonl: one JSON object per submission (metadata only)
  - threads/<id>.json: one JSON object per submission including comments array
  - errors.jsonl: failures per submission without stopping the run
  - manifest.json: run configuration and summary
"""

import argparse
import json
import logging
import os
import random
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import praw
import prawcore
from praw.exceptions import RedditAPIException
from praw.models import MoreComments


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def clamp_int(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


def parse_retry_after_seconds(exc: BaseException) -> Optional[float]:
    """
    Try to extract a retry delay from:
      - HTTP Retry-After header (seconds or HTTP-date)
      - PRAW/prawcore exception message like:
        'Please wait at least 3.0 seconds before re-trying this request.'
    """
    # 1) If the exception exposes a response with headers, prefer Retry-After.
    resp = getattr(exc, "response", None)
    if resp is not None:
        try:
            hdr = resp.headers.get("retry-after") or resp.headers.get("Retry-After")
            if hdr:
                hdr = hdr.strip()
                # Retry-After can be delay-seconds or an HTTP-date.
                if re.fullmatch(r"\d+(\.\d+)?", hdr):
                    return float(hdr)
                try:
                    dt = parsedate_to_datetime(hdr)
                    delta = (dt - datetime.now(timezone.utc)).total_seconds()
                    return max(0.0, delta)
                except Exception:
                    pass
        except Exception:
            pass

    # 2) Fallback: parse the string representation.
    m = re.search(r"wait at least\s+([0-9]+(?:\.[0-9]+)?)\s+seconds", str(exc), re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None

    return None


def parse_api_ratelimit_seconds(exc: RedditAPIException) -> Optional[int]:
    """
    Best-effort parse for messages like:
      RATELIMIT: '... try again in 2 minutes.' on field 'ratelimit'
    If PRAW is configured with ratelimit_seconds high enough, it may auto-sleep.
    This is only a fallback if an exception escapes.
    """
    text = str(exc).lower()
    m = re.search(r"try again in\s+(\d+)\s+(second|seconds|minute|minutes|hour|hours)", text)
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2)
    if "hour" in unit:
        return n * 3600
    if "minute" in unit:
        return n * 60
    return n


def sleep_with_jitter(seconds: float, jitter: float, logger: logging.Logger, reason: str) -> None:
    seconds = max(0.0, float(seconds))
    extra = random.uniform(0.0, max(0.0, jitter))
    total = seconds + extra
    if total > 0:
        logger.warning("Sleeping %.2fs (%s)", total, reason)
        time.sleep(total)


def init_reddit(args: argparse.Namespace) -> praw.Reddit:
    client_id = args.client_id or os.getenv("REDDIT_CLIENT_ID")
    client_secret = args.client_secret or os.getenv("REDDIT_CLIENT_SECRET")
    user_agent = args.user_agent or os.getenv("REDDIT_USER_AGENT")

    if not client_id or not client_secret or not user_agent:
        raise SystemExit(
            "Missing Reddit API credentials.\n"
            "Provide --client-id/--client-secret/--user-agent or set env vars:\n"
            "  REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT\n"
        )

    reddit = praw.Reddit(
        client_id=client_id,
        client_secret=client_secret,
        user_agent=user_agent,
        ratelimit_seconds=args.ratelimit_seconds,
        timeout=args.timeout,
    )
    # Read-only is fine for scraping
    reddit.read_only = True
    return reddit


def submission_to_dict(s: praw.models.Submission) -> Dict[str, Any]:
    return {
        "id": s.id,
        "fullname": getattr(s, "fullname", None),
        "subreddit": str(s.subreddit) if getattr(s, "subreddit", None) else None,
        "title": s.title,
        "selftext": s.selftext,
        "author": str(s.author) if s.author else None,
        "created_utc": s.created_utc,
        "created_iso": datetime.fromtimestamp(s.created_utc, tz=timezone.utc).isoformat(),
        "permalink": s.permalink,
        "url": s.url,
        "is_self": s.is_self,
        "score": s.score,
        "upvote_ratio": getattr(s, "upvote_ratio", None),
        "num_comments": s.num_comments,
        "over_18": s.over_18,
        "spoiler": getattr(s, "spoiler", None),
        "locked": s.locked,
        "stickied": s.stickied,
        "link_flair_text": getattr(s, "link_flair_text", None),
        "retrieved_at": utc_now_iso(),
    }


def comment_to_dict(c: praw.models.Comment) -> Dict[str, Any]:
    return {
        "id": c.id,
        "fullname": getattr(c, "fullname", None),
        "link_id": getattr(c, "link_id", None),
        "parent_id": getattr(c, "parent_id", None),
        "author": str(c.author) if c.author else None,
        "created_utc": c.created_utc,
        "created_iso": datetime.fromtimestamp(c.created_utc, tz=timezone.utc).isoformat(),
        "permalink": getattr(c, "permalink", None),
        "body": c.body,
        "score": c.score,
        "is_submitter": getattr(c, "is_submitter", None),
        "distinguished": getattr(c, "distinguished", None),
        "edited": getattr(c, "edited", None),
        "retrieved_at": utc_now_iso(),
    }


def iter_comments_dfs(comment_forest: Iterable[Any]) -> Iterable[praw.models.Comment]:
    """
    Depth-first traversal of a CommentForest after replace_more().
    Avoids building a giant flat list in memory.
    """
    stack = list(reversed(list(comment_forest)))
    while stack:
        item = stack.pop()
        if isinstance(item, MoreComments):
            continue
        yield item
        replies = getattr(item, "replies", None)
        if replies:
            stack.extend(reversed(list(replies)))


def expand_all_comments(
    submission: praw.models.Submission,
    args: argparse.Namespace,
    logger: logging.Logger,
) -> None:
    """
    Expand all MoreComments. Retries on transient errors and rate limits.
    """
    # Optional: set before fetching comments, per PRAW docs.
    if args.comment_sort:
        submission.comment_sort = args.comment_sort

    for attempt in range(1, args.max_retries + 1):
        try:
            submission.comments.replace_more(limit=None, threshold=args.replace_threshold)
            return

        except prawcore.exceptions.TooManyRequests as e:
            wait = parse_retry_after_seconds(e)
            if wait is None:
                wait = min(args.max_backoff_seconds, args.base_backoff_seconds * (2 ** (attempt - 1)))
            # Add a small buffer
            sleep_with_jitter(wait + 1.0, args.jitter_seconds, logger, f"429 TooManyRequests (attempt {attempt})")

        except RedditAPIException as e:
            wait = parse_api_ratelimit_seconds(e)
            if wait is None:
                wait = min(args.max_backoff_seconds, args.base_backoff_seconds * (2 ** (attempt - 1)))
            sleep_with_jitter(wait + 1.0, args.jitter_seconds, logger, f"RedditAPIException (attempt {attempt})")

        except (prawcore.exceptions.ServerError,
                prawcore.exceptions.RequestException,
                prawcore.exceptions.ResponseException) as e:
            wait = min(args.max_backoff_seconds, args.base_backoff_seconds * (2 ** (attempt - 1)))
            sleep_with_jitter(wait, args.jitter_seconds, logger, f"transient error {type(e).__name__} (attempt {attempt})")

    raise RuntimeError(f"Failed to expand comments after {args.max_retries} retries")


def dump_thread_json(
    submission: praw.models.Submission,
    out_file: Path,
    args: argparse.Namespace,
    logger: logging.Logger,
) -> Dict[str, Any]:
    """
    Write one JSON file per submission:
      {"submission": {...}, "comments": [ {...}, {...}, ... ]}
    Comment array is streamed so we do not hold it all in memory.
    Returns small stats dict.
    """
    expand_all_comments(submission, args, logger)

    sub_dict = submission_to_dict(submission)
    comment_count = 0

    out_file.parent.mkdir(parents=True, exist_ok=True)
    with out_file.open("w", encoding="utf-8") as f:
        f.write('{"submission":')
        json.dump(sub_dict, f, ensure_ascii=False)
        f.write(',"comments":[')

        first = True
        for c in iter_comments_dfs(submission.comments):
            c_dict = comment_to_dict(c)
            if not first:
                f.write(",")
            json.dump(c_dict, f, ensure_ascii=False)
            first = False
            comment_count += 1

        f.write("]}\n")

    return {"submission_id": submission.id, "comments_written": comment_count}


def main() -> int:
    parser = argparse.ArgumentParser(description="Dump last N subreddit submissions plus all comments (PRAW).")
    parser.add_argument("--subreddit", required=True, help="Subreddit name, without r/")
    parser.add_argument("--limit", type=int, default=1000, help="Number of posts to fetch (1-1000).")
    parser.add_argument("--out", default="out", help="Output base directory.")
    parser.add_argument("--resume", action="store_true", help="Skip threads/<id>.json if it already exists.")

    # Credentials
    parser.add_argument("--client-id", default=None)
    parser.add_argument("--client-secret", default=None)
    parser.add_argument("--user-agent", default=None)

    # Rate limiting / robustness
    parser.add_argument("--ratelimit-seconds", type=int, default=900,
                        help="Max seconds PRAW will auto-sleep on JSON ratelimit responses.")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP request timeout seconds.")
    parser.add_argument("--max-retries", type=int, default=8)
    parser.add_argument("--base-backoff-seconds", type=float, default=2.0)
    parser.add_argument("--max-backoff-seconds", type=float, default=300.0)
    parser.add_argument("--jitter-seconds", type=float, default=0.5)

    # Comment expansion knobs
    parser.add_argument("--replace-threshold", type=int, default=0,
                        help="Only replace MoreComments with >= threshold children (0 = replace all).")
    parser.add_argument("--comment-sort", default="new",
                        help="Comment sort to request before fetching (new, top, etc).")

    # Politeness pacing between submissions
    parser.add_argument("--inter-submission-sleep", type=float, default=0.25,
                        help="Sleep between processing each submission (seconds).")

    # Logging
    parser.add_argument("--log-level", default="INFO", help="DEBUG, INFO, WARNING, ERROR")
    args = parser.parse_args()

    args.limit = clamp_int(args.limit, 1, 1000)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    logger = logging.getLogger("dump")

    reddit = init_reddit(args)

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base_dir = Path(args.out).expanduser().resolve()
    run_dir = base_dir / f"{args.subreddit}_{run_id}"
    threads_dir = run_dir / "threads"
    run_dir.mkdir(parents=True, exist_ok=True)
    threads_dir.mkdir(parents=True, exist_ok=True)

    submissions_index_path = run_dir / "submissions.jsonl"
    errors_path = run_dir / "errors.jsonl"
    manifest_path = run_dir / "manifest.json"

    manifest = {
        "subreddit": args.subreddit,
        "limit_requested": args.limit,
        "started_at": utc_now_iso(),
        "output_dir": str(run_dir),
        "praw_ratelimit_seconds": args.ratelimit_seconds,
        "notes": "threads/<id>.json contains submission + fully expanded comments.",
    }

    # Validate subreddit early
    try:
        sub = reddit.subreddit(args.subreddit)
        _ = sub.id  # triggers a fetch
    except prawcore.exceptions.Forbidden:
        logger.error("Forbidden: subreddit is private or you do not have access.")
        return 2
    except prawcore.exceptions.NotFound:
        logger.error("NotFound: subreddit does not exist.")
        return 2

    total = 0
    ok = 0
    failed = 0
    total_comments = 0

    logger.info("Starting dump: r/%s (up to %d posts)", args.subreddit, args.limit)

    with submissions_index_path.open("w", encoding="utf-8") as sub_index, \
            errors_path.open("w", encoding="utf-8") as err_f:

        for i, submission in enumerate(sub.new(limit=args.limit), start=1):
            total += 1
            thread_path = threads_dir / f"{submission.id}.json"

            if args.resume and thread_path.exists():
                logger.info("[%d/%d] Skip existing %s", i, args.limit, submission.id)
                # Still write the submission index entry for convenience
                sub_index.write(json.dumps(submission_to_dict(submission), ensure_ascii=False) + "\n")
                continue

            logger.info("[%d/%d] Fetch %s (%s)", i, args.limit, submission.id, submission.title[:80])

            # Write submission index line (metadata only)
            sub_index.write(json.dumps(submission_to_dict(submission), ensure_ascii=False) + "\n")
            sub_index.flush()

            try:
                stats = dump_thread_json(submission, thread_path, args, logger)
                ok += 1
                total_comments += int(stats.get("comments_written", 0))
                logger.info("Wrote %s with %d comments", submission.id, stats.get("comments_written", 0))

            except Exception as e:
                failed += 1
                logger.exception("Failed %s: %s", submission.id, e)
                err_f.write(json.dumps({
                    "submission_id": submission.id,
                    "permalink": submission.permalink,
                    "error_type": type(e).__name__,
                    "error": str(e),
                    "when": utc_now_iso(),
                }, ensure_ascii=False) + "\n")
                err_f.flush()

            # Polite pacing between submissions (PRAW also rate limits internally)
            if args.inter_submission_sleep > 0:
                time.sleep(args.inter_submission_sleep + random.uniform(0.0, args.jitter_seconds))

    manifest.update({
        "finished_at": utc_now_iso(),
        "posts_seen": total,
        "posts_ok": ok,
        "posts_failed": failed,
        "comments_written_total": total_comments,
    })
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    logger.info("Done. Output in %s", run_dir)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
```

### How to run it

1. Install PRAW:

```bash
pip install praw
```

2. Set credentials (recommended via env vars):

```bash
export REDDIT_CLIENT_ID="..."
export REDDIT_CLIENT_SECRET="..."
export REDDIT_USER_AGENT="script:subreddit-dump:v1 (by u/YOUR_USERNAME)"
```

3. Run:

```bash
python dump_subreddit_threads.py --subreddit InventoryManagement --limit 500 --out ./out --resume
```

## Notes on why this works

* **Post cap**: even if you request more, the script clamps `--limit` to 1000 because most Reddit listings max out at ~1000 items. ([PRAW Documentation][1])
* **All comments**: `replace_more(limit=None)` keeps expanding until there are no `MoreComments` left (subject to `threshold`), and default behavior replaces only up to 32, so `None` is important. ([PRAW Documentation][2])
* **Rate limiting**: PRAW rate limits dynamically based on response headers, but if a 429 happens anyway, the script sleeps using `Retry-After` if present. ([PRAW Documentation][3])
* **API limit guidance**: Reddit’s Data API help docs state 100 QPM per OAuth client id (averaged over a window), so the script also sleeps a bit between submissions to reduce burstiness. ([Reddit Help][4])
* **Long ratelimit waits**: setting `ratelimit_seconds` higher lets PRAW auto-sleep longer when it sees a JSON ratelimit response, instead of raising immediately past the default short threshold. ([PRAW Documentation][5])

## Optional Script 2: merge outputs into a single JSONL

If you prefer one file you can stream-process later:

```python
#!/usr/bin/env python3
import argparse
import json
from pathlib import Path

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-dir", required=True, help="Path like out/<subreddit>_<timestamp>")
    p.add_argument("--out", required=True, help="Output JSONL path")
    args = p.parse_args()

    run_dir = Path(args.run_dir)
    threads_dir = run_dir / "threads"
    out_path = Path(args.out)

    with out_path.open("w", encoding="utf-8") as out_f:
        for fp in sorted(threads_dir.glob("*.json")):
            obj = json.loads(fp.read_text(encoding="utf-8"))
            out_f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    print(f"Wrote {out_path}")

if __name__ == "__main__":
    main()
```

---

If you want, I can adapt the main dumper to output a single normalized `events.jsonl` where each line is either `{"type":"submission", ...}` or `{"type":"comment", ...}`. That format is usually easier for analytics pipelines than nested comment arrays.

[1]: https://praw.readthedocs.io/en/latest/code_overview/other/listinggenerator.html?utm_source=chatgpt.com "ListingGenerator - PRAW 7.8.2.dev0 documentation"
[2]: https://praw.readthedocs.io/en/stable/code_overview/other/commentforest.html?utm_source=chatgpt.com "CommentForest - PRAW 7.7.1 documentation"
[3]: https://praw.readthedocs.io/en/latest/getting_started/multiple_instances.html?utm_source=chatgpt.com "Running Multiple Instances of PRAW - Read the Docs"
[4]: https://support.reddithelp.com/hc/en-us/articles/16160319875092-Reddit-Data-API-Wiki?utm_source=chatgpt.com "Reddit Data API Wiki - Reddit Help"
[5]: https://praw.readthedocs.io/en/stable/getting_started/configuration/options.html?utm_source=chatgpt.com "Configuration Options - PRAW 7.7.1 documentation"
