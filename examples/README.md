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

## 新作品放在 `models/`

這裡只供參考，不要在 `examples/` 裡做新設計或改版。新模型用 `python tools/new_model.py <id> "名稱"` 建立在 `models/` 下；想以這個範例為起點，請 AI 把需要的檔案複製到新模型的資料夾。
