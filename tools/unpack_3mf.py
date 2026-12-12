"""List what a 3MF project holds and, if asked, write each of its objects out as its own STL.

Models downloaded from MakerWorld are Bambu Studio projects: one .3mf holds several objects placed on
a build plate, each made of one or more parts. To change one object, this shows what the file holds
and gets each object out as a binary STL that measure_mesh.py and other mesh tools read. Python
standard library only; run with plain python from any folder; a relative path is taken from that folder:
    python tools/unpack_3mf.py references/vendor/hook.3mf                  # list only; writes nothing
    python tools/unpack_3mf.py references/vendor/hook.3mf --json
    python tools/unpack_3mf.py references/vendor/hook.3mf references/vendor/hook-parts
    python tools/unpack_3mf.py hook.3mf out --frame plate --ignore-negative-parts

One entry per object that the file's build refers to, in build order. Its parts are the meshes reached
through its components; Bambu's Metadata/model_settings.config names objects and parts and says which
parts are normal parts (geometry), negative parts (subtracted from the object) or modifiers, support
blockers and enforcers (slicing only, not geometry). An object's triangles, bounds and STL cover its
normal parts only; an object with a negative part is not written unless --ignore-negative-parts.
--frame object (default) keeps each object in its own coordinates; --frame plate also applies the
build item, i.e. where and how the object sits on the plate. Existing files are never overwritten.
All lengths in mm, rounded to 0.001.

The file is untrusted input: entries are read in memory only, never extracted, and no output path is
built from an entry's name.
"""

import argparse
import io
import json
import math
import re
import struct
import sys
import zipfile
import xml.etree.ElementTree as ET
from array import array
from pathlib import Path

CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
PROD = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"
ROOT_ENTRY = "3D/3dmodel.model"
SETTINGS_ENTRY = "Metadata/model_settings.config"
UNIT_MM = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
MAX_ENTRY_BYTES = 512 * 1024 * 1024
MAX_TRIANGLES = 5_000_000
MAX_VERTICES = 5_000_000
MAX_DEPTH = 16
IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
NORMAL = "normal_part"
NEGATIVE = "negative_part"
MESH_SUFFIXES = (".stl", ".3mf", ".step", ".obj")
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
MAX_STEM = 120
STL_RECORD = struct.Struct("<12fH")

T_MODEL, T_META, T_OBJECT, T_VERTEX, T_TRIANGLE = (CORE + n for n in ("model", "metadata", "object", "vertex", "triangle"))
T_VERTICES, T_TRIANGLES, T_COMPONENT, T_ITEM, T_BUILD = (CORE + n for n in ("vertices", "triangles", "component", "item", "build"))


class UnpackError(ValueError):
    pass


def r3(value):
    value = round(float(value), 3)
    return 0.0 if value == 0 else value


def vec3(v):
    return [r3(c) for c in v]


def bbox_dict(lo, hi):
    return {"min": vec3(lo), "max": vec3(hi), "size": vec3(h - l for l, h in zip(lo, hi))}


def clean(text):
    text = (text or "").strip()
    return text or None


# ---------------------------------------------------------------- transforms

def parse_transform(text, factor, where):
    """12 numbers, row-vector convention; the translation is converted to mm with the file's factor."""
    if text is None:
        return IDENTITY
    try:
        values = [float(v) for v in text.split()]
    except ValueError:
        values = []
    if len(values) != 12 or not all(math.isfinite(v) for v in values):
        raise UnpackError(f"{where}: a transform needs 12 finite numbers, got {text.strip()[:80]!r}")
    return tuple(values[:9]) + tuple(v * factor for v in values[9:])


def compose(inner, outer):
    """The transform that applies inner first, then outer."""
    a, b = inner, outer
    m = [0.0] * 12
    for r in range(3):
        for c in range(3):
            m[3 * r + c] = a[3 * r] * b[c] + a[3 * r + 1] * b[3 + c] + a[3 * r + 2] * b[6 + c]
    for c in range(3):
        m[9 + c] = a[9] * b[c] + a[10] * b[3 + c] + a[11] * b[6 + c] + b[9 + c]
    return tuple(m)


