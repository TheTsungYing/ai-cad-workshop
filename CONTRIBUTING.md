# 參與貢獻

感謝你協助改善 AI CAD Workshop。這份說明涵蓋回報問題、修改後的測試，以及提交時的約定。

## 回報問題

怎麼使用的疑問、想法討論或作品分享，請到 [Discussions](https://github.com/TheTsungYing/ai-cad-workshop/discussions)。確定是錯誤時，到 [Issues](https://github.com/TheTsungYing/ai-cad-workshop/issues/new/choose) 選「問題回報」，表單會請你提供：

- 作業系統與版本，使用的 AI 工具（Claude Code 或 Codex）與版本
- 在工作室資料夾執行 `python tools/check_setup.py` 的完整輸出，以及 `cad --version`
- 印表機型號、噴嘴與材料（問題與列印或可印性檢查有關時）
- 你對 AI 說了什麼、實際發生什麼、原本預期什麼；錯誤訊息請完整貼上
- 選填：模型識別碼與相關檔案，例如 `brief.md`、`model.json`、`src/`、`release.md` 或量測輸出

附上檔案或截圖前，先確認內容可以公開，包括其中的路徑與使用者名稱。

`cad` 命令、預覽器、外掛程式安裝或上游技能本身的問題，請回報到 [text-to-cad](https://github.com/earthtojake/text-to-cad/issues)（上游以英文溝通）。想要新功能時選「功能建議」。

## 修改與測試

需要 Python 3.10 以上。在工作室根目錄執行：

```powershell
python -m unittest discover -s tests -v
```

測試只用 Python 標準函式庫。需要 text-to-cad 的測試在找不到 `cad` 或 cad 服務沒有執行時會自動略過；要完整跑過，先依 [docs/setup.md](docs/setup.md) 完成初始化，再執行 `cad server start`。

### CI 檢查什麼

[`.github/workflows/check.yml`](.github/workflows/check.yml) 在推送到 `main`、對 `main` 開 pull request、每週一定時與手動觸發時執行兩個工作：

- **fast**（Ubuntu、macOS 與 Windows，Python 3.10）：單元測試、以 `py_compile` 檢查 `tools/*.py`、確認 `config/*.json` 與 `templates/model/model.json` 都能解析。
- **cad**（Windows、macOS 與 Ubuntu；macOS 為 Apple 晶片）：從 PyPI 安裝最新版 cad，執行 `cad doctor` 與測試件驗收（`python tools/check_setup.py --smoke`），重建範例 `examples/desk-cable-clip/` 並匯出 STEP，在 cad 服務執行中跑完整測試，最後做 FDM 可印性檢查（0.4 mm 噴嘴）。Ubuntu 上先安裝 CAD 核心需要的 `libgl1`。三個系統都要通過。每週的定時執行用來及早發現上游 cad 新版造成的相容問題。

## 檔案在哪裡

| 內容 | 位置 |
| --- | --- |
| AI 工作規則 | `AGENTS.md`（Claude Code 透過 `CLAUDE.md` 引入） |
| 初始化步驟與建模命令 | `docs/setup.md` |
| 工具程式 | `tools/` |
| 新模型與版本說明的範本 | `templates/` |
| 做完一版的完整範例 | `examples/` |
| 設備預設與印表機型號表 | `config/` |
| 需求訪談技能（來自 mattpocock/skills，MIT 授權） | `skills/grilling/` |
| 測試 | `tests/` |

修改 `AGENTS.md` 會直接改變 AI 的行為。請在 pull request 說明要解決的情境，並一併檢查 `docs/setup.md` 與 `README.md` 的描述是否仍然一致。

## 提交

- Commit 訊息使用英文的 Conventional Commits 格式 `type(scope): summary`，例如 `fix(tools): report STEP holes per solid in assemblies`、`docs(readme): ...`、`ci: ...`。常用的 type 有 `feat`、`fix`、`docs`、`ci`、`chore`。
- 中文內容使用台灣用語，例如「程式碼」、「檔案」、「設定」。
- 一個 pull request 處理一件事，並說明你如何驗證。

## 不要提交個人設計

`models/` 與 `config/workshop.local.json` 被 Git 忽略，裡面是每個人自己的設計與設備設定。不要用 `git add -f` 加入，也不要把其中的檔案複製到其他位置提交。想新增公開範例時，先開 issue 討論；範例放在 `examples/`，比照 [examples/README.md](examples/README.md) 附上從需求到交付的完整紀錄。

## 授權

你提交的內容以本專案的 [MIT 授權](LICENSE) 釋出。
