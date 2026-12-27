"""Savegame backup & restore manager for RoadCraft.

Automatically locates %LOCALAPPDATA%\\Saber\\RoadCraftGame\\storage\\steam\\user\\<SteamID>\\Main\\save
and manages compressed snapshots of SLOT_* directories under save_backups/.
"""
import json
import os
import re
import shutil
import time
import zipfile

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS_DIR)
SAVE_BACKUPS_DIR = os.path.join(ROOT, "save_backups")
INDEX_PATH = os.path.join(SAVE_BACKUPS_DIR, "index.json")

SLOT_RE = re.compile(r"^SLOT_\d+$", re.IGNORECASE)


def find_default_save_dir():
    """Auto-detect RoadCraft's Main\\save directory under %LOCALAPPDATA%."""
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return ""
    base = os.path.join(local, "Saber", "RoadCraftGame", "storage", "steam", "user")
    if not os.path.isdir(base):
        return ""
    candidates = []
    for entry in os.listdir(base):
        cand = os.path.join(base, entry, "Main", "save")
        if os.path.isdir(cand):
            candidates.append(cand)
    if not candidates:
        return ""
    # Pick the most recently modified save directory if multiple Steam users exist
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0]


def _slot_stats(slot_path):
    files = 0
    total = 0
    latest_mtime = os.path.getmtime(slot_path)
    for r, _, fns in os.walk(slot_path):
        for fn in fns:
            fp = os.path.join(r, fn)
            try:
                st = os.stat(fp)
                files += 1
                total += st.st_size
                if st.st_mtime > latest_mtime:
                    latest_mtime = st.st_mtime
            except OSError:
                pass
    return files, total, latest_mtime


def list_live_slots(save_dir):
    """Return list of live SLOT_* dicts inside save_dir."""
    if not save_dir or not os.path.isdir(save_dir):
        return []
    slots = []
    for entry in sorted(os.listdir(save_dir)):
        full = os.path.join(save_dir, entry)
        if os.path.isdir(full) and SLOT_RE.match(entry):
            fcount, size, mtime = _slot_stats(full)
            slots.append({
                "name": entry,
                "path": full,
                "files": fcount,
                "size": size,
                "mtime": mtime,
                "mtime_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
            })
    return slots


def _load_index():
    if os.path.isfile(INDEX_PATH):
        try:
            with open(INDEX_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [x for x in data if os.path.isfile(os.path.join(SAVE_BACKUPS_DIR, x.get("zip_file", "")))]
        except Exception:
            pass
    return []


def _save_index(items):
    os.makedirs(SAVE_BACKUPS_DIR, exist_ok=True)
    tmp = INDEX_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
    os.replace(tmp, INDEX_PATH)


def list_backups():
    """Return saved backup records, newest first."""
    items = _load_index()
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return items


def create_backup(save_dir, slots=None, label="", active_mods=None):
    """Create a compressed backup of selected SLOT_* folders (or all SLOT_* if slots is None)."""
    live = list_live_slots(save_dir)
    if not live:
        raise ValueError(f"В папке '{save_dir}' не найдены слоты сохранений (SLOT_0, SLOT_1, ...).")
    selected = [s for s in live if (slots is None or s["name"] in slots)]
    if not selected:
        raise ValueError("Не выбрано ни одного слота для резервного копирования.")

    os.makedirs(SAVE_BACKUPS_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    bid = f"save_{ts}"
    i = 2
    while os.path.exists(os.path.join(SAVE_BACKUPS_DIR, f"{bid}.zip")):
        bid = f"save_{ts}_{i}"
        i += 1

    zip_name = f"{bid}.zip"
    zip_path = os.path.join(SAVE_BACKUPS_DIR, zip_name)
    tmp_zip = zip_path + ".tmp"

    file_count = 0
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for s in selected:
            for r, _, fns in os.walk(s["path"]):
                for fn in fns:
                    fp = os.path.join(r, fn)
                    rel = os.path.relpath(fp, save_dir).replace("\\", "/")
                    z.write(fp, rel)
                    file_count += 1
    os.replace(tmp_zip, zip_path)

    rec = {
        "id": bid,
        "label": label.strip() or f"Бэкап ({', '.join(s['name'] for s in selected)})",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "slots": [s["name"] for s in selected],
        "file_count": file_count,
        "zip_size": os.path.getsize(zip_path),
        "zip_file": zip_name,
        "active_mods": list(active_mods or []),
    }
    items = _load_index()
    items.append(rec)
    _save_index(items)
    return rec


def restore_backup(backup_id, save_dir, auto_safety_backup=True, active_mods=None):
    """Restore SLOT_* folders from a backup zip into save_dir.

    Creates an automatic safety backup of the affected live slots first.
    """
    if not save_dir or not os.path.isdir(save_dir):
        raise ValueError(f"Папка сохранений не найдена: {save_dir}")

    items = _load_index()
    rec = next((x for x in items if x["id"] == backup_id), None)
    if not rec:
        raise ValueError(f"Бэкап '{backup_id}' не найден.")

    zip_path = os.path.join(SAVE_BACKUPS_DIR, rec["zip_file"])
    if not os.path.isfile(zip_path):
        raise ValueError(f"Файл бэкапа отсутствует: {zip_path}")

    slots_in_zip = rec.get("slots", [])
    if not slots_in_zip:
        raise ValueError("В метаданных бэкапа нет списка слотов.")

    safety_rec = None
    if auto_safety_backup:
        live_names = {s["name"] for s in list_live_slots(save_dir)}
        overlap = [s for s in slots_in_zip if s in live_names]
        if overlap:
            safety_rec = create_backup(
                save_dir,
                slots=overlap,
                label=f"[Авто] Перед откатом к '{rec['label']}'",
                active_mods=active_mods,
            )

    # Extract each slot cleanly (only replacing the backed-up SLOT_* directories)
    for slot_name in slots_in_zip:
        if not SLOT_RE.match(slot_name):
            raise ValueError(f"Некорректное имя слота в бэкапе: {slot_name}")
        target_slot = os.path.join(save_dir, slot_name)
        if os.path.isdir(target_slot):
            shutil.rmtree(target_slot)
        os.makedirs(target_slot, exist_ok=True)

    restored_files = 0
    with zipfile.ZipFile(zip_path, "r") as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            parts = info.filename.replace("\\", "/").split("/")
            if not parts or parts[0] not in slots_in_zip:
                continue
            dst = os.path.join(save_dir, *parts)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(info) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
            restored_files += 1

    return rec, restored_files, safety_rec


def rename_backup(backup_id, new_label):
    items = _load_index()
    for x in items:
        if x["id"] == backup_id:
            x["label"] = new_label.strip() or x["label"]
            _save_index(items)
            return True
    return False


def delete_backup(backup_id):
    items = _load_index()
    rec = next((x for x in items if x["id"] == backup_id), None)
    if not rec:
        return False
    zp = os.path.join(SAVE_BACKUPS_DIR, rec["zip_file"])
    if os.path.isfile(zp):
        os.remove(zp)
    items = [x for x in items if x["id"] != backup_id]
    _save_index(items)
    return True
