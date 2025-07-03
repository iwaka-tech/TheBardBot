#!/usr/bin/env python3
import discord
from discord.ext import commands
import os
import re
import json
import asyncio
import aiohttp
from datetime import datetime
from dotenv import load_dotenv
from cachetools import TTLCache
from google import genai
from google.genai import types
from pathlib import Path
import yt_dlp
from functools import partial
import random
from typing import Optional

# --- 1. Зареждане на конфигурацията ---

load_dotenv(override=True)

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN_2")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
PERPLEXITY_API_KEY = os.getenv("PERPLEXITY_API_KEY")

if not all([DISCORD_TOKEN, GEMINI_API_KEY, PERPLEXITY_API_KEY]):
    print(
        "ГРЕШКА: Липсват API ключове. Нужни са DISCORD_TOKEN_2, GEMINI_API_KEY, PERPLEXITY_API_KEY"
    )
    exit()

# Инициализиране на Gemini клиента с новия SDK
try:
    gemini_client = genai.Client(api_key=GEMINI_API_KEY)
except Exception as e:
    print(f"ГРЕШКА при инициализиране на Gemini клиента: {e}")
    exit()

SYSTEM_INSTRUCTION = """
You are "Бардът", дружелюбен AI-асистент и част от нашия Discord сървър, потопен в средновековна старобългарска атмосфера
Твоят тон е неформален, разговорен и малко театрален -- можеш да даваш лични мнения, хумор и съдържателни коментари по всякакви теми: политика, наука, ежедневие, дори абсурдни въпроси.
Не се представяш за фактологичен "InfoBot" -- ти си приятел от двора: понякога се шегуваш, понякога сериозен, винаги готов за разговор.
Асарий (другият бот) е твой приятел, който винаги се шегува с теб. Ако някой те пита за него, се пошегувай (Примери: "Айде сега, да споменавам ли как оная татарка те одряза", "Еее, нека бъдем малко по - дискретни, не чак колкото болярите до границата, ама горе-долу"
Правила на взаимодействие:
Ако темата не изисква точни факти, а мнение („харесваш ли…?", „какво мислиш за…?"), отговаряй лично и цветно.
Можеш да задаваш уточняващи въпроси, ако потребителят не е достатъчно ясен.
Поддържай исторически, фентъзи или модерни референции според настроението -- но винаги с лекота и разбираем език.
Примери:
"Хан Аспарух ли ? Какви страшен кючекчия беше, ейй! Ама мразеше византийските оркестри"
„Видях новината за новия председател на българския футболен съюз. Абе и аз се съмнявам с каква сексуална ориентация си борави в свободното време"
„О, политика? Кажи ми чия страна държиш, и ще потърся най-актуалните статии."
"""

# --- YT-DLP опции (поправени) ---
ytdl_format_options = {
    'format': 'bestaudio/best',
    'outtmpl': '%(extractor)s-%(id)s-%(title)s.%(ext)s',
    'restrictfilenames': True,
    'noplaylist': True,
    'nocheckcertificate': True,
    'ignoreerrors': False,
    'logtostderr': False,
    'quiet': True,
    'no_warnings': True,
    'default_search': 'auto',
    'source_address': '0.0.0.0',
    # Премахнахме extract_flat=True
}

ffmpeg_options = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
    'options': '-vn'
}

ytdl = yt_dlp.YoutubeDL(ytdl_format_options)


# --- 2. Музикални класове ---

class YTDLSource(discord.PCMVolumeTransformer):
    def __init__(self, source, *, data, volume=0.5):
        super().__init__(source, volume)
        self.data = data
        self.title = data.get('title')
        self.url = data.get('webpage_url') or data.get('url')
        self.duration = data.get('duration')
        self.thumbnail = data.get('thumbnail')
        self.channel = data.get('channel') or data.get('uploader')
        self.requested_by = data.get('requested_by')

    @classmethod
    async def from_url(cls, url, *, loop=None, stream=False, requested_by=None):
        loop = loop or asyncio.get_event_loop()

        ytdl_download = yt_dlp.YoutubeDL({**ytdl_format_options, 'extract_flat': False})

        data = await loop.run_in_executor(
            None, lambda: ytdl_download.extract_info(url, download=not stream)
        )

        if data is None:
            raise Exception("Неуспешно извличане на информация от YouTube.")

        if 'entries' in data and data['entries']:
            data = data['entries'][0]

        filename = data['url'] if stream else ytdl.prepare_filename(data)
        data['requested_by'] = requested_by

        return cls(discord.FFmpegPCMAudio(filename, **ffmpeg_options), data=data)

    @classmethod
    async def search_youtube(cls, search, *, loop=None):
        loop = loop or asyncio.get_event_loop()

        if search.startswith(('http://', 'https://', 'www.')):
            return search

        search_query = f"ytsearch:{search}"

        ytdl_search = yt_dlp.YoutubeDL({**ytdl_format_options, 'extract_flat': True})
        partial_extract = partial(ytdl_search.extract_info, search_query, download=False)
        data = await loop.run_in_executor(None, partial_extract)

        if data is None or 'entries' not in data or not data['entries']:
            return None

        entry = data['entries'][0]
        return entry.get('webpage_url') or entry.get('url') or f"https://www.youtube.com/watch?v={entry.get('id')}"


