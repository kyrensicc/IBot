import os
import re
import io
import time
import asyncio
import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv

import storage
from instagram_checker import check_instagram_status, get_usage, reset_usage
from card_renderer import render_profile_card_png

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
CHECK_INTERVAL_SECONDS = int(os.getenv("CHECK_INTERVAL_SECONDS", "600"))  # default 10 min
SEVEN_DAYS_SECONDS = 7 * 24 * 60 * 60

# Message Content Intent is required for prefix ("!") commands to read
# arguments from the message text. Enable it in the Discord Developer
# Portal under your app's Bot tab, or these commands won't parse input.
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)


def extract_username(raw: str) -> str:
    """Pull a bare Instagram username out of a raw handle or URL.

    Handles inputs like:
      username
      @username
      instagram.com/username
      https://www.instagram.com/username/
      https://instagram.com/username?hl=en
    """
    raw = raw.strip()

    match = re.search(r'instagram\.com/([A-Za-z0-9_.]+)', raw, re.IGNORECASE)
    if match:
        return match.group(1)

    return raw.lstrip('@/').split('/')[0].split('?')[0]


def format_elapsed(seconds: float) -> str:
    """Turn a duration in seconds into 'X hours, Y minutes, Z seconds'."""
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours} hours, {minutes} minutes, {secs} seconds"


def build_profile_card_embed(username: str, result, show_bio: bool = True) -> discord.Embed:
    """Builds an embed styled like Instagram's own link-preview card:
    profile pic, username, post/follower/following counts, full name, and
    optionally the bio."""
    followers = result.data.get("edge_followed_by", {}).get("count", "?")
    following = result.data.get("edge_follow", {}).get("count", "?")
    posts = result.data.get("edge_owner_to_timeline_media", {}).get("count", "?")
    full_name = result.data.get("full_name") or ""
    bio = result.data.get("biography") or ""
    pic_url = result.data.get("profile_pic_url_hd") or result.data.get("profile_pic_url")

    stats_line = f"**{posts}** posts \u2003 **{followers}** followers \u2003 **{following}** following"
    description_parts = [stats_line]
    if full_name:
        description_parts.append(full_name)
    if show_bio and bio:
        description_parts.append(bio)

    embed = discord.Embed(
        color=discord.Color.from_rgb(0, 0, 0),
        description="\n".join(description_parts),
        url=f"https://www.instagram.com/{username}",
    )
    embed.set_author(name=username, url=f"https://www.instagram.com/{username}")
    if pic_url:
        embed.set_thumbnail(url=pic_url)
    return embed


class ProfileLinkView(discord.ui.View):
    """A single 'Follow' link button pointing to the real Instagram profile,
    mirroring Instagram's own link-preview button."""

    def __init__(self, username: str):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="Follow",
            url=f"https://www.instagram.com/{username}",
            style=discord.ButtonStyle.link,
        ))


def build_profile_embed(username: str, result, title: str, color: discord.Color, footer_text: str = None) -> discord.Embed:
    """Builds the rich profile embed (same info as !check) for an active account."""
    followers = result.data.get("edge_followed_by", {}).get("count", "?")
    following = result.data.get("edge_follow", {}).get("count", "?")
    posts = result.data.get("edge_owner_to_timeline_media", {}).get("count", "?")
    full_name = result.data.get("full_name") or "—"
    bio = result.data.get("biography") or ""
    pic_url = result.data.get("profile_pic_url_hd") or result.data.get("profile_pic_url")

    embed = discord.Embed(title=title, description=bio, color=color, url=f"https://www.instagram.com/{username}")
    embed.add_field(name="Full name", value=full_name, inline=True)
    embed.add_field(name="Followers", value=followers, inline=True)
    embed.add_field(name="Following", value=following, inline=True)
    embed.add_field(name="Posts", value=posts, inline=True)
    if pic_url:
        embed.set_thumbnail(url=pic_url)
    if footer_text:
        embed.set_footer(text=footer_text)
    return embed


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (id: {bot.user.id})")
    if not monitor_accounts.is_running():
        monitor_accounts.start()


