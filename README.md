# Instagram Status Discord Bot

Tracks Instagram usernames and posts an update in Discord when their status
changes between **active** and **unavailable** (banned, deactivated, or deleted).

## How status detection works

This bot uses the `instagram120` API on RapidAPI. That API does not expose a
distinct "banned" flag — a banned, deactivated, and deleted account all return
the same "link not found" response. So the bot reports two states:

- ✅ **active** — profile data was returned normally
- 🚫 **unavailable** — the API returned `"success": false` (covers banned,
  deactivated, deleted, or never-existed accounts — these can't be told apart)

## Commands

- `/check <username>` — one-off status check
- `/track <username>` — start monitoring in the current channel; posts here when status changes
- `/untrack <username>` — stop monitoring
- `/list` — show what's tracked in the current channel

## Setup

1. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env` and fill in your values:
   ```
   cp .env.example .env
   ```
   - `DISCORD_TOKEN` — from the Discord Developer Portal (Bot page)
   - `RAPIDAPI_KEY` — from your RapidAPI account for the instagram120 API
   - `CHECK_INTERVAL_MINUTES` — how often to poll tracked accounts (default 15)

3. Run the bot:
   ```
   python bot.py
   ```

## Notes on the RapidAPI plan

Free/low tiers on RapidAPI have limited monthly requests. Each tracked
account uses one request per polling cycle, per account. With a 1000/month
plan and a 15-minute interval, you can comfortably track a handful of
accounts — do the math for your specific tier before tracking many:

```
requests_per_month ≈ (accounts tracked) × (30 × 24 × 60 / interval_minutes)
```

If you hit the plan's rate limit, the bot will log the error and skip that
check rather than crash — it'll pick back up on the next cycle.

## Security

Never commit your `.env` file or share your `RAPIDAPI_KEY` / `DISCORD_TOKEN`
in chat, screenshots, or public repos. If a key is ever exposed, reset it
immediately in the RapidAPI dashboard / Discord Developer Portal.
