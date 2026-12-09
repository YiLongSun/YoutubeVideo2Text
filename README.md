# 🎬 YoutubeVideo2Text 影片批次轉文字

將 YouTube 影片下載為 mp4 (保留在本機), 再用 Whisper 轉成 **Markdown 逐字稿**。支援 Windows 本機 (圖形介面) 與 Google Colab。

## 功能

- 批次處理多個 YouTube 網址, 單一影片失敗不影響其他影片
- 影片保存為 **mp4** (不會刪除), 已下載過的影片直接重用, 不再連 YouTube
- 輸出 **Markdown**: 影片資訊表格, 分段逐字稿, 可點擊跳轉的時間軸; 可選擇另存 SRT / VTT 字幕
- 中文自動轉為**繁體中文 (台灣)** (Whisper 提示詞 + zhconv)
- 本機版有圖形介面 (Windows 11 風格, 淺色 / 深色主題), 雙擊捷徑即可使用; 環境由 [uv](https://docs.astral.sh/uv/) 管理
- 自動偵測 NVIDIA GPU: 有就用 GPU (CUDA 12.8), 沒有就用 CPU

## 專案結構

| 檔案 | 說明 |
| --- | --- |
| `YTV2T.bat` | **雙擊開啟圖形介面** (第一次會自動安裝環境) |
| `create_shortcut.ps1` | 在桌面建立 YTV2T 捷徑 |
| `update_ytdlp.bat` | 更新 yt-dlp (YouTube 改版, 下載失敗時執行) |
| `ytv2t_gui.py` | 本機版圖形介面 |
| `ytv2t_local.py` | 本機版命令列主程式 |
| `download_local.py` | 本機版下載函式 (FFmpeg / deno / cookies) |
| `ytv2t_colab.ipynb` | Colab 版主程式 |
| `download_colab.ipynb` | Colab 版下載函式 (Google Drive / 上傳 cookies) |
| `ytv2t/` | 共用核心: 轉錄, Markdown 輸出, 批次流程, yt-dlp 參數 |

## 本機使用 (Windows)

**需求**: [uv](https://docs.astral.sh/uv/) (`winget install astral-sh.uv`) 與 FFmpeg (`winget install Gyan.FFmpeg`, 或把 `ffmpeg.exe` 放到專案的 `bin/`)。Python, PyTorch (CUDA 12.8 版), deno 都由 uv 自動安裝。有 NVIDIA 顯卡 (需支援 CUDA 12.8 的較新驅動) 會自動使用 GPU, 沒有則自動改用 CPU, 介面右上角會顯示目前的運算裝置。

1. 雙擊 `YTV2T.bat` (想要桌面捷徑: 對 `create_shortcut.ps1` 按右鍵 → 用 PowerShell 執行)
2. 貼上網址 (一行一個), 選擇模型, 語言等設定, 按「開始」
3. Markdown 輸出到 `transcripts/`, 影片保存在 `videos/` (介面上可改資料夾); 設定與主題會自動記住
4. 右上角開關可切換深色模式

命令列 (適合批次 / 自動化):

```powershell
uv run ytv2t_local.py https://www.youtube.com/watch?v=XXXX --model medium --language zh
uv run ytv2t_local.py --urls-file urls.txt --model turbo --subtitles
uv run ytv2t_local.py --help
```

## Colab 使用

1. 在 Colab 開啟 `ytv2t_colab.ipynb` (檔案 → 開啟筆記本 → GitHub)
2. 切換 GPU: 執行階段 → 變更執行階段類型 → T4 GPU
3. 編輯第一個 Cell 的網址與設定, 依序執行所有 Cell
4. `SAVE_TO_DRIVE = True` 時, 影片與 Markdown 會存在 Google Drive 的 `MyDrive/ytv2t/`

## 設定說明

| 參數 | 可選值 | 說明 |
| --- | --- | --- |
| 模型 | `tiny` / `base` / `small` / `medium` / `large` / `turbo` | 越大越準越慢; 中文建議 `medium`, `turbo` 準度接近 `large` 但快很多 |
| 語言 | `zh` / `en` / `ja` / `ko` / `auto` | `auto` 交給 Whisper 自動偵測 |
| 影片解析度上限 | 360p ~ 2160p | 只影響 mp4 檔案大小, 不影響轉錄品質 |
| 每部影片間隔 | 秒數範圍 | 下載前隨機等待, 降低被 YouTube 擋的機率 |
| Cookies 來源 | 不使用 / 瀏覽器 / cookies.txt | 被擋或年齡限制影片才需要 |

## 被 YouTube 擋住怎麼辦

YouTube 會依 IP 與帳號限制請求次數 (yt-dlp 官方說明: 未登入約每小時 300 部, 登入帳號約 2000 部), 超過或行為像機器人時會出現 `Sign in to confirm you're not a bot` 或 `This content isn't available, try again later`。**這無法百分之百解決**, 但本專案已做了下列處理:

1. **已下載的影片直接重用**: 用影片 ID 比對 `videos/` 資料夾, 重新轉錄 (例如換模型) 完全不會連 YouTube
2. **放慢速度**: 每個請求間隔 1 秒, 每部影片下載前隨機等待 5~10 秒 (官方建議值), 失敗時指數退避重試
3. **JavaScript 挑戰**: 安裝 `yt-dlp[default]` (含 yt-dlp-ejs) 與 deno, 讓 yt-dlp 能通過 YouTube 的 JS 驗證
4. **保持 yt-dlp 最新**: YouTube 常改版, 下載失敗時先執行 `update_ytdlp.bat`
5. **錯誤提示**: 失敗時會顯示中文的原因與建議

如果還是被擋:

- **先等待**: 限流通常數十分鐘到數小時後解除
- **使用 cookies**: 但 yt-dlp 官方警告, 用帳號下載可能讓**該帳號被暫時或永久停權**, 請用小帳號, 不要用主帳號
  - Firefox 最穩定; Chrome / Edge 新版會加密 cookies, 直接讀取常失敗
  - 或匯出 cookies.txt: 開無痕視窗登入 YouTube → 在同一分頁打開 `https://www.youtube.com/robots.txt` → 用瀏覽器擴充功能匯出 youtube.com cookies → 關閉無痕視窗 (避免 cookies 被輪替失效)
- **換網路**: 手機熱點或不同的 IP; Colab 使用機房 IP, 比家用網路更容易被擋
- **進階**: PO Token Provider 外掛 (例如 `bgutil-ytdlp-pot-provider`), 需另外架設服務, 本專案未內建

參考: [yt-dlp Extractors wiki (YouTube)](https://github.com/yt-dlp/yt-dlp/wiki/Extractors), [EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS), [PO Token Guide](https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide)

## 開發

```powershell
uv sync                 # 安裝環境
uv run ruff check .     # 程式碼檢查
uv run ruff format .    # 格式化
```
