# 交付紀錄 r001

| 項目 | 內容 |
| --- | --- |
| 模型 | `desk-cable-clip`（桌邊集線座） |
| 版本 | r001 |
| 日期 | 2026-12-07 |
| 本版變更 | 第一版：60 × 22 × 12 mm 實心長條，三個由上壓入的線座（直徑 5.4 mm、入口縫 4.0 mm、45° 導角），平整底面貼雙面膠 |

## 進度

| 階段 | 狀態 | 說明 |
| --- | --- | --- |
| 幾何檢查 | 完成 | 由匯出的 STEP 回讀量測，見下表；dfm 通過 |
| Bambu Studio 切片 | 未開始 | 尚無 `bambu/` 專案 |
| 實物試印 | 未開始 | 結果記在 `print-log.md` |

## 受驗檔案

| 檔名 | 格式 | 內容（完整件、試配片、預覽） |
| --- | --- | --- |
| `desk-cable-clip_r001.step` | STEP | 完整件，1 個實體 |
| `desk-cable-clip_r001.png` | PNG | 預覽圖（`cad model snapshot --preview`） |

## 量測結果

對照 `brief.md` 的驗收條件，量測受驗檔案本身：`cad run source/src/measure_step.py desk-cable-clip_r001.step`（以 build123d 讀回 STEP）。

| 驗收條件 | 目標值 (mm) | 實測值 (mm) | 結果 |
| --- | --- | --- | --- |
| 外尺寸 X × Y × Z | ≤ 70 × 25 × 20（設計 60 × 22 × 12） | 60.000 × 22.000 × 12.000 | 通過 |
| 線座直徑（三個） | 5.4（`cable_seat_diameter`） | 5.400、5.400、5.400 | 通過，三者相同 |
| 線座中心 X 位置 | 間距 18 | −18.000、0.000、18.000；中心高 Z 5.700 | 通過 |
| 入口縫寬（三個） | 4.0（`entry_gap_width`），且 < 線座直徑 | 4.000、4.000、4.000 | 通過 |
| 入口縫頸部（等寬段） | ≥ 1.5 | Z 7.514 至 10.500，長 2.986 | 通過 |
| 手碰觸的外緣 | 圓角或倒角 | 垂直角 R3、頂面外緣 R1.5、入口 45° 導角、線座兩端 0.5 倒角、底緣 0.4 倒角（依模型與預覽圖核對，非數值量測） | 通過 |

| 實體／零件數 | 預期 | 實測 |
| --- | --- | --- |
| 實體 | 1 | 1 |
| 線座 | 3 | 3 |
| 體積 (mm³) | — | 12 994.8 |

## 可印性檢查

`cad model dfm 0d8bb2f8-666b-5ddb-9c16-575a2c2e4f00 --process printing --technology fdm --nozzle 0.4 --build-volume 256x256x256 --material pla`（另以 `--material petg` 重跑，以及 `cad step dfm desk-cable-clip_r001.step` 對交付檔重跑，結果相同）

| 項目 | 結果 |
| --- | --- |
| 結論 | `OK`（PLA、PETG 皆是），無錯誤、無警告 |
| 摘要 | 12994.8 mm³，1 個實體；45° 以下懸垂 0 mm²；壁厚最小 3、p05 3.33、中位數 12 mm；支撐約 0 mm³ |
| 線座 | 判為水平通孔 5.4 mm，頂部開口（teardrop），不需支撐 |
| 成型範圍 | 放得下 256 × 256 × 256 mm；底面接觸 1249 mm²（佔外框 95%） |
| info | `rules_general`：依通用設計準則判定，非特定機台或代工廠的限制 |
| NOT CHECKED | 無 |
| 未傳的參數 | `--layer-height`：有效設定為 null（待確認），未傳；階梯效應以預設層高估算 |

## 建模與重建

| 項目 | 內容 |
| --- | --- |
| cad 版本 | cad 0.11.22（cadgen 0.11.22、build123d 0.13.0、OCP 8.0.1.1.0、Python 3.12.15，Windows） |
| 執行方式 | 在 `models/desk-cable-clip/` 執行 `cad run src/clip.py`；匯出 `cad model export <id> work/r001/desk-cable-clip_r001.step`、預覽 `cad model snapshot <id> work/r001/desk-cable-clip_r001.png --preview` |
| 文件 ID | `0d8bb2f8-666b-5ddb-9c16-575a2c2e4f00` |
| 原始碼快照 | `source/`（`src/clip.py`、`src/measure_step.py`、`model.json`；無其他輸入） |

## 設備設定

標明每項的來源（`model.json`、`workshop.local.json`、`workshop.json`）；未知者寫「待確認」。

| 項目 | 實際採用 | 來源 |
| --- | --- | --- |
| 機型 | Bambu Lab A1 | `workshop.local.json` |
| 噴嘴 (mm) | 0.4 | `workshop.local.json` |
| 材料 | PLA、PETG（兩種各檢查一次） | `workshop.local.json` |
| 層高 (mm) | 待確認 | `workshop.local.json`（null） |
| 列印範圍 (mm) | 256 × 256 × 256 | `workshop.local.json` |

`model.json` 的 `print_overrides` 為空，全部沿用。

## 驗收者

| 角色 | 誰 |
| --- | --- |
| 建模 | Claude Code（Opus 5.5） |
| 驗收（建模者自驗或獨立 agent） | 建模者自驗（單一零件的簡單件） |

## 待確認

- 入口縫 4.0 mm 是假設值：試印確認 5 mm 線可用手壓入、拉出，壓入後不自行脫出。太緊改 4.3、太鬆改 3.7（下一版）。
- 線座 5.4 mm 對 5 mm 線的間隙（每側 0.2 mm）待試印確認。
- 小於約 4 mm 的線會從入口滑出，本版不處理。
- 層高未設定；切片時在 Bambu Studio 選定後補記。
- 尚未在 Bambu Studio 切片，也未試印。
