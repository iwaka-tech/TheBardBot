# The Bard: Discord music and AI bot

A Discord bot that plays music in voice channels, chats with AI, searches for movies, music and games, and manages server roles through reactions.

## Features

- **AI chat**: mention the bot (`@Бардът <question>`) to talk to it. It uses Google Gemini (`gemini-2.0-flash`) and Perplexity, and keeps conversation context
- **Music**: `!play`, `!pause`, `!resume`, `!skip`, `!stop`, `!queue`, `!nowplaying`, `!volume`, `!loop`, `!loopqueue`, `!shuffle`, `!join`, `!leave` (audio through yt-dlp)
- **Search and recommendations**: `!movie`, `!music`, `!game`, `!gaming_news`, `!recommend`
- **Reaction roles (admin)**: `!setup_roles`, `!add_role`, `!remove_role`, `!reload_roles`, `!list_roles`
- **Context**: `!clear_context`, `!show_context`
- A small Flask web server (`webserver.py`) that keeps the bot alive on free hosting

## Tech stack

Python 3.11+, discord.py, yt-dlp, Google Gen AI SDK, aiohttp, Flask, python-dotenv

## Getting started

Requirements: Python 3.11+ and [FFmpeg](https://ffmpeg.org/) on your PATH (needed for music playback).

```bash
python -m venv venv
venv\Scripts\activate          # on Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env         # on Linux/macOS: cp; then fill in the values
python barda.py
```

| Variable | Description |
|---|---|
| `DISCORD_TOKEN_2` | Discord bot token |
| `GEMINI_API_KEY` | Google Gemini API key |
| `PERPLEXITY_API_KEY` | Perplexity API key |

## How it was built

Developed with the help of AI tools.

<!-- TODO (Ivaylo): write 2-4 sentences in your own words: what you changed or built yourself, what was hard, what you learned. -->
