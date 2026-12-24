# 首次初始化與 CAD 命令

使用者說「幫我初始化建模工作室」時，AI 依本頁的步驟執行；也可以自己照著做。命令以 Windows PowerShell 為例，從工作室根目錄（`ai-cad-workshop`）執行。macOS 與 Linux 在終端機（Terminal）執行相同的命令，把 `python` 換成 `python3`；寫法不同的地方另外註明。

原則：

- 先檢查、再回報。把找到的版本和缺少的項目一次列給使用者。
- 安裝或更新任何軟體前，說明要裝什麼、從哪裡來、大約多大，取得使用者同意後才進行。
- 每一步都看實際輸出判斷成敗。失敗時回報原始錯誤訊息，修正後重跑該步驟。
- 以第 4 步測試件的 STEP 回讀結果作為初始化完成的驗收。

## 1. 確認 Python

```powershell
python --version
```

成功：顯示 `Python 3.10` 或更新版本。

Windows 若 `python` 找不到或版本太舊，試 `py -3 --version`；可用時，本頁所有 `python` 都換成 `py -3`。兩者都沒有時，向使用者說明需要安裝 Python 3.10 以上，取得同意後依 [Python 官方下載頁](https://www.python.org/downloads/) 安裝，安裝後重開終端。

macOS 與 Linux 用 `python3 --version`，本頁所有 `python` 都換成 `python3`。找不到或版本太舊時，一樣先說明並取得同意再安裝：macOS 依 [Python 官方下載頁](https://www.python.org/downloads/)，Linux 用發行版的套件管理員（Ubuntu 為 `sudo apt install python3`）。

工作室的設備工具使用 Python 標準函式庫。建模時 `cad run` 使用 text-to-cad 自己管理的 Python。

## 2. 檢查工具

```powershell
python tools/check_setup.py
```

它依序列出：

| 輸出 | 意思 |
| --- | --- |
| `Python 3.x.y` | 目前執行的 Python 版本；低於 3.10 會另行標示 |
| `Blender (optional): ...` | 找到的 Blender 位置，或 `not found ...`。只有製作有機外形時需要 |
| `Bambu Studio (optional): ...` | 找到的 Bambu Studio 位置，或 `not found ...`。切片時使用；交付前的[背景切片](#背景切片)也靠它，沒有時略過 |
| `cad 0.11.xx` | text-to-cad 命令列的版本 |
| `Note: this workshop was verified with cad 0.11.23; found ...` | 版本與參考版本不同。這是提示，不是錯誤；第 4 步的測試才是判準 |
| `cad auto-update: on` | cad 的自動更新開著（cad 的預設值），下一行說明它會怎麼更新。見 [cad 有新版或更新失敗時](#cad-有新版或更新失敗時) |
| `Note: cad installs a newer release by itself when its server next starts. ...` | 有新版時，cad 會在下次啟動服務時自行安裝；工作室不觸發也不阻擋，`cad update auto off` 可關閉，由使用者決定 |
| `cad auto-update: off` | 自動更新已關閉，cad 只在使用者執行 `cad update` 時更新 |
| `cad auto-update: unknown (...)` | 讀不到自動更新的設定（例如較舊的 cad）。只是提示，不影響結束碼 |
| `Update available: cad 0.11.25 (installed 0.11.22).` | cad 有新版。見 [cad 有新版或更新失敗時](#cad-有新版或更新失敗時) |
| `Newest cad release unknown: ...` | cad 還沒查過最新版，或讀不到上次查到的結果。只是提示 |
| `Last cad update attempt: ...` | cad 上次自動更新失敗或有警告，後面是它記下的原因 |
| `cad doctor: ...` | `cad doctor` 發現 uv 在市集 App 的私有資料夾留了檔案（僅 Windows），照訊息處理 |
| `cad doctor suggests: ...` | `cad doctor` 建議的下一步 |
| `The workshop never runs a cad update itself (AGENTS.md); ...` | 以上任何一項出現時附上：工作室不會執行更新，但 cad 在自動更新開著時會在啟動服務時自行更新；要不要更新由使用者決定 |
| `cad doctor --json gave no report (...); update status unknown.` | 讀不到 `cad doctor` 的報告（例如較舊的 cad），更新狀態未知。只是提示 |
| `cad is installed at ... but its folder is not on PATH; ...` | cad 已安裝，只是所在資料夾不在 PATH。**不要重新安裝**，照下一行 `Fix:` 處理（見第 3 步的 [cad 已安裝但找不到](#cad-已安裝但找不到)），程式以失敗結束 |
| `Missing cad: not on PATH and not in uv's tool folders. ...` | PATH 和 uv 的工具資料夾都找不到 cad，表示沒有安裝，進行第 3 步 |
| `Setup incomplete, missing: ...` | 列出所有缺項，程式以失敗結束。cad 已安裝但不在 PATH 時列為 `cad on PATH` |

程式會先跑完所有檢查再回報，所以一次就能看到全部缺項。與 cad 更新有關的幾行都是提示，不影響結束碼；cad 已是最新版、上次更新也沒有問題時不會出現。Blender 或 Bambu Studio 裝在自訂目錄時可能顯示找不到，請使用者確認實際位置即可，它們不影響初始化結果。Bambu Studio 裝在自訂目錄時，可以把環境變數 `WORKSHOP_BAMBU_STUDIO` 設為它執行檔的完整路徑，檢查、背景切片與層高判定都會改用這個位置；設為 `none` 則一律視為沒有安裝。下載頁：[Blender](https://www.blender.org/download/) · [Bambu Studio](https://bambulab.com/en/download/studio)

## 3. 安裝 text-to-cad（缺少時）

text-to-cad 有兩個部分，要分別確認：

- **命令列 `cad`**：第 2 步有顯示版本即已安裝。可再執行 `cad doctor` 檢查它的資料夾、CAD 核心與服務，最後一行會說明下一步該做什麼。
- **目前 AI 工具裡的 text-to-cad 插件**：在使用中的 AI 工具確認插件已啟用，例如 Claude Code 的插件清單裡有 `text-to-cad`，或 Codex 的 Plugins 裡已安裝 text-to-cad。

兩者都在就跳到第 4 步。缺任何一項時，先把下列事項告訴使用者，取得同意後再安裝。內容依 [text-to-cad 官方安裝說明](https://github.com/earthtojake/text-to-cad/blob/main/docs/install.md)：

- Windows 的一鍵安裝命令，在**一般的 PowerShell 或 Windows Terminal 視窗**執行：

  ```powershell
  irm https://www.texttocad.dev/install.ps1 | iex
  ```

- macOS 與 Linux 的一鍵安裝命令，在終端機執行：

  ```bash
  curl -fsSL https://texttocad.dev/install.sh | sh
  ```

- 僅 Windows：不要在 Windows 市集安裝的 App 裡的終端執行，例如 Claude 桌面版內的終端。Windows 可能把這類 App 中命令寫出的檔案留在 App 自己的資料夾，其他終端和程式找不到。AI 若在這類環境中執行，請使用者自己開一個 PowerShell 視窗貼上命令。
- 它會安裝或更新 uv，以 `uv tool install` 安裝 cad 並加入使用者 PATH；已有 cad 時會更新到最新版。
- 它會在電腦上找到的**每個** AI 工具（Claude Code、Codex、Cursor、Gemini CLI 等）安裝或更新插件，並開啟插件自動更新。
- 下載量：cad 約 130 MB；第一次建模時再下載 CAD 核心約 620 MB，合計約 750 MB。
- 僅 Linux：CAD 核心需要系統的 OpenGL 程式庫 `libGL.so.1`，Debian 與 Ubuntu 的套件名稱是 `libgl1`。一般桌面版通常已內建；缺少時先說明並取得同意，再執行 `sudo apt install libgl1`。
- Windows 11 若出現 `ImportError: DLL load failed while importing OCP`，先核對 Windows 是否同時回報「智慧型應用程式控制」封鎖該 DLL。若已確認封鎖，可選擇在 WSL 執行 CAD。若考慮調整系統保護，先在「Windows 安全性 › 應用程式與瀏覽器控制」查看本機可用選項，再由使用者決定。部分已更新裝置可直接重新啟用這項保護，其他裝置可能需要重設。[text-to-cad 安裝說明](https://github.com/earthtojake/text-to-cad/blob/main/docs/install.md#what-it-needs) · [Microsoft 常見問題](https://support.microsoft.com/zh-tw/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)

只想裝某一個 AI 工具的插件、或一鍵安裝失敗時，依上游 [Install by hand](https://github.com/earthtojake/text-to-cad/blob/main/docs/install.md#install-by-hand) 的對應段落手動安裝。

安裝後：

1. 重開終端與 AI 工具，讓新的 PATH 和插件生效。
2. 重跑 `python tools/check_setup.py`，確認顯示 cad 版本。
3. 執行 `cad doctor`，依最後一行的提示處理。

僅 Windows：若 cad 回報 `uv left files in an app's private folder: ...`，表示之前曾在市集 App 的終端裡執行過 uv。照訊息在檔案總管刪除該資料夾（在該 App 裡刪除無效），再從一般 PowerShell 重新安裝。

### cad 已安裝但找不到

uv 把 cad 放在它的工具資料夾：有設定 `UV_TOOL_BIN_DIR` 時用它，否則依序是 `XDG_BIN_HOME`、`XDG_DATA_HOME` 旁的 `bin`，最後是使用者資料夾下的 `.local/bin`（Windows 是 `%USERPROFILE%\.local\bin`）。`uv tool dir --bin` 會顯示本機實際的位置。`check_setup.py` 在 PATH 找不到 cad 時會到這些資料夾找；顯示 `cad is installed at ... but its folder is not on PATH` 時，cad 已經裝好，不需要重新安裝（重裝要再下載約 750 MB）：

- Windows：安裝程式已把該資料夾加入使用者 PATH，但安裝前就開著的終端看不到。關掉終端與 AI 工具再重開；仍然找不到時執行 `uv tool update-shell`，再重開一次。
- macOS 與 Linux：在目前的終端執行輸出裡的 `export PATH="<資料夾>:$PATH"`，即可在這個視窗使用。要以後都生效，把同一行加到 `~/.zshrc`（macOS 預設的 zsh）或 `~/.bashrc`（Linux 常見的 bash），或執行 `uv tool update-shell`，再開新的終端機。

### cad 有新版或更新失敗時

cad 預設會自己更新：有新版時，它在下次啟動服務（`cad server start`，包括第 4 步測試替你啟動的那一次）時自行安裝。`cad update auto status` 顯示這項設定，`cad update auto off` 關閉、`cad update auto on` 開啟。關閉後 cad 只在執行 `cad update` 時更新。`check_setup.py` 只讀取這項設定（`cad auto-update: on` 或 `off`），不會更改它。

更新失敗時，訊息通常只出現在預覽器或某一次命令的輸出，AI 不一定看得到。所以 `python tools/check_setup.py` 會讀 `cad doctor --json`，把下列情形印出來：有新版、上次更新失敗、uv 在 App 的私有資料夾留了檔案，以及 `cad doctor` 建議的處理方式。這一步不連網，也不改變任何東西；最新版本是 cad 上次查到後記下來的。

AI 每次對話第一次用到 cad 之前會執行一次，有狀況就在回覆裡告知一次：目前版本、最新版本、失敗的原因與建議的處理方式。工作室的工具與 AI 都不會執行 `cad update`；但自動更新開著時，cad 會在啟動服務時自行更新，工作室不觸發也不阻擋。要不要更新、要不要關閉自動更新，都由使用者決定。

決定更新時，由使用者在**一般的 PowerShell 或 Windows Terminal 視窗**執行 `cad update`，或重跑上面的一鍵安裝命令。`cad doctor` 回報 `uv left files in an app's private folder` 時，先照上一段刪除該資料夾。更新後重跑 `python tools/check_setup.py --smoke`，確認仍能建模並讀回 STEP。不更新也可以繼續使用目前的版本，是否可用以第 4 步的測試為準。

## 4. 測試件驗收

執行前，第 2 步若顯示 `cad auto-update: on`，AI 先告訴使用者：這次測試若需要啟動 cad 服務，cad 可能在啟動時自行更新到最新版；問使用者要不要先執行 `cad update auto off` 關閉自動更新。使用者決定後再執行測試，AI 不自行更改這項設定。

```powershell
python tools/check_setup.py --smoke
```

它先做第 2 步的檢查，再：

1. 若 cad 服務沒有在執行，先執行 `cad server start`。自動更新開著（或讀不到設定）時，啟動前會先印一行 `Note: cad auto-update is on, so starting the cad server may update cad first.`（讀不到時為 `... is unknown; ...`）；
2. 建一塊 30 × 20 × 4 mm、中央有 6 mm 通孔的測試板；
3. 匯出 STEP 到系統暫存目錄，再把 STEP 讀回來量測；
4. 刪除暫存檔；若服務是它啟動的，最後執行 `cad server stop`；
5. 再讀一次 cad 版本。版本和測試前不同時印出 `cad updated itself during this check: 0.11.24 -> 0.11.30. ...`，AI 把新舊版本告訴使用者。

第一次執行需要連網下載 CAD 核心，可能要幾分鐘。成功時最後顯示：

```text
STEP OK: 30.000 x 20.000 x 4.000 mm, through bore 6.000 mm, 1 solid
```

這一行就是初始化的驗收：尺寸、孔徑與實體數量都是從匯出的 STEP 量得的。沒有這一行、或程式以 `Setup check failed:` 結束時，把完整輸出回報給使用者。常見原因：

- `DLL load failed while importing OCP`（Windows）：依第 3 步核對是否有 Windows 封鎖訊息。
- `libGL.so.1: cannot open shared object file`（Linux）：依第 3 步安裝 `libgl1`。
- 下載核心失敗：檢查網路後重跑。
- 其他錯誤：執行 `cad doctor`，依它最後一行的建議處理後重跑。

## 5. 記住常用印表機

先執行 `python tools/printers.py list`。已經登記的設備直接沿用。第一次只問「你平常用哪台印表機？也可以先跳過。」使用者說「拓竹 A1」就帶入原廠成型尺寸，噴嘴標成「原廠預設」，接著談作品。材料與實裝噴嘴等使用者提到，或確實影響作品時再補；最晚在該模型第一次執行可印性檢查前問（見[回讀量測與有效設定](#回讀量測與有效設定)）。跳過設備設定也能建模。

以下為獨立操作範例，在工作室根目錄執行。名稱依使用者回答填寫。

```powershell
python tools/printers.py catalog "拓竹 A1"
python tools/printers.py add "拓竹 A1" --name 家用
python tools/printers.py edit 家用 --nozzle 0.6 --filament PETG
python tools/printers.py add "A1 mini" --name 小台
python tools/printers.py default 小台
python tools/printers.py use desk-cable-clip 小台
```

- `add` 在標準輸出印出登記結果的 JSON，另在標準錯誤印出摘要：機型、成型尺寸與噴嘴（`[factory]` 為原廠值，`[confirmed]` 為已確認的值）、材料，以及還沒確認的項目要用哪個 `edit` 命令補上。材料顯示 `to be confirmed` 時，之後的 DFM 命令不會帶 `--material`。
- 第一台會成為預設機。可省略 `--name`，也可以替兩台同型機取不同名字。「以後用小台」改 `default`，新模型建立時會記住它。「這件用小台」用 `use`，只換指定模型，同時清掉先前指定的機型、噴嘴與機器範圍，保留材料與層高。「這件用 PETG」只改該模型的 `print_overrides.filament`。
- 用 `catalog "Ender"` 可列出候選，再確認完整型號。表外機先查原廠，可用 `add "完整機型" --custom --source "https://..." --factory-volume X Y Z --factory-nozzle 0.4` 保存原廠資料。缺資料的選項可省略。只知道床面長寬時可填 `--factory-volume 250 220 "?"`，之後檢查只會把高度標成未知。
- 實際範圍與原廠不同，說明兩組數字。使用者確認改裝或實測後，用 `edit 家用 --volume X Y Z --confirm-volume` 記住。H2D 用 `print_settings.py <id> --mode single` 或 `--mode dual` 指定本次模式，固定模式可用 `printers.py edit <名稱> --mode dual`。
- 設備存在本機 `config/workshop.local.json`。舊式 `print_defaults` 仍有效。第一次登記同一款實機會帶入舊設定。未綁定的舊模型沿用舊資料；缺少紀錄時，等它需要列印再選機並用 `use` 記住。
- 有安裝 Bambu Studio 時，第一次[背景切片](#背景切片)會把它目前選的機型、列印設定與耗材記進同一個檔案的 `slicer_presets`，並說明記了什麼。使用者不需要另外準備。
- `config/printer-catalog.json` 每款附原廠來源與核對日期。隨機噴嘴與支援的選配口徑分開記。實際材料依使用者選擇，層高、溫度與速度依本次切片設定。

## 參考版本

本工作室在 Windows 11、cad 0.11.23 上實際使用與驗證。text-to-cad 約每兩三天發布一個修正版，插件也會自動更新，所以本機版本常會和參考版本不同；第 2 步只會顯示提示，是否可用以第 4 步的 STEP 回讀結果為準。

macOS（Apple 晶片）與 Linux（Ubuntu）由 GitHub Actions 自動化測試，和 Windows 一起在每次推送到 `main` 時及每週一次執行：以當時最新版 cad 完成第 4 步的測試件驗收，重建範例 `examples/desk-cable-clip/`、讀回匯出的 STEP，並做 FDM 可印性檢查（內容見 [CONTRIBUTING](../CONTRIBUTING.md#ci-檢查什麼)）。這兩個平台還沒有人實際操作過；Intel Mac 與其他 Linux 發行版不在測試範圍內。

## 建模與匯出

以下是 AI 建模時使用的命令，供需要時手動操作。每個 `models/<id>/` 是一個獨立的 CAD 專案，命令都從該資料夾執行，相對路徑以它為起點。以已用 `python tools/new_model.py desk-cable-clip "桌邊集線座"` 建立的集線座為例。這裡的腳本是簡化示意；完整做完一版的實例見 [examples/desk-cable-clip/](../examples/desk-cable-clip/)。

### 模型腳本

`models/desk-cable-clip/model.json` 的尺寸：

```json
{
  "name": "桌邊集線座",
  "parameters_mm": {
    "clip_width": 30,
    "clip_depth": 20,
    "clip_thickness": 4,
    "cable_hole_diameter": 6
  },
  "print_overrides": {}
}
```

`models/desk-cable-clip/src/clip.py`：

```python
import json
from pathlib import Path

import build123d as bd
from cad import model

MODEL_DIR = Path(__file__).resolve().parents[1]


@model
def clip():
    settings = json.loads((MODEL_DIR / "model.json").read_text(encoding="utf-8"))
    p = settings["parameters_mm"]
    body = bd.Box(p["clip_width"], p["clip_depth"], p["clip_thickness"])
    body -= bd.Cylinder(p["cable_hole_diameter"] / 2, p["clip_thickness"])
    body.label = "clip"
    return body


if __name__ == "__main__":
    clip()
```

- `model.json` 以腳本自身位置定位，並在 `@model` 函式內讀取。如此從哪個目錄執行都讀到同一檔，改了 `model.json` 也會觸發重建。
- 最後兩行不可省略。只有呼叫 `clip()` 才會建模；少了它，`cad run` 不報錯也不建任何東西。

### 建模

```powershell
cd models/desk-cable-clip
cad server start
cad run src/clip.py
```

`cad server start` 每次開機後執行一次即可，`cad server status` 可確認服務狀態。服務沒有執行時，其他命令會顯示 ``the cad server is not running: run `cad server start` ``。成功的輸出類似：

```text
built src/clip.py::clip cold in 4.55s: bodies 1 run; 6 misses, 0 hits; ...
  parts 1 · bounds 30 × 20 × 4 mm · joints 0 · sequences 0
  id: 71997b58-e5da-5e00-a8c7-b48a17a8b6d0
  view: http://127.0.0.1:3245/71997b58-e5da-5e00-a8c7-b48a17a8b6d0?token=...
```

- `id:` 是文件 ID，之後的命令都用它。ID 由腳本路徑和函式名稱決定，重跑時不變；換了腳本位置或函式名稱才會變。
- `view:` 是即時預覽網址，交給使用者在瀏覽器開啟。之後每次重跑，已開啟的頁面會自動更新。網址指向本機（`127.0.0.1`），只有執行 cad 服務的那台電腦打得開；使用者在別台電腦或手機上時，改附 `cad model snapshot` 的預覽圖。網址帶 token，只放在回覆裡，不寫進檔案；檔案只記文件 ID。
- 先核對 `parts` 和 `bounds` 是否符合設計。
- **沒有 `id:` 行就是沒有建出任何模型**，即使命令沒有報錯；檢查腳本最後是否呼叫了 `@model` 函式。
- **結束碼不是 0 時，先修好腳本再匯出。** 建模失敗後 cad 仍保留上一次成功的模型，`cad model export`、`snapshot`、`dfm` 會拿舊形狀照做，結束碼仍是 0。不要用管線過濾 `cad run` 的輸出（例如接 `Select-String` 或 `tail`），管線會蓋掉它的結束碼；要篩選時先把輸出存成檔案。

### 核對、匯出、預覽圖、可印性

在 PowerShell 先把 ID 存入變數（換成這次輸出的 ID）：

```powershell
$id = "71997b58-e5da-5e00-a8c7-b48a17a8b6d0"
cad model inspect $id
cad model export $id work/r001/desk-cable-clip_r001.step work/r001/desk-cable-clip_r001.geometry.3mf
cad model snapshot $id work/r001/desk-cable-clip_r001.png
cad step dfm work/r001/desk-cable-clip_r001.step --process printing --technology fdm --json > work/r001/dfm.json
python ../../tools/dfm_summary.py work/r001/dfm.json
```

macOS 與 Linux 的終端機（zsh、bash）把第一行寫成 `id="71997b58-e5da-5e00-a8c7-b48a17a8b6d0"`，等號兩邊不留空格；其餘各行不變。

| 命令 | 用途 |
| --- | --- |
| `cad model inspect` | 零件名稱、外尺寸、體積 |
| `cad model export` | 依副檔名寫出檔案（`.step`、`.stl`、`.3mf` 等），可一次寫多個 |
| `cad model snapshot` | 存一張預覽圖。`--camera` 指定視角（`iso`、`front`、`back`、`left`、`right`、`top`、`bottom`），要多個角度時各存一張 |
| `cad step dfm <受驗檔> --process printing --technology fdm` | FDM 可印性檢查，檢查的是要交付的 STEP 本身。不加 `--json` 時直接印出結果，最後一行 `OK` 為通過、`FAILED` 為有錯誤。完整的參數（設備、層高、材料）由 `print_settings.py --step <受驗檔>` 印出 |
| `tools/dfm_summary.py` | 把一個或多個 `dfm --json` 的結果彙整成可以貼進 `release.md` 的摘要 |

**可印性檢查只跑這一條。** 交付的檢查以受驗的 STEP 為準。`cad model dfm <文件 ID>` 用同樣的參數檢查還沒匯出的模型，建模途中想先看時可用，交付時不必兩條都跑。有螺牙的零件面很多，一次可能要好幾分鐘，在背景執行。

`dfm_summary.py` 只取 cad 判定的結果（`status`）、發現的問題（`findings`）與沒有檢查到的項目，不改動原來的 JSON。每種問題一列，附件數、最嚴重的一處與位置。JSON 缺欄位或不是 `dfm --json` 的輸出時，它指出缺什麼，結束碼是 1；零件有沒有通過不影響結束碼。

**疑似誤判的「沒有貼平台」。** cad 以網格的最低點當作平台。零件有自由曲面時，網格可能比平的底面低百分之幾 mm，整個底面就被當成懸空，回報 `no_bed_contact`。摘要發現離平台 0.1 mm 以內有朝下的水平平面時，標「疑似誤判」，加總這些平面的面積，並附上判斷依據與確認方法；沒有這種平面時不標。這只是標註，該項仍然列出。要在切片預覽的第一層確認底面確實貼著平台，才能當成誤判。

### 回讀量測與有效設定

```powershell
cad run ../../tools/measure_step.py work/r001/desk-cable-clip_r001.step
python ../../tools/print_settings.py desk-cable-clip --step work/r001/desk-cable-clip_r001.step
```

| 命令 | 用途 |
| --- | --- |
| `tools/measure_step.py` | 讀回匯出的 STEP 本身，列出實體數、外尺寸、體積、圓孔與圓槽的直徑和位置、平行面之間的槽寬與壁厚；圓角另列，不算成孔。加 `--json` 輸出 JSON。曲面或斜面的壁厚不量，輸出會列明。有自由曲面時外尺寸另以網格核對，見下方說明 |
| `tools/print_settings.py` | 列出模型、具名設備、原廠與共用設定的有效值和來源，並輸出各種耗材對應的 DFM 命令。沒有明確設定層高時，帶入這次切片會用的層高。加 `--step <受驗檔>` 時印出 `cad step dfm <受驗檔>`，不加時印出 `cad model dfm <id>`，兩者的參數相同 |

DFM 命令的 `--layer-height` 用的是這次切片實際會用的層高，依序取：模型 `model.json` 的 `slicer_overrides.layer_height`、設定的 `layer_height_mm`（模型、具名設備、共用設定）、這次採用的 Bambu Studio 專案檔、[切片設定](#背景切片)的列印設定檔（工作室紀錄、Bambu Studio 目前選擇、原廠預設）。後兩種會在 `layer_height_mm` 那一列標明來源，例如 `[列印設定檔 0.20mm Standard @BBL A1（工作室紀錄）]`；這只影響檢查，不會寫入任何設定，JSON 的 `effective.layer_height_mm` 仍只代表明確設定的值，推得的值在 `check_layer_height`。有多個專案檔還沒選定、找不到 Bambu Studio 的設定資料夾，或用 `--device` 臨時換機時，層高維持 `to be confirmed` 並說明原因。

有欄位待確認時，DFM 命令下方的 `Left off, to be confirmed:` 列出沒有帶入的參數。缺的是材料（包含耗材名稱對應不到 cad 材料）或層高時，再多一行 `Incomplete check:`：少了 `--material` 或 `--layer-height`，DFM 不會做與它相關的判定，結果仍可能是 `OK`，不能當成完整的可印性結果。該模型第一次執行 DFM 前看到這一行，先問使用者材料或層高並附建議值（耗材已設定、只是對應不到 cad 材料時不必問）；使用者決定先不定時，在 `release.md` 的「可印性檢查」寫明這次未含的判定。

設備工具會取最近有儲存 Bambu Studio 專案的版本。該版只有一個 3MF 時會採用該檔，有多個時會列出候選，用 `--printer` 選一個，或用 `--no-project` 改用工作室的設定。[標示作廢的版本](#作廢已交付的版本)會被跳過，並在輸出與 JSON 的 `warnings` 說明跳過了哪一版、改用哪一版；用 `--printer` 明確指定作廢版本的專案時照用，同樣附上提醒。可在模型資料夾執行 `python ../../tools/print_settings.py desk-cable-clip --printer "releases/r001/bambu/A1 fit test.3mf"` 指定試印或正式件的專案。路徑可用絕對路徑，或相對於模型資料夾。JSON 的 `printer_projects` 列出候選，`printer_file` 是選定的檔案，多個候選尚待選擇時為 `null`。

零件有自由曲面（平面、圓柱、圓錐、球面、環面以外的面）時，CAD 核心算出的外框可能比實際形狀大。`measure_step.py` 會另以 0.01 mm 的網格核對整件與各實體的外框，某一側相差超過 0.05 mm 時，那一側改採網格的數值，並以 `Size read from a 0.01 mm mesh ...` 列出改了哪一側、原本是多少；JSON 記在 `mesh_bounds`，沒有改動時是 `null`。其餘各側維持核心算出的數值，圓柱等外形不會因網格而變小。有面轉不成網格時不改採網格，並在輸出註明。較早的版本沒有這項核對，拿舊的量測 JSON 當基線比對時，外尺寸的差異可能來自這裡，重新量一次基線即可確認。

寬度（2 × 面積 ÷ 周長）小於 0.05 mm 的極窄面以 `Reminder: ... narrower than 0.05 mm` 列出，每個實體最多列 5 個並附總數，JSON 的 `narrow_faces` 記全部的數量。這種碎面常是布林運算或圓角留下的，切片通常不受影響，強度分析的網格卻可能因此產生不了。這是提醒，不影響結束碼。

量測、形狀比對、切片與擺向比較的 JSON 都有 `input_file`，記下量的是哪一個檔：檔名、SHA256 與大小。`releases.py check` 用它核對報告量的是不是交付的那個檔（見[交付](#交付)）。

`measure_step.py`、`measure_mesh.py` 的 `--output-json` 與 `print_settings.py --snapshot` 不覆寫既有的檔案。輸出檔已經存在，或資料夾不存在時，工具在量測之前就停下並說明：檔案仍是上次的內容，請換一個檔名再執行。

組裝 STEP 的圓孔會標出所屬實體編號與圓柱段長度。兩片各厚 3 mm 的板子若各有一個 Ø4 mm 孔，報告會列出兩筆孔位。兩孔同軸、等徑、首尾相接，且整個孔徑沿軸向穿出組裝件的路徑暢通時，另列一條長 6 mm 的貫通孔。JSON 中各孔的 `solid_index` 對應 `solids` 的編號，組裝貫通孔列在 `assembly_bores`。

### 自寫檢查

`measure_step.py` 不量的特徵（曲面的壁厚、配合物所在的空間有沒有材料、活動件掃過的空間）要另外寫檢查腳本，以 `cad run` 執行。以下是實際踩過的陷阱。

**判斷一個點在不在零件裡，用網格，不用 `Solid.is_inside`。** 實體的點位判斷在扭轉的曲面（螺牙）附近會答錯，而且慢。在一個有印出式螺牙的握把上各測 1500 個點：螺孔周圍有 5 個點答錯（其中一點在孔裡、離表面 1.1 mm，卻被判為在實體內），每個點要 0.05 到 0.09 秒；網格的判斷每個點 0.007 到 0.02 秒，沒有答錯。

```python
import build123d as bd
import numpy as np
import trimesh
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer


def to_mesh(shape, path, tolerance=0.01):
    """Mesh a shape at an absolute tolerance in mm and load it for point tests."""
    BRepMesh_IncrementalMesh(shape.wrapped, tolerance, False, 0.3, True)
    StlAPI_Writer().Write(shape.wrapped, str(path))
    return trimesh.load(path, process=True)


part = bd.import_step("work/r001/part.step")
mesh = to_mesh(part, "work/r001/check/_part.stl")
assert mesh.is_watertight
inside = mesh.contains(np.array([[10.0, 5.0, 2.0], [200.0, 0.0, 0.0]]))
```

- 網格自己控制公差。`bd.export_stl(..., tolerance=0.01)` 與 `Shape.tessellate()` 的公差是相對值，不是 0.01 mm（見[前後版形狀比對](#前後版形狀比對)）。
- 離表面比網格公差還近的點，答案不可靠。檢查的容差要大於網格公差，或把貼著表面的點排除並說明排除了多少。
- 體積（重疊多少、某個範圍內有多少材料）用實體的布林運算，數值是精確的。兩個幾乎重合的自由曲面互相做布林運算會失敗或給出無效的結果，這種情形改用 `compare_shapes.py`。

**先估時間，再決定取樣量。** 先用一百個點跑一次，乘上要取的點數。一次檢查超過兩分鐘時在背景執行；取樣點通常幾千到一萬個就夠，細網格加幾十萬個點很容易超過時間上限。要量點到表面的距離時，`trimesh.proximity.closest_point` 很慢，12 萬個點約 80 秒；`compare_shapes.py` 用的 `scipy.spatial.cKDTree` 快得多。

**結論是「0」的檢查都附反向對照。**「這個範圍內體積為 0」「沒有點落在零件裡」這類結果，檢查寫錯時也會得到 0。把零件或檢查區域移動 1 到 2 mm 再跑同一個檢查，確認測得非零，並把兩個數字一起寫進 `release.md`，例如「電池蓋擺動範圍內 0 mm³；零件朝電池蓋移 2 mm 時測得 1046 mm³」。

**讀截面要看整條輪廓。** 只取極值（最寬、最深）會漏掉凹槽、凸起與缺口。

### 尺寸核對與重印

設計前從根目錄執行 `python tools/print_settings.py <id> --size 280 10 4`，可看到預計擺放方向上哪一軸超出多少。可討論旋轉擺放，拆件或縮放需由使用者決定。

交付時在模型資料夾執行以下範例，換成本版實際檔名。範例假設暫存目錄已建立。STEP 座標軸應對應預定列印方向；其他擺法要實際旋轉零件後重測，或在切片器驗證並記錄方向。

```powershell
cad run ../../tools/measure_step.py work/r001/clip.step --output-json work/r001/measurements.json
python ../../tools/print_settings.py desk-cable-clip --measurements work/r001/measurements.json --snapshot work/r001/print-settings.json
```

整件列印查整體外尺寸。每個實體確定各自獨立列印時可加 `--separate`。一個列印件含多個實體，或各件需要不同擺法時，逐件回讀實際定向的 STEP。外尺寸在範圍內之後，禁印區、裙邊、支撐與同盤排列仍需在切片器確認。材料提醒要有原廠依據，卡扣手感留待試印。

切片專案的機型、口徑或可用範圍與模型設定有差異，先說明差異，確認本次專案或設備後再採計 DFM 結果。幾何 3MF 缺設備資料時，切片條件標待確認。重印時用 `--printer` 指定本次實際專案。`--measurements` 或 `--compare` 指到作廢版本裡的檔案時照常處理，並提醒那一版已作廢。

H2D 的切片專案可能記錄整個平台的寬度。設備與專案都選 H2D 時，用 `--mode single` 或 `--mode dual` 指定本次模式，尺寸檢查與 DFM 才能套用對應的可用範圍。模式未知時，能先確認超出平台的尺寸，平台內的擺放仍待確認。

有多份定向 STEP 時，重複帶入 `--measurements` 即可把每件的檢查結果放進同一份快照。本次只有幾何、尚無適用切片專案時可用 `--no-project` 略過舊專案。

將 `print-settings.json` 隨新版本保存。重印時從模型資料夾執行 `python ../../tools/print_settings.py desk-cable-clip --compare releases/r001/print-settings.json`。本次臨時換機可加 `--device 小台`。只針對變動重查，例如換噴嘴要複驗薄壁與細節。舊版若沒有快照，參考當版 `release.md`，未記錄的欄位保留待確認。

### 背景切片

幾何檢查只能推測切片的結果。交付前讓 Bambu Studio 在背景實際切一次，不會開啟視窗，再把結果讀回來。在模型資料夾執行，每個列印件給一個檔案：

```powershell
python ../../tools/slice_report.py desk-cable-clip work/r001/desk-cable-clip_r001.step --output work/r001/slice
python ../../tools/slice_report.py pen-box work/r001/body.step work/r001/lid.step --output work/r001/slice
python ../../tools/slice_report.py desk-cable-clip work/r001/desk-cable-clip_r001.step --output work/r001/slice --filament PETG
```

STEP 由工具呼叫 `cad step export` 轉成網格，所以 cad 服務要在執行中；STL 與 3MF 直接使用。零件照檔案的座標軸切，不自動轉向。

它回報七項：

| 項目 | 怎麼得到 |
| --- | --- |
| 網格是否封閉 | 切片前量測要切的網格；輸入是 STEP 時另以 0.01 mm 轉一份一起檢查。不需要 Bambu Studio |
| 需不需要支撐 | 設定沒開支撐時多切一次並打開支撐，看有沒有產生支撐料。沒開支撐的切片一定沒有支撐，不能拿來判斷 |
| 支撐約幾克 | 把 G-code 裡支撐區段的擠出量加總，是估算值 |
| 總用料 | 切片器的數字 |
| 預估時間 | 切片器的估計，含開機準備流程 |
| 切片器警告 | 例如懸空、超出盤面 |
| 實際採用的設定 | 從切好的 G-code 讀回，並標明來源 |

設定的來源依序是：

1. 該模型的 Bambu Studio 專案檔。用 `--project` 指定，或取最新一版 `bambu/` 內唯一的 3MF；有多個時不切片並列出候選，要用 `--project` 選一個，或用 `--no-project` 改用工作室的切片設定，再重跑。自動尋找時跳過[作廢的版本](#作廢已交付的版本)，報告的 `warnings` 會說明；`--project` 指定作廢版本的專案，或輸入檔位於作廢版本的資料夾時照做並提醒。
2. 工作室記的切片設定。
3. Bambu Studio 目前選的機型、列印設定與耗材。第一次切片時採用並記進 `config/workshop.local.json`，只在它的機型和工作室的機型相同時採用。
4. 原廠預設：依工作室的機型與噴嘴，取該機型設定檔指定的預設列印設定與耗材。

材料依序取 `--filament`、該模型的 `print_overrides.filament` 第一項、工作室設定的第一種。使用者說「這件用 PETG」時先寫入 `print_overrides.filament`，之後每次切片都用它。沒有指定時以第一種材料計算，報告會標明；換材料後時間與用料略有不同。

| 狀態 | 意思 | 結束碼 |
| --- | --- | --- |
| `ok` | 切片完成，回讀的機型、噴嘴、成型範圍與耗材都和預期相同 | 0 |
| `failed` | 切片器回報錯誤、逾時或轉檔失敗 | 1 |
| `untrusted` | 切片完成，但回讀的設定和預期不同，或被自動分成一盤以上（結果只有第一盤，會少報時間與用料）。數字不採計 | 1 |
| `skipped` | 找不到 Bambu Studio、無法決定設定，或有多個專案檔待選 | 3 |

結束碼不是 0 時，輸出最後會逐項印出「處置：」，說明要修正、由使用者決定，還是可以照常交付；最後一行是「結束碼 N：意思」。`--json` 與 `slice-report.json` 的 `next_steps` 是同樣的處置文字。

`failed`、`untrusted` 與 `skipped` 不擋交付：先排除能排除的原因，仍然不行就照常交付模型，`release.md` 的切片進度維持待確認並寫明原因。例外是有多個專案檔待選：先選定專案並重跑，不能當成照常交付的略過。工具不會自動改用工作室的設定，因為兩者的層高、牆數或填充不同時，時間與用料可以差一半以上。

**Bambu Studio 不接受設定時。** 訊息是「Bambu Studio 不接受這次的設定（結束碼 -2）」，並列出這次的全部覆寫。工具不重試同一組設定，改用一個 10 mm 的方塊逐項加入覆寫，找出被拒的是哪幾項；要搭配別項才合法的設定不會被誤認。沒有覆寫時，被拒的是設定檔本身。零件是 `failed`，修正 `slicer_overrides` 後重跑。

**覆寫有沒有生效。** 切片後工具從 G-code 讀回每一個覆寫。值和要求的不同時列提醒，例如 `wall_loops` 寫 2.5，實際會變成 2；G-code 沒有寫出的設定標「未回讀」。這只是提醒，不影響結束碼。

**兩件以上時的時間。** 每一件都是單獨切的，各自含開機準備。各件的時間不能相加，整盤的時間要排盤後另外切。

切片器程序異常結束（結束碼不是 0，也沒有留下結果，也不是拒絕設定的 -2）時，工具會自動再跑一次，並在該零件的提醒註明「重試後成功」，或在原因註明「重試一次後仍然失敗」。切片器自己回報的錯誤碼（例如 -100）與逾時不重試。

輸出資料夾裡上一次的檔案刪不掉時（有程式開著其中的檔案，或終端機的工作目錄在裡面），工具會等一下再試，仍然不行就回報「無法清除上一次的輸出」和路徑，只有那個零件是 `failed`。關閉占用的程式後重跑，或換一個 `--output`。

#### 網格是否封閉

STEP 的實體有效、切片也通過，轉成網格後仍可能有破邊，例如溝紋漸淡到零深度留下的薄邊。切片器遇到這種網格多半照切，數字卻可能不對。工具在切片前量測網格，每個零件多一列：

```text
網格            封閉（切片用的網格與 0.01 mm 的網格）
網格            不封閉：切片用的網格 4 條破邊，位於 x 4.5–6.2、y -15.9–-14.6、z 58.1–60.5；0.01 mm 的網格 4 條破邊
```

- 檢查兩份：要切的那一份，以及輸入是 STEP 時另以 0.01 mm 轉出的一份（放在 `mesh-check/`，不拿去切片）。`--tolerance` 已經是 0.01 或更細時只檢查一份。STL 輸入檢查檔案本身；3MF 輸入不檢查。
- 有破邊（只被一個三角形用到的邊）就是不封閉，並列出破邊所在的範圍。零件互相接觸而共用的邊不算。三角形繞向不一致與退化三角形只列為提醒。
- 不封閉時照常切片，數字僅供參考，**結束碼是 5**，優先於 1、3、4。修正幾何、重新匯出並重跑，封閉後才交付。改造既有模型時，原件本來就有的破洞記入基線，由使用者決定。
- 找不到 Bambu Studio 時零件仍是 `skipped`，但這項檢查照做。
- 檢查沒做成時，「網格」一列寫「未檢查」，提醒會說明原因。輸入檔找不到或 STEP 轉檔失敗（例如 cad 服務沒有在執行）的零件是 `failed`，有沒有 Bambu Studio 都一樣。

#### 列印要求

切片後，工具會對照該模型 `model.json` 的 `print_requirements`，說明符不符合：

```json
"print_requirements": {
  "supports": "none",
  "max_time_min": null,
  "max_filament_g": null,
  "orientation": "平面朝下，線槽開口朝上"
}
```

| 欄位 | 值 | 判定 |
| --- | --- | --- |
| `supports` | `"none"` 不可用支撐、`"allowed"` 可以用、`null` 還沒問 | `"none"` 時，切片判定需要支撐就是不符合 |
| `max_time_min` | 分鐘，或 `null`。以單件單獨列印計，不是整盤的時間 | 預估總時間超過就是不符合 |
| `max_filament_g` | 克，或 `null` | 總用料超過就是不符合 |
| `orientation` | 文字，或 `null` | 不判定，只供紀錄 |

- 新功能件在需求確認時問「能不能接受支撐」並記入 `supports`。擺向由建模者提議，理由寫在 `brief.md` 的「列印方式」。時間與用料上限等使用者提到才填。
- 沒有 `print_requirements`，或某一項是 `null`，那一項就不判定，只列數字。舊模型不必修改。
- 允許支撐而且零件需要支撐時，時間與用料取開支撐那次切片；其他情況取照設定那次。
- 切片完成但有任一項不符合時，結束碼是 4。這和 1、3 的處理不同：先回報哪一項不符與實測值，並提出改法（修改形狀、改擺向，或放寬要求），由使用者決定。放寬時更新 `print_requirements` 與 `brief.md` 再切一次。
- 切片狀態不是 `ok` 時不判定，結束碼維持 1 或 3。
- 「不需要支撐」是依切片器的判定與設定檔的門檻角度。懸空處的表面品質仍以試印為準。

沒有專案檔時，列印板類型取該機型在 Bambu Studio 新專案的預設（A1 是 Textured PEI Plate），報告的「覆寫」會列出來。少了這一項，命令列會以 Cool Plate 切片，PETG 這類耗材會被拒絕。實際用別種列印板時，在 `slicer_overrides` 加 `curr_bed_type`。

其他選項：`--tolerance` 指定 STEP 轉網格的公差（有配合的零件依上游 `exports.md` 的 Mesh tolerance），`--timeout` 是每次切片的秒數上限（預設 300），`--slicer` 指定 Bambu Studio 執行檔的位置，`--json` 輸出完整報告。

輸出資料夾內有 `slice-report.json`（隨版保存）、`<零件>_slice-check.gcode.3mf`（只供檢查）、`presets/`（這次用的完整設定檔）、轉出的網格、`mesh-check/`（只供封閉檢查的細網格），`runs/<零件>/` 下每次切片的原始輸出，以及設定被拒時逐項診斷用的 `settings-probe/`。切片檔沒有經過使用者在畫面上確認擺盤與支撐，要列印時仍在 Bambu Studio 開啟模型、確認後另存專案。

查詢與更新工作室記的切片設定，在工作室根目錄執行：

```powershell
python tools/slicer_presets.py show
python tools/slicer_presets.py show desk-cable-clip --filament PETG
python tools/slicer_presets.py remember
python tools/slicer_presets.py set-filament PETG "Generic PETG @BBL A1"
```

- `show` 列出這次會用的機型、列印設定與耗材設定檔及各自的來源，不寫入任何檔案。Bambu Studio 目前選的機型、列印設定，或這次計算的材料所用的耗材設定，和工作室記的不同時會提醒；其他材料的耗材設定不同不提醒。
- `remember` 重新讀取 Bambu Studio 目前的選擇並取代紀錄。使用者在 Bambu Studio 換了層高或耗材、並確認以後都用新的設定時執行。Bambu Studio 選的機型和工作室的機型不同時它會拒絕，先用 `printers.py` 更新設備或在 Bambu Studio 改選。
- `set-filament` 指定某種材料用哪個耗材設定檔。沒有指定時，工具會找適用這台機型的 `Generic <材料>` 設定檔，並在報告標為推定；找不到或有多個時列出候選，請使用者指定。這時 Bambu Studio 如果選了同材料的另一個設定（例如自己存的設定），提醒或原因會寫出它的名稱與完整的 `set-filament` 命令；工具不會自動改用它。
- 在 Bambu Studio 自己存的耗材設定也可以用 `set-filament` 指定。這類設定沒有上層設定時可能缺少切片器要求的欄位，工具寫出完整設定檔時會補上，不改動原本的設定。
- Bambu Studio 目前選的機型或噴嘴和工作室的設定不同時，工具不採用它的選擇，改用工作室機型與噴嘴的原廠預設，並提醒。
- 單一模型要用不同的切片設定時，在它的 `model.json` 加 `slicer_overrides`，鍵名用 Bambu Studio 的設定名稱，例如 `{"sparse_infill_density": "30%", "wall_loops": 3}`。
- 要實心填充時，密度和圖樣要一起寫：`{"sparse_infill_density": "100%", "sparse_infill_pattern": "zig-zag"}`。大部分填充圖樣不能用在 100%，只寫密度時 Bambu Studio 會拒絕整組設定。

用工作室紀錄或原廠預設切出來的數字，在使用者沒有另外調整設定時才會和 Bambu Studio 畫面上一致。命令列的行為依 Bambu Studio 版本而異，這個流程在 2.9.1 驗證過。

### 匯出專案

切片報告的「覆寫」列出模型自己的設定（填充、層高、風扇等）時，這些設定不在交付的 STEP 裡。這支工具把設定、零件與件數放進一個 Bambu Studio 專案，使用者開啟後核對即可，不必逐項設定。在模型資料夾執行，每個檔案後面寫件數：

```powershell
python ../../tools/export_project.py desk-cable-clip --plate work/r002-build/clip.step=4 --output work/r002-build/project
python ../../tools/export_project.py pen-box --plate work/r001/body.step=1 work/r001/lid.step=1 --output work/r001/project
```

- 所有零件放在同一盤，由 Bambu Studio 自動排列。自動排列可能讓零件繞 Z 軸轉向，不會傾倒；有外觀紋路方向的要求時，開啟後在畫面上調整。
- 設定的決定方式和沒有專案檔時的[背景切片](#背景切片)相同，不採用該模型已存的專案，有的話會提醒。`--filament` 指定材料，`--timeout`、`--slicer`、`--json` 也相同。
- STEP 以 0.01 mm 轉成網格，因為這份網格就是實物的形狀；模型另有指定時用 `--tolerance`。cad 服務要在執行中。網格不封閉就不匯出。
- 專案寫成 `<id>_<機型>.3mf`，放在 `--output`。那個資料夾已有 3MF 時不執行，避免蓋掉使用者改過的檔案。同一個資料夾還有 `export-report.json`、轉出的網格、設定檔與 `runs/` 下的原始輸出。`--output` 不能在 `releases/` 裡。
- 一盤放不下時 Bambu Studio 會自己分成幾盤並回報成功；工具把它當成失敗，不交出專案。

**為什麼不直接用命令列匯出。** Bambu Studio 開啟專案時，會重新載入專案所依據的系統設定，只保留專案列為「改過」的項目。命令列預設不寫這兩個欄位（`inherits_group` 與 `different_settings_to_system`），覆寫在開啟時就沒有作用，畫面也不會提示。工具會補上這兩個欄位，自存的耗材設定改過的項目也列進去。

**匯出後的檢查。** 讀回兩個欄位、每一項覆寫、件數、每件的高度與盤數；再以 `--uptodate` 重新載入系統設定並切片一次，確認覆寫仍在，整盤的時間與用料取自這一次；專案沒有開啟支撐時，這兩個數字不含支撐。任何一項不符都不交出專案。`slicer_overrides` 的鍵不在任何內建設定檔裡時（例如 `interlocking_beam`），這項檢查看不出它會不會被還原，工具會提醒，開啟後要核對那幾項。

**支撐。** 這支工具不判斷零件需不需要支撐，那要看[背景切片](#背景切片)報告的「需要支撐」。它只回報兩件事：專案有沒有開啟支撐（從專案檔讀回，`export-report.json` 的 `plate.support_enabled`），以及這一盤有沒有切出支撐（從 G-code 的支撐用料判斷，`plate.support_used`）。沒有開啟時一定切不出支撐，所以 `support_used` 是 `false` 不代表不需要。切片報告說需要、而專案沒有開啟時：

- 列印要求允許支撐（`supports` 是 `"allowed"`）：在 `slicer_overrides` 加 `"enable_support": 1` 後重新匯出，或在畫面上勾「開啟支撐」。
- 列印要求是不可（`"none"`）：照切片報告結束碼 4 的處置，由使用者決定改設計、改擺向或放寬要求，不要直接開啟。
- 還沒問過：先問使用者能不能用支撐。

| 結束碼 | 意思 |
| --- | --- |
| 0 | 專案已匯出並通過檢查，畫面待使用者確認 |
| 1 | 匯出失敗、檢查不符、輸出資料夾已有專案，或輸出位置在 `releases/` 裡 |
| 3 | 找不到 Bambu Studio，或無法決定設定 |
| 4 | 放不下一盤，或零件超過成型高度 |
| 5 | 網格不封閉 |

這個流程在 Bambu Studio 2.9.2 的命令列與畫面都驗證過：開啟後覆寫的值都在，切片的時間與用料和工具回報的相同。驗證時的機型是 A1、單一耗材；多耗材與其他機型未驗證。

### 擺向比較

同一個零件換個擺法，支撐、時間與用料可以差很多。這支工具把零件轉成幾種候選擺法，各自在背景切片，列成一張表並給建議。在模型資料夾執行，一次比一個列印件：

```powershell
python ../../tools/compare_orientations.py desk-cable-clip work/r001/desk-cable-clip_r001.step --output work/r001/orientations
python ../../tools/compare_orientations.py desk-cable-clip work/r001/desk-cable-clip_r001.step --output work/r001/orientations --count 6
```

- 候選來自 `cad step dfm --candidates`，它依幾何估算把可能的擺法排名。工具一定包含目前的擺法，再依名次補到 `--count` 種（預設 4）。放不進成型範圍的，以及和已選的擺法只是鏡像關係的會略過。取候選時帶入工作室的噴嘴、成型範圍與這次切片會用的層高。需要 cad 服務在執行中。
- 每種擺法都實際切片，設定、材料與列印要求的判定和[背景切片](#背景切片)相同。表格裡的支撐、用料與時間是切片的數字；「幾何名次」是 cad 的估算，兩者可能不一致，以切片為準。
- 排序：不符列印要求的排最後；其餘不需要支撐的優先，再比支撐用料，再比時間。
- 建議：最好的擺法不是目前的那一種時，只有在可以免除支撐、時間少 10% 以上，或目前的擺法不符列印要求時才建議換。差距更小就建議維持，因為換擺法要改模型並重新量測。
- 強度（層紋方向）和外觀（哪一面朝上、支撐痕跡）工具量不到，由建模者另外說明，最後由使用者選。
- 選定不同的擺法後，在模型腳本以表格裡的 `bd.Rot(...)` 轉向並重新匯出，再照一般流程量測與切片。
- 零件的網格在轉向前檢查一次是否封閉，方式和[背景切片](#網格是否封閉)相同。不封閉時照常比較，表格前會說明破邊的數量與位置，結束碼是 5：先修正幾何再比。
- 個別擺法切片失敗時不參與排序，表格下方列出原因。切片器異常結束會自動重試一次；它自己回報的錯誤碼（例如 -100）是那份網格在那個擺法下切不出來，重跑也一樣。
- 結束碼：完成比較是 0；取不到候選、轉檔失敗、每一種都切片失敗，或輸出資料夾裡上一次的檔案被占用而清不掉是 1；找不到 Bambu Studio 或無法決定切片設定是 3，這時只列出 cad 的幾何排名；網格不封閉是 5，優先於其他結束碼。輸出的最後一行是「結束碼 N：意思」。
- 輸出資料夾內有 `orientation-report.json`（該版有做比較時隨版保存）、`meshes/`（各擺法的網格）、`mesh-check/`（只供封閉檢查的細網格）與 `slices/`（切片的輸出）。

候選只有 cad 列出的那些，任意角度的斜放不會被比較。同樣不需要支撐的兩種擺法，表面品質可能不同，仍以試印為準。

### 前後版形狀比對

修改一個已經交付或已經驗收過的零件之後，用這支工具看形狀實際上變了哪裡。在模型資料夾執行，一次比一個列印件：

```powershell
cad run ../../tools/compare_shapes.py releases/r001/desk-cable-clip_r001.step work/r002/desk-cable-clip_r002.step --output-json work/r002/shape-diff.json
cad run ../../tools/compare_shapes.py releases/r001/desk-cable-clip_r001.step work/r002/desk-cable-clip_r002.step --expect -22 -11 7 22 11 12
```

把三個線槽的入口由 4.0 mm 加寬到 4.4 mm（第二行的預期範圍框住三個入口），輸出類似：

```text
before: releases/r001/desk-cable-clip_r001.step (STEP, 1 solid)
after:  work/r002/desk-cable-clip_r002.step (STEP, 1 solid)
Threshold 0.05 mm; STEP meshed at 0.01 mm.
Volume: 12994.839 -> 12874.414 mm3 (-120.425)
Differences over 0.05 mm: 6 regions, largest 0.200 mm; 13.7% of the surface (698 mm2)
  moved by more than 0.1 mm: 675 mm2
Nothing differs outside the expected box.
Expected (1 box): 6 regions, largest 0.200 mm
   1  removed  max 0.200 at (-20.00, -8.53, 10.48)  x -21.65..-20.00  y -11.00..11.00  z 7.33..12.00  area 114 mm2  about -20.0 mm3
   2  removed  max 0.200 at (-16.00, 8.53, 10.48)  x -16.00..-14.35  y -11.00..11.00  z 7.33..12.00  area 114 mm2  about -20.0 mm3
   3  removed  max 0.200 at (-2.00, -8.53, 10.48)  x -3.65..-2.00  y -11.00..11.00  z 7.33..12.00  area 114 mm2  about -20.0 mm3
   4  removed  max 0.200 at (2.00, 8.53, 10.48)  x 2.00..3.65  y -11.00..11.00  z 7.33..12.00  area 114 mm2  about -20.0 mm3
   5  removed  max 0.200 at (16.00, -8.53, 10.48)  x 14.35..16.00  y -11.00..11.00  z 7.33..12.00  area 114 mm2  about -20.0 mm3
   6  removed  max 0.200 at (20.00, 8.53, 10.48)  x 20.00..21.65  y -11.00..11.00  z 7.33..12.00  area 114 mm2  about -20.0 mm3
Largest difference under the threshold: 0.049 mm
Not compared:
  differences of 0.05 mm or less
  colours, names and the assembly structure; which solid a difference belongs to
  the sizes of features (hole diameters, slot widths, walls): see compare_measurements.py
```

六個區域是三個入口各自的兩面壁，每面退了 0.2 mm。預期範圍只框住左邊那個入口時，另外四區會列在 `NOT expected` 底下，結束碼是 4。

- 兩個檔案各自可以是 STEP 或 STL。STEP 由工具自己轉成 0.01 mm 的細網格再比；STL 照原樣比，所以 STL 自己的三角化誤差會算進差異。粗的 STL（例如 `cad step export` 預設公差轉出的）和它的 STEP 互比，整個曲面都會被列為差異，這時把 `--threshold` 調到大於那份網格的誤差，或改用 STEP。3MF 先以 `cad threemf export` 或 `tools/unpack_3mf.py` 轉成 STL。
- 門檻預設 0.05 mm：比列印的精度細，比 0.01 mm 網格的誤差大。只有超過門檻的地方會被列出；整個落在門檻以下的變更（例如圓角半徑改 0.1 mm）不列區域，但輸出會顯示門檻以下的最大差異與體積變化，例如 `No difference over 0.05 mm (largest 0.045 mm; volume -7.971 mm3).`。要看位置就把 `--threshold` 調小（`--tolerance` 要跟著調到門檻的一半以下）。兩個檔案的形狀完全相同時是 `Identical.`。
- 要比兩個 STEP 的形狀時，直接把 STEP 交給這支工具，不要自己先轉成網格。`bd.export_stl(..., tolerance=0.01)` 與 `Shape.tessellate()` 的公差是相對值，不是 0.01 mm；在一個 97 mm 的握把上，這樣轉出的網格和原形狀差到 0.14 mm，兩份這樣的網格互比會把網格的誤差看成形狀的變動。
- 每個區域列出座標範圍、最大差異與所在位置、面積、增加（`added`）或移除（`removed`），以及估計的體積。最大差異是表面到表面的距離，不是特徵的尺寸：新開一個孔，數字是孔壁離原表面多遠，不是孔徑。孔徑與槽寬這類數值看 [`compare_measurements.py`](#與基線比對)。每區的體積是位移乘以面積的估計，變更很薄時才準；第四行的體積變化在兩邊都是 STEP 時是精確值。
- `--expect X0 Y0 Z0 X1 Y1 Z1` 給出預期會變的範圍（方框的兩個對角點，可重複）。範圍外的差異會另外列在 `NOT expected` 底下，結束碼是 4。一塊跨出範圍的差異會在邊界被切成兩區。範圍依這次的需求決定，不要看了結果再放大。
- 兩個檔案要在同一個座標下。整件被平移或轉向時幾乎所有表面都會不同，工具會提示；平移可用 `--move-after DX DY DZ` 對回去。以底面貼平台為原點的零件加厚底座後，上半部會整個上移，也用這個參數對齊後再看其餘的差異。
- 大部分表面都離另一個形狀很遠時（整件移動、兩個不同的設計），工具不把每個點都量到精確，輸出會有一行 `Note: ... sample points were not measured exactly`，那些區域的最大差異標為 `(max is an upper bound)`：數值不會低估，最多高估一個取樣間距左右。
- 結束碼：比完了是 0（沒有給 `--expect` 時，有沒有差異都是 0）；檔案讀不到、格式不對，或 `--tolerance` 大於門檻的一半是 1；給了 `--expect` 而範圍外有差異是 4。`--output-json` 寫不進去（資料夾不存在、檔案被占用）時，比對結果照常印出，存檔失敗的訊息印在 stderr，結束碼是 1；這時就算範圍外有差異也是 1 而不是 4，因為要求的報告檔沒有存下來，範圍外的差異仍看得到 `NOT expected`。修正路徑後重跑。輸出的最後一行是 `exit code N: ...`，JSON 的 `exit_code` 是同一個數字。
- 檔案位在已[作廢的版本](#作廢已交付的版本)裡時照常比對，並附上提醒。
- 和 `measure_step.py` 一樣以 `cad run` 執行。握把大小的零件（約十萬個三角形）一次約 20 到 40 秒，記憶體約 1.5 GB；理線夾約 10 到 20 秒。兩個完全不同的設計互比最慢，握把大小的約 1 分鐘、2 GB。
- 它不比顏色、名稱、組裝結構，也不指出差異屬於哪一個實體。
- 文字輸出最多列 12 區，其餘只說有幾區與其中最大的差異；`--json` 與 `--output-json` 列出全部。

交付時把 `shape-diff.json` 放進版本目錄，並把各區填入 `release.md` 的「與前一版的形狀差異」。

### 交付

一個模型資料夾裡，每種檔案有固定的位置：

```text
models/<id>/
  brief.md、model.json、print-log.md
  references/          參考資料；photos/ 放使用者的照片（含試印照片），vendor/ 放外來 CAD
  src/                 建模程式
  work/                可重建的草稿、暫存預覽、試算輸出
  prints/              候選件：<日期>-<主題>/ 放 rNNN-rcN 的檔案與它的列印專案
  releases/rNNN/       正式交付；bambu/ 放這一版要列印的專案
  publish/             公開上傳用的專案、說明與照片，可以覆寫
```

`prints/` 與 `publish/` 用到時才建立。工具只從 `releases/rNNN/bambu/` 自動找切片專案，放在這兩個資料夾的專案不會被當成設定來源；要用時以 `--project` 指定。

**候選件。** 有手感、卡扣、螺紋或工具配合的零件，在擺向選定後、獨立驗收與寫 `release.md` 之前先印一件，拿到實物回饋再定案。檔名帶版本與候選序號，例如 `prints/2026-12-23-snap-fit/desk-cable-clip_r002-rc1.step`，要列印的專案另存在同一個資料夾。候選件不是交付版本，`releases.py` 與切片工具都不會把它算進去。試印結果記在 `print-log.md`，照片放 `references/photos/`。

**公開上傳。** 上架的紀錄從 `templates/publish.md` 起草，存為 `publish/publish.md`。

正式交付的步驟：

1. 匯出和核對都在 `work/` 下的暫存目錄進行（上例為 `work/r001/`）。
2. 全部核對完成後，建立新的版本目錄 `releases/r001/`（已存在就用下一個號碼），把檔案複製進去並核對：
   - `releases/r001/desk-cable-clip_r001.step`
   - `releases/r001/desk-cable-clip_r001.geometry.3mf`（需要幾何 3MF 時）
   - `releases/r001/desk-cable-clip_r001.png`
   - `releases/r001/release.md` 與本版 `print-settings.json`，說明由 `templates/release.md` 開始填寫
   - `releases/r001/slice-report.json`（有背景切片時）。`_slice-check.gcode.3mf` 留在 `work/`
   - `releases/r001/orientation-report.json`（本版有做擺向比較時）
   - `releases/r001/shape-diff.json`（修改既有版本時，見[前後版形狀比對](#前後版形狀比對)；多個列印件時檔名加零件名稱，例如 `shape-diff_lid.json`）
   - `releases/r001/strength/`（交付前做了[強度估算](#強度估算)時）
   - `releases/r001/source/`：這版的 `src/`、`model.json`、`brief.md` 與重建用到的輸入
3. 從根目錄執行 `python tools/releases.py check desk-cable-clip r001`，補正它列出的項目。
4. 在 Bambu Studio 選好機型、擺盤與支撐後（或開啟[匯出的專案](#匯出專案)核對後），專案另存為 `releases/r001/bambu/desk-cable-clip_r001_<機型>.3mf`。

`releases.py check` 只讀取，不更動任何檔案：

| 檢查 | 不符時 |
| --- | --- |
| 第一層至少一個交付檔，並有 `release.md`、`source/src`、`source/model.json` | 要補正 |
| 報告記的 SHA256 和交付檔相同 | 同名的檔雜湊不同時要補正。雜湊不同只代表不是同一個檔，重新匯出也會變，不代表形狀不同：對交付檔重跑那項檢查；或用 `compare_shapes.py` 確認形狀相同並寫進 `release.md`，這時結束碼仍是 4，可以照常交付。報告沒有記雜湊，或量的檔不在第一層時，列為提示「無法核對」。擺向比較的報告不核對：它量的是選定擺法、轉向之前的檔 |
| 檔案裡沒有帶 token 的預覽網址 | 要補正。只列檔名與個數，不顯示 token。3MF、壓縮檔與圖片不掃描 |
| `release.md` 沒有留下範本裡一定要改寫的字（`YYYY-MM-DD`、`<受驗檔>` 等），也沒有原封不動的「模型」列與受驗檔案列 | 要補正 |
| 有 `source/brief.md`、`print-settings.json`、`slice-report.json`，沒有仍是「待填」的格子 | 提示 |

有要補正的項目時結束碼是 4；只有提示時是 0；版本不存在等無法檢查的情形是 1。它不判斷內容對不對，驗收仍照 `brief.md`。對已經交付的舊版執行時，缺少的檔案不回頭補，依[交付後補充](#交付後補充)處理。

試片或局部件以檔名區分，例如 `desk-cable-clip_r002_fit-test.step`。同一模型下的多個零件（例如盒身與盒蓋）以零件名稱命名輸出，例如 `body`、`lid`。

交付之後，版本目錄裡的檔案維持交付時的內容。事後只有三種追加：作廢時 `release.md` 最上面的「狀態」列、末尾的「交付後補充」（這兩種用 `tools/releases.py` 寫入），以及 `bambu/` 的新專案（另取名稱，保留舊檔）。

### 在 Bambu Studio 開啟交付檔

背景切片只是檢查。要列印時，由使用者在 Bambu Studio 開啟檔案，確認後另存專案。

切片報告的「覆寫」列有模型自己的設定時，開啟工具[匯出的專案](#匯出專案)，設定與件數都已經在裡面：

1. 「檔案 › 開啟專案」，選回覆裡附的專案檔（3MF）。
2. 使用自存且沒有上層設定的耗材時，會跳出「自定義的預設」的提示並列出耗材名稱；名稱正確就按「確認」。
3. 核對機型、耗材與「覆寫」列出的值，再看擺盤，然後從下面第 6 步（確認支撐）接著做。

沒有匯出的專案時，開啟交付的 STEP：

1. 「檔案 › 匯入 › 匯入 3MF/STL/STEP/SVG/OBJ/AMF」選版本目錄裡的 STEP，或把檔案拖進視窗。
2. 匯入 STEP 時會跳出「匯入step檔案選項」（簡體中文介面是「导入step文件选项」，英文是 Step file import parameters）。它問的是把 STEP 轉成網格要多細：線偏轉值預設 0.003、角偏轉值預設 0.5，數字愈小愈細、愈慢。**用預設值按確定即可**，預設值已經比工作室檢查用的網格細。「將複合體和複合實體拆分為多個物件」不用勾；一個檔案就是一個列印件。
3. 確認機型、噴嘴與耗材和 `release.md`「設備設定」寫的一樣。
4. 確認擺向。交付的 STEP 已經轉成預定的列印方向，匯入後不需要再轉；`release.md` 的「列印要求對照」寫了擺向。「自動朝向」可能換成別的方向，不要按。
5. 套用覆寫的設定。背景切片的「覆寫」有列出項目時（`release.md`「切片回讀」也會記），那些設定不在 Bambu Studio 的設定檔裡，要在畫面上逐項改成列出的值，例如填充密度、牆數、層高、列印板類型；項目多時改請 AI [匯出專案](#匯出專案)。沒有列出就跳過。
6. 確認支撐。`release.md` 寫「支撐：不可」的零件，確認「開啟支撐」沒有勾；寫「可以」而且需要支撐的，勾選它。
7. 切片，看預估時間與用料是否接近 `release.md`「切片回讀」的數字。差很多時，通常是機型、耗材、層高、填充或牆數不同。
8. 「檔案 › 專案另存為」存到該版的 `bambu/`，檔名帶機型，例如 `releases/r001/bambu/desk-cable-clip_r001_A1.3mf`。之後工作室的工具會讀這個專案的設定。

對話框與選單的名稱、預設值取自 Bambu Studio 2.9.1 的翻譯檔與設定檔，除了開啟匯出的專案時「自定義的預設」這個提示，**未經實際操作確認**；畫面上的名稱或位置不同時，以畫面為準並回報。

### 作廢已交付的版本

交付後才發現某一版不能用（例如裝不上、尺寸錯誤）時，不刪除、不改寫那一版，而是標示作廢。從根目錄執行：

```powershell
python tools/releases.py withdraw desk-cable-clip r001 --reason "卡扣內寬比線材小，夾不進去"
python tools/releases.py status desk-cable-clip
```

`withdraw` 做兩件事：

- 在 `model.json` 的 `release_status` 記下這一版的狀態、原因與日期。工具以這裡為準。

  ```json
  "release_status": {
    "r001": {"status": "withdrawn", "reason": "卡扣內寬比線材小，夾不進去", "date": "2026-12-13", "superseded_by": "r002"}
  }
  ```

- 把 `releases/r001/release.md` 最上面表格的「狀態」列改成 `**作廢，請勿列印**（日期）：原因。取代版本：r002`，其餘內容不動。舊的 `release.md` 沒有這一列時會補上；連表格都沒有時，在標題下加一行引言。

修正用下一個版本號碼，作廢的號碼不重複使用。新版交付後再執行一次 `withdraw`，加上 `--superseded-by r002` 補記取代版本；重複執行只更新原因與取代版本，日期維持第一次的。標錯時用 `python tools/releases.py restore desk-cable-clip r001` 取消。`status` 列出每一版是有效還是作廢、存有幾個切片專案、每項交付後補充的日期、主題與結論，並標出最新有效版本。「最新有效」只看有沒有作廢，不代表該列印那一版。加 `--json` 給程式讀。

標示之後：

- `print_settings.py`、`slice_report.py` 與 `compare_orientations.py` 自動尋找切片專案（含用專案推層高）時跳過作廢的版本，改用較舊而仍有效的版本；都沒有時當作沒有專案。輸出會說明跳過了哪一版。
- 明確指定作廢版本的專案或檔案（`--printer`、`--project`、`--measurements`、`--compare`，或把那一版的 STEP 交給切片）時照做，並附上提醒。AI 看到提醒會轉告，確認是否真的要用那一版。
- `release_status` 的格式有錯時，這些工具會報錯並指出檔案；記了不存在的版本只會提醒。

誰決定作廢：依據是量測或干涉檢查這類幾何上可驗證的事實時，AI 會直接標示並在同一則回覆說明依據，不同意就 `restore`。依據是強度估算或其他推估時，AI 會先說明並取得同意才標示。

### 交付後補充

交付後才做的檢查或發現（強度估算、補做的干涉檢查、使用後的量測）不改已交付的內容，另外歸檔：

```powershell
python tools/releases.py addendum desk-cable-clip r002 strength "強度初步估算"
```

它建立 `releases/r002/addenda/<日期>-strength/`，放入由 `templates/addendum.md` 起草的 `addendum.md`，並在 `release.md` 末尾的「交付後補充」表格追加一列（沒有這一節時補上整節），結論先寫「待填」。主題只用小寫英數字與連字號。同一天同一主題的資料夾已存在時會拒絕，沿用它或換一個主題。那張表的表頭不是「日期、主題、結論、資料夾」時也會拒絕，而且不建立任何東西，先改正表格再執行。

接著把重做這次檢查需要的輸入、腳本、結果摘要與圖放進那個資料夾，在 `addendum.md` 寫明檢查對象、方法、結果、限制與對本版的影響，再把結論填回 `release.md` 的那一列：

```powershell
python tools/releases.py conclude desk-cable-clip r002 2026-12-13-strength "初步估算餘裕 3.1 倍"
```

`conclude` 只填仍是「待填」的那一列，已有結論時拒絕。結論要更正時另做一次補充。標題、結論與作廢原因裡有帶 token 的預覽網址時，工具會拒絕寫入。可以重算的大檔留在 `work/`，在 `addendum.md` 註明位置。試印結果仍記在 `print-log.md`；會改變幾何的修改用下一個交付版本。

下一版的起因是前一版的缺點時，交付新版之前先這樣替前一版補記，之後翻到舊版的人才看得到那個缺點。前一版不能用時改用上一節的作廢。

### 強度估算

使用者問到零件夠不夠強、會不會斷時，AI 用 text-to-cad 的 fea 技能（`cad step solve`）做線性靜力的初步估算。新功能件有明確受力時，需求確認會多問一題要不要做。規則見 `AGENTS.md` 的「強度檢查」。

**第一次求解前要下載。** 求解用的是 cad 的 `calculix` 整合套件，第一次用到時才下載，內含求解器 CalculiX、網格產生器 Netgen 與它們用的 CAD 核心。先執行 `cad doctor` 看 `calculix` 一行：

| `cad doctor` 顯示 | 意思 |
| --- | --- |
| `cad[calculix] 0.11.xx in <資料夾>` | 已安裝，可以直接求解 |
| `cad[calculix] 0.11.xx, made on first need in <資料夾>: ...` | 還沒安裝，第一次求解時會下載到該資料夾 |

上游 fea 技能的說明寫 Netgen 約 11 MB、CalculiX 約 13 MB，這是兩個套件本身的大小。裝好的 `calculix` 環境放在 cad 的快取資料夾（`cad doctor` 的 `cache` 一行，本機是使用者資料夾下的 `.cache\cad`）。本機（Windows 11、cad 0.11.22）2026-12-13 逐檔核對的結果：

| 量的是什麼 | 大小 | 說明 |
| --- | --- | --- |
| 這個資料夾單獨量 | 約 730 MB（16587 個檔案） | 檔案總管或 `du` 對這個資料夾顯示的數字。其中約 560 MB 是和 CAD 核心環境共用的同一批檔案（硬連結），不另外佔空間 |
| 比已經有的 CAD 核心環境多出來的 | 約 170 MB（實測 168 MB） | 求解器 41 MB、Netgen 25 MB，其餘是它們帶來的套件。這是安裝後實際多佔的空間的估計 |
| 下載量 | 沒有量過 | 下載的是壓縮檔，預期不超過上一列的數字（推測）。本機沒有為了量測而移除或重新下載 |

所以向使用者說明時的說法是：會多佔約 170 MB，資料夾本身看起來約 730 MB 是因為和已安裝的 CAD 核心共用檔案。AI 會先說明要下載什麼、大小與位置，取得同意後才求解。交付流程用不到的其他整合套件（`kicad`、`mujoco`、`coacd`、`netgen`、`blender`）第一次使用前也一樣先問。

**用工具做一次估算。** 受力情境寫在模型的 `src/strength.json`（從 `templates/strength.json` 起草）：哪些面固定、哪些面受力、力的大小與方向，以及每個情境用層內還是層間強度判讀。面用幾何條件描述（平面或圓柱、法向、中心位置、面積範圍），不用編號，因為零件一改編號就會變。

在模型資料夾執行：

    python ../../tools/strength_check.py desk-cable-clip work/r002-build/desk-cable-clip_r002.step --output work/r002-build/strength --faces-only
    python ../../tools/strength_check.py desk-cable-clip work/r002-build/desk-cable-clip_r002.step --output work/r002-build/strength

第一行只列出挑到的面、採用的材料數值與力偶的力矩，不求解，用來先確認。第二行求解每個情境（一個情境從幾十秒到兩分鐘），再寫出：

| 檔案 | 內容 |
| --- | --- |
| `strength-summary.md` | 可以貼進 `release.md` 或 `addendum.md` 的表格 |
| `strength-report.json` | 完整數字：材料數值與來源、挑到的面、各情境的結果 |
| `<情境>/setup.png` | 哪些面固定（藍）、哪些面受力（紅） |
| `<情境>/stress-away-from-fixture.png` | 應力分佈，色階上限是採用的讀數 |
| `<情境>/study.json`、`result.json`、`stress.png`、`displacement.png` | 交給求解器的設定與它的原始輸出 |

| 結束碼 | 意思 |
| --- | --- |
| 0 | 都算完，餘裕都在門檻以上 |
| 1 | 輸入有錯或求解失敗 |
| 3 | 沒有執行：求解器還沒安裝。同意下載後加 `--allow-download` |
| 4 | 都算完，但有情境的餘裕低於門檻（預設 2 倍；採用的讀數達到、讀數範圍上限沒達到時也算），或位移超過情境設的上限 |
| 5 | 挑面條件找不到面，或找到不只一個 |
| 6 | 這個檔案產生不了分析網格，要另建簡化模型 |

輸出的最後一行是「結束碼 N：意思」。

**負載怎麼寫。** 每種負載只有一個數值欄位，寫錯名稱或缺少時在求解前就停下：

| `type` | 數值欄位 | `faces` |
| --- | --- | --- |
| `force` | `vector_N`：`[Fx, Fy, Fz]`，平均分佈在所列的面上 | 要寫 |
| `pressure` | `pressure_MPa`：一個數，正值往零件內壓 | 要寫 |
| `gravity`、`acceleration` | `vector_g`：`[x, y, z]`，以 g 為單位，例如往下的重力是 `[0, 0, -1]` | 不寫，作用在整個零件 |

位移要有上限時，在情境加 `"checks": [{"kind": "displacement", "limit_mm": 0.5, "faces": ["load_face"]}]`，`faces` 用 `strength.json` 裡的面名稱，不寫時看整個零件。位移超過上限時結束碼是 4，摘要會列出實測值與上限。應力檢查會自動補上。

**扭轉用力偶。** 用兩個大小相同、方向相反的力表示扭轉時，`--faces-only` 會印出它們對零件原點的力矩（N·mm）。知道力矩應該是多少時，在情境寫 `"expected_moment_N_mm": [Mx, My, Mz]`，相差超過 3% 工具就在求解前停下（結束碼 1）。曲面上的壓力、重力與加速度的力矩算不出來，標「未計入」；有未計入的負載時不比對。

**只重新彙整。** 只改判讀方式（`judged_by`、`why`）、餘裕門檻、名稱或 `regions` 時，加 `--summarize-only` 重跑，不必重新求解。工具會核對上次求解的條件與 STEP：負載、固定或受力的面、材料數值、網格或 STEP 不同時，該情境標為失敗並列出差異，其他情境照常彙整，結束碼是 1，這時要重新求解。STEP 以檔案雜湊比對，重新匯出一次也算不同。較早版本留下的結果沒有記錄雜湊，照常彙整並標明「無法確認是同一個 STEP」。

**到達強度的力什麼時候用倍數。** 所有負載都是力而且方向相同時，報告寫到達強度的力是多少 N。力偶、方向不同的力、壓力、重力或加速度的情境，合力不代表負載的大小，報告改寫「負載的幾倍」。

**和前一版對照。** 加 `--baseline <前一版的 strength-report.json>` 會列出前後版的應力、位移與到達強度的力。應力也受計算條件影響，工具會比對最終網格尺寸、網格設定、排除距離、讀數來源、材料，以及各負載的大小、方向與受力面積。網格尺寸與受力面積相差 5% 以內視為相同。有不同時標明「計算條件不同，應力不能直接比較」並列出前後值；讀數來源不同時，另列兩版以同一種讀法得到的數字；前一版的報告沒有記錄的項目寫「無法判斷」。這些只是提醒，不影響結束碼。要讓兩版的網格接近，可在 `strength.json` 的 `mesh.size_mm` 指定前一版的最終網格尺寸；cad 仍可能自動加密，以報告列出的最終尺寸為準。

**為什麼不直接用求解器報的最大應力。** 分析把固定面當成完全不動，固定面的邊緣因此會算出很高、但實際上不存在的應力，網格越細數字越高。工具找出固定面的邊緣，改讀離邊緣一段距離（預設網格尺寸的 1.5 倍）以外的最大應力，並列出不同距離的讀數。真正吃力的地方如果緊鄰固定面，讀數會隨距離變，工具會標出來並給範圍；`regions` 指定的範圍也一樣。網格尺寸 1 到 2 倍之間的讀數跨過所對照的強度時，這個情境沒有可用的結論：工具這樣寫明，餘裕以範圍上限計，結束碼是 4。沒有跨過強度，但只有採用的讀數達到餘裕門檻、範圍上限沒達到時，結束碼也是 4：工具保留採用的應力與餘裕，另外列出範圍上限和它的餘裕。`regions` 的讀數只提醒，不影響結束碼。這兩種情形都要加密網格，或在分析用的模型把固定面移遠再算。零件最窄處剛好就在固定面邊緣時（例如從牆面伸出的懸臂根部），這個讀法會低估，要在分析用的模型把固定面移遠。

**交付的檔案算不動時。** 曲面多的零件常常產生不了分析網格（結束碼 6）。錯誤訊息點名的面不一定是受力面，也不一定是要改的面：先看它自己的面積，再檢查和它共邊的碎面、小倒角或自由曲面。改不掉時另建一個分析用的簡化模型：保留受力路徑上的形狀，把不受力的曲面換成簡單的形狀，在 `strength.json` 的 `analysis_model` 寫明改了什麼、為什麼不影響結果，執行時加 `--delivered <交付的 STEP>` 讓工具列出兩者外尺寸與體積的對照。

**材料數值有來源。** `config/print-materials.json` 收錄 PLA 與 PETG 的彈性模數、強度與密度，每筆附原廠資料表、網址與查證日期，層內與層間分開記。原廠資料表沒有的欄位（例如蒲松比）是 `null`，要用時由 AI 說明採用的假設值並標示「假設」。使用者的耗材有對應來源時用該來源；沒有時強度取各來源的最低值再減去公差，彈性模數取各來源、各方向的最低值。

**結果怎麼讀。** 估算把零件當成實心的等向材料，沒有計入填充率、壁數與列印缺陷，也不涵蓋疲勞、衝擊、潛變與溫度。受力會把層拉開的部位以層間強度判斷。每個情境用層內還是層間強度判讀由 AI 依受力方式決定並寫明理由，兩種的數字都會給。AI 回報時會列出固定面與受力面、採用的材料數值與來源、採用的應力與位置、餘裕、到達強度的力與最大位移，並附固定與受力的示意圖讓使用者確認位置。是否足夠仍以試印與實際使用為準。

**放在哪裡。** 交付前做的估算放在該版的 `releases/rNNN/strength/`，寫入 `release.md` 的「強度估算」一節。交付後才做的依[交付後補充](#交付後補充)放在 `addenda/`。`result.vtu` 與 `result.glb` 可以重算，留在 `work/`。

### 標準五金

標準的螺絲、螺帽、墊圈可以用零件庫 [bd_warehouse](https://github.com/gumyr/bd_warehouse) 產生，尺寸取自它隨附的標準表，不必手動查表或憑記憶輸入。它也給出螺絲過孔與攻牙孔的建議直徑。

**先告知再使用。** `cad run` 的環境沒有這個零件庫。產生器以 `uv run` 執行，uv 會另外下載一套 build123d 與 CAD 核心到自己的快取，約數百 MB。第一次使用前告知使用者要下載什麼、大小與位置，取得同意後才執行。使用者不同意時，尺寸照原本的做法查標準或型錄。

產生器放在模型的 `references/vendor/`，輸出的 STEP 放在旁邊。`references/vendor/generate_screw.py`：

```python
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["bd-warehouse==0.4.0"]
# ///
"""Generate an ISO 4762 socket head cap screw as a reference solid."""
from pathlib import Path

from bd_warehouse.fastener import SocketHeadCapScrew
from build123d import export_step

if __name__ == "__main__":
    folder = Path(__file__).resolve().parent
    screw = SocketHeadCapScrew("M5-0.8", 16, fastener_type="iso4762", simple=True)
    solids = screw.solids()
    solid = solids[0].fuse(*solids[1:]) if len(solids) > 1 else solids[0]
    assert solid.is_valid and len(solid.solids()) == 1
    solid.label = "ISO_4762_M5-0.8x16"
    print("head diameter:", screw.head_diameter, "head height:", screw.head_height)
    print("clearance holes:", screw.clearance_hole_diameters)
    print("tap holes:", screw.tap_hole_diameters)
    export_step(solid, folder / "iso_4762_m5-0.8x16.step")
```

在模型資料夾執行：

```powershell
uv run references/vendor/generate_screw.py
```

輸出如下，過孔分 Close、Normal、Loose 三級：

```text
head diameter: 8.72 head height: 5.0
clearance holes: {'Close': 5.3, 'Normal': 5.5, 'Loose': 5.8}
tap holes: {'Soft': 4.2, 'Hard': 4.5}
```

模型腳本以 `step.read` 讀入產生的 STEP，放到定位：

```python
from cad import step

screw = step.read(str(MODEL_DIR / "references/vendor/iso_4762_m5-0.8x16.step")).solids()[0]
```

- **釘住版本。** 腳本開頭的 `dependencies` 寫明確版本，同一版日後才能重建出相同的零件。規格（直徑、螺距、長度）會隨設計改變時，從 `model.json` 的 `parameters_mm` 讀取。
- **記下來源。** `brief.md` 的「需另購的零件」寫標準編號、套件與版本，例如「ISO 4762，bd-warehouse 0.4.0」；`release.md` 的重建說明也記套件版本。產生器與 STEP 隨 `source/` 快照保存。
- **螺紋。** `simple=True` 不畫螺紋，只當參考件、用來開孔或做干涉檢查時用它。要把螺紋印出來時用 `simple=False`；面數會多很多，切片與形狀比對都會變慢。
- **標準值不等於實物。** 表內是標準的公稱尺寸。使用者買到的零件以卡尺實測為準；過孔與攻牙孔的直徑是給金屬加工用的，列印件的孔通常偏小，螺絲與螺帽都用印的時螺紋也常要放鬆，這些待試配片或試印確認。
- **表裡沒有的零件。** 磁鐵、非標準件與特定品牌的零件照 [AGENTS.md](../AGENTS.md) 的規則查型錄或量測。熱熔螺母的表只收錄少數廠牌，採用前對照實際購買的型錄。

### 與上游的差異

上游的目錄範例和匯出說明見 [專案配置](https://github.com/earthtojake/text-to-cad/blob/main/skills/cad/references/project-layout.md) 與 [匯出](https://github.com/earthtojake/text-to-cad/blob/main/skills/cad/references/exports.md)。上游預設把輸出放在 `STEP/`、`STL/`、`3MF/` 等資料夾；本工作室改用 `work/`（暫存）和 `releases/rNNN/`（正式交付），兩者衝突時以工作室規則（`AGENTS.md`）為準。

## 改造既有模型

修改從網路下載的模型時使用。規則見 `AGENTS.md` 的「改造既有模型」。先依原檔格式決定路線：

| 原檔 | 路線 | 交付 |
| --- | --- | --- |
| 有 STEP | 實體修改：讀入後加料或減料 | STEP，照一般流程 |
| 只有 STL 或 3MF，受影響的零件幾何單純 | 量測重建：量出尺寸後重畫該零件 | 重畫件交 STEP |
| 只有 STL 或 3MF，造型無法重畫 | 網格編修：在 Blender 修改網格 | STL 或 3MF |

原頁面常另附 STEP，先找過再決定。以下以下載的 `hook.step` 為例。

### 建立模型並記錄來源

從工作室根目錄執行，`--from` 指向下載的檔案：

```powershell
python tools/new_model.py cable-hook "理線掛勾" --from C:\Downloads\hook.step --source-url "https://..." --source-title "原作標題" --author "原作者" --license "CC BY 4.0"
```

成功時顯示建立的資料夾，以及每個原檔的位置與 SHA256：

```text
Created models/cable-hook
  references/vendor/hook.step  sha256 261cea0801308fcac1fc1b446cd5a36854c9c4cd30112bc9052d0bec901e987a
```

- 原檔原樣複製到 `references/vendor/`。支援 `.step`、`.stp`、`.stl`、`.3mf`，有多個檔案時重複 `--from`。
- `model.json` 多出 `upstream`，記下來源、取得日期與每個原檔的 SHA256。`--source-url`、`--source-title`、`--author`、`--license` 都可省略，省略的欄位留空，之後補上或填「待確認」。
- `brief.md` 多出「來源與授權」「原件基線」「保持不變的特徵」「這次的變更」四節。
- 原檔全是 STEP 時 `route` 預填 `solid-edit`（實體修改）；含網格時留空，決定路線後填 `rebuild`（量測重建）或 `mesh-edit`（網格編修）。
- `units` 留空，檢查原檔確認單位後填入。

之後的命令從 `models/cable-hook/` 執行，並假設 `work/baseline/` 與 `work/r001/` 已建立。在 `model.json` 的 `parameters_mm` 填入這次變更的尺寸，補齊 `upstream`：

```json
{
  "name": "理線掛勾",
  "parameters_mm": {
    "mount_hole_diameter": 3.4,
    "mount_hole_x": 9,
    "mount_hole_y": 0
  },
  "print_overrides": {},
  "upstream": {
    "url": "https://...",
    "title": "原作標題",
    "author": "原作者",
    "license": "CC BY 4.0",
    "retrieved": "2026-12-12",
    "route": "solid-edit",
    "files": [
      {"path": "references/vendor/hook.step", "sha256": "261cea08...", "units": "mm"}
    ]
  }
}
```

模型已經存在、事後才加入原檔時，手動把檔案複製到 `references/vendor/`，照上面的格式在 `model.json` 加上 `upstream`，SHA256 用這個命令算：

```powershell
python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" references/vendor/hook.step
```

### 檢查原檔並量測基線

```powershell
cad step inspect references/vendor/hook.step
cad step export references/vendor/hook.step references/vendor/hook.xbf
cad run ../../tools/measure_step.py references/vendor/hook.step --output-json work/baseline/measurements.json
cad step dfm references/vendor/hook.step --process printing --technology fdm
```

| 命令 | 用途 |
| --- | --- |
| `cad step inspect` | 零件數、外尺寸、原點位置與體積。尺寸不合理時先確認單位 |
| `cad step export ... .xbf` | 轉成 XBF，建模腳本讀它比讀 STEP 快 |
| `tools/measure_step.py --output-json` | 原件的孔、槽、壁厚，存成基線 |
| `cad step dfm` | 原件本身的可印性，分清楚哪些問題是原件就有的 |

### 實體修改

`src/remix.py`，在原件上開一個安裝孔：

```python
import json
from pathlib import Path

import build123d as bd
from cad import model, xbf
from cad.build123d import leaves

MODEL_DIR = Path(__file__).resolve().parents[1]


@model
def remix():
    p = json.loads((MODEL_DIR / "model.json").read_text(encoding="utf-8"))["parameters_mm"]
    original = xbf.read(MODEL_DIR / "references/vendor/hook.xbf")
    parts = leaves(original)
    if len(parts) != 1:
        raise ValueError(f"expected one part in the source file, found {len(parts)}")
    body = parts[0]
    box = body.bounding_box()
    cutter = bd.Pos(p["mount_hole_x"], p["mount_hole_y"], box.center().Z) * bd.Cylinder(
        p["mount_hole_diameter"] / 2, box.size.Z + 2)
    body = body - cutter
    body.label = "hook"
    return body


if __name__ == "__main__":
    remix()
```

- `leaves(original)` 取出原檔裡已就定位的零件。原檔有多個零件時依 `label` 挑出要改的那一件。
- 位置以原檔的座標為準，先用 `cad step inspect` 或基線量測確認原點在哪裡。

建模、匯出、回讀：

```powershell
cad run src/remix.py
cad model export $id work/r001/cable-hook_r001.step
cad model export $id work/r001/cable-hook_r001.stl --tolerance 0.02
cad run ../../tools/measure_step.py work/r001/cable-hook_r001.step --output-json work/r001/measurements.json
```

STEP 與帶 `--tolerance` 的網格要分兩次匯出；同一個命令裡有 STEP 又有 `--tolerance` 會被拒絕。

### 與基線比對

```powershell
python ../../tools/compare_measurements.py work/baseline/measurements.json work/r001/measurements.json
```

在一個 60 × 22 × 12 mm 的零件上開 ⌀3.4 貫穿孔，輸出類似：

```text
Solids: 1 (unchanged)
Size: 60.000 x 22.000 x 12.000 mm (unchanged)
Volume: 12994.839 mm3 -> 12885.889 mm3 (-108.950)
Thinnest material between flat parallel faces (curved and sloped walls not measured; for minimum wall see cad model dfm): 10.000 (unchanged)
Cylindrical features: 3 unchanged, 0 changed, 0 removed, 1 added
  added    hole ⌀3.400 along Z, length 12.000, 360 deg at (9.000, 0.000, 6.000)
Gaps: 3 unchanged, 0 changed, 0 removed, 0 added
Walls: 6 unchanged, 1 changed, 2 removed, 0 added
  changed  12.000 across Z, area 209.000 at (9.000, 0.000, 6.000)
           area 209.000 -> 199.921 (-9.079)
  removed  14.000 across X, area 65.696 at (9.000, 0.000, 9.007)
  removed  22.000 across Y, area 448.220 at (0.000, 0.000, 5.167)
  note: a wall listed as removed may only have been cut through: ...
Fillets/rounds: unchanged
```

- 留在原位的特徵會和原件的同一個特徵配對。孔徑加大、槽加寬列為 `changed` 並寫出前後數值；位置移動超過 `--tolerance`（預設 0.01 mm）的特徵列為一筆 `removed` 加一筆 `added`。
- 壁厚只計算兩平面之間全程實心的區域。新開的孔穿過一道壁時，那道壁會列為 `removed`，上例的兩筆就是被新孔穿過的壁。
- 這支工具只列出差異，不判斷對錯，有差異時結束碼仍是 0。對照 `brief.md`：每一項差異都要是「這次的變更」造成的，「保持不變的特徵」不能出現在差異裡。結果填入 `release.md` 的「與原件基線的差異」。
- 零件整體移動過位置時，所有特徵都會對不上。原件與改後的零件要在同一個座標下量測。
- 加 `--json` 輸出 JSON。它只讀量測檔，不需要啟動 cad 服務。

`compare_measurements.py` 比的是特徵的數值。形狀本身哪裡變了，另以 `cad run ../../tools/compare_shapes.py <原檔> <交付檔>` 比對（見[前後版形狀比對](#前後版形狀比對)）：曲面、斜面上的局部變動只有它看得到，每個差異區域同樣要對應「這次的變更」。原檔與交付檔的原點不同時以 `--move-after` 對齊。

### MakerWorld 的 3MF 專案

MakerWorld 的下載多半是 Bambu Studio 的專案 3MF：一個檔案有好幾個物件，排在盤面上，並帶著作者的切片設定。作者有時在頁面另附 STEP 或 STL，先看過再決定路線。頁面的網址不在檔案裡，建立模型時用 `--source-url` 帶入。

`new_model.py --from` 讀到 3MF 時，會帶入檔案內的標題、作者與授權：

```text
Created models/cable-hook
  references/vendor/hook.3mf  sha256 a3fb4ca7...
  title from hook.3mf: Cable hook
  author from hook.3mf: some_designer
  license from hook.3mf: Standard Digital File License
  design_model_id from hook.3mf: US0123456789abcd
```

先列出檔案的內容，再把各物件拆成 STL：

```powershell
python ../../tools/unpack_3mf.py references/vendor/hook.3mf
python ../../tools/unpack_3mf.py references/vendor/hook.3mf references/vendor/hook-parts
```

列出的內容類似：

```text
Cable hook by some_designer; license Standard Digital File License; written by BambuStudio-01.10.01.50
3 objects, coordinates of each object's own frame (mm)
  0: hook_body.stl, plate 1, 57240 triangles, size 113.000 x 41.923 x 14.645, on the plate at (129.544, 175.618, 7.323)
  1: hook_arm.stl, plate 1, 64141 triangles, size 19.000 x 35.925 x 60.000, on the plate at (161.638, 99.209, 9.500), rotated on the plate
  2: hook_clip.stl, plate 1, 23480 triangles, size 26.135 x 15.552 x 52.797, on the plate at (92.378, 101.333, 26.399)
```

- 給了輸出資料夾才會寫檔，每個物件一個 STL，檔名取物件名稱。已存在的檔案不會被覆寫。
- 預設寫出物件自己的座標，也就是作者建模時的擺向。加 `--frame plate` 改成盤面上的位置與擺向；上例第 1 件在盤面上被轉過，兩種座標的尺寸順序不同。
- 修改器和支撐用的零件不是幾何，不會寫出。物件含負零件（用來挖除的形狀）時預設不寫出並說明原因，因為只寫出一般零件會和作者的形狀不同；確定要寫出時加 `--ignore-negative-parts`。
- 拆出的 STL 是衍生檔。`model.json` 的 `upstream.files` 記的仍是原 3MF。
- 它只用 Python 標準函式庫，不需要 cad 服務。加 `--json` 輸出 JSON。

讀出作者的切片設定，和自己的設備比對：

```powershell
python ../../tools/print_settings.py cable-hook --printer references/vendor/hook.3mf
```

機型或可用範圍不同時會列出提醒，例如 `模型指定 Bambu Lab A1，切片專案選了 Bambu Lab P1S`。

### 只有網格時

網格不能放進 text-to-cad 的模型，也不能轉成 STEP。3MF 先用上一節的 `unpack_3mf.py` 拆成各物件的 STL，再對要改的那一件量測基線：

```powershell
python ../../tools/measure_mesh.py references/vendor/hook-parts/hook_clip.stl --output-json work/baseline/mesh.json
cad stl dfm references/vendor/hook-parts/hook_clip.stl --process printing --technology fdm
```

`measure_mesh.py` 的輸出類似：

```text
C:\...\models\cable-hook\references\vendor\hook.stl
STL (binary), units mm; 1732 triangles, 866 vertices
1 shell, watertight; size 60.000 x 22.000 x 12.000 mm; volume 12889.506 mm3
Not measured on a mesh: hole diameters, gaps and wall thickness (see cad stl dfm for sampled walls)
```

| 命令 | 用途 |
| --- | --- |
| `tools/measure_mesh.py` | 外尺寸、體積、三角形數、殼數、是否封閉。只用 Python 標準函式庫，不需要 cad 服務。網格不封閉時不計算體積 |
| `cad stl dfm` | 可印性。最後一行列出取樣得到的最小壁厚，並說明網格無法判定的項目；保存輸出作為基線 |
| `tools/compare_shapes.py` | 兩份網格的表面在哪裡不同、差多少（見[前後版形狀比對](#前後版形狀比對)）。以 `cad run` 執行 |

- 下載的零件常由好幾塊互相接觸的網格組成，輸出會寫成 `5 shells, watertight, 14 edges shared by more than two triangles (bodies that touch)`。這不是破洞，切片器能處理，體積照算。`NOT watertight (N open edges)` 才是破洞，這時不計算體積，並多一行 `Open edges lie within min (...) max (...)` 指出破邊所在的範圍。
- 原件本身可能就有破洞，`cad stl dfm` 也可能對原件回報錯誤。把這些記入基線並告訴使用者，交付時和這次修改造成的差異分開列。
- STL 不帶單位。尺寸明顯不合理時，用 `--units in`、`--units cm` 或 `--units m` 宣告檔案的單位，輸出一律換算成 mm。
- 網格量不到孔徑、槽寬和壁厚。這些尺寸要在切片器或試印確認，並寫入 `release.md` 的待確認。
- `measure_mesh.py` 存下的 JSON 可交給 `print_settings.py --measurements` 核對成型尺寸，也可交給 `compare_measurements.py` 比對。

### 量測重建

在腳本裡以 `stl.read` 讀出外尺寸與頂點座標，作為重畫的依據：

```python
from cad import stl

mesh = stl.read(MODEL_DIR / "references/vendor/hook.stl")
size = mesh.bounding_box().size   # mesh.vertices、mesh.triangles 可取得座標
```

重畫件照一般流程交付 STEP。驗收時拿原網格的量測和重畫件的 STEP 回讀結果比對：

```powershell
python ../../tools/compare_measurements.py work/baseline/mesh.json work/r001/measurements.json
```

有一份報告來自網格時，只比外尺寸、體積、殼數與是否有效，孔和壁不比。網格的體積含三角化誤差，和 STEP 會有些微差距。重畫件與沿用件的接合尺寸另外核對。

重畫件與原網格的形狀差多少，可用 `cad run ../../tools/compare_shapes.py references/vendor/hook.stl work/r001/cable-hook_r001.step --threshold 0.2` 比對，門檻設為可接受的重建誤差（原網格自己的三角化誤差也算在裡面）。

### 從網格取配合輪廓

新零件要和原作的某個面配合（例如原作握把背面的凹槽扣住相機的凸起），而原作只有網格時，從網格取出那個面的輪廓。全新設計只把原作當成量測依據時也適用。

- **取截面的頂點，不要開窗取樣。** 用 `trimesh` 的 `mesh.section(plane_origin=..., plane_normal=...)` 切出截面，直接用截面線上的頂點。在表面上取樣、再挑出某個高度 ±0.2 mm 以內的點，得到的輪廓會偏淺：窗裡混進了相鄰曲面的點。
- **先看整條截面，再決定哪一段屬於配合面。** 把截面畫出來或列出頂點。同一個座標範圍裡常有別的東西：零件自己的外形面、通進凹槽的銷孔、倒角。用座標範圍或單調性（過了最深點之後只會變淺）把它們排除，並在腳本與 `brief.md` 寫明排除了什麼、依據是什麼。
- **多切幾個高度。** 比較各高度的輪廓是否相同，找出截面不變的範圍與兩端收尾的位置。
- **取出的輪廓記下來源**：哪個檔案、哪個截面、腳本在哪裡。數值放進 `src/` 的 JSON，建模腳本從那裡讀。
- **做完再反過來核對。** 在原作的配合面上取樣，確認這些點都不在新零件裡（新的凹槽不比原作的小），並附反向對照（見[自寫檢查](#自寫檢查)）。有點落在新零件裡時，先查是輪廓取錯了，還是那些點其實屬於銷孔這類應該排除的特徵。整體差多少可用 `compare_shapes.py` 看。

### 網格編修

在 Blender 以腳本修改網格，腳本存入 `src/`，尺寸從 `model.json` 讀取。`src/mesh_edit.py`，在網格上開一個安裝孔：

```python
import json
import math
import sys
from pathlib import Path

import bpy

MODEL_DIR = Path(__file__).resolve().parents[1]
SEGMENTS = 96


def main():
    source, output = (Path(a).resolve() for a in sys.argv[sys.argv.index("--") + 1:][:2])
    p = json.loads((MODEL_DIR / "model.json").read_text(encoding="utf-8"))["parameters_mm"]

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=str(source))
    part = bpy.context.selected_objects[0]
    z = [v.co.z for v in part.data.vertices]

    # The cutter is a polygon: sized so its flats touch the wanted circle, the hole is never undersize.
    radius = p["mount_hole_diameter"] / 2 / math.cos(math.pi / SEGMENTS)
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=SEGMENTS, radius=radius, depth=max(z) - min(z) + 2,
        location=(p["mount_hole_x"], p["mount_hole_y"], (min(z) + max(z)) / 2))
    cutter = bpy.context.active_object

    cut = part.modifiers.new("mount_hole", "BOOLEAN")
    cut.operation = "DIFFERENCE"
    cut.object = cutter
    cut.solver = "EXACT"
    bpy.context.view_layer.objects.active = part
    bpy.ops.object.modifier_apply(modifier=cut.name)
    bpy.data.objects.remove(cutter, do_unlink=True)

    bpy.ops.object.select_all(action="DESELECT")
    part.select_set(True)
    bpy.ops.wm.stl_export(filepath=str(output), export_selected_objects=True)
    print("mesh_edit: wrote", output)


main()
```

執行時 Blender 不開視窗。`blender` 通常不在 PATH，用 `python tools/check_setup.py` 顯示的完整路徑：

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python-exit-code 1 --python src/mesh_edit.py -- references/vendor/hook.stl work/r001/cable-hook_r001.stl
```

macOS 與 Linux 的終端機去掉開頭的 `&`，路徑換成本機的 Blender，例如 `/Applications/Blender.app/Contents/MacOS/Blender`。

- `--python-exit-code 1` 不可省略。少了它，腳本出錯時 Blender 仍以成功結束，容易把沒寫出檔案的執行當成成功。看到 `mesh_edit: wrote ...` 才算完成。
- `--` 之後的參數交給腳本。輸出資料夾要先建立。
- 圓孔的切刀是多邊形。範例把半徑除以 `cos(π/邊數)`，讓多邊形的邊貼著目標圓，孔不會小於目標直徑。
- STL 的數值原樣進出 Blender，座標與單位不變。

交付前量測、比對、檢查可印性：

```powershell
python ../../tools/measure_mesh.py work/r001/cable-hook_r001.stl --output-json work/r001/mesh.json
python ../../tools/compare_measurements.py work/baseline/mesh.json work/r001/mesh.json
cad run ../../tools/compare_shapes.py references/vendor/hook-parts/hook_clip.stl work/r001/cable-hook_r001.stl
cad stl dfm work/r001/cable-hook_r001.stl --process printing --technology fdm
```

在 60 × 22 × 12 mm 的網格上開 ⌀3.4 貫穿孔，比對的輸出類似：

```text
baseline: C:\...\references\vendor\hook.stl (mesh)
current:  C:\...\work\r001\cable-hook_r001.stl (mesh)
Solids: 1 (unchanged)
Size: 60.000 x 22.000 x 12.000 mm (unchanged)
Volume: 12889.506 mm3 -> 12780.517 mm3 (-108.989)
Not compared:
  each solid's own size and volume in a file with several solids
  holes, slots, walls and fillets: the baseline and current reports are of a mesh, which holds none of them
```

改後的網格要仍然封閉、殼數不變、外尺寸不變，體積減少的量接近孔的體積（上例理論值 108.95 mm³）。`compare_shapes.py` 列出表面不同的區域：沒有被編修碰到的表面維持原位，所以差異只該出現在編修的地方（上例是孔壁與孔口），別處出現差異就表示網格被動到了。`release.md` 的受驗檔案填交付的 STL，並列明孔徑等網格量不到的項目待切片或試印確認。
