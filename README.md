# 3D 列印工作室

用中文描述想做的東西，由 Claude Code 或 Codex 畫出可以 3D 列印的零件。AI 會先問清楚用途和尺寸，再建模、量測，最後交給你可以拿去 Bambu Studio 切片的 STEP 檔和預覽圖。你不需要會 CAD 或寫程式。

可以這樣說：

- 「新增模型：桌邊集線座」
- 「我要做放遙控器的收納盒」
- 「修改 desk-cable-clip，把線槽加寬 1 mm」

## 開始前要準備

- **Claude Code 或 Codex**，已可以正常使用。
- **一台 Windows 電腦**。目前只在 Windows 11 上驗證過；macOS 和 Linux 尚未測試。
- **約 750 MB 的下載量**。第一次初始化會安裝建模工具 text-to-cad，第一次建模時再下載 CAD 核心。
- 選用：[Blender](https://www.blender.org/download/)（製作有機外形時使用）、[Bambu Studio](https://bambulab.com/en/download/studio)（切片時使用）。

## 第一次使用

1. 取得這個資料夾：在 GitHub 頁面按 **Code › Download ZIP** 解壓縮，或用 Git 下載：

   ```powershell
   git clone https://github.com/TheTsungYing/ai-cad-workshop.git
   ```

2. 在 Claude Code 或 Codex 開啟 `ai-cad-workshop` 資料夾。
3. 說 **「幫我初始化建模工作室」**。

接著 AI 會：

- 檢查電腦上的 Python、建模工具，以及有沒有 Blender 和 Bambu Studio；
- 列出缺少的項目，**每一項安裝前都先問你**；
- 問你的印表機、噴嘴、常用材料和成型尺寸，記在這台電腦的設定裡；
- 建一塊 30 × 20 × 4 mm、中間有 6 mm 孔的測試板，匯出後再讀回量測。量得正確就代表初始化完成。

有一件事可能要你親手做：text-to-cad 的安裝命令要在**一般的 PowerShell 視窗**執行，不要在 Claude 桌面版裡的終端執行，否則安裝的檔案可能留在 App 自己的資料夾，其他程式找不到。AI 遇到這種情況會把命令給你貼上。另外，若 Windows 11 開著「智慧型應用程式控制」（Smart App Control），CAD 核心會被擋下；關閉它之後只能重灌 Windows 才能再開啟，要不要關由你決定。兩者的說明見 [text-to-cad 官方安裝說明](https://github.com/earthtojake/text-to-cad/blob/main/docs/install.md#what-it-needs)。

AI 執行的完整步驟和建模命令在 [docs/setup.md](docs/setup.md)，想自己操作也可以照著做。

## 平常怎麼用

- **一個設計開一個對話**，比較容易追蹤。之後換對話時說出名稱或識別碼就能接續，例如「繼續做 desk-cable-clip」。名稱可能指向兩個設計時，AI 會列出來讓你選。
- **做有功能的零件前，AI 會先問幾輪問題**：要放什麼、怎麼拿取、要承受多少重量、怎樣算做好了。它把結論整理成需求文件，你確認後才開始建模。小修改只問這次變更相關的部分。
- **每次建模或修改後，回覆裡會附一個預覽網址**。在瀏覽器打開可以旋轉、點選零件、加註記，之後的修改會自動更新到同一頁。
- **正式交付時建立一個版本**，例如 `r001`，裡面有 STEP 檔、預覽圖、說明這版量測結果與待確認事項的 `release.md`，以及重建這版用的原始程式快照。舊版本都會保留。你在 Bambu Studio 存的切片專案放在該版的 `bambu/` 資料夾。
- **試印後告訴 AI 結果**（哪裡太緊、哪裡太鬆），它會記在試印紀錄，下一版依此修改。

## 到哪裡找檔案

| 要找的東西 | 位置 |
| --- | --- |
| AI 工作規則 | `AGENTS.md`，Claude Code 透過 `CLAUDE.md` 引入 |
| 初始化步驟與建模命令 | `docs/setup.md` |
| 共用的設備預設 | `config/workshop.json` |
| 這台電腦的印表機設定 | `config/workshop.local.json`（初始化時建立，不進 Git） |
| 新模型的初始文件 | `templates/model/` |
| 版本說明的範本 | `templates/release.md` |
| 量測匯出檔、查詢有效設定的工具 | `tools/measure_step.py`、`tools/print_settings.py` |
| 某個模型的需求與尺寸 | `models/<id>/brief.md`、`models/<id>/model.json` |
| 目前設計的程式 | `models/<id>/src/` |
| 給 Bambu Studio 的模型 | `models/<id>/releases/rNNN/*.step` |
| 已儲存的 Bambu 切片專案 | `models/<id>/releases/rNNN/bambu/*.3mf` |
| 試印結果 | `models/<id>/print-log.md` |
| 做完一版的完整範例 | `examples/desk-cable-clip/`（說明見 `examples/README.md`） |

## 你的設計要自己保存

所有作品都在 `models/` 裡，這個資料夾被本專案的 Git 忽略，更新工作室時不會被覆蓋，但也**沒有任何版本紀錄或備份**。

建議把 `models/` 做成你自己的私人 Git 儲存庫：可以跟 AI 說「把 models 資料夾設成我自己的 Git 儲存庫，每次交付新版本時提交」，需要時再推送到你在 GitHub 等處建立的私人儲存庫。另外也定期把整個 `models/` 複製到雲端硬碟或外接硬碟。

## 來源與授權

- 建模使用 [text-to-cad](https://github.com/earthtojake/text-to-cad)（`cad` 命令列與 AI 工具插件）。
- 需求訪談技能 `skills/grilling/SKILL.md` 來自 Matt Pocock 的 [mattpocock/skills](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md)，採用 MIT 授權（[隨附授權](skills/grilling/LICENSE)）。Claude Code 和 Codex 不會自動載入這個資料夾；工作室規則在開始新的功能件時指向這個檔案，兩種工具都會照著讀取。
- 本工作室範本的授權見 [LICENSE](LICENSE)。