def determinant(m):
    return (m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6])
            + m[2] * (m[3] * m[7] - m[4] * m[6]))


# ---------------------------------------------------------------- reading the archive

class Archive:
    def __init__(self, path):
        self.path = path
        try:
            self.zip = zipfile.ZipFile(path)
            self.infos = {info.filename: info for info in self.zip.infolist()}
        except (zipfile.BadZipFile, OSError, ValueError) as error:
            raise UnpackError(f"cannot read {path}: {error}") from None
        self.models = {}
        self.parsed_triangles = 0
        self.parsed_vertices = 0

    def read(self, entry):
        info = self.infos.get(entry)
        if info is None:
            return None
        if info.file_size > MAX_ENTRY_BYTES:
            raise UnpackError(f"{entry} is {info.file_size / 2**20:.0f} MB uncompressed; "
                              f"entries over {MAX_ENTRY_BYTES // 2**20} MB are refused")
        try:
            with self.zip.open(info) as stream:
                data = stream.read(MAX_ENTRY_BYTES + 1)
        except (zipfile.BadZipFile, OSError, EOFError, ValueError, NotImplementedError, RuntimeError) as error:
            raise UnpackError(f"cannot read {self.path}: {entry}: {error}") from None
        except Exception as error:  # zlib.error, lzma.LZMAError and similar on a damaged entry
            raise UnpackError(f"cannot read {self.path}: {entry}: {error}") from None
        if len(data) > MAX_ENTRY_BYTES:
            raise UnpackError(f"{entry} is over {MAX_ENTRY_BYTES // 2**20} MB uncompressed; refused")
        if b"<!ENTITY" in data:
            raise UnpackError(f"{entry} declares XML entities; refused")
        return data

    def model(self, entry):
        if entry not in self.models:
            data = self.read(entry)
            if data is None:
                raise UnpackError(f"{entry} is not in the file")
            self.models[entry] = parse_model(data, entry, self)
        return self.models[entry]


class Model:
    def __init__(self, entry):
        self.entry = entry
        self.unit = "millimeter"
        self.factor = 1.0
        self.metadata = {}
        self.objects = {}
        self.items = []


def parse_model(data, entry, archive):
    model = Model(entry)
    depth, obj, in_build, root_seen = 0, None, False, False
    try:
        for event, elem in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            tag = elem.tag
            if event == "start":
                depth += 1
                if tag == T_VERTEX and obj is not None:
                    try:
                        x, y, z = float(elem.get("x")), float(elem.get("y")), float(elem.get("z"))
                    except (TypeError, ValueError):
                        raise UnpackError(f"{entry} object {obj['id']}: a vertex needs numbers x, y and z") from None
                    f = model.factor
                    obj["vertices"].extend((x * f, y * f, z * f))
                elif tag == T_TRIANGLE and obj is not None:
                    try:
                        obj["triangles"].extend((int(elem.get("v1")), int(elem.get("v2")), int(elem.get("v3"))))
                    except (TypeError, ValueError, OverflowError):
                        raise UnpackError(f"{entry} object {obj['id']}: a triangle needs whole numbers "
                                          f"v1, v2 and v3") from None
                elif depth == 1:
                    root_seen = True
                    if tag != T_MODEL:
                        raise UnpackError(f"{entry} is not a 3MF model (its root is {tag})")
                    unit = elem.get("unit", "millimeter")
                    if unit not in UNIT_MM:
                        raise UnpackError(f"{entry}: unknown unit {unit!r}")
                    model.unit, model.factor = unit, UNIT_MM[unit]
                elif tag == T_OBJECT:
                    oid = elem.get("id")
                    if not oid:
                        raise UnpackError(f"{entry}: an object has no id")
                    if oid in model.objects:
                        raise UnpackError(f"{entry}: two objects have id {oid}")
                    obj = {"id": oid, "name": clean(elem.get("name")), "entry": entry, "kind": None,
                           "vertices": array("d"), "triangles": array("l"), "components": []}
                elif tag == T_COMPONENT and obj is not None:
                    target = elem.get("objectid")
                    if not target:
                        raise UnpackError(f"{entry} object {obj['id']}: a component has no objectid")
                    path = elem.get(PROD + "path")
                    obj["components"].append({
                        "entry": path.lstrip("/") if path else entry, "objectid": target,
                        "transform": parse_transform(elem.get("transform"), model.factor,
                                                     f"{entry} object {obj['id']} component")})
                elif tag == T_BUILD and depth == 2:
                    in_build = True
                elif tag == T_ITEM and in_build:
                    target = elem.get("objectid")
                    if not target:
                        raise UnpackError(f"{entry}: a build item has no objectid")
                    path = elem.get(PROD + "path")
                    model.items.append({
                        "entry": path.lstrip("/") if path else entry, "objectid": target,
                        "transform": parse_transform(elem.get("transform"), model.factor, f"{entry} build item"),
                        "printable": elem.get("printable", "1").strip() not in ("0", "false")})
            else:
                depth -= 1
                if tag == T_META and depth == 1:
                    name = elem.get("name")
                    if name:
                        model.metadata[name] = clean(elem.text)
                elif tag == T_OBJECT and obj is not None:
                    finish_object(obj, archive)
                    model.objects[obj["id"]] = obj
                    obj = None
                    elem.clear()
                elif tag in (T_VERTICES, T_TRIANGLES):
                    if obj is not None:
                        limit_check(obj, archive, tag == T_VERTICES)
                    elem.clear()
                elif tag == T_BUILD:
                    in_build = False
    except ET.ParseError as error:
        raise UnpackError(f"malformed XML in {entry}: {error}") from None
    if not root_seen:
        raise UnpackError(f"{entry} is empty")
    return model


