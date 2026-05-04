# 🎬 YoutubeVideo2Text 影片批次轉文字

將 YouTube 影片轉為文字檔，支援 Windows 本機執行與 Google Colab。

---

## 功能

- 批次處理多個 YouTube 網址
- 自動輸出**繁體中文**（Whisper `zh` + zhconv 轉換）
- 輸出格式：純文字（`.txt`）、SRT 字幕、VTT 字幕
- 本機版強制 CPU，無需 CUDA 環境
- Colab 版自動偵測 GPU，速度更快

---

## 快速開始

### 方法一：Google Colab（推薦，免安裝）

1. 在 Google Colab 開啟 `ytv2t_colab.ipynb`
2. 切換 GPU Runtime：執行階段 → 變更執行階段類型 → T4 GPU
3. 編輯第一個 Cell，填入 YouTube 網址與設定
4. 依序執行所有 Cell

### 方法二：本機執行

**系統需求**
- Python 3.10
- FFmpeg

**安裝**

```bash
# 建立虛擬環境
python -m venv ytv2t
ytv2t\Scripts\activate      # Windows

# 安裝套件
pip install -r requirements.txt
```

**使用**

1. 開啟 `ytv2t_local.py`，在頂部「使用者設定」區塊填入網址與參數：

```python
URLS = """
https://www.youtube.com/watch?v=XXXXXXXX

https://www.youtube.com/watch?v=YYYYYYYY
"""

MODEL_SIZE = "medium"   # 模型大小
LANGUAGE   = "zh"       # 語言
OUTPUT_FMT = "txt"      # 輸出格式
```

2. 執行：

```bash
python ytv2t_local.py
```

3. 轉錄結果儲存於 `transcripts/` 目錄。

---

## 設定說明

| 參數 | 可選值 | 說明 |
|---|---|---|
| `MODEL_SIZE` | `tiny` / `base` / `small` / `medium` / `large` | 模型越大越準確，但速度越慢 |
| `LANGUAGE` | `zh` / `en` / `ja` / ... | 語言代碼，留空自動偵測 |
| `OUTPUT_FMT` | `txt` / `srt` / `vtt` / `all` | 輸出格式 |
| `OUTPUT_DIR` | 任意路徑 | 輸出目錄，預設 `transcripts` |
