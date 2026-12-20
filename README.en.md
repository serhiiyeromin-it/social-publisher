# social-publisher

A small Python tool that publishes **one video with one command** to **YouTube**, **Instagram** and **Facebook** using the official APIs (YouTube Data API v3, Meta Graph API), with no browser automation.

## Structure

```
              publish.py   (asks for channel, video, texts, schedule; dry run first, then confirmation)
                  |
       +----------+-----------+
       |                      |
youtube_uploader.py     meta_uploader.py      meta_replies.py (optional)
YouTube Data API v3     Instagram Reels +     template replies to simple comments
multiple channels       Facebook Pages
```

The uploaders are deliberately standalone files (no imports between them); `publish.py` runs them as separate processes, so one failing service never blocks the others.

## Features

- Dry run by default: nothing is uploaded without `--publish`.
- Multiple channels/accounts per platform, one token each.
- Duplicate protection via SHA-1 of the video per account (`--force` to override).
- "AI-generated" disclosure label where the API supports it, with a clear fallback message.
- YouTube: scheduled publishing (`--publish-at`, Berlin time), tags from hashtags, resumable upload with retries, readable quota errors.
- Facebook: Reel (vertical) or normal video (horizontal), chosen by aspect ratio.
- Secrets stay out of the repo and out of logs; tokens are never printed or put in URLs.
- Unit tests (`pytest`) run in GitHub Actions.

## Status

YouTube and Facebook uploads are tested in real use. Instagram Reels follow the official flow (container, upload, publish); real-world testing is in progress.

## Setup and usage

See the German [README.md](README.md) (commands are identical): `pip install -r requirements.txt`, copy `.env.example` to `.env.meta`, put the Google OAuth client in `client_secret.json`, run `python youtube_uploader.py login --account <name>` once per channel, then `python publish.py`.

## Limits

No queue or UI; Instagram/Facebook publish immediately (scheduling is YouTube only); personal Facebook profiles are not reachable via the API; YouTube quota is 10,000 units per Google Cloud project per day (an upload costs 1,600).

## License

All rights reserved, see [LICENSE](LICENSE). Viewing for information and application purposes is allowed.