def limit_check(obj, archive, vertices):
    if vertices:
        archive.parsed_vertices += len(obj["vertices"]) // 3
        if archive.parsed_vertices > MAX_VERTICES:
            raise UnpackError(f"the file has more than {MAX_VERTICES:,} vertices; stopped")
    else:
        archive.parsed_triangles += len(obj["triangles"]) // 3
        if archive.parsed_triangles > MAX_TRIANGLES:
            raise UnpackError(f"the file has more than {MAX_TRIANGLES:,} triangles; stopped")


def finish_object(obj, archive):
    where = f"{obj['entry']} object {obj['id']}"
    has_mesh = len(obj["vertices"]) > 0 or len(obj["triangles"]) > 0
    if has_mesh and obj["components"]:
        raise UnpackError(f"{where} has both a mesh and components")
    obj["kind"] = "components" if obj["components"] else "mesh"
    if obj["kind"] == "mesh":
        vertex_count = len(obj["vertices"]) // 3
        tris = obj["triangles"]
        if tris and (min(tris) < 0 or max(tris) >= vertex_count):
            bad = next(i for i in tris if i < 0 or i >= vertex_count)
            raise UnpackError(f"{where}: a triangle uses vertex {bad}, but the object has "
                              f"{vertex_count} vertices (0 to {vertex_count - 1})")
        if not all(map(math.isfinite, obj["vertices"])):
            raise UnpackError(f"{where}: a vertex coordinate is not a finite number")


# ---------------------------------------------------------------- Bambu settings

def read_settings(archive):
    """{object id: {"name", "parts": {part id: (name, subtype)}}} and {object id: plate number}."""
    data = archive.read(SETTINGS_ENTRY)
    objects, plates = {}, {}
    if data is None:
        return objects, plates
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise UnpackError(f"malformed XML in {SETTINGS_ENTRY}: {error}") from None

    def meta(elem, key):
        for m in elem.findall("metadata"):
            if m.get("key") == key:
                return clean(m.get("value"))
        return None

    for o in root.findall("object"):
        parts = {}
        for p in o.findall("part"):
            if p.get("id"):
                parts[p.get("id")] = (meta(p, "name"), clean(p.get("subtype")) or NORMAL)
        objects[o.get("id")] = {"name": meta(o, "name"), "parts": parts}
    for plate in root.findall("plate"):
        number = meta(plate, "plater_id")
        try:
            number = int(number)
        except (TypeError, ValueError):
            continue
        for inst in plate.findall("model_instance"):
            oid = meta(inst, "object_id")
            if oid is not None and oid not in plates:
                plates[oid] = number
    return objects, plates


# ---------------------------------------------------------------- objects and parts

