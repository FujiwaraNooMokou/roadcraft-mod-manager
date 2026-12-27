"""Universal mod registry, importer, load order, and conflict analyzer for RoadCraft Mod Manager.

Supports two mod formats under mods/<mod_id>/:
  1. 'file_overlay' — regular Nexus Mods files for default_other.pak (in files/...)
  2. 'ssl_patch'    — dynamic SSL/patch mods with a declarative mod.json + ssl/... sources
"""
import json
import os
import re
import shutil
import time
import zipfile

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS_DIR)
MODS_DIR = os.path.join(ROOT, "mods")
LOAD_ORDER_PATH = os.path.join(MODS_DIR, "load_order.json")
SETTINGS_PATH = os.path.join(MODS_DIR, "settings.json")
BACKUP_OTHER_PAK = os.path.join(ROOT, "backup", "default_other.pak")

IGNORE_EXTS = (".txt", ".md", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".url", ".lnk", ".ini")


def ensure_mods_dir():
    os.makedirs(MODS_DIR, exist_ok=True)


def load_settings(default_game_dir):
    if os.path.isfile(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("game_dir", default_game_dir)
                return data
        except Exception:
            pass
    return {"game_dir": default_game_dir}


def save_settings(settings):
    ensure_mods_dir()
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
    os.replace(tmp, SETTINGS_PATH)


def slugify(name):
    s = re.sub(r"[^a-zA-Z0-9_\-]+", "_", name.strip()).strip("_").lower()
    return s or f"mod_{int(time.time())}"


def load_order_data():
    """Return {"mods": [{"id": str, "enabled": bool}, ...]}."""
    data = {"mods": []}
    if os.path.isfile(LOAD_ORDER_PATH):
        try:
            with open(LOAD_ORDER_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data["mods"] = [m for m in raw.get("mods", []) if isinstance(m, dict) and "id" in m]
        except Exception:
            pass
    existing_ids = set()
    if os.path.isdir(MODS_DIR):
        for entry in sorted(os.listdir(MODS_DIR)):
            if os.path.isfile(os.path.join(MODS_DIR, entry, "mod.json")):
                existing_ids.add(entry)
    ordered = []
    seen = set()
    for m in data["mods"]:
        mid = m["id"]
        if mid in existing_ids and mid not in seen:
            ordered.append(m)
            seen.add(mid)
    for mid in sorted(existing_ids):
        if mid not in seen:
            ordered.append({"id": mid, "enabled": False})
            seen.add(mid)
    data["mods"] = ordered
    return data


def save_order_data(data):
    ensure_mods_dir()
    tmp = LOAD_ORDER_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, LOAD_ORDER_PATH)


def get_mod_meta(mod_id):
    mod_dir = os.path.join(MODS_DIR, mod_id)
    meta_path = os.path.join(mod_dir, "mod.json")
    if not os.path.isfile(meta_path):
        return None
    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    meta.setdefault("id", mod_id)
    meta.setdefault("type", "file_overlay")
    meta["_dir"] = mod_dir
    return meta


def list_mods():
    """Return list of mod metadata dicts in load order, each with 'enabled' and '_dir'."""
    order = load_order_data()
    out = []
    for item in order["mods"]:
        meta = get_mod_meta(item["id"])
        if meta:
            meta["enabled"] = bool(item.get("enabled", False))
            out.append(meta)
    return out


def _load_pak_index(pak_path=None):
    p = pak_path or BACKUP_OTHER_PAK
    if not os.path.isfile(p):
        return [], {}
    with zipfile.ZipFile(p, "r") as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
    by_base = {}
    for n in names:
        base = n.rsplit("/", 1)[-1].lower()
        by_base.setdefault(base, []).append(n)
    return names, by_base


def _normalize_internal_path(rel_path, pak_index=None):
    p = rel_path.replace("\\", "/").lstrip("/")
    parts = [x for x in p.split("/") if x and x != "."]
    if not parts:
        return None
    if "__MACOSX" in parts or parts[-1].startswith("._"):
        return None
    if parts[-1].lower().endswith(IGNORE_EXTS):
        return None
    low = [x.lower() for x in parts]
    if "ssl" in low:
        idx = low.index("ssl")
        return "/".join(parts[idx:])
    for anchor in ("default_other", "files"):
        if anchor in low:
            idx = low.index(anchor)
            if idx + 1 < len(parts):
                return "/".join(parts[idx + 1:])
    if pak_index:
        _, by_base = pak_index
        base = low[-1]
        candidates = by_base.get(base, [])
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            for k in range(len(low), 0, -1):
                suffix = "/" + "/".join(low[-k:])
                hits = [c for c in candidates if ("/" + c.lower()).endswith(suffix)]
                if len(hits) == 1:
                    return hits[0]
    return None


def _unique_mod_id(preferred):
    base_id = slugify(preferred)
    mod_id = base_id
    i = 2
    while os.path.exists(os.path.join(MODS_DIR, mod_id)):
        mod_id = f"{base_id}_{i}"
        i += 1
    return mod_id


def _register_new_mod(mod_id):
    order = load_order_data()
    if not any(m["id"] == mod_id for m in order["mods"]):
        order["mods"].append({"id": mod_id, "enabled": False})
    save_order_data(order)


def _import_ssl_patch_from_map(manifest, rel_files, source=""):
    ensure_mods_dir()
    mod_id = _unique_mod_id(manifest.get("id") or manifest.get("name") or "ssl_mod")
    mod_dir = os.path.join(MODS_DIR, mod_id)
    os.makedirs(mod_dir, exist_ok=True)
    for rel, data in rel_files.items():
        dst = os.path.join(mod_dir, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(data)
    meta = dict(manifest)
    meta["id"] = mod_id
    meta["type"] = "ssl_patch"
    meta["source"] = source
    meta["imported_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(os.path.join(mod_dir, "mod.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    _register_new_mod(mod_id)
    meta["_dir"] = mod_dir
    return meta


def _save_file_overlay_mod(name, file_map, source=""):
    ensure_mods_dir()
    mod_id = _unique_mod_id(name)
    mod_dir = os.path.join(MODS_DIR, mod_id)
    files_dir = os.path.join(mod_dir, "files")
    os.makedirs(files_dir, exist_ok=True)
    for rel, data in file_map.items():
        dst = os.path.join(files_dir, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(data)
    meta = {
        "id": mod_id,
        "name": name,
        "type": "file_overlay",
        "target_pak": "default_other.pak",
        "files": sorted(file_map.keys()),
        "source": source,
        "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(os.path.join(mod_dir, "mod.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    _register_new_mod(mod_id)
    meta["_dir"] = mod_dir
    return meta


def import_mod_from_zip(zip_path, mod_name=None, pak_path=None):
    """Import either an ssl_patch mod (with mod.json) or a regular file_overlay mod from a .zip."""
    if not os.path.isfile(zip_path):
        raise ValueError(f"Файл не найден: {zip_path}")
    base_name = mod_name or os.path.splitext(os.path.basename(zip_path))[0]

    with zipfile.ZipFile(zip_path, "r") as z:
        infos = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename]
        # Check for declarative ssl_patch mod.json
        manifest_info = next((i for i in infos if i.filename.replace("\\", "/").split("/")[-1] == "mod.json"), None)
        if manifest_info is not None:
            manifest = json.loads(z.read(manifest_info).decode("utf-8"))
            if manifest.get("type") == "ssl_patch":
                prefix = manifest_info.filename.replace("\\", "/").rsplit("mod.json", 1)[0]
                rel_files = {}
                for i in infos:
                    fn = i.filename.replace("\\", "/")
                    if fn.startswith(prefix) and fn != manifest_info.filename.replace("\\", "/"):
                        rel = fn[len(prefix):].lstrip("/")
                        if rel.startswith("ssl/"):
                            rel_files[rel] = z.read(i)
                return _import_ssl_patch_from_map(manifest, rel_files, source=zip_path)

        # Otherwise treat as regular Nexus file_overlay mod
        pak_index = _load_pak_index(pak_path)
        extracted = {}
        has_raw_pak = []
        for i in infos:
            if i.filename.lower().endswith(".pak"):
                has_raw_pak.append(i.filename)
                continue
            norm = _normalize_internal_path(i.filename, pak_index=pak_index)
            if norm:
                extracted[norm] = z.read(i)

    if not extracted:
        if has_raw_pak:
            raise ValueError(
                f"Архив содержит готовый .pak ({', '.join(has_raw_pak)}), а не отдельные файлы."
            )
        raise ValueError("В архиве не найдены файлы для default_other.pak или mod.json (ssl_patch).")
    return _save_file_overlay_mod(base_name, extracted, source=zip_path)


def import_mod_from_folder(folder_path, mod_name=None, pak_path=None):
    """Import either an ssl_patch mod (with mod.json) or a regular file_overlay mod from a folder."""
    if not os.path.isdir(folder_path):
        raise ValueError(f"Папка не найдена: {folder_path}")
    base_name = mod_name or os.path.basename(os.path.normpath(folder_path))

    # Check for declarative ssl_patch mod.json at root (or 1 level down)
    for root_dir, _, files in os.walk(folder_path):
        if "mod.json" in files:
            mp = os.path.join(root_dir, "mod.json")
            manifest = json.load(open(mp, encoding="utf-8"))
            if manifest.get("type") == "ssl_patch":
                rel_files = {}
                ssl_root = os.path.join(root_dir, "ssl")
                if os.path.isdir(ssl_root):
                    for r, _, fns in os.walk(ssl_root):
                        for fn in fns:
                            full = os.path.join(r, fn)
                            rel = os.path.relpath(full, root_dir).replace("\\", "/")
                            with open(full, "rb") as f:
                                rel_files[rel] = f.read()
                return _import_ssl_patch_from_map(manifest, rel_files, source=folder_path)
            break

    pak_index = _load_pak_index(pak_path)
    extracted = {}
    has_raw_pak = []
    for root_dir, _, files in os.walk(folder_path):
        for fn in files:
            full = os.path.join(root_dir, fn)
            rel = os.path.relpath(full, folder_path)
            if fn.lower().endswith(".pak"):
                has_raw_pak.append(rel)
                continue
            norm = _normalize_internal_path(rel, pak_index=pak_index)
            if norm:
                with open(full, "rb") as f:
                    extracted[norm] = f.read()

    if not extracted:
        if has_raw_pak:
            raise ValueError(f"В папке найден готовый .pak ({', '.join(has_raw_pak)}), а не отдельные файлы.")
        raise ValueError("В папке не найдены файлы для default_other.pak или mod.json (ssl_patch).")
    return _save_file_overlay_mod(base_name, extracted, source=folder_path)


def set_mod_enabled(mod_id, enabled):
    order = load_order_data()
    for m in order["mods"]:
        if m["id"] == mod_id:
            m["enabled"] = bool(enabled)
            break
    save_order_data(order)


def move_mod(mod_id, delta):
    order = load_order_data()
    mods = order["mods"]
    idx = next((i for i, m in enumerate(mods) if m["id"] == mod_id), None)
    if idx is None:
        return False
    new_idx = idx + delta
    if new_idx < 0 or new_idx >= len(mods):
        return False
    mods[idx], mods[new_idx] = mods[new_idx], mods[idx]
    save_order_data(order)
    return True


def delete_mod(mod_id):
    mod_dir = os.path.join(MODS_DIR, mod_id)
    if os.path.isdir(mod_dir):
        shutil.rmtree(mod_dir)
    order = load_order_data()
    order["mods"] = [m for m in order["mods"] if m["id"] != mod_id]
    save_order_data(order)


def collect_enabled_mods():
    """Return (overlay_bytes, file_owners, enabled_ssl_patch_mods, enabled_mod_ids)."""
    mods = list_mods()
    overlay = {}
    owners = {}
    ssl_mods = []
    enabled_ids = []
    for m in mods:
        if not m["enabled"]:
            continue
        enabled_ids.append(m["id"])
        if m["type"] == "ssl_patch":
            ssl_mods.append(m)
        else:
            files_dir = os.path.join(m["_dir"], "files")
            for rel in m.get("files", []):
                fp = os.path.join(files_dir, rel.replace("/", os.sep))
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        overlay[rel] = f.read()
                    owners.setdefault(rel, []).append(m["name"])
    return overlay, owners, ssl_mods, enabled_ids


def analyze_conflicts(ssl_patch_paths_by_name=None):
    """Analyze overlaps across enabled file_overlay mods and dynamic ssl_patch mods."""
    mods = list_mods()
    owners = {}
    for m in mods:
        if not m["enabled"] or m["type"] != "file_overlay":
            continue
        for rel in m.get("files", []):
            owners.setdefault(rel, []).append(m["name"])

    patch_map = {}
    for mname, paths in (ssl_patch_paths_by_name or {}).items():
        for p in paths:
            patch_map.setdefault(p, []).append(mname)

    report = []
    for path, mod_names in sorted(owners.items()):
        patchers = patch_map.get(path, [])
        if len(mod_names) > 1:
            winner = mod_names[-1]
            if patchers:
                winner = f"{winner} + {', '.join(patchers)} (динамически поверх)"
            report.append({
                "path": path,
                "mods": mod_names + patchers,
                "winner": winner,
                "kind": "conflict",
            })
        elif patchers:
            report.append({
                "path": path,
                "mods": mod_names + patchers,
                "winner": f"{mod_names[0]} + {', '.join(patchers)} (совместимое наложение)",
                "kind": "auto_merge",
            })
    return report
