# 3D 列印工作室規則

使用者說「幫我初始化建模工作室」時，依 [docs/setup.md](docs/setup.md) 執行首次初始化。先回報本機工具和缺項，取得同意後才安裝或更新軟體。先查已記住的設備。首次只問機型，可跳過；依型號表帶入成型尺寸與原廠噴嘴，已知的實裝噴嘴、材料用 `tools/printers.py` 記在 `config/workshop.local.json`。第一次使用以測試件的 STEP 回讀結果驗收。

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
- 新功能件的需求確認固定包含一題：這個零件能不能接受支撐。連同建議一起問，例如外觀面朝上、手拆不到的內部就建議不用。答案記入 `model.json` 的 `print_requirements.supports`（`"none"` 或 `"allowed"`）。擺向由建模者提議，在 `brief.md` 的「列印方式」說明理由，使用者不同意再改；提議的依據見下一條。列印時間與用料的上限等使用者提到才記入 `max_time_min`、`max_filament_g`。小改版沿用已確認的列印要求；沒有經過需求確認的小東西不設定，切片時只列數字。
- 新功能件第一次建好模型後，在模型資料夾執行 `python ../../tools/compare_orientations.py <id> <STEP> --output work/<暫存目錄>/orientations`，每個列印件各一次。它把零件轉成幾種候選擺法實際切片，列出各自的支撐、用料與時間並給建議。把表格、建議與理由告訴使用者，擺法用白話描述（例如底面朝下、側躺）。強度（層紋方向、卡扣與懸臂的受力）和外觀（哪一面朝上、支撐痕跡留在哪）工具量不到，由建模者補上文字提醒。目前的擺法已是建議時說一句結論並附表格即可；工具建議換擺法時由使用者選定。切片結果不符列印要求（結束碼 4）時，回報前也執行一次，把「改擺向」的實際數字一起給使用者。結束碼 5 表示零件轉成網格後不封閉，比較結果只供參考，先修正幾何再比。小改版不比，使用者問到時再比。
- 使用者選了不同的擺法時，在模型腳本以工具給的 `bd.Rot(...)` 轉向，重新匯出、回讀量測並切片；更新 `brief.md` 的「列印方式」、`model.json` 的 `print_requirements.orientation`，以及驗收條件中依座標軸寫的尺寸。該版有做擺向比較時，`orientation-report.json` 隨版保存，各候選的網格與切片檔留在 `work/`。
- 改造既有模型時從原件問起，例如原件印過沒有、哪裡不合用、哪些接合面不能變。

## 改造既有模型

- 使用者拿下載的模型要求修改時，先看原頁面有沒有 STEP 等實體格式。下載由使用者進行，或取得同意後進行。依來源格式與變更內容選一條路線，開工時說明路線與理由：
  - 實體修改：有 STEP。用 `cad step export` 轉成 XBF，以 `xbf.read` 讀入後加料或減料，之後照一般流程交付 STEP。
  - 量測重建：只有網格，受影響的零件幾何單純。以 `stl.read` 與原頁面資料取得尺寸，把該零件重畫成參數化模型。重畫件要對照原網格的外尺寸與體積，以及它與沿用件的接合尺寸。
  - 網格編修：只有網格且無法重畫。在 Blender 以存入 `src/` 的腳本編修，交付 STL 或 3MF。開工前說明這條路線量不到孔徑、槽寬與壁厚，這些要靠切片器與試印確認。