@bot.command(name="check")
async def check(ctx: commands.Context, *usernames: str):
    """!check <username> [username2 username3 ...] — check the current
    status of one or more Instagram usernames."""
    if not usernames:
        await ctx.send("⚠️ Give me at least one username, e.g. `!check user1 user2`.")
        return

    failed = []
    for raw_username in usernames:
        username = extract_username(raw_username)
        try:
            result = await asyncio.to_thread(check_instagram_status, username)
        except RuntimeError as e:
            failed.append(f"{username} ({str(e)[:100]})")
            continue

        if result.is_active:
            try:
                png_bytes = await asyncio.to_thread(render_profile_card_png, username, result)
                file = discord.File(io.BytesIO(png_bytes), filename=f"{username}.png")
                await ctx.send(content=f"✅ **{username}** is active", file=file, view=ProfileLinkView(username))
            except RuntimeError as e:
                # Fall back to the embed card if rendering fails, so !check
                # never goes silent just because the image renderer broke.
                print(f"[check] card render failed for '{username}': {e}")
                embed = build_profile_card_embed(username, result, show_bio=False)
                await ctx.send(content=f"✅ **{username}** is active", embed=embed, view=ProfileLinkView(username))
        else:
            await ctx.send(f"🚫 **{username}** appears to be banned/unavailable.")

    if failed:
        await ctx.send(f"⚠️ Couldn't check: {', '.join(failed)}")


@bot.command(name="unban")
async def unban(ctx: commands.Context, *usernames: str):
    """!unban <username> [username2 username3 ...] — starts tracking one or
    more accounts until each is unbanned or 7 days pass with no change,
    whichever comes first for that account."""
    if not usernames:
        await ctx.send("⚠️ Give me at least one username, e.g. `!unban user1 user2`.")
        return

    already_tracked = storage.list_tracked(ctx.channel.id)

    started = []
    failed = []
    already = []
    for raw_username in usernames:
        username = extract_username(raw_username).lower()

        if username in already_tracked:
            tracked_since = already_tracked[username].get("tracked_since", time.time())
            elapsed = format_elapsed(time.time() - tracked_since)
            already.append(f"**{username}** — already being monitored (started {elapsed} ago)")
            continue

        try:
            result = await asyncio.to_thread(check_instagram_status, username)
        except RuntimeError as e:
            failed.append(f"{username} ({str(e)[:100]})")
            continue

        if result.is_active:
            try:
                png_bytes = await asyncio.to_thread(render_profile_card_png, username, result)
                file = discord.File(io.BytesIO(png_bytes), filename=f"{username}.png")
                await ctx.send(content=f"✅ **{username}** is already active — not tracking.", file=file, view=ProfileLinkView(username))
            except RuntimeError as e:
                print(f"[unban] card render failed for '{username}': {e}")
                embed = build_profile_card_embed(username, result, show_bio=False)
                await ctx.send(content=f"✅ **{username}** is already active — not tracking.", embed=embed, view=ProfileLinkView(username))
        else:
            storage.track(ctx.channel.id, username, result.status)
            started.append(username)
            await ctx.send(f"🚫 **{username}** appears to be banned/unavailable — now monitoring.")

    if started:
        embed = discord.Embed(
            title="Monitoring Started",
            description=f"Monitoring for **{len(started)}** username{'s' if len(started) != 1 else ''} has started.",
            color=discord.Color.red(),
        )
        await ctx.send(embed=embed)

    if already:
        embed = discord.Embed(
            title="Already Being Monitored",
            description="\n".join(already),
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)

    if failed:
        await ctx.send(f"⚠️ Couldn't start tracking: {', '.join(failed)}")


@bot.command(name="untrack")
async def untrack(ctx: commands.Context, *usernames: str):
    """!untrack <username> [username2 username3 ...] — stop monitoring one
    or more Instagram usernames in this channel."""
    if not usernames:
        await ctx.send("⚠️ Give me at least one username, e.g. `!untrack user1 user2`.")
        return

    removed = []
    not_found = []
    for raw_username in usernames:
        username = extract_username(raw_username).lower()
        if storage.untrack(ctx.channel.id, username):
            removed.append(username)
        else:
            not_found.append(username)

    if removed:
        await ctx.send(f"🛑 Stopped tracking: {', '.join(f'**{u}**' for u in removed)}")
    if not_found:
        await ctx.send(f"⚠️ Not being tracked here: {', '.join(f'**{u}**' for u in not_found)}")


@bot.command(name="list")
async def list_tracked(ctx: commands.Context):
    """!list — shows accounts currently being monitored (red) and accounts
    that have been unbanned (green) in this channel."""
    tracked = storage.list_tracked(ctx.channel.id)
    recovered = storage.list_recovered(ctx.channel.id)

    if not tracked and not recovered:
        await ctx.send("No accounts are being tracked in this channel yet.")
        return

    if tracked:
        lines = []
        for username, info in tracked.items():
            tracked_since = info.get("tracked_since", time.time())
            elapsed = format_elapsed(time.time() - tracked_since)
            lines.append(f"🚫 **{username}** — monitoring for {elapsed}")
        embed = discord.Embed(
            title="Currently Monitoring",
            description="\n".join(lines),
            color=discord.Color.red(),
        )
        await ctx.send(embed=embed)

    if recovered:
        lines = []
        for username, info in recovered.items():
            recovered_at = info.get("recovered_at", time.time())
            elapsed = format_elapsed(time.time() - recovered_at)
            lines.append(f"✅ **{username}** — unbanned {elapsed} ago")
        embed = discord.Embed(
            title="Unbanned",
            description="\n".join(lines),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)


