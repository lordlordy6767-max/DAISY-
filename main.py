import os
from threading import Thread
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"DAISY is alive!")
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass

def keep_alive():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()

Thread(target=keep_alive, daemon=True).start()
import os
import discord
from discord.ext import commands
import music

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.guilds = True
intents.members = True

bot = commands.Bot(command_prefix=["daisy ", "daisy", "Daisy ", "!"], intents=intents, help_command=None)

@bot.event
async def on_ready():
    print(f"DAISY ONLINE as {bot.user}")
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.listening, name="daisy play"))

# Load music file (flat, no cogs)
music.setup(bot)

bot.run(os.getenv("DISCORD_TOKEN"))
