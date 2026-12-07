# 3D 列印工作室規則

使用者說「幫我初始化建模工作室」時，依 [docs/setup.md](docs/setup.md) 執行首次初始化。先回報本機工具和缺項，取得同意後才安裝或更新軟體。詢問使用者的印表機、噴嘴、材料與成型尺寸，寫入 `config/workshop.local.json`。第一次使用以測試件的 STEP 回讀結果驗收。

本規則與上游 text-to-cad 的 `cad` 技能不同處，以本規則為準：

- 安裝與更新：不自行執行上游的 `uv tool install --force cad` 或 `cad update`；`cad` 缺少或版本不符時回報，取得同意後才執行。
- 輸出位置：使用 `work/`、`releases/rNNN/` 與 `references/vendor/`，不建立上游的 `STEP/`、`STL/`、`3MF/`、`tmp/`、`vendor/`；改寫上游範例（如 `exports.py`）時也換成這些路徑。
- 預覽：每次建模或修改成功，都在回覆附上該次輸出的 `view:` 網址，讓使用者旋轉、選取和標註；AI 工具有自己的瀏覽器窗格時，也可在窗格開啟同一頁。使用者自己的瀏覽器、分頁、鍵盤與滑鼠由使用者操作。

## 先決定這次在做哪個模型

- 每個獨立設計用一個固定識別碼，例如 `desk-cable-clip`。同一組裝件的盒身、盒蓋、試配片都屬於同一個模型。用途不同或需要獨立演進的設計另開資料夾。
- 從使用者指定的識別碼、中文名稱或這次對話已確認的模型定位目標，開工時說明目標路徑。如果「上一個盒子」可能指向兩個設計，先列出候選項讓使用者選。平行對話各自指定目標。
- 新建模型用 `python tools/new_model.py <id> "中文名稱"`。續做時先讀該模型的 `brief.md`、`model.json`、`print-log.md` 和相關版本紀錄。
- 每次建模只寫入目標的 `models/<id>/`。跨模型參考由使用者指定，將必要來源複製到目標的 `references/` 並記錄來源與版本。修改共用設備設定或規則要有針對該項的需求。

## 功能件建模前的需求確認

- 新功能件預設使用本專案的 [grilling 技能](skills/grilling/SKILL.md)。先查現有設定與參考資料，再針對會改變設計的選擇分輪詢問，例如要容納什麼、怎麼取用、承受多少重量，以及怎樣算符合需求。每輪列出當下可決定的問題並附建議；可查到的規格由建模者查證。
- 在 `brief.md` 整理用途、限制及可檢查的驗收條件，讓使用者確認共識後開始建模。小改版沿用已確認的條件，只追問這次變更牽涉的新選擇；描述明確時直接修改並複驗受影響的項目。

## 多 agent 分工與獨立驗收

- 複雜功能件由主 agent 自行決定分工，例如將結構、活動關節與外觀分給不同 agent。分派前以同一份 `brief.md` 和 `model.json` 對齊尺寸、接合位置與須保留的空間，指定各自負責的檔案，由主 agent 整合並匯出。
- 複雜功能件交付前，由另一位未參與該版建模的 agent 獨立回讀本次實際要交付的模型檔，依 `brief.md` 的驗收條件量測。依用途核對外尺寸、零件數、配合間隙、裝入路徑或活動範圍。若發現問題，由建模者修正、重新匯出，再由驗收者複核。
- 在 `release.md` 記下受驗檔名、實測結果與待切片或試印確認的項目。小修改由單一 agent 直接完成，回讀匯出檔並複驗受影響的項目即可。

## 設定怎麼讀

