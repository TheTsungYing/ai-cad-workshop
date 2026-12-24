# 範例

這裡放的是依本工作室規則（`AGENTS.md`）從頭做到交付的完整範例，讓你和 AI 都看得到一個模型做完後長什麼樣子。

## desk-cable-clip（桌邊集線座）

貼在桌面後緣、固定三條充電線的小零件：60 × 22 × 12 mm，三個由上壓入的線座，平整底面貼雙面膠，平放列印不需支撐。

![桌邊集線座 r001 預覽](desk-cable-clip/releases/r001/desk-cable-clip_r001.png)

## 怎麼讀

依建模的順序看：

1. **`brief.md`**：需求共識。用途、配合物、選擇理由、哪些尺寸是待試印確認的假設，以及驗收條件。
2. **`model.json`**：所有設計尺寸集中在 `parameters_mm`，數量在 `counts`。要改尺寸就改這裡。
3. **`src/clip.py`**：建模程式。它以自身位置讀取 `model.json`，所以整個資料夾搬到哪裡都能重建。`src/measure_step.py` 把匯出的 STEP 讀回來量測。
4. **`releases/r001/`**：第一版交付。STEP 檔、預覽圖、`release.md`（從 STEP 實測的尺寸、可印性檢查結果、待確認事項），以及重建這版用的 `source/` 快照。
5. **`print-log.md`**：試印紀錄。這個範例還沒試印，所以是空的。

想自己重建，在 `examples/desk-cable-clip/` 執行（需已完成初始化，並已執行 `cad server start`）：

```powershell
cad run src/clip.py
```

輸出的 `bounds` 應為 `60 × 22 × 12 mm`。

`release.md` 裡寫的路徑是在 `models/desk-cable-clip/` 建模時的原樣，複製到這裡後未改寫。

## 這個範例早於現行的交付項目

`releases/r001/` 是已交付的版本，內容維持交付時的樣子：STEP、預覽圖、`release.md` 與 `source/` 快照。它早於下列交付項目，所以資料夾裡沒有這些檔案，`release.md` 也沒有對應的章節。現在依 `AGENTS.md` 交付新模型時，另外需要：

| 現行交付另外需要 | 怎麼產生 |
| --- | --- |
| 回讀量測改用共用工具 | `cad run ../../tools/measure_step.py <STEP> --output-json work/<暫存目錄>/measurements.json`；範例的 `src/measure_step.py` 是當時模型自帶的腳本，新模型不需要 |
| `print-settings.json`（設備設定紀錄） | `python ../../tools/print_settings.py <id> --measurements work/<暫存目錄>/measurements.json --snapshot work/<暫存目錄>/print-settings.json` |
| 帶入設備設定的可印性檢查 | 執行 `python ../../tools/print_settings.py <id> --step <受驗檔>` 印出的 `cad step dfm` 命令，加 `--json` 存檔後以 `python ../../tools/dfm_summary.py <檔案>` 彙整；材料或層高待確認時先問使用者 |
| `slice-report.json`（背景切片回讀與網格是否封閉） | `python ../../tools/slice_report.py <id> <STEP> --output work/<暫存目錄>/slice` |
| `orientation-report.json`（擺向比較，新功能件第一次建模時） | `python ../../tools/compare_orientations.py <id> <STEP> --output work/<暫存目錄>/orientations` |
| `shape-diff.json`（與前一版的形狀差異，第二版起） | `cad run ../../tools/compare_shapes.py <前一版的交付檔> <本版的受驗檔> --output-json work/<暫存目錄>/shape-diff.json` |
| `source/` 快照內的 `brief.md` | 複製交付當時的 `brief.md` |
| 幾何 3MF 或 STL（使用者需要時） | `cad model export <文件 ID> <檔名>.step <檔名>.geometry.3mf`，與 STEP 出自同一版幾何 |
| `release.md` 的「切片回讀」「列印要求對照」「設備設定」等章節 | 從現行的 `templates/release.md` 起草 |

各步驟的說明見 [設定與交付說明](../docs/setup.md)。這個範例沒有用現行流程重做一版。

## 新作品放在 `models/`

這裡只供參考，不要在 `examples/` 裡做新設計或改版。新模型用 `python tools/new_model.py <id> "名稱"` 建立在 `models/` 下。

### 以範例為起點

先用 `new_model.py` 建立新模型，再把範例的內容搬進去；不要整個資料夾複製過去蓋掉。

| 範例的檔案 | 怎麼處理 |
| --- | --- |
| `src/clip.py` | 複製到新模型的 `src/`，依新設計修改 |
| `src/measure_step.py` | 不複製，改用 `tools/measure_step.py` |
| `model.json` | 不覆蓋新模型的檔案。只把 `parameters_mm`、`counts` 與 `print_requirements` 的內容併入，保留 `new_model.py` 寫入的 `name`、`printer_profile` 與 `print_overrides`；直接覆蓋會弄丟設備綁定 |
| `brief.md` | 當成寫法的參考，在新模型的 `brief.md` 依新需求重寫用途、配合物與驗收條件 |
| `print-log.md`、`releases/` | 不複製。新模型的版本從 `r001` 重新開始 |

綁定不小心弄丟時，用 `python tools/printers.py use <id> <設備名稱>` 重新指定。