- 新建改造模型用 `python tools/new_model.py <id> "中文名稱" --from <原檔>`，可重複 `--from`，並以 `--source-url`、`--source-title`、`--author`、`--license` 帶入已知的來源資料。它把原檔原樣複製到 `references/vendor/`，在 `model.json` 的 `upstream` 記下 SHA256 與取得日期，並在 `brief.md` 加入改造用的段落。原檔是 3MF 時，它也會帶入檔案內的標題、作者與授權。模型已存在時手動放入原檔並補上 `upstream`。轉出的 XBF 放在原檔旁邊。
- 補齊 `upstream` 的網址、標題、作者、授權、採用路線與每個原檔的單位，查不到的欄位標為待確認。MakerWorld 的 3MF 不含頁面網址，向使用者要。授權條款只記錄並提醒，例如禁止改作或禁止商用，是否繼續由使用者決定。
- 原檔是 Bambu Studio 專案 3MF（MakerWorld 的主要格式）時，先用 `python tools/unpack_3mf.py <3MF>` 列出它含的物件、零件類型與盤面位置，再給輸出資料夾把各物件拆成 STL，放在 `references/vendor/<檔名>-parts/`。預設寫出物件自己的座標，要列印時的擺向用 `--frame plate`。含負零件的物件預設不寫出，先向使用者說明再決定。拆出的 STL 是衍生檔，`upstream.files` 記的仍是原 3MF。
- 3MF 帶著作者的切片設定。用 `python tools/print_settings.py <id> --printer references/vendor/<檔>.3mf` 讀出作者設定的機型、噴嘴與可用範圍，與使用者的設備不同時說明差異。
- 動工前先檢查原檔並回報：單位、外尺寸、零件或殼數、實體是否有效或網格是否封閉、原點與擺向。STL 不帶單位，尺寸不合理時先確認單位。
- 修改前量測原件作為基線，存入 `work/baseline/`。STEP 用 `tools/measure_step.py --output-json`。STL 用 `python tools/measure_mesh.py <STL> --output-json`，它回報外尺寸、體積、殼數與是否封閉；另保存 `cad stl dfm` 的結果。3MF 先以 `unpack_3mf.py` 拆成各物件的 STL。
- 下載的網格常由好幾塊互相接觸的殼組成，原件本身也可能有破洞或可印性錯誤。`measure_mesh.py` 的 open edges 才是破洞，被兩個以上三角形共用的邊只是殼互相接觸。原件既有的問題記入基線並告知使用者，交付時和這次修改造成的差異分開列。
- 網格編修的腳本以 `blender --background --factory-startup --python-exit-code 1 --python src/<腳本>.py -- <來源> <輸出>` 執行，從 `model.json` 讀取尺寸。少了 `--python-exit-code 1`，腳本出錯時 Blender 仍以成功結束。圓孔的切刀是多邊形，邊數要足夠，並把半徑除以 `cos(π/邊數)`，孔才不會小於目標直徑。
- 在 `brief.md` 的「來源與授權」「原件基線」「保持不變的特徵」「這次的變更」寫下對應內容，手動加入原檔的模型自行增列這四節。`parameters_mm` 只放這次變更的尺寸，原件的尺寸屬於基線。
- 驗收時以 `python tools/compare_measurements.py <基線 JSON> <本版 JSON>` 比對交付檔的回讀結果與基線：每一項差異都要對應「這次的變更」，「保持不變的特徵」不在差異之列。它只列出差異，是否符合預期依 `brief.md` 判斷。差異與來源寫入 `release.md`。
- 兩份量測有任一份來自網格時，比對只涵蓋外尺寸、體積、殼數與是否封閉。網格編修的交付檔另以 `measure_mesh.py` 確認仍然封閉、殼數不變，以 `cad stl dfm` 檢查可印性，並在 `release.md` 列明網格無法判定的項目。
- `source/` 快照含原檔。使用者要對外分享該版時，提醒依原作授權處理。

## 多 agent 分工與獨立驗收

- 複雜功能件由主 agent 自行決定分工，例如將結構、活動關節與外觀分給不同 agent。分派前以同一份 `brief.md` 和 `model.json` 對齊尺寸、接合位置與須保留的空間，指定各自負責的檔案，由主 agent 整合並匯出。
- 複雜功能件交付前，由另一位未參與該版建模的 agent 獨立回讀本次實際要交付的模型檔，依 `brief.md` 的驗收條件量測。依用途核對外尺寸、零件數、配合間隙、裝入路徑或活動範圍。若發現問題，由建模者修正、重新匯出，再由驗收者複核。
- 在 `release.md` 記下受驗檔名、實測結果與待切片或試印確認的項目。小修改由單一 agent 直接完成，回讀匯出檔並複驗受影響的項目即可。

## 設定怎麼讀

