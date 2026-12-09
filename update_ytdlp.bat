@echo off
rem 更新 yt-dlp / yt-dlp-ejs / deno 到最新版 (YouTube 改版或下載失敗時執行)
chcp 65001 >nul
cd /d "%~dp0"
echo [ytv2t] 更新 yt-dlp 中...
uv lock --upgrade-package yt-dlp --upgrade-package yt-dlp-ejs --upgrade-package deno && uv sync
uv run yt-dlp --version
pause