@bot.command(name="usage")
@commands.has_permissions(administrator=True)
async def usage(ctx: commands.Context):
    """!usage — (admin only) shows how many RapidAPI calls have been made
    since tracking started."""
    data = get_usage()
    since = format_elapsed(time.time() - data.get("since", time.time()))
    embed = discord.Embed(
        title="API Usage",
        description=f"**{data.get('count', 0)}** requests made\nTracking for {since}",
        color=discord.Color.blue(),
    )
    try:
        await ctx.author.send(embed=embed)
        if ctx.guild is not None:
            await ctx.send("📬 Sent you the usage stats in DMs.")
    except discord.Forbidden:
        await ctx.send("⚠️ Couldn't DM you — check your privacy settings allow DMs from server members, then try again.")


@usage.error
async def usage_error(ctx: commands.Context, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("🚫 This command is admin-only.")
    else:
        raise error


@bot.command(name="usagereset")
@commands.has_permissions(administrator=True)
async def usage_reset(ctx: commands.Context):
    """!usagereset — (admin only) resets the API usage counter to 0.
    Useful at the start of a new billing cycle."""
    reset_usage()
    await ctx.send("✅ API usage counter reset to 0.")


@usage_reset.error
async def usage_reset_error(ctx: commands.Context, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("🚫 This command is admin-only.")
    else:
        raise error


@tasks.loop(seconds=CHECK_INTERVAL_SECONDS)
async def monitor_accounts():
    data = storage.all_tracked()
    for channel_id_str, accounts in data.items():
        channel_id = int(channel_id_str)
        channel = bot.get_channel(channel_id)
        if channel is None:
            continue

        # list() so we can safely untrack mid-iteration without mutating
        # the dict we're looping over
        for username, info in list(accounts.items()):
            last_status = info.get("last_status")
            tracked_since = info.get("tracked_since", time.time())
            elapsed = time.time() - tracked_since

            # Give up after 7 days if nothing has changed
            if elapsed >= SEVEN_DAYS_SECONDS:
                storage.untrack(channel_id, username)
                embed = discord.Embed(
                    title="Monitoring Stopped",
                    description=(
                        f"No status change for **{username}** after {format_elapsed(elapsed)}. "
                        f"Use `!unban {username}` again if you want to keep watching it."
                    ),
                    color=discord.Color.orange(),
                )
                await channel.send(embed=embed)
                continue

            try:
                result = await asyncio.to_thread(check_instagram_status, username)
            except RuntimeError as e:
                print(f"Error checking {username}: {e}")
                continue

            if result.status != last_status:
                storage.update_status(channel_id, username, result.status)

                if result.is_active:
                    content = (
                        f"*Account Recovered | @{username} 🏆✅*\n"
                        f"⏱️ *Time taken: {format_elapsed(elapsed)}*"
                    )
                    try:
                        png_bytes = await asyncio.to_thread(render_profile_card_png, username, result)
                        file = discord.File(io.BytesIO(png_bytes), filename=f"{username}.png")
                        await channel.send(content=content, file=file, view=ProfileLinkView(username))
                    except RuntimeError as e:
                        print(f"[monitor_accounts] card render failed for '{username}': {e}")
                        embed = build_profile_card_embed(username, result, show_bio=False)
                        await channel.send(content=content, embed=embed, view=ProfileLinkView(username))
                    # Auto-stop tracking now that it's recovered, and log it
                    # to recovered history so !list can show it
                    storage.untrack(channel_id, username)
                    storage.mark_recovered(channel_id, username)
                else:
                    embed = discord.Embed(
                        title=f"Account Banned | @{username} 🚫",
                        description=f"⏱️ Time active: {format_elapsed(elapsed)}",
                        color=discord.Color.red(),
                        url=f"https://www.instagram.com/{username}",
                    )
                    await channel.send(embed=embed)


@monitor_accounts.before_loop
async def before_monitor():
    await bot.wait_until_ready()


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN is not set. Add it to your .env file.")
    bot.run(TOKEN)