def leaves(archive, entry, objectid, transform, depth, seen, top_component, where):
    """(mesh object, total transform, id of the top-level component it hangs from) for each mesh reached."""
    model = archive.model(entry)
    obj = model.objects.get(objectid)
    if obj is None:
        raise UnpackError(f"{where} points at object {objectid} in {entry}, which does not exist")
    if obj["kind"] == "mesh":
        yield obj, transform, top_component
        return
    if depth >= MAX_DEPTH:
        raise UnpackError(f"components nest more than {MAX_DEPTH} levels deep at {entry} object {objectid}")
    for comp in obj["components"]:
        key = (comp["entry"], comp["objectid"])
        if key in seen:
            raise UnpackError(f"components form a cycle at {comp['entry']} object {comp['objectid']}")
        if comp["entry"] not in archive.infos:
            raise UnpackError(f"a component of {entry} object {objectid} points at {comp['entry']}, "
                              f"which is not in the file")
        yield from leaves(archive, comp["entry"], comp["objectid"], compose(comp["transform"], transform),
                          depth + 1, seen | {key}, top_component or comp["objectid"],
                          f"a component of {entry} object {objectid}")


def transformed(mesh, m):
    """Vertex coordinates after transform m, as three lists."""
    v = mesh["vertices"]
    xs, ys, zs = v[0::3], v[1::3], v[2::3]
    return ([x * m[0] + y * m[3] + z * m[6] + m[9] for x, y, z in zip(xs, ys, zs)],
            [x * m[1] + y * m[4] + z * m[7] + m[10] for x, y, z in zip(xs, ys, zs)],
            [x * m[2] + y * m[5] + z * m[8] + m[11] for x, y, z in zip(xs, ys, zs)])


def collect(archive, frame):
    root = archive.model(ROOT_ENTRY)
    if not root.items:
        raise UnpackError("the file has no build items")
    settings, plates = read_settings(archive)
    order, by_key = [], {}
    for item in root.items:
        if item["entry"] not in archive.infos:
            raise UnpackError(f"a build item points at {item['entry']}, which is not in the file")
        target = archive.model(item["entry"]).objects.get(item["objectid"])
        if target is None:
            raise UnpackError(f"a build item points at object {item['objectid']} in {item['entry']}, "
                              f"which does not exist")
        key = (item["entry"], item["objectid"])
        if key in by_key:
            by_key[key]["instances"] += 1
        else:
            by_key[key] = {"key": key, "item": item, "instances": 1}
            order.append(by_key[key])

    objects, expanded = [], 0
    for index, entry in enumerate(order):
        item, (ent, oid) = entry["item"], entry["key"]
        obj = archive.model(ent).objects[oid]
        info = settings.get(oid, {}) if ent == ROOT_ENTRY else {}
        part_info = info.get("parts", {})
        start = item["transform"] if frame == "plate" else IDENTITY
        parts, geometry = [], []
        for mesh, m, top in leaves(archive, ent, oid, start, 0, frozenset({(ent, oid)}), None,
                                   f"build item {index}"):
            pid = mesh["id"]
            pname, subtype = part_info.get(pid) or part_info.get(top) or (None, NORMAL)
            count = len(mesh["triangles"]) // 3
            expanded += count
            if expanded > MAX_TRIANGLES:
                raise UnpackError(f"the objects hold more than {MAX_TRIANGLES:,} triangles in all; stopped")
            parts.append({"id": pid, "name": pname or mesh["name"], "subtype": subtype, "triangles": count})
            if subtype == NORMAL:
                geometry.append((mesh, m))
        triangles = sum(p["triangles"] for p in parts if p["subtype"] == NORMAL)
        bounds = None
        lo, hi = [math.inf] * 3, [-math.inf] * 3
        for mesh, m in geometry:
            if not mesh["triangles"]:
                continue
            coords = transformed(mesh, m)
            used = set(mesh["triangles"])
            for k in range(3):
                values = [coords[k][i] for i in used]
                lo[k], hi[k] = min(lo[k], min(values)), max(hi[k], max(values))
        if triangles:
            bounds = bbox_dict(lo, hi)
        t = item["transform"]
        rotated = any(abs(t[i] - IDENTITY[i]) > 1e-9 for i in range(9))
        negatives = sum(1 for p in parts if p["subtype"] == NEGATIVE)
        objects.append({
            "index": index, "id": oid,
            "name": info.get("name") or obj["name"] or f"object_{oid}",
            "plate": plates.get(oid) if ent == ROOT_ENTRY else None,
            "printable": item["printable"], "instances": entry["instances"],
            "placement": {"position": vec3(t[9:12]), "rotated": rotated},
            "triangles": triangles, "bounds": bounds, "parts": parts,
            "written": None, "skipped": None,
            "_geometry": geometry, "_negatives": negatives,
        })
    return root, objects


