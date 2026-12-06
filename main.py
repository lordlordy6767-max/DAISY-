import os
import discord
from discord.ext import commands
import music

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.guilds = True

bot = commands.Bot(command_prefix=["daisy ", "daisy", "Daisy ", "!"], intents=intents, help_command=None)

@bot.event
async def on_ready():
    print(f"DAISY ONLINE as {bot.user}")
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.listening, name="daisy play"))

# Load music file (flat, no cogs)
music.setup(bot)

bot.run(os.getenv("DISCORD_TOKEN"))
