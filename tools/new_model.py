"""Create an independent model workspace from the workshop template.

With --from, start from downloaded model files instead: each file is copied to
references/vendor/, its SHA256 and the source details are recorded under
"upstream" in model.json, and remix sections are added to brief.md.
"""

import argparse
from datetime import date
import hashlib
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
SOURCE_SUFFIXES = (".step", ".stp", ".stl", ".3mf")
SOLID_SUFFIXES = (".step", ".stp")
ACCEPTANCE_HEADING = re.compile(r"^## 驗收條件[ \t]*$", re.MULTILINE)


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_sources(parser, args):
    """Reject bad --from options before anything is created."""
    details = (args.source_url, args.source_title, args.author, args.license)
    if not args.sources:
        if any(details):
            parser.error("--source-url, --source-title, --author and --license need --from.")
        return []
    sources = []
    names = {}
    for raw in args.sources:
        path = Path(raw)
        if not path.is_file():
            parser.error(f"Source file not found: {raw}")
        if path.suffix.lower() not in SOURCE_SUFFIXES:
            parser.error(f"Unsupported source file: {raw} (supported: {', '.join(SOURCE_SUFFIXES)})")
        key = path.name.lower()
        if key in names:
            parser.error(f"Two sources have the same file name: {names[key]} and {raw}")
        names[key] = raw
        sources.append(path)
    return sources


def add_remix_sections(brief):
    """Insert the remix headings before the acceptance criteria, or at the end."""
    text = brief.read_text(encoding="utf-8")
    block = (ROOT / "templates" / "remix-brief.md").read_text(encoding="utf-8").strip("\n")
    match = ACCEPTANCE_HEADING.search(text)
    if match:
        before = text[:match.start()].rstrip("\n")
        text = (before + "\n\n" if before else "") + block + "\n\n" + text[match.start():]
    else:
        before = text.rstrip("\n")
        text = (before + "\n\n" if before else "") + block + "\n"
    brief.write_text(text, encoding="utf-8")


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
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("id", help="Lowercase slug, for example desk-cable-clip")
    parser.add_argument("name", help="Display name for this model")
    parser.add_argument("--from", dest="sources", action="append", default=[], metavar="FILE",
                        help="Downloaded model file to start from (.step, .stp, .stl or .3mf); "
                             "repeat for several files")
    parser.add_argument("--source-url", default="", metavar="URL", help="Where the files were downloaded from")
    parser.add_argument("--source-title", default="", metavar="TITLE", help="Title of the original model")
    parser.add_argument("--author", default="", metavar="NAME", help="Author of the original model")
    parser.add_argument("--license", default="", metavar="LICENSE", help="License of the original model, for example CC BY 4.0")
    args = parser.parse_args()
    for field in ("source_url", "source_title", "author", "license"):
        setattr(args, field, getattr(args, field).strip())
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", args.id):
        parser.error("Start with a lowercase letter, then use lowercase letters, numbers "
                     "and single hyphens between words, for example desk-cable-clip.")
    if re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", args.id):
        parser.error("Choose an ID that is valid on Windows.")
    if not args.name.strip():
        parser.error("A display name is required.")
    sources = check_sources(parser, args)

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
        for folder in ("references", "src", "work", "releases"):
            (staged / folder).mkdir()
        copied = []
        if sources:
            vendor = staged / "references" / "vendor"
            vendor.mkdir()
            for source in sources:
                try:
                    shutil.copyfile(source, vendor / source.name)
                    digest = sha256_of(vendor / source.name)
                except OSError as error:
                    parser.error(f"Could not copy {source}: {error}")
                copied.append({"path": f"references/vendor/{source.name}", "sha256": digest, "units": ""})
            data["upstream"] = {
                "url": args.source_url,
                "title": args.source_title,
                "author": args.author,
                "license": args.license,
                "retrieved": date.today().isoformat(),
                # STEP keeps exact solids that can be edited directly; meshes need another route.
                "route": "solid-edit" if all(s.suffix.lower() in SOLID_SUFFIXES for s in sources) else "",
                "files": copied,
            }
            add_remix_sections(staged / "brief.md")
        settings.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.rename(target)
    print(f"Created models/{args.id}")
    for entry in copied:
        print(f"  {entry['path']}  sha256 {entry['sha256']}")


if __name__ == "__main__":
    main()
