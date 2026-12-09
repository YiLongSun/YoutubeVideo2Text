@echo off
rem ytv2t 圖形介面啟動器: 雙擊即可 (第一次會用 uv 自動安裝環境)
chcp 65001 >nul
cd /d "%~dp0"

where uv >nul 2>nul || (
    echo [ytv2t] 找不到 uv, 請先安裝: winget install astral-sh.uv
    pause
    exit /b 1
)

echo [ytv2t] 檢查環境中... 第一次執行需下載套件, 約數分鐘
uv sync --quiet || (
    echo [ytv2t] 環境安裝失敗, 請查看上方錯誤訊息
    pause
    exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" "%~dp0ytv2t_gui.py"
