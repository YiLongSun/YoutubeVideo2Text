# YoutubeVideo2Text

把 YouTube 影片下載成 mp4, 再用 Whisper 轉成 Markdown 逐字稿 (中文自動轉繁體)。
可以在 Windows 本機用圖形介面操作, 也可以在 Google Colab 執行。

![圖形介面](docs/images/gui_light.png)

---

## 本機使用 (Windows)

### 1. 安裝

需要先安裝 [uv](https://docs.astral.sh/uv/) 與 [FFmpeg](https://ffmpeg.org/), 在 PowerShell 執行:

```powershell
winget install astral-sh.uv
winget install Gyan.FFmpeg
```

下載專案並建立環境 (Python, PyTorch, Whisper 等都會自動安裝, 第一次約需數分鐘):

```powershell
git clone https://github.com/YiLongSun/YoutubeVideo2Text.git
cd YoutubeVideo2Text
uv sync
```

> 有 NVIDIA 顯卡會自動用 GPU 加速, 沒有則自動改用 CPU。

### 2. 開啟圖形介面

- **雙擊** 專案資料夾裡的 `YTV2T.bat`
- 想要桌面捷徑: 對 `create_shortcut.ps1` 按右鍵 → **用 PowerShell 執行**, 之後雙擊桌面的「YTV2T」即可

### 3. 操作步驟

1. **① 下載影片**: 貼上 YouTube 網址 (一行一個), 按「下載影片」
2. **② 轉錄**: 在右邊清單選取影片 (可按 Ctrl 多選), 選擇模型與語言, 按「轉錄選取的影片」
3. 完成後會自動開啟輸出資料夾

| 資料夾 | 內容 |
| --- | --- |
| `videos/` | 下載的 mp4 影片 (會保留, 下次不用重新下載) |
| `transcripts/` | Markdown 逐字稿 |

右上角可以切換深色模式:

![深色模式](docs/images/gui_dark.png)

### 命令列 (選用)

```powershell
# 下載並轉錄
uv run ytv2t_local.py https://www.youtube.com/watch?v=XXXX

# 指定模型與語言
uv run ytv2t_local.py https://www.youtube.com/watch?v=XXXX --model turbo --language auto

# 只下載影片
uv run ytv2t_local.py --download-only https://www.youtube.com/watch?v=XXXX

# 查看所有參數
uv run ytv2t_local.py --help
```

---

## Colab 使用

1. 開啟 [Google Colab](https://colab.research.google.com/) → 檔案 → 開啟筆記本 → GitHub, 輸入本專案網址, 選擇 `ytv2t_colab.ipynb`
2. 執行階段 → 變更執行階段類型 → 選 **T4 GPU**
3. 在第一個 Cell 填入網址與設定
4. 從上到下依序執行每個 Cell (Shift + Enter)

影片與 Markdown 預設存在 Google Drive 的 `MyDrive/ytv2t/`, 最後一個 Cell 會把 Markdown 下載到電腦。

---

## 模型怎麼選

| 模型 | 說明 |
| --- | --- |
| `tiny` / `base` | 最快, 適合試跑 |
| `small` | 速度與準度平衡 |
| `medium` | 中文推薦 |
| `large` / `turbo` | 最準; `turbo` 比 `large` 快很多 |

---

## 常見問題

**下載失敗, 出現 `Sign in to confirm you're not a bot`?**

短時間下載太多部會被 YouTube 暫時限制, 這無法完全避免。可以:

1. 等一段時間 (數十分鐘到數小時) 再試, 或把「影片間隔」調大
2. 雙擊 `update_ytdlp.bat` 更新下載元件
3. 在「Cookies」選 Firefox 或 cookies.txt。注意: 用帳號下載有被 YouTube 停權的風險, 請用小帳號

**為什麼第一次轉錄比較慢?**

第一次使用某個模型時要先下載模型檔, 之後就不用了。
