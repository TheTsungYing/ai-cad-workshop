"""Create an independent model workspace from the workshop template.

With --from, start from downloaded model files instead: each file is copied to
references/vendor/, its SHA256 and the source details are recorded under
"upstream" in model.json, and remix sections are added to brief.md. For .3mf
files (such as MakerWorld downloads) the title, designer, license, origin URL
and design ID stored in the file fill the details not given on the command line.
"""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
if __package__:
    from . import printers
else:
    import printers


ROOT = Path(__file__).resolve().parents[1]
STALE_STAGING_SECONDS = 10 * 60
SOURCE_SUFFIXES = (".step", ".stp", ".stl", ".3mf")
SOLID_SUFFIXES = (".step", ".stp")
ACCEPTANCE_HEADING = re.compile(r"^## 驗收條件[ \t]*$", re.MULTILINE)
MODEL_ENTRY = "3D/3dmodel.model"
MODEL_ENTRY_LIMIT = 50 * 1024 * 1024
CORE_NAMESPACE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
# upstream key -> 3MF metadata name, in the order the details are reported.
METADATA_FIELDS = (("title", "Title"), ("author", "Designer"), ("license", "License"),
                   ("url", "Origin"), ("design_model_id", "DesignModelId"))
UNREADABLE_3MF = (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, OSError, EOFError,
                  RuntimeError, NotImplementedError, ValueError, zlib.error, ET.ParseError)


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


def read_3mf_details(path):
    """Return {upstream key: value} from a 3MF's model metadata, or None if it cannot be read.

    Only the model entry is read, in memory; the archive is never extracted.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(MODEL_ENTRY)
            if info.file_size > MODEL_ENTRY_LIMIT:
                return None
            with archive.open(info) as entry:
                content = entry.read(MODEL_ENTRY_LIMIT + 1)
        if len(content) > MODEL_ENTRY_LIMIT:
            return None
        root = ET.fromstring(content)
    except UNREADABLE_3MF:
        return None
    if root.tag != CORE_NAMESPACE + "model":
        return None
    found = {}
    for element in root.findall(CORE_NAMESPACE + "metadata"):
        found.setdefault(element.get("name"), (element.text or "").strip())
    details = {}
    for key, name in METADATA_FIELDS:
        value = found.get(name, "")
        if key == "url" and not value.lower().startswith(("http://", "https://")):
            value = ""
        if value:
            details[key] = value
    return details


def details_from_3mf(sources, given):
    """Agree the 3MF details per field; fields in `given` (from the command line) are skipped.

    Returns (values, notes) where values maps key -> (value, file names) and notes are
    the lines about unreadable files and disagreeing fields.
    """
    readable = []
    notes = []
    for source in sources:
        if source.suffix.lower() != ".3mf":
            continue
        details = read_3mf_details(source)
        if details is None:
            notes.append(f"{source.name}: source details could not be read")
        else:
            readable.append((source.name, details))
    values = {}
    for key, _ in METADATA_FIELDS:
        if given.get(key):
            continue
        found = [(name, details[key]) for name, details in readable if key in details]
        if not found:
            continue
        if len({value for _, value in found}) == 1:
            values[key] = (found[0][1], [name for name, _ in found])
        else:
            notes.append(f"{key} differs between the 3MF files; left empty")
    return values, notes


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
                             "repeat for several files. A .3mf's own title, designer, license "
                             "and origin URL fill the source details not given below")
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
        filled, notes = {}, []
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
            given = {"url": args.source_url, "title": args.source_title,
                     "author": args.author, "license": args.license}
            filled, notes = details_from_3mf(sources, given)
            upstream = {key: filled[key][0] if key in filled else value for key, value in given.items()}
            if "design_model_id" in filled:
                upstream["design_model_id"] = filled["design_model_id"][0]
            data["upstream"] = {
                **upstream,
                "retrieved": date.today().isoformat(),
                # STEP keeps exact solids that can be edited directly; meshes need another route.
                "route": "solid-edit" if all(s.suffix.lower() in SOLID_SUFFIXES for s in sources) else "",
                "files": copied,
            }
            add_remix_sections(staged / "brief.md")
        settings.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.rename(target)
    # The model now exists; a console that cannot show a downloaded title must not fail the run.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    print(f"Created models/{args.id}")
    for entry in copied:
        print(f"  {entry['path']}  sha256 {entry['sha256']}")
    for key, _ in METADATA_FIELDS:
        if key in filled:
            value, names = filled[key]
            print(f"  {key} from {', '.join(names)}: {value}")
    for note in notes:
        print(f"  {note}")


if __name__ == "__main__":
    main()
