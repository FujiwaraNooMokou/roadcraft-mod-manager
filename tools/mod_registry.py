"""Universal mod registry, importer, load order, and conflict analyzer for RoadCraft Mod Manager.

Supports two mod formats under mods/<mod_id>/:
  1. 'file_overlay' — Nexus Mods files for default_other.pak, default_ssl.pak, resources.pak,
                      plus optional loose game files under root/... (e.g. root/rollon_minimap/*.png)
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
BACKUP_DIR = os.path.join(ROOT, "backup")
BACKUP_OTHER_PAK = os.path.join(BACKUP_DIR, "default_other.pak")

SUPPORTED_PAKS = ("default_other.pak", "default_ssl.pak", "resources.pak")

IGNORE_EXTS = (
    ".txt", ".md", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".url", ".lnk", ".ini", ".py", ".bat", ".cmd", ".ps1", ".exe", ".dll",
)
SYSTEM_JUNK = {".ds_store", "thumbs.db", "desktop.ini"}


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


def get_mod_pak_files(meta):
    """Return {pak_name: [rel_path, ...]} for a file_overlay mod (backwards compatible)."""
    if meta.get("type") != "file_overlay":
        return {}
    if isinstance(meta.get("pak_files"), dict):
        return {k: list(v) for k, v in meta["pak_files"].items() if v}
    legacy = meta.get("files") or []
    if legacy:
        target = meta.get("target_pak") or "default_other.pak"
        return {target: list(legacy)}
    return {}


def get_mod_game_files(meta):
    """Return [rel_path_from_game_dir, ...] for loose files under root/..."""
    if meta.get("type") != "file_overlay":
        return []
    return list(meta.get("game_files") or [])


def count_mod_files(meta):
    pak_total = sum(len(v) for v in get_mod_pak_files(meta).values())
    game_total = len(get_mod_game_files(meta))
    return pak_total + game_total


def _resolve_stored_pak_file(mod_dir, pak_name, rel):
    """Locate a stored pak file on disk (supports both new paks/<pak>/ and legacy files/)."""
    p_new = os.path.join(mod_dir, "paks", pak_name, rel.replace("/", os.sep))
    if os.path.isfile(p_new):
        return p_new
    p_legacy = os.path.join(mod_dir, "files", rel.replace("/", os.sep))
    if os.path.isfile(p_legacy):
        return p_legacy
    return None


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


def _load_single_pak_index(pak_path):
    if not pak_path or not os.path.isfile(pak_path):
        return [], {}
    with zipfile.ZipFile(pak_path, "r") as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
    by_base = {}
    for n in names:
        base = n.rsplit("/", 1)[-1].lower()
        by_base.setdefault(base, []).append(n)
    return names, by_base


def _load_pak_indexes(pak_path=None):
    """Load filename lookup indexes for default_other.pak, default_ssl.pak, and resources.pak."""
    indexes = {}
    other_p = pak_path or BACKUP_OTHER_PAK
    pak_dir = os.path.dirname(other_p) if other_p and os.path.isfile(other_p) else BACKUP_DIR

    # Locate sibling paks either next to pak_path (backup/ or game dir) or in BACKUP_DIR
    candidates = {
        "default_other.pak": [other_p, os.path.join(BACKUP_DIR, "default_other.pak")],
        "default_ssl.pak": [os.path.join(pak_dir, "default_ssl.pak"), os.path.join(BACKUP_DIR, "default_ssl.pak")],
        "resources.pak": [
            os.path.join(pak_dir, "resources.pak"),
            os.path.join(os.path.dirname(pak_dir), "resources.pak"),
            os.path.join(BACKUP_DIR, "resources.pak"),
        ],
    }
    for name, paths in candidates.items():
        chosen = next((p for p in paths if p and os.path.isfile(p)), None)
        indexes[name] = _load_single_pak_index(chosen)
    return indexes


def _lookup_in_index(low_parts, pak_index):
    if not pak_index:
        return None
    _, by_base = pak_index
    base = low_parts[-1]
    candidates = by_base.get(base, [])
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        for k in range(len(low_parts), 0, -1):
            suffix = "/" + "/".join(low_parts[-k:])
            hits = [c for c in candidates if ("/" + c.lower()).endswith(suffix)]
            if len(hits) == 1:
                return hits[0]
    return None


def _detect_pak_marker(segment_low):
    """Detect explicit pak target folder names like 'ADD_TO_default_ssl.pak' or 'default_other'."""
    for pak_name, stem in (
        ("default_ssl.pak", "default_ssl"),
        ("default_other.pak", "default_other"),
        ("resources.pak", "resources"),
    ):
        if segment_low == stem or segment_low == pak_name or segment_low.endswith("_" + stem) or segment_low.endswith("_" + pak_name):
            return pak_name
    return None


def _classify_entry(rel_path, pak_indexes=None):
    """Classify an archive/folder entry into ('game', rel) or ('pak', pak_name, internal_path) or None."""
    p = rel_path.replace("\\", "/").lstrip("/")
    parts = [x for x in p.split("/") if x and x != "."]
    if not parts:
        return None
    if "__MACOSX" in parts or parts[-1].startswith("._") or parts[-1].lower() in SYSTEM_JUNK:
        return None
    low = [x.lower() for x in parts]
    fname_low = low[-1]

    # 1. Loose game files under root/... (excluding root/paks/...)
    if "root" in low:
        ridx = low.index("root")
        rest = parts[ridx + 1:]
        if rest and rest[0].lower() != "paks":
            return ("game", "root/" + "/".join(rest))

    # Ignore scripts / docs / images outside root/...
    if fname_low.endswith(IGNORE_EXTS):
        return None

    # 2. Explicit target pak folder prefix (e.g. ADD_TO_default_ssl.pak/ssl/..., default_other/ssl/...)
    for i, seg in enumerate(low[:-1]):
        pak_name = _detect_pak_marker(seg)
        if pak_name and i + 1 < len(parts):
            sub = parts[i + 1:]
            return ("pak", pak_name, "/".join(sub))

    # 3. Auto-detect by extension (.sslbin -> default_ssl.pak, .resource -> resources.pak)
    if fname_low.endswith(".sslbin"):
        if "ssl" in low:
            return ("pak", "default_ssl.pak", "/".join(parts[low.index("ssl"):]))
        hit = _lookup_in_index(low, (pak_indexes or {}).get("default_ssl.pak"))
        if hit:
            return ("pak", "default_ssl.pak", hit)
        return ("pak", "default_ssl.pak", "/".join(parts))

    if fname_low.endswith(".resource"):
        if "ssl" in low:
            return ("pak", "resources.pak", "/".join(parts[low.index("ssl"):]))
        hit = _lookup_in_index(low, (pak_indexes or {}).get("resources.pak"))
        if hit:
            return ("pak", "resources.pak", hit)
        return ("pak", "resources.pak", "/".join(parts))

    # 4. Standard default_other.pak paths
    if "ssl" in low:
        return ("pak", "default_other.pak", "/".join(parts[low.index("ssl"):]))
    if "files" in low:
        idx = low.index("files")
        if idx + 1 < len(parts):
            return ("pak", "default_other.pak", "/".join(parts[idx + 1:]))

    # 5. Fallback lookup across pak indexes (default_other first, then resources, then default_ssl)
    if pak_indexes:
        for pak_name in SUPPORTED_PAKS:
            hit = _lookup_in_index(low, pak_indexes.get(pak_name))
            if hit:
                return ("pak", pak_name, hit)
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


def _finalize_file_overlay_mod(mod_id, mod_dir, name, pak_files, game_files, source=""):
    clean_paks = {k: sorted(set(v)) for k, v in pak_files.items() if v}
    clean_game = sorted(set(game_files))
    meta = {
        "id": mod_id,
        "name": name,
        "type": "file_overlay",
        "pak_files": clean_paks,
        "game_files": clean_game,
        "files": clean_paks.get("default_other.pak", []),
        "source": source,
        "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(os.path.join(mod_dir, "mod.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    _register_new_mod(mod_id)
    meta["_dir"] = mod_dir
    return meta


def import_mod_from_zip(zip_path, mod_name=None, pak_path=None):
    """Import an ssl_patch mod or a multi-pak / loose-file file_overlay mod from a .zip (streaming)."""
    if not os.path.isfile(zip_path):
        raise ValueError(f"Файл не найден: {zip_path}")
    base_name = mod_name or os.path.splitext(os.path.basename(zip_path))[0]

    with zipfile.ZipFile(zip_path, "r") as z:
        infos = [i for i in z.infolist() if not i.is_dir() and "__MACOSX" not in i.filename]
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

        pak_indexes = _load_pak_indexes(pak_path=pak_path)
        plan = []
        has_raw_pak = []
        for i in infos:
            if i.filename.lower().endswith(".pak"):
                has_raw_pak.append(i.filename)
                continue
            cls = _classify_entry(i.filename, pak_indexes=pak_indexes)
            if cls:
                plan.append((i, cls))

        if not plan:
            if has_raw_pak:
                raise ValueError(
                    f"Архив содержит готовый .pak ({', '.join(has_raw_pak)}), а не отдельные файлы."
                )
            raise ValueError("В архиве не найдены файлы для .pak, папки root/... или mod.json (ssl_patch).")

        ensure_mods_dir()
        mod_id = _unique_mod_id(base_name)
        mod_dir = os.path.join(MODS_DIR, mod_id)
        os.makedirs(mod_dir, exist_ok=True)
        pak_files = {}
        game_files = []
        try:
            for info, cls in plan:
                if cls[0] == "game":
                    rel = cls[1]
                    dst = os.path.join(mod_dir, "game_files", rel.replace("/", os.sep))
                    game_files.append(rel)
                else:
                    _, pak_name, rel = cls
                    dst = os.path.join(mod_dir, "paks", pak_name, rel.replace("/", os.sep))
                    pak_files.setdefault(pak_name, []).append(rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with z.open(info, "r") as src_f, open(dst, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f, length=1024 * 1024)
        except Exception:
            shutil.rmtree(mod_dir, ignore_errors=True)
            raise

    return _finalize_file_overlay_mod(mod_id, mod_dir, base_name, pak_files, game_files, source=zip_path)


def import_mod_from_folder(folder_path, mod_name=None, pak_path=None):
    """Import an ssl_patch mod or a multi-pak / loose-file file_overlay mod from a folder."""
    if not os.path.isdir(folder_path):
        raise ValueError(f"Папка не найдена: {folder_path}")
    base_name = mod_name or os.path.basename(os.path.normpath(folder_path))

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

    pak_indexes = _load_pak_indexes(pak_path=pak_path)
    plan = []
    has_raw_pak = []
    for root_dir, _, files in os.walk(folder_path):
        for fn in files:
            full = os.path.join(root_dir, fn)
            rel = os.path.relpath(full, folder_path)
            if fn.lower().endswith(".pak"):
                has_raw_pak.append(rel)
                continue
            cls = _classify_entry(rel, pak_indexes=pak_indexes)
            if cls:
                plan.append((full, cls))

    if not plan:
        if has_raw_pak:
            raise ValueError(f"В папке найден готовый .pak ({', '.join(has_raw_pak)}), а не отдельные файлы.")
        raise ValueError("В папке не найдены файлы для .pak, папки root/... или mod.json (ssl_patch).")

    ensure_mods_dir()
    mod_id = _unique_mod_id(base_name)
    mod_dir = os.path.join(MODS_DIR, mod_id)
    os.makedirs(mod_dir, exist_ok=True)
    pak_files = {}
    game_files = []
    try:
        for full, cls in plan:
            if cls[0] == "game":
                rel = cls[1]
                dst = os.path.join(mod_dir, "game_files", rel.replace("/", os.sep))
                game_files.append(rel)
            else:
                _, pak_name, rel = cls
                dst = os.path.join(mod_dir, "paks", pak_name, rel.replace("/", os.sep))
                pak_files.setdefault(pak_name, []).append(rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(full, dst)
    except Exception:
        shutil.rmtree(mod_dir, ignore_errors=True)
        raise

    return _finalize_file_overlay_mod(mod_id, mod_dir, base_name, pak_files, game_files, source=folder_path)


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
    """Return (pak_overlays, file_owners, game_files_map, enabled_ssl_patch_mods, enabled_mod_ids)."""
    mods = list_mods()
    pak_overlays = {p: {} for p in SUPPORTED_PAKS}
    owners = {}
    game_files_map = {}
    ssl_mods = []
    enabled_ids = []
    for m in mods:
        if not m["enabled"]:
            continue
        enabled_ids.append(m["id"])
        if m["type"] == "ssl_patch":
            ssl_mods.append(m)
        else:
            for pak_name, rels in get_mod_pak_files(m).items():
                if pak_name not in pak_overlays:
                    pak_overlays[pak_name] = {}
                for rel in rels:
                    fp = _resolve_stored_pak_file(m["_dir"], pak_name, rel)
                    if fp:
                        with open(fp, "rb") as f:
                            pak_overlays[pak_name][rel] = f.read()
                        owners.setdefault((pak_name, rel), []).append(m["name"])
            for rel in get_mod_game_files(m):
                fp = os.path.join(m["_dir"], "game_files", rel.replace("/", os.sep))
                if os.path.isfile(fp):
                    game_files_map[rel] = fp
                    owners.setdefault(("root", rel), []).append(m["name"])
    return pak_overlays, owners, game_files_map, ssl_mods, enabled_ids


def analyze_conflicts(ssl_patch_paths_by_name=None):
    """Analyze overlaps across enabled file_overlay mods (all paks + root/) and dynamic ssl_patch mods."""
    mods = list_mods()
    owners = {}
    for m in mods:
        if not m["enabled"] or m["type"] != "file_overlay":
            continue
        for pak_name, rels in get_mod_pak_files(m).items():
            for rel in rels:
                owners.setdefault((pak_name, rel), []).append(m["name"])
        for rel in get_mod_game_files(m):
            owners.setdefault(("root", rel), []).append(m["name"])

    patch_map = {}
    for mname, paths in (ssl_patch_paths_by_name or {}).items():
        for p in paths:
            patch_map.setdefault(("default_other.pak", p), []).append(mname)

    report = []
    for (target, path), mod_names in sorted(owners.items()):
        patchers = patch_map.get((target, path), [])
        display_path = path if target == "default_other.pak" else f"[{target}] {path}"
        if len(mod_names) > 1:
            winner = mod_names[-1]
            if patchers:
                winner = f"{winner} + {', '.join(patchers)} (динамически поверх)"
            report.append({
                "path": display_path,
                "mods": mod_names + patchers,
                "winner": winner,
                "kind": "conflict",
            })
        elif patchers:
            report.append({
                "path": display_path,
                "mods": mod_names + patchers,
                "winner": f"{mod_names[0]} + {', '.join(patchers)} (совместимо)",
                "kind": "auto_merge",
            })
    return report