- 設備設定以 `python tools/print_settings.py [<id>]` 查詢，不手動合併。依同名欄位取用，優先順序為 `model.json` 的 `print_overrides` > `config/workshop.local.json` > `config/workshop.json`；`print_overrides` 為空物件表示全部沿用。公開的 `config/workshop.json` 保持通用值，使用者的實際設備只寫入不進版控的 `workshop.local.json`。null 表示待確認。記錄試印時使用當次實際設定。
- 每件作品的設計尺寸集中在 `model.json` 的 `parameters_mm`，欄位名稱描述其意義，例如 `lid_clearance_per_side`。數量、角度等另用明確標示單位的欄位。`model.json` 是本工作室約定：在 `@model` 函式內以腳本位置讀取，例如 `Path(__file__).resolve().parent.parent / "model.json"`，修改後重新建模並量測受影響的特徵。若要用預覽器直接編輯參數，先決定將相關尺寸移至腳本頂層的 `model.param`，每個尺寸只保留一處可編輯來源。
- `brief.md` 記用途、配合物、實測依據、待量尺寸及驗收條件。把暫定值標示為假設；影響裝配且無從推定的尺寸先詢問。改一件模型的間隙，只更新該件設定。

## 檔案放置與交付

- `references/` 放照片、尺寸圖與外來 CAD。`src/` 放可重建的程式。`work/` 放可重建的草稿、暫存預覽、試算輸出。
- 使用 text-to-cad 時，以本次的 `models/<id>/` 為工作目錄；所有相對輸出路徑以此為起點。外來 STEP、掃描網格與由其轉出的 XBF 放在 `references/vendor/`，建模程式以自身位置定位。組裝件的入口為 `src/assembly.py`。
- 每個模型腳本在 `if __name__ == "__main__":` 下呼叫自己的 `@model` 函式。`cad run` 沒有印出 `id:` 行就是沒有建出模型，不可回報為成功。
- 在 `work/` 下新建本次交付的暫存目錄，完成所有匯出和核對後再放入新的版本目錄。CAD 輸出的 STEP、STL、幾何 3MF 和其他另行要求的 CAD 格式放在版本目錄第一層；Bambu Studio 專案專用 `bambu/`。預覽器手動下載的檔案要核對版本再歸檔。
- 正式交付時建立新目錄 `releases/r001/`，依序遞增；已交付版本保留。若目錄已存在，檢查紀錄再選下一版。預覽、局部試片和完整件以檔名區分，例如 `desk-cable-clip_r002_fit-test.step`。
- 每版保存交付的 STEP、預覽圖及從 `templates/release.md` 起草的 `release.md`。同版保留 `source/` 快照，含 src、model.json 與重建用到的輸入，維持其相對路徑；記下建模工具版本、執行方式、實際採用的設備設定或未知欄位。使用者另外需要 STL 時從同一版幾何匯出；有配合的零件匯出 STL 或 3MF 時，依上游 `exports.md` 的 Mesh tolerance 指定 `--tolerance`。
- Bambu Studio 儲存的切片專案放入對應版本的 `bambu/`，檔名帶機型和用途。追加新的切片設定時另取名稱，保留舊檔。
- 交付前以 `cad run <工作室根目錄>/tools/measure_step.py <匯出的 STEP>` 回讀交付檔，比對外尺寸、關鍵配合尺寸與實體數量；它不量的特徵（曲面或斜面的壁厚等，輸出會列明）另寫檢查並註明方法。要列印的零件執行 `python tools/print_settings.py <id>` 印出的 `cad model dfm` 命令，它已依有效設定帶入參數、略過 null 欄位，多種耗材各一行；該模型已有 Bambu Studio 存的 3MF 時改用 `--printer <檔案>`。錯誤先修正，留下的警告與 `NOT CHECKED` 項目寫入 `release.md`。
- 將量測值、dfm 結果及仍待確認的項目寫入 `release.md`。區分幾何檢查、Bambu Studio 切片、實物試印三個進度；依實際完成情形記錄。
- 試印後在 `print-log.md` 追加版本、零件、機型、噴嘴、材料、量測或手感、下一步。試印回饋引起的幾何變更用下一個交付版本。