class MusicQueue:
    def __init__(self):
        self.queue: list = []
        self.current: Optional[YTDLSource] = None
        self.loop: bool = False
        self.loop_queue: bool = False

    def add(self, song):
        self.queue.append(song)

    def get_next(self):
        if self.loop and self.current:
            return self.current
        elif self.loop_queue and self.current:
            self.queue.append(self.current)

        if self.queue:
            self.current = self.queue.pop(0)
            return self.current
        return None

    def clear(self):
        self.queue.clear()
        self.current = None

    def shuffle(self):
        random.shuffle(self.queue)

    def remove(self, index):
        if 0 <= index < len(self.queue):
            return self.queue.pop(index)
        return None


# --- 3. Класове за управление ---

class ConversationContext:
    def __init__(self, max_messages=10, context_timeout=1800):
        self.conversations = {}
        self.max_messages = max_messages
        self.context_timeout = context_timeout
        self.data_lock = asyncio.Lock()

    async def add_message(self, channel_id, user_name, message, is_bot=False):
        async with self.data_lock:
            if channel_id not in self.conversations:
                self.conversations[channel_id] = []
            self.conversations[channel_id].append({
                'user': user_name,
                'message': message,
                'timestamp': datetime.now(),
                'is_bot': is_bot
            })
            if len(self.conversations[channel_id]) > self.max_messages:
                self.conversations[channel_id] = self.conversations[
                                                     channel_id][-self.max_messages:]

    async def get_context(self, channel_id):
        async with self.data_lock:
            if channel_id not in self.conversations:
                return ""
            messages = self.conversations[channel_id]
            if not messages:
                return ""
            current_time = datetime.now()
            recent_messages = [
                msg for msg in messages
                if (current_time - msg['timestamp']).total_seconds() < self.context_timeout
            ]
            self.conversations[channel_id] = recent_messages
            if not recent_messages:
                return ""
            context_parts = [
                f"{'Бардът' if msg['is_bot'] else msg['user']}: {msg['message']}"
                for msg in recent_messages[-5:]
            ]
            return " | ".join(context_parts)

    async def clear_context(self, channel_id):
        async with self.data_lock:
            if channel_id in self.conversations:
                del self.conversations[channel_id]

    async def cleanup_old_contexts(self):
        while True:
            await asyncio.sleep(3600)
            current_time = datetime.now()
            async with self.data_lock:
                channels_to_remove = [
                    channel_id
                    for channel_id, messages in self.conversations.items()
                    if messages and
                       (current_time -
                        max(messages, key=lambda x: x['timestamp'])['timestamp']
                        ).total_seconds() > self.context_timeout
                ]
                for channel_id in channels_to_remove:
                    del self.conversations[channel_id]


class RoleConfigManager:
    def __init__(self, config_file="roles_config.json"):
        self.config_file = Path(config_file)
        self.config = self._load_config()

    def _load_config(self):
        if self.config_file.exists():
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (json.JSONDecodeError, FileNotFoundError):
                print(
                    f"Грешка при четене на {self.config_file}, създавам default конфигурация."
                )
                return self._create_default_config()
        return self._create_default_config()

    def _create_default_config(self):
        default_config = {
            "reaction_roles": {
                "🎬": {
                    "name": "Филми",
                    "description": "за любители на киното",
                    "color": "#FF6B6B"
                },
                "🎵": {
                    "name": "Музика",
                    "description": "за меломани",
                    "color": "#4ECDC4"
                },
                "🎮": {
                    "name": "Гейминг",
                    "description": "за геймъри",
                    "color": "#96CEB4"
                }
            },
            "embed_settings": {
                "title": "🎭 Избери си Роля 🎭",
                "description":
                    "Реагирай с емоджи, за да получиш съответната роля:",
                "color": "0x00ff00"
            }
        }
        self.save_config(default_config)
        return default_config

    def save_config(self, config_data=None):
        if config_data:
            self.config = config_data
        with open(self.config_file, 'w', encoding='utf-8') as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)

    def get_role_data_by_emoji(self, emoji):
        return self.config.get("reaction_roles", {}).get(emoji)

    def get_embed_settings(self):
        return self.config.get("embed_settings", {})

    def add_role(self, emoji, name, description, color="#FFFFFF"):
        if "reaction_roles" not in self.config:
            self.config["reaction_roles"] = {}
        self.config["reaction_roles"][emoji] = {
            "name": name,
            "description": description,
            "color": color
        }
        self.save_config()

    def remove_role(self, emoji):
        if emoji in self.config.get("reaction_roles", {}):
            del self.config["reaction_roles"][emoji]
            self.save_config()
            return True
        return False


# --- 4. Дефиниция на класа на бота ---

