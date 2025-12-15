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