def skip_reason(obj, ignore_negative):
    if not obj["triangles"]:
        return "no normal part"
    n = obj["_negatives"]
    if n and not ignore_negative:
        return (f"has {n} negative part{'' if n == 1 else 's'}: its shape is not the normal parts alone "
                f"(--ignore-negative-parts writes them anyway)")
    return None


# ---------------------------------------------------------------- writing

def file_stem(name, oid):
    stem = name.strip()
    for suffix in MESH_SUFFIXES:
        if stem.lower().endswith(suffix):
            stem = stem[:-len(suffix)]
            break
    stem = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "-_. ")) or (not ch.isascii() and ch.isalpha())
                   else "_" for ch in stem)
    stem = stem[:MAX_STEM].strip(". ")
    if not stem:
        stem = re.sub(r"[^A-Za-z0-9_-]", "_", f"object_{oid}")
    if stem.split(".")[0].upper() in WINDOWS_RESERVED:
        stem += "_"
    return stem


def file_names(objects):
    taken, names = set(), {}
    for obj in objects:
        if obj["skipped"]:
            continue
        stem = file_stem(obj["name"], obj["id"])
        name, n = stem + ".stl", 1
        while name.lower() in taken:
            n += 1
            name = f"{stem}-{n}.stl"
        taken.add(name.lower())
        names[obj["index"]] = name
    return names


def stl_bytes(obj):
    header = ("unpack_3mf " + obj["name"]).encode("ascii", "replace")[:80].ljust(80, b" ")
    chunks = [header, b""]
    count = 0
    for mesh, m in obj["_geometry"]:
        xs, ys, zs = transformed(mesh, m)
        flip = determinant(m) < 0
        tris = mesh["triangles"]
        for t in range(0, len(tris), 3):
            a, b, c = tris[t], tris[t + 1], tris[t + 2]
            if flip:
                b, c = c, b
            ax, ay, az = xs[a], ys[a], zs[a]
            ux, uy, uz = xs[b] - ax, ys[b] - ay, zs[b] - az
            vx, vy, vz = xs[c] - ax, ys[c] - ay, zs[c] - az
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length > 0:
                nx, ny, nz = nx / length, ny / length, nz / length
            else:
                nx = ny = nz = 0.0
            chunks.append(STL_RECORD.pack(nx, ny, nz, ax, ay, az, xs[b], ys[b], zs[b], xs[c], ys[c], zs[c], 0))
            count += 1
    chunks[1] = struct.pack("<I", count)
    return b"".join(chunks)


def write_all(objects, folder):
    names = file_names(objects)
    if folder.exists() and not folder.is_dir():
        raise UnpackError(f"{folder} exists and is not a folder")
    for name in names.values():
        if (folder / name).exists():
            raise UnpackError(f"{folder / name} already exists")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise UnpackError(f"cannot create {folder}: {error}") from None
    payloads = {}
    for obj in objects:
        if obj["index"] in names:
            try:
                payloads[obj["index"]] = stl_bytes(obj)
            except (OverflowError, struct.error) as error:
                raise UnpackError(f"cannot write {obj['name']}: a coordinate does not fit an STL: {error}") from None
    for obj in objects:
        if obj["index"] in names:
            target = folder / names[obj["index"]]
            try:
                with open(target, "xb") as out:
                    out.write(payloads[obj["index"]])
            except FileExistsError:
                raise UnpackError(f"{target} already exists") from None
            except OSError as error:
                raise UnpackError(f"cannot write {target}: {error}") from None
            obj["written"] = names[obj["index"]]