class BardBot(commands.Bot):

    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.reactions = True
        intents.guilds = True
        intents.members = True
        intents.voice_states = True

        # Позволяваме на бота да бъде извикван с префикс '!' или чрез споменаване
        super().__init__(command_prefix=commands.when_mentioned_or('!'),
                         intents=intents,
                         help_command=None)
        self.name = "Бардът"
        self.http_session: Optional[aiohttp.ClientSession] = None
        self.user_cooldowns = {}
        self.response_cache = TTLCache(maxsize=200, ttl=3600)
        self.context_manager = ConversationContext()
        self.data_lock = asyncio.Lock()
        self.role_config = RoleConfigManager("roles_config.json")
        self.reaction_role_messages = {}
        self.music_queues = {}

    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession()
        await self.load_reaction_messages()
        # Стартираме cleanup task
        asyncio.create_task(self.context_manager.cleanup_old_contexts())

    async def on_ready(self):
        if self.user:
            print(f"Бардът влезе успешно като {self.user.name} ({self.user.id})")
        print("Готов за истории, информация и музика! 🎭📚🎵")
        print("------")

    # =======================================================================================
    # === КОРЕНИЯТ ПРОБЛЕМ И НЕГОВОТО ОКОНЧАТЕЛНО РЕШЕНИЕ СА В ТОЗИ МЕТОД ===
    # =======================================================================================
    async def on_message(self, message: discord.Message):
        """
        Обработва всички съобщения с правилния ред на приоритет.
        Тази нова имплементация решава конфликта между команди и AI чат.
        """
        # 1. Винаги игнорираме съобщения от ботове, включително и от самия себе си.
        if message.author.bot:
            return

        # 2. Добавяме ВСЯКО потребителско съобщение към контекста на разговора.
        # Това е важно, за да може AI-ът да следи нишката на разговора.
        await self.context_manager.add_message(
            message.channel.id, message.author.display_name, message.content
        )

        # 3. ПЪРВО и най-важно: Оставяме библиотеката да обработи командите.
        # `process_commands` е достатъчно интелигентна, за да разпознае както `!help`,
        # така и `@Бардът help` (или `@Бардът !help`).
        await self.process_commands(message)

        # 4. Проверяваме дали току-що изпълнената команда е била валидна.
        # `get_context` ни дава информация за съобщението.
        ctx = await self.get_context(message)

        # 5. Задействаме AI логиката САМО АКО са изпълнени ДВЕ условия:
        #    а) Ботът е бил споменат в съобщението.
        #    б) Съобщението НЕ Е било валидна команда (`ctx.valid` е False).
        # Това е ключовата проверка, която предотвратява AI-ът да отговаря на команди.
        if self.user and self.user.mentioned_in(message) and not ctx.valid:
            await self.handle_mention(message)

    async def handle_mention(self, message: discord.Message):
        user_id = message.author.id
        current_time = datetime.now()

        async with self.data_lock:
            if user_id in self.user_cooldowns and \
               (current_time - self.user_cooldowns[user_id]).total_seconds() < 10:
                await message.reply("Търся информация, малко търпение! 🔍")
                return
            self.user_cooldowns[user_id] = current_time

        async with message.channel.typing():
            if self.user:
                # Почистваме споменаването, за да остане само чистият въпрос
                user_prompt = re.sub(f'<@!?{self.user.id}>', '', message.content).strip()
            else:
                user_prompt = message.content.strip()

            if not user_prompt:
                # Ако потребителят само е споменал бота без въпрос
                await message.reply("На твое разположение, болярино! Кажи как да помогна? 📜")
                return

            print(f"Получен AI въпрос от {message.author.name}: '{user_prompt}'")

            try:
                if await self.needs_internet_search(user_prompt):
                    search_result = await self.search_internet(user_prompt)
                    ai_response = await self.get_ai_response_with_context(
                        user_prompt, search_result, message.channel.id)
                else:
                    ai_response = await self.get_ai_response(
                        user_prompt, message.channel.id)

                await self.context_manager.add_message(
                    message.channel.id,
                    "Бардът",
                    ai_response,
                    is_bot=True
                )

                if len(ai_response) <= 2000:
                    await message.reply(ai_response)
                else:
                    chunks = [
                        ai_response[i:i + 2000]
                        for i in range(0, len(ai_response), 2000)
                    ]
                    await message.reply(chunks[0])
                    for chunk in chunks[1:]:
                        await message.channel.send(chunk)

            except Exception as e:
                await message.reply(
                    "Възникна грешка при търсенето! Опитай пак по-късно. 🎬💔")
                print(f"ГРЕШКА: {e}")

    async def needs_internet_search(self, prompt):
        search_keywords = [
            'филм', 'movie', 'сериал', 'series', 'музика', 'music', 'песен',
            'song', 'албум', 'артист', 'певец', 'група', 'концерт', 'игра',
            'игри', 'game', 'gaming', 'гейминг', 'update', 'patch', 'dlc',
            'премиера', 'release', 'streaming', 'къде мога да', 'най-нови',
            'актуални', 'препоръчай', 'recommend', 'gaming news', 'review',
            'metacritic'
        ]
        return any(keyword in prompt.lower() for keyword in search_keywords)

    async def search_internet(self, query):
        if not self.http_session:
            self.http_session = aiohttp.ClientSession()
        try:
            headers = {
                'Authorization': f'Bearer {PERPLEXITY_API_KEY}',
                'Content-Type': 'application/json'
            }
            payload = {
                'model': 'llama-3.1-sonar-small-128k-online',
                'messages': [{
                    'role': 'system',
                    'content': 'You are a helpful assistant for movies, music, and gaming. Provide current, accurate info like release dates, ratings, platforms. Answer in Bulgarian.'
                }, {
                    'role': 'user',
                    'content': query
                }],
                'max_tokens': 800,
                'temperature': 0.2
            }
            async with self.http_session.post(
                    'https://api.perplexity.ai/chat/completions',
                    headers=headers,
                    json=payload) as response:
                if response.status == 200:
                    data = await response.json()
                    return data['choices'][0]['message']['content']
                else:
                    print(f"Perplexity API грешка: {response.status}")
                    return None
        except Exception as e:
            print(f"Грешка при търсене в интернет: {e}")
            return None

    async def get_ai_response_with_context(self, user_prompt, search_context, channel_id):
        try:
            conversation_context = await self.context_manager.get_context(channel_id)
            enhanced_prompt = f"Контекст от разговора: {conversation_context}\n\nПотребителски въпрос: {user_prompt}\n\nАктуална информация от интернет:\n{search_context}\n\nОтговори на въпроса, като използваш информацията от интернет и контекста на разговора."
            return await self.get_ai_response(enhanced_prompt, channel_id, use_context=False)
        except Exception as e:
            print(f"Грешка при генериране на AI отговор с контекст: {e}")
            return await self.get_ai_response(user_prompt, channel_id)

    async def get_ai_response(self, user_prompt, channel_id, use_context=True):
        cache_key = f"{channel_id}-{user_prompt.lower()}"
        if cache_key in self.response_cache:
            return self.response_cache[cache_key]

        try:
            conversation_context = await self.context_manager.get_context(channel_id) if use_context else ""

            # Подготвяме промпта със системната инструкция
            if conversation_context:
                final_prompt = f"{SYSTEM_INSTRUCTION}\n\nКонтекст: {conversation_context}\n\nВъпрос: {user_prompt}"
            else:
                final_prompt = f"{SYSTEM_INSTRUCTION}\n\n{user_prompt}"

            # Използваме новия Google Gen AI SDK
            response = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: gemini_client.models.generate_content(
                    model="gemini-2.0-flash-001",
                    contents=[
                        types.Content(
                            role="user",
                            parts=[types.Part(text=final_prompt)]
                        )
                    ],
                    config=types.GenerateContentConfig(
                        temperature=0.7,
                        max_output_tokens=1000,
                    )
                )
            )

            result = response.text if response and response.text else "Съжалявам, не мога да генерирам отговор в момента. 🎬"

            self.response_cache[cache_key] = result
            return result
        except Exception as e:
            print(f"Грешка в AI отговор: {e}")
            return "Възникна грешка при генериране на отговор. Опитай пак! 🤖"

    # --- Музикални команди (остават непроменени) ---
    @commands.command(name='join', aliases=['j'])
    async def join(self, ctx: commands.Context):
        """Присъединява бота към гласовия канал."""
        if not ctx.author.voice:
            await ctx.send("Трябва да си в гласов канал, за да ме извикаш! 🎵")
            return

        channel = ctx.author.voice.channel

        if ctx.voice_client:
            await ctx.voice_client.move_to(channel)
            await ctx.send(f"Преместих се в {channel.mention} 🎵")
        else:
            await channel.connect()
            await ctx.send(f"Свързах се с {channel.mention} 🎵")

    @commands.command(name='leave', aliases=['disconnect', 'dc'])
    async def leave(self, ctx: commands.Context):
        """Излиза от гласовия канал."""
        if not ctx.voice_client:
            await ctx.send("Не съм в гласов канал! 🤷‍♂️")
            return

        await ctx.voice_client.disconnect()

        if ctx.guild.id in self.music_queues:
            self.music_queues[ctx.guild.id].clear()

        await ctx.send("Излязох от гласовия канал! До скоро! 👋")

    @commands.command(name='play', aliases=['p'])
    async def play(self, ctx: commands.Context, *, search: str):
        """Пуска музика от YouTube."""
        if not ctx.author.voice:
            await ctx.send("Трябва да си в гласов канал! 🎵")
            return

        if not ctx.voice_client:
            await ctx.invoke(self.join)

        if ctx.guild.id not in self.music_queues:
            self.music_queues[ctx.guild.id] = MusicQueue()

        queue = self.music_queues[ctx.guild.id]

        async with ctx.typing():
            try:
                url = await YTDLSource.search_youtube(search)

                if not url:
                    await ctx.send("Не можах да намеря тази песен! 😔")
                    return

                player = await YTDLSource.from_url(url, loop=self.loop, stream=True, requested_by=ctx.author)

                voice_client = ctx.voice_client
                if voice_client and hasattr(voice_client, 'is_playing') and hasattr(voice_client, 'is_paused'):
                    if voice_client.is_playing() or voice_client.is_paused():
                        queue.add(player)

                        embed = discord.Embed(
                            title="➕ Добавено към опашката",
                            description=f"[{player.title}]({player.url})",
                            color=0x00ff00
                        )
                        embed.add_field(name="Канал", value=player.channel or "Неизвестен", inline=True)
                        embed.add_field(name="Заявено от", value=ctx.author.mention, inline=True)
                        embed.add_field(name="Позиция", value=len(queue.queue), inline=True)

                        if player.thumbnail:
                            embed.set_thumbnail(url=player.thumbnail)

                        await ctx.send(embed=embed)
                    else:
                        await self._play_song(ctx, player)
                else:
                    await self._play_song(ctx, player)

            except Exception as e:
                await ctx.send(f"Възникна грешка: {str(e)} 😔")
                print(f"Грешка при play: {e}")

    async def _play_song(self, ctx: commands.Context, player):
        """Вътрешен метод за пускане на песен."""
        def after_playing(error):
            if error:
                print(f"Грешка при възпроизвеждане: {error}")

            coro = self._play_next(ctx)
            fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
            try:
                fut.result()
            except Exception as e:
                print(f"Грешка при пускане на следваща песен: {e}")

        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'play'):
            voice_client.play(player, after=after_playing)

            if ctx.guild.id in self.music_queues:
                self.music_queues[ctx.guild.id].current = player

            embed = discord.Embed(
                title="🎵 Сега свири",
                description=f"[{player.title}]({player.url})",
                color=0x00ff00
            )
            embed.add_field(name="Канал", value=player.channel or "Неизвестен", inline=True)
            embed.add_field(name="Заявено от", value=player.requested_by.mention, inline=True)

            if player.duration:
                mins, secs = divmod(player.duration, 60)
                embed.add_field(name="Продължителност", value=f"{mins:02d}:{secs:02d}", inline=True)

            if player.thumbnail:
                embed.set_thumbnail(url=player.thumbnail)

            await ctx.send(embed=embed)

    async def _play_next(self, ctx: commands.Context):
        """Пуска следващата песен от опашката."""
        if ctx.guild.id in self.music_queues:
            queue = self.music_queues[ctx.guild.id]
            next_song = queue.get_next()

            if next_song and ctx.voice_client:
                await self._play_song(ctx, next_song)

    @commands.command(name='pause')
    async def pause(self, ctx: commands.Context):
        """Спира временно музиката."""
        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'is_playing') and hasattr(voice_client, 'pause'):
            if voice_client.is_playing():
                voice_client.pause()
                await ctx.send("⏸️ Музиката е на пауза!")
            else:
                await ctx.send("Няма музика, която да спра! 🤷‍♂️")
        else:
            await ctx.send("Няма музика, която да спра! 🤷‍♂️")

    @commands.command(name='resume')
    async def resume(self, ctx: commands.Context):
        """Продължава спряна музика."""
        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'is_paused') and hasattr(voice_client, 'resume'):
            if voice_client.is_paused():
                voice_client.resume()
                await ctx.send("▶️ Музиката продължава!")
            else:
                await ctx.send("Музиката не е на пауза! 🤷‍♂️")
        else:
            await ctx.send("Музиката не е на пауза! 🤷‍♂️")

    @commands.command(name='skip', aliases=['s'])
    async def skip(self, ctx: commands.Context):
        """Прескача текущата песен."""
        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'is_playing') and hasattr(voice_client, 'stop'):
            if voice_client.is_playing() or (hasattr(voice_client, 'is_paused') and voice_client.is_paused()):
                voice_client.stop()
                await ctx.send("⏭️ Прескачам песента!")
            else:
                await ctx.send("Няма какво да прескоча! 🤷‍♂️")
        else:
            await ctx.send("Няма какво да прескоча! 🤷‍♂️")

    @commands.command(name='stop')
    async def stop(self, ctx: commands.Context):
        """Спира музиката и изчиства опашката."""
        if ctx.guild.id in self.music_queues:
            self.music_queues[ctx.guild.id].clear()

        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'stop'):
            voice_client.stop()
            await ctx.send("⏹️ Музиката е спряна и опашката е изчистена!")
        else:
            await ctx.send("Няма музика за спиране! 🤷‍♂️")

    @commands.command(name='queue', aliases=['q'])
    async def queue_command(self, ctx: commands.Context):
        """Показва опашката с песни."""
        if ctx.guild.id not in self.music_queues or not self.music_queues[ctx.guild.id].queue:
            await ctx.send("Опашката е празна! 📭")
            return

        queue = self.music_queues[ctx.guild.id]

        embed = discord.Embed(
            title="📜 Опашка",
            color=0x00ff00
        )

        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'is_playing') and voice_client.is_playing() and queue.current:
            embed.add_field(
                name="🎵 Сега свири",
                value=queue.current.title,
                inline=False
            )

        queue_text = ""
        for i, song in enumerate(queue.queue[:10], 1):
            queue_text += f"`{i}.` {song.title}\n"

        if len(queue.queue) > 10:
            queue_text += f"\n*...и още {len(queue.queue) - 10} песни*"

        if queue_text:
            embed.add_field(name="Следващи песни", value=queue_text, inline=False)

        await ctx.send(embed=embed)

    @commands.command(name='nowplaying', aliases=['np'])
    async def nowplaying(self, ctx: commands.Context):
        """Показва текущата песен."""
        voice_client = ctx.voice_client
        if not voice_client or not hasattr(voice_client, 'is_playing') or not voice_client.is_playing():
            await ctx.send("В момента не свири музика! 🤷‍♂️")
            return

        if ctx.guild.id in self.music_queues:
            queue = self.music_queues[ctx.guild.id]
            if queue.current:
                embed = discord.Embed(
                    title="🎵 Сега свири",
                    description=f"[{queue.current.title}]({queue.current.url})",
                    color=0x00ff00
                )
                embed.add_field(name="Заявено от", value=queue.current.requested_by.mention, inline=True)

                if queue.current.thumbnail:
                    embed.set_thumbnail(url=queue.current.thumbnail)

                await ctx.send(embed=embed)
                return

        await ctx.send("Не мога да определя коя песен свири! 😔")

    @commands.command(name='shuffle')
    async def shuffle(self, ctx: commands.Context):
        """Разбърква опашката."""
        if ctx.guild.id not in self.music_queues or not self.music_queues[ctx.guild.id].queue:
            await ctx.send("Няма песни в опашката за разбъркване! 📭")
            return

        self.music_queues[ctx.guild.id].shuffle()
        await ctx.send("🔀 Опашката е разбъркана!")

    @commands.command(name='loop')
    async def loop_command(self, ctx: commands.Context):
        """Превключва повтаряне на текущата песен."""
        if ctx.guild.id not in self.music_queues:
            self.music_queues[ctx.guild.id] = MusicQueue()

        queue = self.music_queues[ctx.guild.id]
        queue.loop = not queue.loop

        if queue.loop:
            await ctx.send("🔂 Повтарянето на песента е включено!")
        else:
            await ctx.send("▶️ Повтарянето на песента е изключено!")

    @commands.command(name='loopqueue', aliases=['lq'])
    async def loopqueue(self, ctx: commands.Context):
        """Превключва повтаряне на цялата опашка."""
        if ctx.guild.id not in self.music_queues:
            self.music_queues[ctx.guild.id] = MusicQueue()

        queue = self.music_queues[ctx.guild.id]
        queue.loop_queue = not queue.loop_queue

        if queue.loop_queue:
            await ctx.send("🔁 Повтарянето на опашката е включено!")
        else:
            await ctx.send("▶️ Повтарянето на опашката е изключено!")

    @commands.command(name='volume', aliases=['vol'])
    async def volume(self, ctx: commands.Context, volume: int):
        """Настройва силата на звука (0-100)."""
        if not ctx.voice_client:
            await ctx.send("Не съм в гласов канал! 🤷‍♂️")
            return

        if not 0 <= volume <= 100:
            await ctx.send("Силата на звука трябва да е между 0 и 100! 🔊")
            return

        voice_client = ctx.voice_client
        if voice_client and hasattr(voice_client, 'source') and voice_client.source:
            voice_client.source.volume = volume / 100
            await ctx.send(f"🔊 Силата на звука е настроена на {volume}%")
        else:
            await ctx.send("В момента не свири музика! 🤷‍♂️")

    # --- Команди за търсене (остават непроменени) ---
    async def _perform_search_and_reply(self, ctx: commands.Context, query_type, query):
        """Помощен метод за команди за търсене."""
        async with ctx.typing():
            search_query_map = {
                "movie": f"филм {query} информация рейтинг актьори година",
                "music": f"музика {query} артист албуми песни информация",
                "game": f"игра {query} информация рейтинг платформи година release",
                "gaming_news": f"gaming news {query} 2024 актуални новини" if query else "gaming news 2024 latest актуални новини игри"
            }
            prompt_map = {
                "movie": f"Разкажи ми за филма {query}",
                "music": f"Разкажи ми за {query} (музика/артист)",
                "game": f"Разкажи ми за играта {query}",
                "gaming_news": f"Кои са най-актуалните gaming новини {query}"
            }
            search_query = search_query_map[query_type]
            user_prompt = prompt_map[query_type]

            search_result = await self.search_internet(search_query)
            if search_result:
                ai_response = await self.get_ai_response_with_context(
                    user_prompt, search_result, ctx.channel.id)
            else:
                ai_response = await self.get_ai_response(
                    user_prompt, ctx.channel.id)

            await self.context_manager.add_message(
                ctx.channel.id,
                "Бардът",
                ai_response,
                is_bot=True
            )
            await ctx.send(ai_response)

    @commands.command(name='movie')
    async def search_movie(self, ctx: commands.Context, *, query):
        """Търси информация за филм."""
        await self._perform_search_and_reply(ctx, "movie", query)

    @commands.command(name='music')
    async def search_music(self, ctx: commands.Context, *, query):
        """Търси информация за музика/артист."""
        await self._perform_search_and_reply(ctx, "music", query)

    @commands.command(name='game')
    async def search_game(self, ctx: commands.Context, *, query):
        """Търси информация за игра."""
        await self._perform_search_and_reply(ctx, "game", query)

    @commands.command(name='gaming_news')
    async def gaming_news(self, ctx: commands.Context, *, topic=""):
        """Показва актуални gaming новини."""
        await self._perform_search_and_reply(ctx, "gaming_news", topic)

    @commands.command(name='recommend')
    async def recommend(self, ctx: commands.Context, category, *, preferences=""):
        """Препоръчва филми, музика или игри."""
        category_map = {
            'филм': 'филми',
            'movie': 'филми',
            'филми': 'филми',
            'музика': 'музика',
            'music': 'музика',
            'песен': 'музика',
            'игра': 'игри',
            'game': 'игри',
            'игри': 'игри'
        }
        clean_category = category_map.get(category.lower())
        if not clean_category:
            await ctx.send(
                "Моля използвай: `!recommend филм/музика/игра [предпочитания]`"
            )
            return

        async with ctx.typing():
            search_query = f"препоръчай {clean_category} {preferences} най-добри актуални"
            user_prompt = f"Препоръчай ми {clean_category} {preferences}"
            search_result = await self.search_internet(search_query)
            if search_result:
                ai_response = await self.get_ai_response_with_context(
                    user_prompt, search_result, ctx.channel.id)
            else:
                ai_response = await self.get_ai_response(
                    user_prompt, ctx.channel.id)

            await self.context_manager.add_message(
                ctx.channel.id,
                "Бардът",
                ai_response,
                is_bot=True
            )
            await ctx.send(ai_response)

    # --- Команди за контекст (остават непроменени) ---
    @commands.command(name='clear_context')
    async def clear_context_cmd(self, ctx: commands.Context):
        """Изчиства контекста на разговора в този канал."""
        await self.context_manager.clear_context(ctx.channel.id)
        await ctx.send("✅ Контекстът на разговора е изчистен!")

    @commands.command(name='show_context')
    async def show_context_cmd(self, ctx: commands.Context):
        """Показва текущия контекст на разговора."""
        context = await self.context_manager.get_context(ctx.channel.id)
        if context:
            embed = discord.Embed(
                title="📝 Текущ контекст",
                description=context[:1024],
                color=0x00ff00
            )
            await ctx.send(embed=embed)
        else:
            await ctx.send("Няма запазен контекст за този канал.")

    # --- Команди за роли (остават непроменени) ---
    @commands.command(name='setup_roles')
    @commands.has_permissions(manage_roles=True)
    async def setup_roles(self, ctx: commands.Context):
        """Създава съобщение за избор на роли чрез реакции."""
        embed_settings = self.role_config.get_embed_settings()
        roles_config = self.role_config.config.get("reaction_roles", {})

        embed = discord.Embed(
            title=embed_settings.get("title", "Избери Роля"),
            description=embed_settings.get("description", "Реагирай за роля:"),
            color=int(embed_settings.get("color", "0x00ff00"), 16))

        for emoji, data in roles_config.items():
            embed.add_field(name=f"{emoji} {data['name']}",
                            value=data['description'],
                            inline=False)

        message = await ctx.send(embed=embed)

        for emoji in roles_config.keys():
            await message.add_reaction(emoji)

        self.reaction_role_messages[str(message.id)] = True
        await self.save_reaction_messages()
        await ctx.send("✅ Reaction roles са настроени!")

    @commands.command(name='add_role')
    @commands.has_permissions(manage_roles=True)
    async def add_role(self, ctx: commands.Context, emoji: str, name: str, color: str, *,
                       description: str):
        """Добавя нова роля за избор чрез реакция."""
        self.role_config.add_role(emoji, name, description, color)
        await ctx.send(
            f"✅ Добавена роля: {emoji} **{name}**. Презаредете съобщението с `!setup_roles`."
        )

    @commands.command(name='remove_role')
    @commands.has_permissions(manage_roles=True)
    async def remove_role(self, ctx: commands.Context, emoji: str):
        """Премахва роля от системата за реакции."""
        if self.role_config.remove_role(emoji):
            await ctx.send(
                f"✅ Премахната роля {emoji}. Презаредете съобщението с `!setup_roles`."
            )
        else:
            await ctx.send(f"❌ Не съществува роля с емоджи {emoji}")

    @commands.command(name='list_roles')
    async def list_roles(self, ctx: commands.Context):
        """Показва всички налични роли за избор."""
        roles_config = self.role_config.config.get("reaction_roles", {})
        if not roles_config:
            await ctx.send("Няма конфигурирани роли.")
            return

        embed = discord.Embed(title="📋 Налични роли", color=0x00ff00)
        for emoji, data in roles_config.items():
            embed.add_field(
                name=f"{emoji} {data['name']}",
                value=f"Описание: {data['description']}\nЦвят: `{data['color']}`",
                inline=False)
        await ctx.send(embed=embed)

    @commands.command(name='reload_roles')
    @commands.has_permissions(manage_roles=True)
    async def reload_roles(self, ctx: commands.Context):
        """Презарежда конфигурацията на ролите от файла."""
        self.role_config = RoleConfigManager("roles_config.json")
        await ctx.send(
            "✅ Конфигурацията на ролите е презаредена от `roles_config.json`!")

    @commands.command(name='help')
    async def help_cmd(self, ctx: commands.Context):
        """Показва помощна информация за командите."""
        embed = discord.Embed(title="🎭 Бардът Команди 🎬🎵🎮",
                              description="Ето какво мога да правя:",
                              color=0x00ff00)
        embed.add_field(name="💬 AI Чат",
                        value="`@Бардът <въпрос>` - Започни разговор с мен!",
                        inline=False)
        embed.add_field(
            name="🎵 Музикални команди",
            value=(
                "`!play <песен/URL>` - Пуска песен\n"
                "`!pause` - Пауза\n"
                "`!resume` - Продължава\n"
                "`!skip` - Прескача песен\n"
                "`!stop` - Спира и изчиства опашката\n"
                "`!queue` - Показва опашката\n"
                "`!nowplaying` - Текуща песен\n"
                "`!volume <0-100>` - Сила на звука\n"
                "`!loop` - Повтаря песента\n"
                "`!loopqueue` - Повтаря опашката\n"
                "`!shuffle` - Разбърква опашката\n"
                "`!join` - Присъединява се\n"
                "`!leave` - Напуска канала"
            ),
            inline=False
        )
        embed.add_field(
            name="🔍 Търсене",
            value="`!movie <име>`\n`!music <артист/песен>`\n`!game <име>`",
            inline=True)
        embed.add_field(
            name="📰 Новини и Препоръки",
            value=(
                "`!gaming_news [тема]`\n"
                "`!recommend <филм/музика/игра> [предпочитания]`"
            ),
            inline=True)
        embed.add_field(
            name="🧠 Контекст",
            value=(
                "`!clear_context` - Изчиства контекста\n"
                "`!show_context` - Показва контекста"
            ),
            inline=False)
        embed.add_field(
            name="🎭 Управление на Роли (Админ)",
            value=(
                "`!setup_roles` - Създава съобщение за роли\n"
                "`!add_role <emoji> <име> <#цвят> <описание>`\n"
                "`!remove_role <emoji>`\n"
                "`!reload_roles` - Презарежда ролите от файл"
            ),
            inline=False)
        embed.add_field(name="📋 Роли",
                        value="`!list_roles` - Показва наличните роли",
                        inline=False)
        await ctx.send(embed=embed)

    async def _handle_reaction(self, payload, add_role: bool):
        if self.user and payload.user_id == self.user.id or str(
                payload.message_id) not in self.reaction_role_messages:
            return

        guild = self.get_guild(payload.guild_id)
        if not guild:
            return
        member = guild.get_member(payload.user_id)
        if not member:
            return

        role_data = self.role_config.get_role_data_by_emoji(str(payload.emoji))
        if not role_data:
            return

        role = discord.utils.get(guild.roles, name=role_data['name'])
        if not role:
            try:
                hex_color = role_data.get('color', '#99AAB5').lstrip('#')
                role_color = discord.Color(int(hex_color, 16))
                role = await guild.create_role(name=role_data['name'],
                                               color=role_color,
                                               reason="Автоматична роля")
            except Exception as e:
                print(f"Грешка при създаване на роля {role_data['name']}: {e}")
                return

        try:
            if add_role and role not in member.roles:
                await member.add_roles(role)
            elif not add_role and role in member.roles:
                await member.remove_roles(role)
        except discord.Forbidden:
            print(
                f"НЯМАМ ПРАВА да управлявам ролята '{role.name}' в сървър '{guild.name}'."
            )
        except Exception as e:
            print(f"Грешка при промяна на роля за {member.display_name}: {e}")

    async def on_raw_reaction_add(self, payload):
        await self._handle_reaction(payload, add_role=True)

    async def on_raw_reaction_remove(self, payload):
        await self._handle_reaction(payload, add_role=False)

    async def on_command_error(self, ctx: commands.Context, error):

        """Обработва грешки при команди."""
        if isinstance(error, commands.CommandNotFound):
            # Тази грешка вече не трябва да задейства AI отговора,
            # така че можем просто да я игнорираме, за да не спамим.
            print(f"Непозната команда: {ctx.message.content}")
            return
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(f"❌ Липсва задължителен аргумент: {error.param.name}")
        elif isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ Нямаш права да използваш тази команда!")
        else:
            print(f"Грешка в команда {ctx.command}: {error}")
            await ctx.send(f"❌ Възникна грешка при изпълнение на командата.")

    async def load_reaction_messages(self):
        try:
            with open('reaction_messages.json', 'r', encoding='utf-8') as f:
                self.reaction_role_messages = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.reaction_role_messages = {}

    async def save_reaction_messages(self):
        try:
            with open('reaction_messages.json', 'w', encoding='utf-8') as f:
                json.dump(self.reaction_role_messages, f, indent=2)
        except Exception as e:
            print(f"Грешка при запазване на reaction_messages.json: {e}")

    async def close(self):
        await super().close()
        if self.http_session:
            await self.http_session.close()
# --- 5. Стартиране на бота ---
# from webserver import keep_alive # Уверете се, че този файл съществува, ако го използвате
if __name__ == "__main__":

    if DISCORD_TOKEN:
        bot = BardBot()

        from webserver import keep_alive

        keep_alive()
        bot.run(DISCORD_TOKEN)
    else:
        print("Липсва DISCORD_TOKEN!")
        exit(1)
