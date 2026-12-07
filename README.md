# 3D 列印工作室

在 Codex 或 Claude Code 開啟整個 `cad-workshop` 資料夾。可以直接用中文說「新增模型：桌邊集線座」或「修改 desk-cable-clip，把線槽加寬 1 mm」。每個設計開一個對話最容易追蹤，同一件作品換對話時說出名稱即可接續。

## 第一次使用

用已可使用的 Codex 或 Claude Code 開啟範本根目錄，說 **「幫我初始化建模工作室」**。以下步驟供 AI 執行，也可手動操作。命令以 Windows PowerShell 為例。

1. 確認 `python --version` 可用。工作室以 Python 3.11 以上執行，Windows 也可將下方命令的 `python` 換成 `py -3`。首次缺少 Python 時，向使用者說明後依官方安裝方式處理。[Python 下載](https://www.python.org/downloads/)
2. 執行 `python tools/check_setup.py`，列出 Python、CAD CLI 版本，以及能找到的 Blender 和 Bambu Studio。若軟體裝在自訂目錄，依實際路徑確認。Blender 在製作有機外形時使用，Bambu Studio 在切片時使用。[Blender](https://www.blender.org/download/) · [Bambu Studio](https://bambulab.com/en/download/studio)
3. 若缺少 `cad` 或目前 AI 工具的 text-to-cad 插件，列出要安裝的項目，取得同意後依上游對應平台的步驟安裝。命令列與插件要分別確認。CLI 已可用時可執行 `cad doctor` 診斷核心，在使用中的 AI 工具確認插件是否已啟用。上游的一鍵安裝會安裝或更新 CLI、插件和相關工具。安裝後依提示重開終端或 AI 工具。[text-to-cad 官方安裝說明](https://github.com/earthtojake/text-to-cad/blob/main/docs/install.md)
4. 執行 `python tools/check_setup.py --smoke`。它會使用本機 CAD 服務建模，第一次執行可能需連網下載 CAD 核心。程式將測試板匯出到系統暫存目錄，再直接從 STEP 量測。成功會顯示 `STEP OK`、30 × 20 × 4 mm、通孔直徑 6 mm、1 個實體。程式結束後清除暫存 STEP。失敗時回報實際錯誤，修正後重跑。
5. 將已知的印表機、噴嘴與材料填入 `config/workshop.json`，待確認欄位保留 null。之後可說「我要做放遙控器的收納盒」開始建模。也可手動建立一件新作品。

可重現的版本參考為 Windows、Python 3.12.10 與 `cad 0.11.23`。其他組合請以當次 STEP 測試的回讀結果確認。

```sh
python tools/new_model.py desk-cable-clip "桌邊集線座"
```

整個 `models/` 由 Git 忽略。建立第一件作品時會自動產生該目錄。參考圖、設計尺寸、原始碼、正式交付版本與試印紀錄都在這裡，請用自己的備份方式保存。

工作室的共用規則載入隨附的需求訪談技能，Codex 和 Claude Code 都能直接讀取。技能來自 Matt Pocock 的 `mattpocock/skills`，採用 MIT 授權。[上游 grilling](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md) · [隨附授權](skills/grilling/LICENSE)

## 到哪裡找檔案

| 要找的東西 | 位置 |
| --- | --- |
| AI 工作規則 | `AGENTS.md`，Claude Code 透過 `CLAUDE.md` 引入 |
| 新模型的初始文件 | `templates/model/` |
| 某個模型的尺寸與設備例外 | `models/<id>/model.json` |
| 目前設計的程式 | `models/<id>/src/` |
| 給 Bambu Studio 的模型 | `models/<id>/releases/rNNN/*.step` |
| 已儲存的 Bambu 切片專案 | `models/<id>/releases/rNNN/bambu/*.3mf` |
| 試印結果 | `models/<id>/print-log.md` |

## text-to-cad 的建模與匯出

每個 `models/<id>/` 都是可獨立操作的 CAD 專案。以已建立、且已有 `src/clip.py` 模型腳本的集線座為例，從工作室根目錄執行以下 PowerShell 命令。第一次使用先備妥 text-to-cad 執行環境。

```powershell
Set-Location models/desk-cable-clip
cad server start
cad run src/clip.py
```

一般 `@model` 建模成功會回報文件 ID 與預覽頁面。將這次輸出的集線座 ID 填入下方命令，先確認零件名稱與外尺寸，再寫出試作檔。

```powershell
$modelId = Read-Host "貼上目標模型的文件 ID"
cad model inspect $modelId
cad model export $modelId work/clip.step
cad model snapshot $modelId work/clip.png
```

正式交付時，從這次已核對的模型產生新版本。假設版本為 `r001`，CAD 幾何檔會在 `releases/r001/desk-cable-clip_r001.step`。若另外匯出幾何 3MF，可叫 `desk-cable-clip_r001.geometry.3mf`。在 Bambu Studio 選好機型、調整擺盤和支撐後，專案另存為 `releases/r001/bambu/desk-cable-clip_r001_<機型>.3mf`。

工作室的 `model.json` 由建模程式讀取；`workshop.json` 供 AI 查閱設備偏好。Bambu Studio 的實際機型與耗材設定由該切片專案保存。工具的目錄範例與指令可查 [上游專案配置](https://github.com/earthtojake/text-to-cad/blob/main/skills/cad/references/project-layout.md) 及 [上游匯出說明](https://github.com/earthtojake/text-to-cad/blob/main/skills/cad/references/exports.md)。

例如盒身與盒蓋一起設計，兩件放在同一模型下，輸出時以 `body` 和 `lid` 命名。若從這個盒子衍生出要獨立維護的另一款，為新款建立識別碼並在需求檔註明來源版本。模型目錄在第一次新增時自動建立。
