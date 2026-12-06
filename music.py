import asyncio
import os
import discord
from discord.ext import commands
import yt_dlp
import re
import requests

FFMPEG_OPTIONS = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
    'options': '-vn'
}
YDL_OPTIONS = {
    'format': 'bestaudio/best',
    'quiet': True,
    'noplaylist': True,
    'default_search': 'auto',
    'source_address': '0.0.0.0',
}

queues = {}
current = {}
loop_mode = {}  # guild_id -> "off" / "song" / "queue"

def get_queue(guild_id):
    if guild_id not in queues:
        queues[guild_id] = []
    return queues[guild_id]

def get_loop(guild_id):
    return loop_mode.get(guild_id, "off")

# --- SPOTIFY: Get song name from link ---
def get_spotify_name(url):
    # Try 1: Spotify API if you added keys (best)
    try:
        import spotipy
        from spotipy.oauth2 import SpotifyClientCredentials
        cid = os.getenv("SPOTIFY_CLIENT_ID")
        secret = os.getenv("SPOTIFY_CLIENT_SECRET")
        if cid and secret:
            sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials(client_id=cid, client_secret=secret))
            # Track
            if "/track/" in url:
                track_id = url.split("/track/")[1].split("?")[0].split("/")[0]
                t = sp.track(track_id)
                return f"{t['artists'][0]['name']} - {t['name']}"
            # Playlist - just get first track for now
            if "/playlist/" in url:
                pid = url.split("/playlist/")[1].split("?")[0].split("/")[0]
                items = sp.playlist_tracks(pid, limit=1)['items']
                if items:
                    t = items[0]['track']
                    return f"{t['artists'][0]['name']} - {t['name']}"
    except Exception as e:
        print(f"Spotify API failed: {e}")

    # Try 2: No API keys - use Spotify embed page (works without login)
    try:
        # https://open.spotify.com/embed/track/xxx
        embed_url = url.replace("open.spotify.com", "open.spotify.com/embed")
        r = requests.get(embed_url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        # Title is in <title> or meta
        m = re.search(r'<title>(.*?)</title>', r.text, re.IGNORECASE | re.DOTALL)
        if m:
            title = m.group(1).replace(" | Spotify", "").strip()
            if title and title != "Spotify":
                return title
    except Exception as e:
        print(f"Spotify embed failed: {e}")

    return None

def search_with_fallback(query, is_url=False):
    if "open.spotify.com" in query:
        return ("spotify", query)

    sources = []
    if is_url:
        sources = [query]
    else:
        sources = [
            f"scsearch1:{query}",
            f"ytsearch1:{query}",
        ]

    for source in sources:
        try:
            with yt_dlp.YoutubeDL(YDL_OPTIONS) as ydl:
                info = ydl.extract_info(source, download=False)
                if 'entries' in info and info['entries']:
                    info = info['entries'][0]
                if info and 'url' in info:
                    return (info.get('title', 'Unknown'), info['url'])
        except Exception as e:
            print(f"Source failed {source}: {e}")
            continue
    return None

async def play_next(ctx):
    guild_id = ctx.guild.id
    queue = get_queue(guild_id)
    mode = get_loop(guild_id)

    # LOOP SONG: replay same song
    if mode == "song" and guild_id in current:
        # current stores (title, url)
        title, url = current[guild_id]
        # Re-queue it at front
        queue.insert(0, (title, url))
    # LOOP QUEUE: if queue empty but we had a song, it will be re-added by caller

    if not queue:
        # If loop queue and we have history, we need to handle in play command
        # For simplicity, just stop
        return

    title, url = queue.pop(0)
    current[guild_id] = (title, url)

    # For LOOP QUEUE: put it back at end so it repeats
    if mode == "queue":
        queue.append((title, url))

    try:
        source = discord.FFmpegPCMAudio(url, **FFMPEG_OPTIONS)
        ctx.voice_client.play(source, lambda e: asyncio.run_coroutine_threadsafe(play_next(ctx), ctx.bot.loop))
        await ctx.send(f"🎵 Now playing: **{title}** | Loop: `{mode}`")
    except Exception as e:
        print(f"Play error: {e}")
        await ctx.send("⚠️ That song failed, skipping...")
        await play_next(ctx)

def setup(bot):

    @bot.command(name="play")
    async def play(ctx, *, query=None):
        if not query:
            await ctx.send("Usage: `daisy play <song name or link>`")
            return
        if not ctx.author.voice:
            await ctx.send("Join a voice channel first!")
            return
        if ctx.voice_client is None:
            await ctx.author.voice.channel.connect()
        elif ctx.voice_client.channel != ctx.author.voice.channel:
            await ctx.voice_client.move_to(ctx.author.voice.channel)

        # SPOTIFY LINK HANDLING
        if "open.spotify.com" in query:
            await ctx.send("🔍 Spotify link detected, getting song name...")
            name = await asyncio.to_thread(get_spotify_name, query)
            if not name:
                await ctx.send("❌ Couldn't read that Spotify link. Try `daisy play <song name>`")
                return
            await ctx.send(f"Found on Spotify: **{name}** - searching SoundCloud/YouTube...")
            query = name
            is_url = False
        else:
            is_url = query.startswith("http")

        await ctx.send(f"🔍 Searching for **{query}**...")

        result = await asyncio.to_thread(search_with_fallback, query, is_url)
        if not result:
            await ctx.send("❌ Couldn't find that on any source. Try another song.")
            return

        title, url = result
        queue = get_queue(ctx.guild.id)
        queue.append((title, url))

        if ctx.voice_client.is_playing() or ctx.voice_client.is_paused():
            await ctx.send(f"➕ Added to queue: **{title}**")
        else:
            await play_next(ctx)

    @bot.command(name="loop")
    async def loop(ctx):
        gid = ctx.guild.id
        cur = get_loop(gid)
        if cur == "off":
            loop_mode[gid] = "song"
            await ctx.send("🔁 Loop: **SONG** - repeating current song")
        elif cur == "song":
            loop_mode[gid] = "queue"
            await ctx.send("🔁 Loop: **QUEUE** - repeating whole queue")
        else:
            loop_mode[gid] = "off"
            await ctx.send("➡️ Loop: **OFF**")

    @bot.command(name="skip")
    async def skip(ctx):
        if ctx.voice_client and ctx.voice_client.is_playing():
            # If loop song is on, turn it off for this skip so it doesn't replay same song
            if get_loop(ctx.guild.id) == "song":
                loop_mode[ctx.guild.id] = "off"
                await ctx.send("Loop song turned off for skip.")
            ctx.voice_client.stop()
            await ctx.send("⏭️ Skipped!")
        else:
            await ctx.send("Nothing playing.")

    @bot.command(name="stop")
    async def stop(ctx):
        if ctx.voice_client:
            get_queue(ctx.guild.id).clear()
            loop_mode[ctx.guild.id] = "off"
            await ctx.voice_client.disconnect()
            await ctx.send("🛑 Stopped and left VC.")
        else:
            await ctx.send("I'm not in VC.")

    @bot.command(name="queue")
    async def queue_cmd(ctx):
        q = get_queue(ctx.guild.id)
        if not q and ctx.guild.id not in current:
            await ctx.send("Queue is empty.")
            return
        msg = ""
        if ctx.guild.id in current:
            msg += f"**Now:** {current[ctx.guild.id][0]} | Loop: `{get_loop(ctx.guild.id)}`\n\n"
        for i, (t, _) in enumerate(q[:10], 1):
            msg += f"{i}. {t}\n"
        await ctx.send(msg or "Queue is empty.")

    @bot.command(name="pause")
    async def pause(ctx):
        if ctx.voice_client and ctx.voice_client.is_playing():
            ctx.voice_client.pause()
            await ctx.send("⏸️ Paused.")

    @bot.command(name="resume")
    async def resume(ctx):
        if ctx.voice_client and ctx.voice_client.is_paused():
            ctx.voice_client.resume()
            await ctx.send("▶️ Resumed.")

    @bot.command(name="np")
    async def np(ctx):
        if ctx.guild.id in current:
            await ctx.send(f"🎵 Now playing: **{current[ctx.guild.id][0]}** | Loop: `{get_loop(ctx.guild.id)}`")
        else:
            await ctx.send("Nothing playing.")
