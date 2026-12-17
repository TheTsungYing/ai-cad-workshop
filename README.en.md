<div align="center">

[繁體中文](README.md) · **English**

# AI CAD Workshop

Describe a part in Chinese, get a measured STEP file.

<sub>A Traditional Chinese workshop template for Claude Code and Codex that turns plain-language requests into measured, 3D-printable STEP files, built on <a href="https://github.com/earthtojake/text-to-cad">text-to-cad</a>.</sub>

[![check](https://github.com/TheTsungYing/ai-cad-workshop/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/TheTsungYing/ai-cad-workshop/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Windows 11: used hands-on](https://img.shields.io/badge/Windows_11-used_hands--on-0078D4)](docs/setup.md#參考版本)
[![Automated tests: Windows, macOS, Linux](https://img.shields.io/badge/automated_tests-Windows_%7C_macOS_%7C_Linux-2088FF)](docs/setup.md#參考版本)
[![built on text-to-cad](https://img.shields.io/badge/built_on-text--to--cad-555)](https://github.com/earthtojake/text-to-cad)

<img src="docs/images/hero-desk-cable-clip.jpg" width="800" alt="A blue desk cable clip on a light gray desk, with a white, a dark gray and a light brown cable pressed into its three cable seats">

<sub>Example design “desk cable clip”, an illustrative render: 60 × 22 × 12 mm, with three cable seats that the cables press into from above. <a href="examples/desk-cable-clip/">See its full record from request to delivery</a> (in Chinese).</sub>

</div>

This is a workshop template for Claude Code or Codex. The AI first asks what the part is for and how big it must be, then models it, measures it, and hands you a STEP file and preview images that you can slice in Bambu Studio. You do not need to know CAD or programming.

## Language

The workshop works in Traditional Chinese. Its rules (`AGENTS.md`), its templates and the documents it writes for each design (`brief.md`, `release.md`, `print-log.md`) are all in Traditional Chinese. Conversations in English have not been tested. This page is an entry point for English readers; it does not mean the workshop supports English.

Setup starts when you say 「幫我初始化建模工作室」 (“Help me initialize the modeling workshop”) to the AI. [Getting started](#getting-started) has the steps.

Would you use this workshop in English? Say so in [GitHub Discussions](https://github.com/TheTsungYing/ai-cad-workshop/discussions). The interest shown there helps decide whether English support is added.

## How it works

<table>
<tr>
<th width="33%">1. Describe what you need</th>
<th width="33%">2. The AI asks, models and measures</th>
<th width="33%">3. Get the STEP file and previews</th>
</tr>
<tr>
<td><img src="docs/images/step1-conversation.png" width="100%" alt="Illustration of a conversation in Chinese: the user asks the AI for a part that holds three charging cables, and the AI first asks about the cable diameter and how the part is fixed in place"></td>
<td><img src="docs/images/step2-preview.png" width="100%" alt="Illustration: a 3D preview of the cable clip, labeled with its outer dimensions and the diameter of each cable seat"></td>
<td><img src="docs/images/step3-release.png" width="100%" alt="The release folder releases/r001 with the STEP file, release.md and the source snapshot, next to the dimensions measured from the STEP file"></td>
</tr>
<tr>
<td>Describe the part in Chinese. A full specification is not needed.</td>
<td>The AI asks a few rounds of questions that change the design, models it after you confirm, and links a preview you can rotate. The link opens only on the computer running the AI tool; when you are elsewhere or it does not open, the AI sends preview images instead.</td>
<td>Measurements are read back from the exported STEP file and saved in a release folder with the previews and notes.</td>
</tr>
</table>

<sub>Illustrations. The images show the Chinese interface and documents.</sub>

## How it differs from text-to-cad alone

[text-to-cad](https://github.com/earthtojake/text-to-cad) does the modeling. This workshop is a Traditional Chinese workflow built on top of it, and you use the two together. Everything text-to-cad does still works with the workshop added; the right column lists what the workshop adds.

| | text-to-cad alone | With this workshop |
| --- | --- | --- |
| Requirements | You describe a part; the AI writes a build123d script and builds the model | Rules in Traditional Chinese. For a functional part, a requirements interview (`skills/grilling/`) settles its purpose and limits first, and the result becomes a `brief.md` with acceptance criteria for you to confirm |
| Modeling and preview | Parts and assemblies, rotated and inspected in the live viewer | One folder per design, `models/<id>/`, with the design dimensions kept together in `model.json` |
| Changing a downloaded model | Reads a STEP file and changes it. An STL gives dimensions only and cannot be changed directly | Records the source, author, license and the SHA256 of the original file. The original is measured before any change, and the delivered file is compared with it to show what changed and what did not (`tools/compare_measurements.py`); where the shape itself changed is compared with `tools/compare_shapes.py`. A Bambu Studio project 3MF, as MakerWorld serves, is taken apart into one STL per object (`tools/unpack_3mf.py`), and the designer and license stored in it are recorded. A mesh is measured (`tools/measure_mesh.py`) and changed with a Blender script (see [the setup guide](docs/setup.md#改造既有模型), in Chinese) |
| Export and delivery | Exports STEP, STL, 3MF and GLB | Each release goes into `releases/rNNN/` with a `source/` snapshot for rebuilding, and earlier releases are kept. Dimensions are read back from the delivered STEP file (`tools/measure_step.py`). When a delivered part is changed, the shapes of the two releases are compared and the regions that changed are listed with how far each moved, so “nothing else changed” rests on a result (`tools/compare_shapes.py`, see [the setup guide](docs/setup.md#前後版形狀比對), in Chinese). A release that later turns out to be unusable is marked as withdrawn instead of being deleted, and the slicing and settings tools then stop picking up its saved slicer project by themselves. Checks made after delivery, such as a strength estimate, are filed under that release without changing what was delivered (`tools/releases.py`, see [the setup guide](docs/setup.md#作廢已交付的版本), in Chinese). When you ask whether a part is strong enough, a first-pass stress estimate is run for the loads you describe, with the source of each material value, the layer-direction assumption and the limits written down (`tools/strength_check.py`, see [the setup guide](docs/setup.md#強度估算), in Chinese) |
| Printability | Manufacturability checks, including 3D printing | Remembers your printers, nozzles and materials (`tools/printers.py`), uses them in the checks, and checks the build volume (`tools/print_settings.py`). Before a release, the part's mesh is checked for holes, which a valid solid that slices without complaint can still have. Bambu Studio then slices the part in the background with no window, and the result is read back: whether it needs supports, how much filament it uses and the estimated time. The result is compared with the print requirements agreed before modeling, such as printing without supports (`tools/slice_report.py`, see [the setup guide](docs/setup.md#背景切片), in Chinese). For a new functional part, several print orientations are sliced and compared by supports, filament and time, with a recommendation (`tools/compare_orientations.py`) |
| Printing | The `print3d` skill slices with OrcaSlicer and sends the job to Bambu Connect or Bambu Studio | Test-print results are recorded in `print-log.md` and guide the next release |

text-to-cad also does Blender renders, engineering drawings, stress checks, circuit boards and more; see its [project page](https://github.com/earthtojake/text-to-cad).

## Getting started

1. **Get this folder** in one of two ways (to update later, see [Updating the workshop](#updating-the-workshop)):
   - **Without Git (recommended)**: on the GitHub page, click **Code › Download ZIP** and extract it where you want it. The extracted folder is named `ai-cad-workshop-main`; you can rename it to `ai-cad-workshop`. Opening it should show `AGENTS.md` directly; if it holds another folder of the same name, use the inner one.
   - **With Git**: download it with the command below. Running `git pull` later updates it.

     ```powershell
     git clone https://github.com/TheTsungYing/ai-cad-workshop.git
     ```

2. **Open** the `ai-cad-workshop` folder in Claude Code or Codex.
3. **Say 「幫我初始化建模工作室」** (“Help me initialize the modeling workshop”). The AI checks your computer, lists the missing tools (and asks before installing each one), records your printer, and finally builds a test plate and measures it to confirm the setup.

You need:

- **Claude Code or Codex**, installed and signed in. Each requires an account plan that includes the tool. For which plans include it and their usage limits, see the official pages: [Claude plans](https://claude.com/pricing), [Using Codex with your ChatGPT plan](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)
- **A Windows, macOS or Linux computer**: Windows 11 has been used hands-on. macOS (Apple silicon) and Linux (Ubuntu) pass the automated tests (modeling, STEP read-back and the printability check) but have not been used hands-on yet. Details in [reference versions](docs/setup.md#參考版本) (in Chinese).
- **About 750 MB of downloads**: text-to-cad is installed during setup, and the CAD kernel is downloaded when you build your first model.
- Optional: [Blender](https://www.blender.org/download/) (for organic shapes) and [Bambu Studio](https://bambulab.com/en/download/studio) (for slicing).

> [!NOTE]
> **Windows:** run the text-to-cad install command in a **regular PowerShell window**, not in the terminal inside the Claude desktop app. Otherwise the installed files may stay in the app's own folder, where other programs cannot find them. When this happens, the AI gives you the command to paste. macOS and Linux do not have this limitation: run it in a terminal. The commands for each system are in the [setup guide](docs/setup.md#3-安裝-text-to-cad缺少時) (in Chinese).

> [!WARNING]
> If Windows 11 reports that a DLL of the CAD kernel was blocked, first check the cause as the [setup guide](docs/setup.md#3-安裝-text-to-cad缺少時) describes. The Smart App Control options available depend on the device and its Windows updates. [Microsoft FAQ](https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)

The full steps the AI follows, and the modeling commands, are in **[docs/setup.md](docs/setup.md)** (in Chinese); you can also follow them yourself.

> [!IMPORTANT]
> Your designs live in `models/`. This folder is ignored by the project's Git, so updating the workshop does not overwrite it, but it also has **no version history or backup**. Keep your own copy: for example, ask the AI to make `models/` a private Git repository of your own and commit each release, and copy the folder to cloud storage or an external drive from time to time.

A complete example from request to delivery: **[examples/desk-cable-clip/](examples/desk-cable-clip/)** (see [examples/README.md](examples/README.md); in Chinese).

## Updating the workshop

An update replaces only the workshop's own files: rules, tools, setting defaults, templates, examples and documentation. Your designs (`models/`) and printer settings (`config/workshop.local.json`) are not in the project's Git. Keep them as follows, depending on how you got the workshop:

- **With `git clone`**: run the command below in the workshop folder. `models/` and `config/workshop.local.json` are not affected. If you changed the workshop's own files (for example `AGENTS.md`), Git may ask you to resolve conflicts first; the AI can help.

  ```powershell
  git pull
  ```

- **With the ZIP**:
  1. Download the new ZIP and extract it to a separate folder. Keep the old folder for now.
  2. Copy the whole `models/` folder and `config/workshop.local.json` (present only if you recorded a printer) from the old folder to the same places in the new one. If you changed the workshop's own files (for example `AGENTS.md`), carry those changes over yourself.
  3. Open the AI tool in the new folder and check that your designs and printers are there (for example, ask the AI to run `python tools/printers.py list`). Only then deal with the old folder.

After updating, `python tools/check_setup.py --smoke` confirms that modeling and STEP read-back still work. Updating the workshop does not update text-to-cad; its version check is in the [setup guide](docs/setup.md#2-檢查工具) (in Chinese). When text-to-cad has a new version, or its last automatic update failed, `check_setup.py` shows it and the AI tells you; whether to update is your decision. Note that text-to-cad by default updates itself when its server starts, which the workshop does not block; `cad update auto off` turns that off.

## Credits and license

- Modeling uses [text-to-cad](https://github.com/earthtojake/text-to-cad) (the `cad` command line and the AI tool plugin).
- The requirements interview skill `skills/grilling/SKILL.md` comes from Matt Pocock's [mattpocock/skills](https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md) under the MIT license ([included license](skills/grilling/LICENSE)). Claude Code and Codex do not load this folder automatically; the workshop rules point to the file when a new functional part starts, and both tools read it from there.
- This workshop template is released under the MIT license; see [LICENSE](LICENSE).
