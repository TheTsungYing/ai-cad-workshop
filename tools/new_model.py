"""Create an independent model workspace from the workshop template."""

import argparse
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id", help="Lowercase slug, for example desk-cable-clip")
    parser.add_argument("name", help="Display name for this model")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", args.id):
        parser.error("Use lowercase letters, numbers and hyphen-separated words.")
    if re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", args.id):
        parser.error("Choose an ID that is valid on Windows.")
    if not args.name.strip():
        parser.error("A display name is required.")

    models = ROOT / "models"
    models.mkdir(exist_ok=True)
    target = models / args.id
    if target.exists():
        parser.error(f"Model already exists: {target}")
    with TemporaryDirectory(dir=models, prefix=".new-") as tmp:
        staged = Path(tmp) / args.id
        shutil.copytree(ROOT / "templates" / "model", staged)
        settings = staged / "model.json"
        data = json.loads(settings.read_text(encoding="utf-8"))
        data["name"] = args.name.strip()
        settings.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for folder in ("references", "src", "work", "releases"):
            (staged / folder).mkdir()
        staged.rename(target)
    print(f"Created models/{args.id}")


if __name__ == "__main__":
    main()
