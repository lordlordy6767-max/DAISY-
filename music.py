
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

BASE_YDL = {
    'format': 'bestaudio/best',
    'quiet': True,
    'noplaylist': True,
    'default_search': 'auto',
    'source_address': '0.0.0.0',
    'socket_timeout': 10,
}

queues = {}
current = {}
loop_mode = {}
history = {} # guild_id -> list for loop queue

def get_queue(gid):
    if gid not in queues:
        queues[gid] = []
    return queues[gid]

def get_loop(gid):
    return loop_mode.get(gid, "off")

# --- SPOTIFY ---
def get_spotify_tracks(url):
    """Returns list of 'Artist - Title' strings. For track = 1, for playlist = up to 20"""
    # Try API first
    try:
        import spotipy
        from spotipy.oauth2 import SpotifyClientCredentials
        cid = os.getenv("SPOTIFY_CLIENT_ID")
        secret = os.getenv("SPOTIFY_CLIENT_SECRET")
        if cid and secret:
            sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials(client_id=cid, client_secret=secret))
            if "/track/" in url:
                tid = url.split("/track/")[1].split("?")[0].split("/")[0]
                t = sp.track(tid)
                return [f"{t['artists'][0]['name']} - {t['name']}"]
            if "/playlist/" in url:
                pid = url.split("/playlist/")[1].split("?")[0].split("/")[0]
                items = sp.playlist_tracks(pid, limit=20)['items']
                out = []
                for it in items:
                    tr = it.get('track')
                    if tr:
                        out.append(f"{tr['artists'][0]['name']} - {tr['name']}")
                return out
            if "/album/" in url:
                aid = url.split("/album/")[1].split("?")[0].split("/")[0]
                items = sp.album_tracks(aid, limit=20)['items']
                return [f"{t['artists'][0]['name']} - {t['name']}" for t in items]
    except Exception as e:
        print(f"Spotify API failed: {e}")

    # Fallback: embed page (no keys) - single track only
    try:
        embed_url = url.replace("open.spotify.com", "open.spotify.com/embed")
        r = requests.get(embed_url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        m = re.search(r'<title>(.*?)</title>', r.text, re.IGNORECASE | re.DOTALL)
        if m:
            title = m.group(1).replace(" | Spotify", "").strip()
            if title and title != "Spotify":
                return [title]
    except Exception as e:
        print(f"Spotify embed failed: {e}")
    return []

# --- FULL FALLBACK SEARCH ---
def search_with_all_fallbacks(query, is_url=False):
    if "open.spotify.com" in query:
        return ("spotify", query)

    # If direct URL, try it directly first, then as search
    if is_url:
        candidates = [query]
    else:
        candidates = [
            f"scsearch1:{query}",      # TRY 1: SoundCloud - best on Render
            f"scsearch1:{query}",      # retry SoundCloud once (sometimes flaky)
            f"ytsearch1:{query}",      # TRY 2: YouTube
            f"ytsearch1:{query}",      # retry YouTube
        ]

    # TRY 3: Audius - handled via yt-dlp generic, we try audius search via ytsearch fallback
    # TRY 4: Direct yt-dlp extraction as last resort

    for idx, source in enumerate(candidates):
        try:
            opts = dict(BASE_YDL)
            # For YouTube, try with cookies if you uploaded them (optional)
            # If you put cookies.txt in repo, yt-dlp will use it
            if os.path.exists("cookies.txt"):
                opts['cookiefile'] = "cookies.txt"

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(source, download=False)
                if 'entries' in info and info['entries']:
                    info = info['entries'][0]
                if info and 'url' in info:
                    print(f"✅ Found via source {idx+1}: {source} -> {info.get('title')}")
                    return (info.get('title', 'Unknown'), info['url'])
        except Exception as e:
            print(f"❌ Source {idx+1} failed {source}: {e}")
            continue  # Try next, DON'T crash

    # TRY 5: Audius via API (free, no block)
    if not is_url:
        try:
            r = requests.get(f"https://discoveryprovider.audius.co/v1/tracks/search?query={requests.utils.quote(query)}&app_name=DAISY", timeout=10)
            data = r.json().get('data', [])
            if data:
                # Audius gives stream URL, need to build it
                track = data[0]
                # Use yt-dlp to get audius track URL directly
                audius_url = f"https://audius.co/{track.get('handle')}/{track.get('slug')}" if track.get('handle') else None
                if audius_url:
                    with yt_dlp.YoutubeDL(BASE_YDL) as ydl:
                        info = ydl.extract_info(audius_url, download=False)
                        if info and 'url' in info:
                            return (info.get('title', track.get('title', 'Unknown')), info['url'])
        except Exception as e:
            print(f"❌ Audius failed: {e}")

    # TRY 6: If user gave direct mp3 link, try FFmpeg directly
    if is_url and (query.endswith(".mp3") or query.endswith(".m4a") or ".mp3?" in query):
        return (query.split("/")[-1][:60], query)

    return None
    
async def play_next(ctx):
    gid = ctx.guild.id
    queue = get_queue(gid)
    mode = get_loop(gid)

    if mode == "song" and gid in current:
        title, url = current[gid]
        queue.insert(0, (title, url))

    if not queue:
        return

    title, url = queue.pop(0)
    current[gid] = (title, url)

    if mode == "queue":
        queue.append((title, url))

    if gid not in history:
        history[gid] = []
    history[gid].append((title, url))

    try:
        # Get real audio stream URL with yt-dlp
        import yt_dlp
        import imageio_ffmpeg

        ydl_opts = {
            'format': 'bestaudio/best',
            'quiet': True,
            'noplaylist': True,
            'default_search': 'auto',
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if 'url' in info:
                audio_url = info['url']
            elif 'entries' in info and info['entries']:
                audio_url = info['entries'][0]['url']
            else:
                raise Exception("No audio URL found")

        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        source = discord.FFmpegOpusAudio(
            audio_url,
            executable=ffmpeg_path,
            **FFMPEG_OPTIONS
        )
        ctx.voice_client.play(source, after=lambda e: asyncio.run_coroutine_threadsafe(play_next(ctx), ctx.bot.loop))
        await ctx.send(f"🎵 Now playing: **{title}** | Loop: `{mode}`")
    except Exception as e:
        print(f"Play error: {e}")
        await ctx.send(f"⚠️ That song failed, trying next... ({e})")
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

        await ctx.send("DEBUG: Trying to join voice...")
        try:
            if ctx.voice_client is None:
                await ctx.author.voice.channel.connect()
                await ctx.send("DEBUG: Joined!")
            elif ctx.voice_client.channel != ctx.author.voice.channel:
                await ctx.voice_client.move_to(ctx.author.voice.channel)
                await ctx.send("DEBUG: Moved!")
        except Exception as e:
            await ctx.send(f"❌ JOIN FAILED: {e}")
            return

        # SPOTIFY - now supports playlist (up to 20)
        if "open.spotify.com" in query:
            await ctx.send("🔍 Spotify link detected...")
            names = await asyncio.to_thread(get_spotify_tracks, query)
            if not names:
                await ctx.send("❌ Couldn't read that Spotify link. Try `daisy play <song name>`")
                return
            await ctx.send(f"Found {len(names)} song(s) on Spotify. Searching SoundCloud → Audius → YouTube for each...")
            added = 0
            for name in names:
                result = await asyncio.to_thread(search_with_all_fallbacks, name, False)
                if result:
                    get_queue(ctx.guild.id).append(result)
                    added += 1
            if added == 0:
                await ctx.send("❌ Couldn't find any of those songs on any source.")
                return
            await ctx.send(f"➕ Added {added} song(s) from Spotify to queue.")
            if not (ctx.voice_client.is_playing() or ctx.voice_client.is_paused()):
                await play_next(ctx)
            return

        is_url = query.startswith("http")
        await ctx.send(f"🔍 Searching for **{query}**... trying SoundCloud → YouTube → Audius...")
        result = await asyncio.to_thread(search_with_all_fallbacks, query, is_url)
        if not result:
            await ctx.send("❌ Couldn't find that on SoundCloud, Audius, or YouTube. Try another song.")
            return
        title, url = result
        get_queue(ctx.guild.id).append((title, url))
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
            await ctx.send("🔁 Loop: **SONG**")
        elif cur == "song":
            loop_mode[gid] = "queue"
            await ctx.send("🔁 Loop: **QUEUE**")
        else:
            loop_mode[gid] = "off"
            await ctx.send("➡️ Loop: **OFF**")

    @bot.command(name="skip")
    async def skip(ctx):
        if ctx.voice_client and ctx.voice_client.is_playing():
            if get_loop(ctx.guild.id) == "song":
                loop_mode[ctx.guild.id] = "off"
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

    @bot.command(name="help", aliases=["list", "commands", "menu"])
    async def help_cmd(ctx):
        embed = discord.Embed(
            title="🌼 DAISY - Music Commands",
            description="Prefix: `daisy ` or `!`\nExample: `daisy play <song>`",
            color=0xFFC0CB
        )
        embed.add_field(name="🎵 Play", value="`daisy play <song / link>` - Play from SoundCloud / Audius / YouTube / Spotify", inline=False)
        embed.add_field(name="⏭️ Skip", value="`daisy skip` - Skip current song", inline=False)
        embed.add_field(name="⏸️ Pause / Resume", value="`daisy pause` - Pause\n`daisy resume` - Resume", inline=False)
        embed.add_field(name="🔁 Loop", value="`daisy loop` - Cycles: OFF → SONG → QUEUE → OFF", inline=False)
        embed.add_field(name="📜 Queue", value="`daisy queue` - Show queue", inline=False)
        embed.add_field(name="🎵 Now Playing", value="`daisy np` - Show what's playing now", inline=False)
        embed.add_field(name="🛑 Stop", value="`daisy stop` - Stop and leave VC", inline=False)
        embed.add_field(name="🔇 VC Admin", value="`daisy vcmute @user` - Mute in VC\n`daisy vcunmute @user` - Unmute in VC\n`daisy vckick @user` - Kick from VC\n*Admin only*", inline=False)
        embed.add_field(name="📋 List", value="`daisy list` - Show this menu", inline=False)
        embed.add_field(name="🏓 Ping", value="`daisy ping` - Check if DAISY is online", inline=False)
        embed.set_footer(text="DAISY • SoundCloud → Audius → YouTube fallback")
        await ctx.send(embed=embed)

    @bot.command(name="debug")
    async def debug_cmd(ctx):
        vc = ctx.voice_client
        me = ctx.guild.me
        author_vc = ctx.author.voice.channel if ctx.author.voice else None
        msg = (
            f"**DAISY VOICE DEBUG**\n"
            f"Bot connected: {vc is not None and vc.is_connected()}\n"
            f"Bot channel: {vc.channel.name if vc and vc.channel else 'None'}\n"
            f"Your channel: {author_vc.name if author_vc else 'None'}\n"
            f"Same channel: {bool(vc and author_vc and vc.channel == author_vc)}\n"
            f"Is playing: {vc.is_playing() if vc else False}\n"
            f"Is paused: {vc.is_paused() if vc else False}\n"
            f"Latency: {round(vc.latency*1000) if vc else 0}ms\n"
            f"Bot deafened: {me.voice.deaf if me.voice else '?'}\n"
            f"Bot muted: {me.voice.mute if me.voice else '?'}\n"
            f"Bot self-deaf: {me.voice.self_deaf if me.voice else '?'}\n"
            f"Members in bot VC: {[m.name for m in vc.channel.members] if vc and vc.channel else []}"
        )
        await ctx.send(msg)

        @bot.command(name="testtone")
    async def testtone_cmd(ctx):
        if not ctx.author.voice:
            await ctx.send("Join a VC first, then do `daisy testtone`")
            return
        if not ctx.voice_client:
            await ctx.author.voice.channel.connect()
        vc = ctx.voice_client
        if vc.is_playing():
            vc.stop()
        source = discord.FFmpegOpusAudio(
            "sine=frequency=440:duration=5",
            before_options="-f lavfi -re",
            options="-vn"
        )
        vc.play(source, after=lambda e: print(f"TESTTONE FINISHED error={e}"))
        await ctx.send("🔊 Playing OPUS test tone for 5 seconds... do you hear a BEEP? Say yes/no")
        
    @bot.command(name="ping")
    async def ping(ctx):
        latency = round(bot.latency * 1000)
        embed = discord.Embed(
            title="🌼 DAISY is Online!",
            description=f"🏓 Pong! `{latency}ms`\n🎵 Ready to play music!",
            color=0xFFC0CB
        )
        await ctx.send(embed=embed)
    @bot.command(name="vcmute")
    @commands.has_permissions(administrator=True)
    async def vcmute(ctx, member: discord.Member):
        if not member.voice or not member.voice.channel:
            return await ctx.send(f"{member.mention} is not in a VC.")
        await member.edit(mut    @bot.command(name="testtone")
    async def testtone_cmd(ctx):
        if not ctx.author.voice:
            await ctx.send("Join a VC first, then do `daisy testtone`")
            return
        if not ctx.voice_client:
            await ctx.author.voice.channel.connect()
        vc = ctx.voice_client
        if vc.is_playing():
            vc.stop()
        source = discord.FFmpegOpusAudio(
            "sine=frequency=440:duration=5",
            before_options="-f lavfi -re",
            options="-vn"
        )
        vc.play(source, after=lambda e: print(f"TESTTONE FINISHED error={e}"))
        await ctx.send("🔊 Playing OPUS test tone for 5 seconds... do you hear a BEEP? Say yes/no")e=True)
        await ctx.send(f"🔇 {member.mention} muted in VC by {ctx.author.mention}")

    @bot.command(name="vcunmute")
    @commands.has_permissions(administrator=True)
    async def vcunmute(ctx, member: discord.Member):
        if not member.voice or not member.voice.channel:
            return await ctx.send(f"{member.mention} is not in a VC.")
        await member.edit(mute=False)
        await ctx.send(f"🔊 {member.mention} unmuted in VC by {ctx.author.mention}")

    @bot.command(name="vckick")
    @commands.has_permissions(administrator=True)
    async def vckick(ctx, member: discord.Member):
        if not member.voice or not member.voice.channel:
            return await ctx.send(f"{member.mention} is not in a VC.")
        await member.move_to(None)
        await ctx.send(f"👢 {member.mention} kicked from VC by {ctx.author.mention}")

    @vcmute.error
    async def vcmute_error(ctx, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ Only admins can use this.")

    @vcunmute.error
    async def vcunmute_error(ctx, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ Only admins can use this.")

    @vckick.error
    async def vckick_error(ctx, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ Only admins can use this.")
