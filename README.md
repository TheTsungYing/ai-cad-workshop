<div align="center">

**繁體中文** · [English](README.en.md)

# AI CAD Workshop｜3D 列印工作室

用中文說出想做的零件，拿到量測過的 STEP 檔。

<sub>A workshop template for Claude Code and Codex that turns plain-language requests into measured, 3D-printable STEP files, built on <a href="https://github.com/earthtojake/text-to-cad">text-to-cad</a>. Rules, templates and conversations are in Traditional Chinese.</sub>

[![check](https://github.com/TheTsungYing/ai-cad-workshop/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/TheTsungYing/ai-cad-workshop/actions/workflows/check.yml)
[![授權 MIT](https://img.shields.io/badge/授權-MIT-blue)](LICENSE)
[![Windows 11 實機驗證](https://img.shields.io/badge/Windows_11-實機驗證-0078D4)](docs/setup.md#參考版本)
[![自動化測試：Windows、macOS、Linux](https://img.shields.io/badge/自動化測試-Windows_%7C_macOS_%7C_Linux-2088FF)](docs/setup.md#參考版本)
[![built on text-to-cad](https://img.shields.io/badge/built_on-text--to--cad-555)](https://github.com/earthtojake/text-to-cad)

<img src="docs/images/hero-desk-cable-clip.jpg" width="800" alt="藍色的桌邊集線座放在淺灰桌面上，白、深灰、淺棕三條線分別壓進它的三個線座">

<sub>範例作品「桌邊集線座」示意算圖：60 × 22 × 12 mm，三個由上壓入的線座。<a href="examples/desk-cable-clip/">看它從需求到交付的完整紀錄</a></sub>

</div>

這是給 Claude Code 或 Codex 用的工作室範本。AI 會先問清楚用途和尺寸，再建模、量測，最後交給你可以拿去 Bambu Studio 切片的 STEP 檔和預覽圖。你不需要會 CAD 或寫程式。

## 怎麼運作

<table>
<tr>
<th width="33%">1. 說出需求</th>
<th width="33%">2. AI 提問、建模、量測</th>
<th width="33%">3. 拿到 STEP 與預覽</th>
</tr>
<tr>
<td><img src="docs/images/step1-conversation.png" width="100%" alt="對話示意：使用者請 AI 做固定三條充電線的零件，AI 先問線徑和固定方式"></td>
<td><img src="docs/images/step2-preview.png" width="100%" alt="示意圖：集線座的 3D 預覽，標示外尺寸與線座直徑"></td>
<td><img src="docs/images/step3-release.png" width="100%" alt="版本資料夾 releases/r001 內有 STEP 檔、release.md 和 source 快照，以及從 STEP 量得的尺寸"></td>
</tr>
<tr>
<td>用中文描述要做的東西，不必給完整規格。</td>
<td>先問幾輪會影響設計的問題，確認後建模，附上可旋轉的預覽網址。</td>
<td>從匯出的 STEP 讀回量測，連同預覽圖和紀錄放進版本資料夾。</td>
</tr>
</table>

<sub>圖為示意。</sub>

## 用起來像這樣

以下是簡化的示意；實際上 AI 會依零件多問幾輪再開始建模。

> **你：** 新增模型：桌邊集線座
>
> **AI：** 建立 `models/desk-cable-clip/`，先問：要固定幾條線、最粗多粗、怎麼裝在桌上、怎樣算做好了。
>
> **你：** 三條線，最粗 5 mm，貼雙面膠，從上面壓進去。
>
> **AI：** 把結論和驗收條件寫進 `brief.md` 請你確認；確認後建模，回覆附上 `view:` 預覽網址，讓你旋轉、選取和加註記。（網址只在執行 AI 工具的那台電腦打得開；你在別台電腦或手機上、或網址打不開時，AI 會改附預覽圖。）
>
> **你：** 可以，交付吧。
>
> **AI：** 從匯出的 STEP 讀回尺寸、跑 FDM 可印性檢查，建立 `releases/r001/`，在 `release.md` 寫下量測結果和待試印確認的項目。

也可以這樣開頭：「我要做放遙控器的收納盒」、「修改 desk-cable-clip，把線槽加寬 1 mm」、「我下載了一個掛勾的 STEP，幫我加一個 M3 螺絲孔」、「這是 MakerWorld 下載的 3MF，幫我把其中一個零件的螺絲孔加大」。

## 和只用 text-to-cad 有什麼不同

[text-to-cad](https://github.com/earthtojake/text-to-cad) 負責建模本身，本工作室是架在它上面的繁體中文工作流程，兩者一起使用。加上本工作室後，text-to-cad 的功能照常可用，右欄是多出來的部分。

| | 只用 text-to-cad | 加上本工作室 |
| --- | --- | --- |
| 需求 | 向 AI 描述零件，它寫成 build123d 腳本並建模 | 繁體中文規則；功能件先以需求訪談（`skills/grilling/`）問清用途與限制，整理成含驗收條件的 `brief.md` 讓你確認 |
| 建模與預覽 | 零件與組裝件，在即時預覽器旋轉檢視 | 每個設計一個資料夾 `models/<id>/`，設計尺寸集中在 `model.json` |
| 改造下載的模型 | 讀入 STEP 後修改；STL 只能讀出尺寸，不能直接修改 | 記下來源、作者、授權與原檔的 SHA256；修改前先量原件，交付時比對哪些變了、哪些沒變（`tools/compare_measurements.py`），形狀本身哪裡變了另以 `tools/compare_shapes.py` 比對；MakerWorld 的 3MF 專案可拆成各物件的 STL（`tools/unpack_3mf.py`），並帶入檔案內的作者與授權；只有網格時量測網格（`tools/measure_mesh.py`），並以 Blender 腳本修改（見[改造既有模型](docs/setup.md#改造既有模型)） |
| 匯出與交付 | 匯出 STEP、STL、3MF、GLB | 正式交付放進 `releases/rNNN/`，附重建用的 `source/` 快照，舊版保留；從交付的 STEP 讀回量測（`tools/measure_step.py`）；事後發現不能用的版本標示作廢而不刪除，交付後才做的檢查另外歸檔（`tools/releases.py`） |
| 可印性 | 可製造性檢查，涵蓋 3D 列印 | 記住你的印表機、噴嘴與材料（`tools/printers.py`），檢查時帶入這些設定，並核對成型尺寸（`tools/print_settings.py`）；交付前檢查零件轉成網格後有沒有破邊，並讓 Bambu Studio 在背景切片，讀回需不需要支撐、用料與預估時間，對照開工時確認的列印要求，例如不可用支撐（`tools/slice_report.py`，見[背景切片](docs/setup.md#背景切片)） |
| 列印 | `print3d` 技能以 OrcaSlicer 切片，交給 Bambu Connect 或 Bambu Studio | 試印結果記在 `print-log.md`，作為下一版的修改依據 |

text-to-cad 另有 Blender 擬真算圖、工程圖、應力檢查、電路板等功能，詳見它的[專案頁面](https://github.com/earthtojake/text-to-cad)。

## 開始使用

1. **取得這個資料夾**，兩種方式擇一（之後怎麼更新見[更新工作室](#更新工作室)）：
   - **沒用過 Git（建議）**：在 GitHub 頁面按 **Code › Download ZIP**，解壓縮到想放的位置。解壓縮出的資料夾叫 `ai-cad-workshop-main`，可以改名為 `ai-cad-workshop`。打開後應直接看到 `AGENTS.md`；若裡面還有一層同名資料夾，使用內層那個。
   - **已安裝 Git**：用下面的命令下載，之後執行 `git pull` 就能更新。

     ```powershell
     git clone https://github.com/TheTsungYing/ai-cad-workshop.git
     ```

2. **在 Claude Code 或 Codex 開啟** `ai-cad-workshop` 資料夾。
3. **說「幫我初始化建模工作室」**。AI 會檢查電腦、列出缺少的工具（每一項安裝前都先問你）、記下你的印表機，最後建一塊測試板量測驗收。

需要準備：

- **Claude Code 或 Codex**，已安裝並登入。兩者都要有包含該工具的帳號方案；哪些方案包含、用量上限多少，以官方說明為準：[Claude 方案](https://claude.com/pricing)、[在 ChatGPT 方案中使用 Codex](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)
- **Windows、macOS 或 Linux 電腦**：Windows 11 已實際使用；macOS（Apple 晶片）與 Linux（Ubuntu）通過自動化測試（建模、STEP 回讀、可印性檢查），但還沒有實際操作過，詳見[參考版本](docs/setup.md#參考版本)
- **約 750 MB 下載量**：初始化時安裝建模工具 text-to-cad，第一次建模時再下載 CAD 核心
- 選用：[Blender](https://www.blender.org/download/)（製作有機外形時使用）、[Bambu Studio](https://bambulab.com/en/download/studio)（切片時使用）

> [!NOTE]
> **Windows：**text-to-cad 的安裝命令要在**一般的 PowerShell 視窗**執行，不要在 Claude 桌面版裡的終端執行，否則安裝的檔案可能留在 App 自己的資料夾，其他程式找不到。AI 遇到這種情況會把命令給你貼上。macOS 與 Linux 沒有這個限制，在終端機執行即可；各系統的命令見[初始化說明](docs/setup.md#3-安裝-text-to-cad缺少時)。

> [!WARNING]
> 若 Windows 11 回報 CAD 核心的 DLL 遭封鎖，先依[初始化說明](docs/setup.md#3-安裝-text-to-cad缺少時)確認原因。智慧型應用程式控制的可用選項取決於裝置與 Windows 更新狀態。[Microsoft 常見問題](https://support.microsoft.com/zh-tw/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)

AI 執行的完整步驟和建模命令在 **[docs/setup.md](docs/setup.md)**，想自己操作也可以照著做。

<details>
<summary>初始化時 AI 會做什麼</summary>

- 檢查電腦上的 Python、建模工具，以及有沒有 Blender 和 Bambu Studio；
- 列出缺少的項目，**每一項安裝前都先問你**；
- 首次只要說機型（也可跳過），AI 就能查原廠尺寸與隨機噴嘴，並記住你實際使用的設備。開新設計沿用預設機，舊設計保留原先選的機器。
- 建一塊 30 × 20 × 4 mm、中間有 6 mm 孔的測試板，匯出後再讀回量測。量得正確就代表初始化完成。

</details>

## 它會幫你把關什麼

- **先訪談再建模**：功能件先問幾輪用途、取用方式、承重和驗收條件，寫成 `brief.md` 讓你確認。
- **從交付檔讀回量測**：外尺寸、配合尺寸和實體數量從匯出的 STEP 讀回比對，不是只看程式裡的數字。
- **交付前實際切片**：有安裝 Bambu Studio 時，在背景切一次，讀回需不需要支撐、用料與預估時間。開工時說好「不可用支撐」的零件，切出來需要支撐就會告訴你，並提出改法讓你選。零件有指定填充、層高這類設定時，另外匯出設定已套好的專案檔，開啟後核對即可（`tools/export_project.py`，見[匯出專案](docs/setup.md#匯出專案)）。
- **網格有破邊會擋下來**：模型本身有效、切片也通過，轉成網格後仍可能有破邊。交付前會檢查，有破邊就指出位置，修好才交付。
- **擺法有數字可比**：新的功能件會把幾種擺法各切一次，列出支撐、用料與時間的差別並給建議，由你選（`tools/compare_orientations.py`，見[擺向比較](docs/setup.md#擺向比較)）。
- **改版有憑據**：修改已交付的零件時，工具比對前後兩版的形狀，列出哪些區域變了、變了多少；「其他地方沒變」要有比對結果為證（`tools/compare_shapes.py`，見[前後版形狀比對](docs/setup.md#前後版形狀比對)）。
- **強度初步估算**：你問到零件夠不夠強時，AI 依你描述的受力（哪裡固定、哪裡受力、多大）做一次初步估算，寫明材料數值的來源、層紋方向的假設與限制，並附圖讓你確認固定與受力的位置；是否足夠仍以試印為準（`tools/strength_check.py`，見[強度估算](docs/setup.md#強度估算)）。
- **改造下載的模型也留紀錄**：記下來源與授權，修改前先量原件，交付時確認只有你要求的地方變了。有 STEP 的模型可以直接修改。只有 STL 或 3MF 時（例如 MakerWorld 的下載），AI 會重畫受影響的零件，或用 Blender 修改網格，並先說明哪些尺寸量不到、要靠切片和試印確認。
- **FDM 可印性檢查**：依你的噴嘴、材料和成型尺寸檢查，警告和未檢查項目寫進紀錄。
- **每版一個資料夾**：`releases/r001/`、`r002/`……保留 STEP、預覽圖、`release.md` 和重建用的原始程式快照，舊版不覆蓋。事後發現某一版不能用時標示作廢，之後切片與設備檢查就不會自動採用那一版的切片專案；交付後才做的檢查（例如強度估算）歸在該版的 `addenda/`，不改已交付的內容（`tools/releases.py`，見[作廢已交付的版本](docs/setup.md#作廢已交付的版本)）。
- **試印紀錄**：告訴 AI 哪裡太緊、哪裡太鬆，它記在 `print-log.md`，下一版依此修改。

完整範例：**[examples/desk-cable-clip/](examples/desk-cable-clip/)**（說明見 [examples/README.md](examples/README.md)）。

> [!IMPORTANT]
> 你的作品都在 `models/`。這個資料夾被本專案的 Git 忽略，更新工作室時不會被覆蓋，但也**沒有任何版本紀錄或備份**，請自己保存（做法見下方「你的設計要自己保存」）。

<details>
<summary>平常怎麼用</summary>

- **一個設計開一個對話**，比較容易追蹤。之後換對話時說出名稱或識別碼就能接續，例如「繼續做 desk-cable-clip」。名稱可能指向兩個設計時，AI 會列出來讓你選。
- **做有功能的零件前，AI 會先問幾輪問題**：要放什麼、怎麼拿取、要承受多少重量、怎樣算做好了。它把結論整理成需求文件，你確認後才開始建模。小修改只問這次變更相關的部分。
- **每次建模或修改後，回覆裡會附一個預覽網址**。在瀏覽器打開可以旋轉、點選零件、加註記，之後的修改會自動更新到同一頁。
- **正式交付時建立一個版本**，例如 `r001`，裡面有 STEP 檔、預覽圖、說明這版量測結果與待確認事項的 `release.md`，以及重建這版用的原始程式快照。舊版本都會保留。你在 Bambu Studio 存的切片專案放在該版的 `bambu/` 資料夾。
- **試印後告訴 AI 結果**（哪裡太緊、哪裡太鬆），它會記在試印紀錄，下一版依此修改。

</details>

<details>
<summary>到哪裡找檔案</summary>

| 要找的東西 | 位置 |
| --- | --- |
| AI 工作規則 | `AGENTS.md`，Claude Code 透過 `CLAUDE.md` 引入 |
| 初始化步驟與建模命令 | `docs/setup.md` |
| 印表機型號、原廠規格與來源 | `config/printer-catalog.json` |
| 強度估算用的材料數值與來源 | `config/print-materials.json` |
| 共用的設備預設 | `config/workshop.json` |
| 這台電腦的印表機設定 | `config/workshop.local.json`（初始化時建立，不進 Git） |
| 新模型的初始文件 | `templates/model/` |
| 版本說明的範本 | `templates/release.md` |
| 交付後補充的範本 | `templates/addendum.md` |
| 上架紀錄的範本 | `templates/publish.md` |
| 外部參考（市售品等）的範本 | `templates/reference-notes.md` |
| 拍照與量測說明 | `docs/measuring.md` |
| 量測匯出檔、查詢有效設定的工具 | `tools/measure_step.py`、`tools/print_settings.py` |
| 彙整可印性檢查結果的工具 | `tools/dfm_summary.py` |
| 量測 STL 網格、拆開 3MF 專案的工具 | `tools/measure_mesh.py`、`tools/unpack_3mf.py` |
| 比對修改前後量測結果的工具 | `tools/compare_measurements.py` |
| 比對前後兩版形狀的工具 | `tools/compare_shapes.py` |
| 背景切片並讀回結果、查詢切片設定的工具 | `tools/slice_report.py`、`tools/slicer_presets.py` |
| 匯出帶著切片設定的 Bambu Studio 專案的工具 | `tools/export_project.py` |
| 比較幾種列印擺法的工具 | `tools/compare_orientations.py` |
| 檢查版本資料夾、標示作廢版本、歸檔交付後補充的工具 | `tools/releases.py` |
| 其他工具共用的檔案雜湊函式 | `tools/file_record.py` |
| 強度初步估算的工具、受力情境的範本 | `tools/strength_check.py`、`templates/strength.json` |
| 某個模型的需求與尺寸 | `models/<id>/brief.md`、`models/<id>/model.json` |
| 目前設計的程式 | `models/<id>/src/` |
| 給 Bambu Studio 的模型 | `models/<id>/releases/rNNN/*.step` |
| 這一版要列印的 Bambu 切片專案 | `models/<id>/releases/rNNN/bambu/*.3mf` |
| 定案前先試印的候選件與它的切片專案 | `models/<id>/prints/<日期>-<主題>/` |
| 公開上傳用的專案、說明與照片 | `models/<id>/publish/` |
| 試印結果、試印照片 | `models/<id>/print-log.md`、`models/<id>/references/photos/` |
| 做完一版的完整範例 | `examples/desk-cable-clip/`（說明見 `examples/README.md`） |

</details>

<details>
<summary>你的設計要自己保存</summary>

建議把 `models/` 做成你自己的私人 Git 儲存庫：可以跟 AI 說「把 models 資料夾設成我自己的 Git 儲存庫，每次交付新版本時提交」，需要時再推送到你在 GitHub 等處建立的私人儲存庫。另外也定期把整個 `models/` 複製到雲端硬碟或外接硬碟。

各模型的 `work/` 是可重建的草稿，可能很大，備份時可以略過。略過之前，先確認試印照片已移到 `references/photos/`，印過的專案已移到 `prints/` 或該版的 `bambu/`。用 Git 保存時，在 `models/.gitignore` 寫這一行，只排除各模型第一層的 `work/`，各版本快照裡的 `releases/rNNN/source/work/` 仍會保存：

```text
*/work/
```

</details>

## 更新工作室

更新只會換掉工作室本身的檔案：規則、工具、設定預設、範本、範例和文件。你的設計（`models/`）和印表機設定（`config/workshop.local.json`）都不在本專案的 Git 裡，依取得方式照下列步驟保留：

- **用 `git clone` 取得的**：在工作室資料夾執行下面的命令，`models/` 和 `config/workshop.local.json` 不受影響。若你改過工作室本身的檔案（例如 `AGENTS.md`），Git 可能要求先處理衝突，可以請 AI 協助。

  ```powershell
  git pull
  ```

- **用 ZIP 取得的**：
  1. 下載新的 ZIP，解壓縮成另一個資料夾，舊資料夾先保留。
  2. 把舊資料夾裡整個 `models/` 和 `config/workshop.local.json`（記過印表機才有）複製到新資料夾的相同位置。若你改過工作室本身的檔案（例如 `AGENTS.md`），也要自己把修改搬過去。
  3. 在新資料夾開啟 AI 工具，確認作品和印表機都在（例如請 AI 執行 `python tools/printers.py list`）之後，再處理舊資料夾。

更新後可以執行 `python tools/check_setup.py --smoke`，確認仍能建模並讀回 STEP。更新工作室不會更新 text-to-cad；它的版本檢查見[初始化說明](docs/setup.md#2-檢查工具)。text-to-cad 有新版或上次自動更新失敗時，`check_setup.py` 會顯示出來，AI 也會告訴你；要不要更新由你決定。注意 text-to-cad 預設會在啟動服務時自行更新，工作室不會阻擋；要關閉時執行 `cad update auto off`。

## 來源與授權

- 建模使用 [text-to-cad](https://github.com/earthtojake/text-to-cad)（`cad` 命令列與 AI 工具插件）。
- 需求訪談技能 `skills/grilling/SKILL.md` 來自 Matt Pocock 的 [mattpocock/skills](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md)，採用 MIT 授權（[隨附授權](skills/grilling/LICENSE)）。Claude Code 和 Codex 不會自動載入這個資料夾；工作室規則在開始新的功能件時指向這個檔案，兩種工具都會照著讀取。
- 本工作室範本採用 MIT 授權，見 [LICENSE](LICENSE)。
