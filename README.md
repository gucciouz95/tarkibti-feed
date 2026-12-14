# tarkibti-feed

Daily match feed for the Tarkibti Android app (satellite dish / match guide).

- `feed/matches.json` — generated match data (yesterday / today / tomorrow,
  Africa/Cairo) with broadcasting channels per satellite from a curated
  rights mapping. Regenerated every 30 minutes during match hours by
  GitHub Actions.
- `tools/feed/generate_feed.py` — the generator (Python stdlib only).
- `privacy-policy.md` — privacy policy for the Tarkibti app.

No personal data is collected or stored in this repository.
