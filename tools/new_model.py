"""Create an independent model workspace from the workshop template."""

import argparse
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import time
if __package__:
    from . import printers
else:
    import printers


ROOT = Path(__file__).resolve().parents[1]
STALE_STAGING_SECONDS = 10 * 60


def remove_stale_staging(models):
    """Remove .new-* folders left by an interrupted run; recent ones may belong to a running one."""
    cutoff = time.time() - STALE_STAGING_SECONDS
    for folder in models.glob(".new-*"):
        try:
            if folder.is_dir() and folder.stat().st_mtime < cutoff:
                shutil.rmtree(folder)
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id", help="Lowercase slug, for example desk-cable-clip")
    parser.add_argument("name", help="Display name for this model")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", args.id):
        parser.error("Start with a lowercase letter, then use lowercase letters, numbers "
                     "and single hyphens between words, for example desk-cable-clip.")
    if re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", args.id):
        parser.error("Choose an ID that is valid on Windows.")
    if not args.name.strip():
        parser.error("A display name is required.")

    models = ROOT / "models"
    models.mkdir(exist_ok=True)
    remove_stale_staging(models)
    target = models / args.id
    if target.exists():
        parser.error(f"Model already exists: {target}")
    with TemporaryDirectory(dir=models, prefix=".new-") as tmp:
        staged = Path(tmp) / args.id
        shutil.copytree(ROOT / "templates" / "model", staged)
        settings = staged / "model.json"
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["name"] = args.name.strip()
        try:
            local = printers.local_settings(ROOT / "config")
            name = local.get("default_printer")
            if name:
                printers.get_profile(local, name)
                data["printer_profile"] = name
            elif (local.get("print_defaults") or {}).get("printer"):
                # Preserve the original machine even if the workshop later adopts named devices.
                data["print_overrides"].update({k: v for k, v in local["print_defaults"].items() if v is not None})
        except printers.SettingsError as error:
            parser.error(str(error))
        settings.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for folder in ("references", "src", "work", "releases"):
            (staged / folder).mkdir()
        staged.rename(target)
    print(f"Created models/{args.id}")


if __name__ == "__main__":
    main()
