# Reddit Subreddit Dumper

Scripts to download Reddit posts and comments from a subreddit using PRAW (Python Reddit API Wrapper).

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Create Reddit API credentials

1. Go to https://www.reddit.com/prefs/apps
2. Click "create another app..."
3. Select "script" as the app type
4. Fill in name and redirect URI (use `http://localhost:8080` for scripts)
5. Note your `client_id` (under the app name) and `client_secret`

### 3. Set environment variables

```bash
export REDDIT_CLIENT_ID="your_client_id"
export REDDIT_CLIENT_SECRET="your_client_secret"
export REDDIT_USER_AGENT="script:subreddit-dump:v1 (by u/YOUR_USERNAME)"
```

Or pass them as command-line arguments.

## Scripts

### dump_subreddit_threads.py

Downloads posts and all their comments from a subreddit.

**Basic usage:**
```bash
python dump_subreddit_threads.py --subreddit InventoryManagement --limit 500
```

**All options:**
```bash
python dump_subreddit_threads.py \
  --subreddit InventoryManagement \
  --limit 500 \
  --out ./out \
  --resume \
  --log-level INFO
```

| Option | Default | Description |
|--------|---------|-------------|
| `--subreddit` | required | Subreddit name without `r/` |
| `--limit` | 1000 | Number of posts to fetch (max 1000) |
| `--out` | `out` | Output base directory |
| `--resume` | false | Skip threads that already exist |
| `--client-id` | env var | Reddit API client ID |
| `--client-secret` | env var | Reddit API client secret |
| `--user-agent` | env var | Reddit API user agent |
| `--log-level` | INFO | DEBUG, INFO, WARNING, ERROR |
| `--ratelimit-seconds` | 900 | Max seconds PRAW will auto-sleep on rate limits |
| `--timeout` | 30 | HTTP request timeout in seconds |
| `--max-retries` | 8 | Max retries for failed requests |
| `--inter-submission-sleep` | 0.25 | Seconds to wait between posts |
| `--comment-sort` | new | Comment sort order (new, top, etc.) |

**Output structure:**
```
out/<subreddit>_<timestamp>/
├── submissions.jsonl    # One JSON object per post (metadata only)
├── threads/
│   ├── <post_id>.json   # Full post with all comments
│   ├── <post_id>.json
│   └── ...
├── errors.jsonl         # Any failed posts
└── manifest.json        # Run configuration and summary
```

### merge_threads.py

Merges all thread JSON files into a single JSONL file for easier processing.

**Usage:**
```bash
python merge_threads.py \
  --run-dir out/InventoryManagement_20241215T120000Z \
  --out all_threads.jsonl
```

| Option | Description |
|--------|-------------|
| `--run-dir` | Path to a dump run directory |
| `--out` | Output JSONL file path |

**Output format:**
Each line is a complete thread:
```json
{"submission": {"id": "abc123", "title": "...", ...}, "comments": [{"id": "xyz", "body": "...", ...}, ...]}
```

## Example workflow

```bash
# 1. Dump the last 500 posts from r/InventoryManagement
python dump_subreddit_threads.py --subreddit InventoryManagement --limit 500

# 2. Check the output directory
ls out/

# 3. Merge into a single file
python merge_threads.py \
  --run-dir out/InventoryManagement_20241215T120000Z \
  --out inventory_management.jsonl

# 4. If interrupted, resume with --resume flag
python dump_subreddit_threads.py --subreddit InventoryManagement --limit 500 --resume
```

## Rate limiting

The scripts handle Reddit's rate limits automatically:
- PRAW's built-in rate limiting (100 queries/minute for free OAuth)
- Exponential backoff on 429 errors
- Configurable sleep between submissions
- Retry logic for transient failures

## Limitations

- Reddit API returns a maximum of ~1000 posts per listing
- For subreddits with more history, you may need third-party archives
- Deleted content cannot be retrieved