- 設備設定以 `python tools/print_settings.py [<id>]` 查詢。模型的 `print_overrides` 優先於綁定設備、原廠規格與通用設定。具名設備保存在不進版控的 `config/workshop.local.json`。新模型綁定當時的預設機，舊模型未綁定時沿用舊設定。單件換機用 `printers.py use`，更換預設機用 `printers.py default`。表外機型先查原廠，只在資料不足影響設計時補問。
- 設計前用 `print_settings.py <id> --size X Y Z` 核對需求。交付前用 `--measurements` 讀取預定方向 STEP 的回讀 JSON，整件印查整件，分件印依各列印件核對。超限時回報方向及差值，由使用者決定改擺、拆件或改尺寸。尺寸正常時簡短回報，材料提醒附原廠依據，卡扣手感待試印。
- 沒有明確設定層高時，`print_settings.py` 的 dfm 命令帶入這次切片會用的層高並標明來源，依序取模型的 `slicer_overrides.layer_height`、設定的 `layer_height_mm`、這次採用的 Bambu Studio 專案檔、切片設定的列印設定檔。都讀不到時維持待確認並說明原因。
- 核對切片專案與機器的差異後再採計 DFM。用 `--snapshot` 在 `work/` 產生設備紀錄，隨新版本保存。重印用 `--compare` 和當版紀錄比對。操作範例見 [設定與交付說明](docs/setup.md)。
- 切片設定（機型、列印與耗材的設定檔）以 `python tools/slicer_presets.py show [<id>]` 查詢。第一次切片時從 Bambu Studio 目前的選擇記入 `config/workshop.local.json`，之後以工作室紀錄為準。Bambu Studio 的選擇與紀錄不同時說明差異，使用者確認後用 `remember` 更新；某種材料要用特定耗材設定檔時用 `set-filament`。單一模型的切片設定記在該模型 `model.json` 的 `slicer_overrides`，鍵名用 Bambu Studio 的設定名稱，例如 `{"sparse_infill_density": "30%"}`。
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
- 要列印的零件在交付前於模型資料夾執行 `python ../../tools/slice_report.py <id> <受驗檔>... --output work/<暫存目錄>/slice`。每個列印件一個檔案，座標軸為預定列印方向。它先檢查轉成網格後是否封閉（切片用的那一份；輸入是 STEP 時另以 0.01 mm 轉一份），沒有安裝 Bambu Studio 時也檢查。再以 Bambu Studio 在背景切片並回讀：需不需要支撐、支撐約略用料、總用料、預估時間、切片器警告與實際採用的設定。該模型有 Bambu Studio 專案檔時用專案的設定，否則用工作室記的切片設定。使用者指定材料時先寫入該模型的 `print_overrides.filament` 再切；沒有指定時在回覆說明這次以哪種材料計算。建模中途使用者問到支撐、時間或用料時也可執行。
- 切片結果寫入 `release.md`，`slice-report.json` 隨版保存。切出的 `_slice-check.gcode.3mf` 只供檢查，留在 `work/`；要列印的專案仍由使用者在 Bambu Studio 確認擺盤與支撐後另存。結束碼 5 表示有零件的網格不封閉（有破邊），它優先於其他結束碼：實體有效、切片也通過的零件仍可能如此，通常是零厚度的薄邊或相切的面。依回報的破邊位置修正幾何、重新匯出並重跑，封閉後才交付；改造路線中原件既有的破洞依「改造既有模型」記入基線，由使用者決定。結束碼 3（未安裝 Bambu Studio 或無法決定設定）與 1（切片失敗或設定未套用）都照常交付，切片進度維持待確認並寫明原因，`untrusted` 的數字不採計。切片器異常結束時工具已自動重試一次；切片器自己回報的錯誤碼不重試，重跑也不會好。回報「無法清除上一次的輸出」時，關閉占用該資料夾的程式後重跑，或換一個 `--output`。工具會對照 `model.json` 的 `print_requirements`：結束碼 4 表示切片完成但不符列印要求。這時先回報哪一項不符與實測值，並附改法（修改形狀、改擺向，或放寬要求、接受支撐），由使用者決定；放寬時更新 `print_requirements` 與 `brief.md` 的「列印方式」再切一次。沒有設定的項目只列數字。
- 將量測值、dfm 結果、切片回讀及仍待確認的項目寫入 `release.md`。區分幾何檢查、Bambu Studio 切片、實物試印三個進度；依實際完成情形記錄。背景切片完成而使用者尚未在 Bambu Studio 確認時，切片進度寫「背景切片完成，畫面待確認」。
- 試印後在 `print-log.md` 追加版本、零件、機型、噴嘴、材料、量測或手感、下一步。試印回饋引起的幾何變更用下一個交付版本。