# ---------------------------------------------------------------- report

def unpack(path, output=None, frame="object", ignore_negative=False):
    archive = Archive(path)
    if ROOT_ENTRY not in archive.infos:
        raise UnpackError(f"no {ROOT_ENTRY} in the file")
    root, objects = collect(archive, frame)
    for obj in objects:
        obj["skipped"] = skip_reason(obj, ignore_negative)
    if output is not None:
        write_all(objects, output)
    meta = root.metadata
    for obj in objects:
        del obj["_geometry"], obj["_negatives"]
    return {
        "file": str(path),
        "unit": root.unit,
        "application": meta.get("Application"),
        "title": meta.get("Title"),
        "designer": meta.get("Designer"),
        "license": meta.get("License"),
        "frame": frame,
        "objects": objects,
        "output": str(output) if output is not None else None,
    }


def fmt(values):
    return "(" + ", ".join(f"{v:.3f}" for v in values) + ")"


def human(data):
    lines = [data["file"]]
    head = data["title"] or ""
    if data["designer"]:
        head = (head + " by " if head else "by ") + data["designer"]
    pieces = [head] if head else []
    if data["license"]:
        pieces.append("license " + data["license"])
    if data["application"]:
        pieces.append("written by " + data["application"])
    if pieces:
        lines.append("; ".join(pieces))
    n = len(data["objects"])
    where = "each object's own frame" if data["frame"] == "object" else "the plate"
    lines.append(f"{n} object{'' if n == 1 else 's'}, coordinates of {where} (mm)")
    for obj in data["objects"]:
        bits = [obj["name"]]
        if obj["plate"] is not None:
            bits.append(f"plate {obj['plate']}")
        if not obj["printable"]:
            bits.append("not printable")
        if obj["instances"] > 1:
            bits.append(f"{obj['instances']} instances")
        bits.append(f"{obj['triangles']} triangles")
        if obj["bounds"]:
            bits.append("size {:.3f} x {:.3f} x {:.3f}".format(*obj["bounds"]["size"]))
            if data["frame"] == "plate":
                bits.append("min " + fmt(obj["bounds"]["min"]))
        else:
            bits.append("no normal part")
        bits.append("on the plate at " + fmt(obj["placement"]["position"]))
        if obj["placement"]["rotated"]:
            bits.append("rotated on the plate")
        lines.append(f"  {obj['index']}: " + ", ".join(bits))
        if len(obj["parts"]) > 1 or any(p["subtype"] != NORMAL for p in obj["parts"]):
            for p in obj["parts"]:
                desc = [p["name"]] if p["name"] else []
                desc += [p["subtype"], f"{p['triangles']} triangles"]
                lines.append(f"      part {p['id']}: " + ", ".join(desc))
        if data["output"] is not None:
            lines.append(f"      wrote {obj['written']}" if obj["written"]
                         else f"      not written: {obj['skipped']}")
    if data["output"] is not None:
        written = sum(1 for o in data["objects"] if o["written"])
        lines.append(f"Wrote {written} STL file(s) to {data['output']}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help=".3mf file to read")
    parser.add_argument("output", nargs="?", help="folder to write one STL per object into (created if missing)")
    parser.add_argument("--frame", choices=("object", "plate"), default="object",
                        help="object: each object's own coordinates (default); plate: as placed on the plate")
    parser.add_argument("--ignore-negative-parts", action="store_true",
                        help="write an object that has negative parts anyway, from its normal parts only")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    args = parser.parse_args()
    path = Path(args.source).resolve()
    if not path.is_file():
        sys.exit(f"unpack_3mf: file not found: {path}")
    if path.suffix.lower() != ".3mf":
        sys.exit(f"unpack_3mf: only .3mf files are read (got {path.suffix or 'no suffix'}): {path}")
    output = Path(args.output).resolve() if args.output else None
    try:
        data = unpack(path, output, args.frame, args.ignore_negative_parts)
    except (UnpackError, MemoryError, RecursionError) as error:
        sys.exit(f"unpack_3mf: {error or type(error).__name__}")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else human(data), flush=True)


if __name__ == "__main__":
    main()
