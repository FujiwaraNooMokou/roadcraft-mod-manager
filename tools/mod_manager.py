"""Universal RoadCraft Mod Manager CLI & Core Engine.

Automatically detects game updates, backs up vanilla paks, builds file_overlay
and dynamic ssl_patch mods, regenerates .pak.cache, and safely restores vanilla.

Usage:
  python -I tools/mod_manager.py status               # read-only state check
  python -I tools/mod_manager.py check [--force]      # refresh & build & verify (no install)
  python -I tools/mod_manager.py install [--force]    # refresh & build & verify & install
  python -I tools/mod_manager.py uninstall            # safely restore vanilla paks
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS_DIR)
sys.path.insert(0, TOOLS_DIR)

import mod_builder
import mod_registry
import pak_cache
import sslbin_classdb

PAK_RELPATHS = {
    "default_ssl.pak": os.path.join("root", "paks", "client", "default", "default_ssl.pak"),
    "default_other.pak": os.path.join("root", "paks", "client", "default", "default_other.pak"),
    "resources.pak": os.path.join("root", "paks", "client", "resources.pak"),
}
NON_RETAIL_RELPATH = os.path.join("root", "paks", "client", "default", "default_non_retail_resources.pak")

BACKUP_DIR = os.path.join(ROOT, "backup")
BUILD_DIR = os.path.join(ROOT, "build")
CORPUS_DIR = os.path.join(ROOT, "corpus", "release")
SSL_SRC_DIR = os.path.join(ROOT, "ssl_src")
CLASSDB_PATH = os.path.join(ROOT, "analysis", "classdb.json")
STATE_PATH = os.path.join(BACKUP_DIR, "state.json")


def find_default_game_dir():
    env_dir = os.environ.get("ROADCRAFT_DIR", "").strip()
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    candidates = [
        r"C:\Program Files (x86)\Steam\steamapps\common\RoadCraft",
        r"C:\Program Files\Steam\steamapps\common\RoadCraft",
    ]
    for drive in ("D", "E", "F", "G", "C"):
        candidates.append(rf"{drive}:\SteamLibrary\steamapps\common\RoadCraft")
        candidates.append(rf"{drive}:\Games\Steam\steamapps\common\RoadCraft")
    for p in candidates:
        if os.path.isdir(p):
            return p
    return candidates[0]


DEFAULT_GAME_DIR = find_default_game_dir()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_game_running():
    try:
        out = subprocess.check_output(
            ["tasklist", "/NH", "/FO", "CSV"],
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
        )
    except Exception:
        return False
    for line in out.splitlines():
        if not line.strip():
            continue
        name = line.split(",", 1)[0].strip('"').lower()
        if name.startswith("roadcraft"):
            return True
    return False


def load_state():
    if os.path.isfile(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_state(state):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)


def is_pak_modded(pak_name, path, state=None):
    """Determine whether a game pak was modified by this manager (via state hash or known SSL markers)."""
    if not os.path.isfile(path):
        return None
    st = state if state is not None else load_state()
    built_hash = st.get("build_sha256", {}).get(pak_name)
    backup_hash = st.get("backup_sha256", {}).get(pak_name)
    if built_hash and built_hash != backup_hash:
        if sha256_file(path) == built_hash:
            return True
    # Also check for installed ssl_patch markers if state.json was reset
    for m in mod_registry.list_mods():
        if m["type"] != "ssl_patch":
            continue
        if pak_name == "default_ssl.pak" and m.get("new_modules"):
            marker = "ssl/" + m["new_modules"][0].rsplit(".", 1)[0] + "_release.sslbin"
            with zipfile.ZipFile(path, "r") as z:
                if marker in z.namelist():
                    return True
        elif pak_name == "resources.pak" and m.get("new_modules"):
            marker = "ssl/" + m["new_modules"][0] + ".resource"
            with zipfile.ZipFile(path, "r") as z:
                if marker in z.namelist():
                    return True
        elif pak_name == "default_other.pak" and m.get("keymap_commands"):
            cmd_name = m["keymap_commands"][0][0]
            with zipfile.ZipFile(path, "r") as z:
                data = z.read(mod_builder.KEYMAP).decode("utf-8", "replace")
                if cmd_name in data:
                    return True
    return False


def files_same(a, b):
    if not (os.path.isfile(a) and os.path.isfile(b)):
        return False
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    return sha256_file(a) == sha256_file(b)


def game_pak_path(game_dir, pak_name):
    return os.path.join(game_dir, PAK_RELPATHS[pak_name])


def inspect_all(game_dir):
    state = load_state()
    info = {}
    for name in PAK_RELPATHS:
        gp = game_pak_path(game_dir, name)
        bp = os.path.join(BACKUP_DIR, name)
        mp = os.path.join(BUILD_DIR, name)
        g_exists = os.path.isfile(gp)
        b_exists = os.path.isfile(bp)
        m_exists = os.path.isfile(mp)
        g_modded = is_pak_modded(name, gp, state=state) if g_exists else None
        b_modded = is_pak_modded(name, bp, state={}) if b_exists else None
        info[name] = {
            "game_path": gp,
            "backup_path": bp,
            "build_path": mp,
            "game_exists": g_exists,
            "backup_exists": b_exists,
            "build_exists": m_exists,
            "game_modded": g_modded,
            "backup_modded": b_modded,
            "game_size": os.path.getsize(gp) if g_exists else 0,
            "backup_size": os.path.getsize(bp) if b_exists else 0,
            "build_size": os.path.getsize(mp) if m_exists else 0,
            "game_matches_backup": files_same(gp, bp) if (g_exists and b_exists) else False,
            "game_matches_build": files_same(gp, mp) if (g_exists and m_exists) else False,
        }
    return info


def cmd_status(game_dir):
    print(f"Игра: {game_dir}")
    if not os.path.isdir(game_dir):
        print("ОШИБКА: папка игры не найдена. Укажите путь через --game или ROADCRAFT_DIR.")
        return 2
    print(f"Процесс RoadCraft: {'ЗАПУЩЕН' if is_game_running() else 'не запущен'}")
    info = inspect_all(game_dir)
    print()
    for name, d in info.items():
        if not d["game_exists"]:
            st = "ОТСУТСТВУЕТ В ИГРЕ"
        elif d["game_modded"]:
            st = "МОДЫ УСТАНОВЛЕНЫ" + (" (совпадает с build/)" if d["game_matches_build"] else " (отличается от build/)")
        else:
            if d["game_matches_backup"]:
                st = "ОРИГИНАЛ (совпадает с backup/)"
            elif d["backup_exists"]:
                st = "ОРИГИНАЛ (НОВЕЕ / ОТЛИЧАЕТСЯ от backup/ — игра обновилась!)"
            else:
                st = "ОРИГИНАЛ (backup/ отсутствует)"
        print(f"  {name:<20} {st}")
    return 0


def verify_cache_format(game_dir):
    print("[1/3] Проверка формата .cache текущей версии игры...")
    for name in PAK_RELPATHS:
        gp = game_pak_path(game_dir, name)
        gc = gp + ".cache"
        if not os.path.isfile(gc):
            continue
        gen = pak_cache.build_cache(gp)
        with open(gc, "rb") as f:
            orig = f.read()
        if gen != orig:
            raise SystemExit(
                f"ОШИБКА: формат {name}.cache изменился в обновлении игры! "
                f"(сгенерировано {len(gen)} байт, в игре {len(orig)} байт). Установка остановлена."
            )
        print(f"  OK: {name}.cache совпадает побайтно ({len(orig)} байт)")


def refresh_backup(game_dir):
    verify_cache_format(game_dir)
    print("[2/3] Обновление backup/ свежими оригиналами игры...")
    os.makedirs(BACKUP_DIR, exist_ok=True)
    backup_hashes = {}
    for name in PAK_RELPATHS:
        gp = game_pak_path(game_dir, name)
        gc = gp + ".cache"
        if is_pak_modded(name, gp):
            raise SystemExit(f"ОШИБКА: {gp} уже содержит моды, нельзя сохранять его в backup/!")
        dst_pak = os.path.join(BACKUP_DIR, name)
        dst_cache = dst_pak + ".cache"
        shutil.copy2(gp, dst_pak)
        if os.path.isfile(gc):
            shutil.copy2(gc, dst_cache)
        else:
            with open(dst_cache, "wb") as f:
                f.write(pak_cache.build_cache(dst_pak))
        backup_hashes[name] = sha256_file(dst_pak)
        print(f"  backup/{name} обновлён ({os.path.getsize(dst_pak)} байт)")

    state = load_state()
    state["backup_sha256"] = backup_hashes
    state["backup_updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    state["ssl_db_matches_backup"] = False
    save_state(state)


def refresh_ssl_corpus_and_db(game_dir):
    print("[3/3] Распаковка SSL-корпуса, исходников и пересборка analysis/classdb.json...")
    tmp_corpus = CORPUS_DIR + "_new"
    if os.path.exists(tmp_corpus):
        shutil.rmtree(tmp_corpus)
    os.makedirs(tmp_corpus, exist_ok=True)
    count_bin = 0
    with zipfile.ZipFile(os.path.join(BACKUP_DIR, "default_ssl.pak"), "r") as z:
        for entry in z.infolist():
            if entry.filename.endswith("_release.sslbin"):
                out_path = os.path.join(tmp_corpus, entry.filename.replace("/", os.sep))
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                with z.open(entry) as src, open(out_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                count_bin += 1
    if os.path.exists(CORPUS_DIR):
        shutil.rmtree(CORPUS_DIR)
    os.replace(tmp_corpus, CORPUS_DIR)
    print(f"  Распаковано {count_bin} файлов _release.sslbin")

    non_retail = os.path.join(game_dir, NON_RETAIL_RELPATH)
    if not os.path.isfile(non_retail):
        raise SystemExit(f"ОШИБКА: не найден {non_retail} (нужен для компиляции SSL-модов).")
    tmp_src = SSL_SRC_DIR + "_new"
    if os.path.exists(tmp_src):
        shutil.rmtree(tmp_src)
    os.makedirs(tmp_src, exist_ok=True)
    count_src = 0
    with zipfile.ZipFile(non_retail, "r") as z:
        for entry in z.infolist():
            if entry.filename.endswith((".ssc", ".ssl")):
                out_path = os.path.join(tmp_src, entry.filename.replace("/", os.sep))
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                with z.open(entry) as src, open(out_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                count_src += 1
    if os.path.exists(SSL_SRC_DIR):
        shutil.rmtree(SSL_SRC_DIR)
    os.replace(tmp_src, SSL_SRC_DIR)
    print(f"  Распаковано {count_src} исходников (.ssc/.ssl)")

    db = sslbin_classdb.build(CORPUS_DIR)
    sslbin_classdb.add_source_attrs(db, SSL_SRC_DIR)
    os.makedirs(os.path.dirname(CLASSDB_PATH), exist_ok=True)
    tmp_db = CLASSDB_PATH + ".tmp"
    with open(tmp_db, "w", encoding="utf-8") as f:
        json.dump(db, f)
    os.replace(tmp_db, CLASSDB_PATH)
    print(f"  Классов в базе: {len(db) - ('__dups__' in db)}, дубликатов: {len(db.get('__dups__', {}))}")

    state = load_state()
    state["ssl_db_matches_backup"] = True
    save_state(state)


def run_build_and_verify(game_dir, force_ssl_db=False):
    pak_overlays, _, game_files_map, ssl_mods, enabled_ids = mod_registry.collect_enabled_mods()
    if not enabled_ids:
        print("\nНет включённых модов — сборка не требуется (будут использованы оригиналы).")
        return {"built_paks": [], "game_files": {}, "enabled_ids": []}

    need_ssl_db = any(m.get("new_modules") or m.get("entry_hooks") for m in ssl_mods)
    state = load_state()
    if need_ssl_db and (
        force_ssl_db
        or not state.get("ssl_db_matches_backup")
        or not os.path.isfile(CLASSDB_PATH)
        or not os.path.isdir(SSL_SRC_DIR)
    ):
        refresh_ssl_corpus_and_db(game_dir)

    pak_file_count = sum(len(v) for v in pak_overlays.values())
    print("\nСборка и проверка модов...")
    print(
        f"  Активных модов: {len(enabled_ids)} "
        f"(SSL/патч: {len(ssl_mods)}, файлов в .pak: {pak_file_count}, файлов в root/: {len(game_files_map)})"
    )

    built_paks = mod_builder.build_paks(
        orig_ssl=os.path.join(BACKUP_DIR, "default_ssl.pak"),
        orig_res=os.path.join(BACKUP_DIR, "resources.pak"),
        orig_other=os.path.join(BACKUP_DIR, "default_other.pak"),
        out_dir=BUILD_DIR,
        pak_overlays=pak_overlays,
        ssl_patch_mods=ssl_mods,
        dbpath=CLASSDB_PATH if need_ssl_db else None,
        ssl_src_dir=SSL_SRC_DIR if need_ssl_db else None,
    )

    print("\nФинальная проверка собранных паков...")
    build_hashes = {}
    for name in built_paks:
        bp = os.path.join(BUILD_DIR, name)
        cache_bytes = pak_cache.build_cache(bp)
        if not cache_bytes:
            raise SystemExit(f"ОШИБКА: пустой кэш для build/{name}!")
        build_hashes[name] = sha256_file(bp)
        print(f"  OK: build/{name} валиден (cache: {len(cache_bytes)} байт)")

    state = load_state()
    state["build_sha256"] = build_hashes
    state["build_updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    state["build_enabled_mods"] = enabled_ids
    save_state(state)
    print("\nВСЕ ПРОВЕРКИ ПРОЙДЕНЫ: сборка совместима с текущей версией игры.")
    return {"built_paks": built_paks, "game_files": game_files_map, "enabled_ids": enabled_ids}


def prepare_and_build(game_dir, force=False):
    if not os.path.isdir(game_dir):
        raise SystemExit(f"ОШИБКА: папка игры не найдена: {game_dir}")
    info = inspect_all(game_dir)
    modded_flags = [d["game_modded"] for d in info.values()]
    if any(x is None for x in modded_flags):
        raise SystemExit("ОШИБКА: не все .pak-файлы найдены в папке игры.")

    need_refresh = force
    any_modded = any(modded_flags)
    if any_modded:
        for name, d in info.items():
            if not d["game_modded"] and not d["game_matches_backup"]:
                raise SystemExit(
                    f"ОШИБКА: смешанное состояние — {name} обновился в игре, пока другие паки с модами. "
                    "Выполните проверку целостности файлов в Steam, затем повторите."
                )
        print("В игре уже установлены моды. Используем существующий backup/ для пересборки.")
        if any(not d["backup_exists"] or d["backup_modded"] for d in info.values()):
            raise SystemExit(
                "ОШИБКА: backup/ отсутствует или повреждён, а в игре уже стоят моды. "
                "Сделайте проверку целостности файлов в Steam, затем повторите."
            )
    else:
        if not all(d["game_matches_backup"] for d in info.values()):
            print("Обнаружено обновление игры (или первый запуск)! Обновляем backup/...")
            need_refresh = True
        else:
            print("Оригиналы в игре совпадают с backup/. Обновление игры не обнаружено.")

    if need_refresh:
        if any_modded:
            raise SystemExit("ОШИБКА: нельзя обновлять backup/ из игры, пока установлены моды (сначала выполните uninstall).")
        refresh_backup(game_dir)

    return run_build_and_verify(game_dir, force_ssl_db=force)


def cmd_check(game_dir, force=False):
    prepare_and_build(game_dir, force=force)
    print("\nРежим check: файлы игры НЕ изменялись. Для установки выполните команду 'install'.")
    return 0


def _cleanup_empty_dirs(game_dir, rel_paths):
    """Remove empty subdirectories created under <game_dir>/root/ without touching root/ itself."""
    root_abs = os.path.abspath(os.path.join(game_dir, "root"))
    paks_abs = os.path.abspath(os.path.join(root_abs, "paks"))
    dirs = set()
    for rel in rel_paths:
        d = os.path.dirname(os.path.abspath(os.path.join(game_dir, rel.replace("/", os.sep))))
        while d.startswith(root_abs + os.sep) and not (d == paks_abs or d.startswith(paks_abs + os.sep)):
            dirs.add(d)
            d = os.path.dirname(d)
    for d in sorted(dirs, key=len, reverse=True):
        try:
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass


def _sync_game_files(game_dir, game_files_map):
    """Sync loose mod files under <game_dir>/root/... (fast skip for unchanged large files)."""
    state = load_state()
    prev_files = set(state.get("installed_game_files") or [])
    new_files = set(game_files_map.keys())
    stale = sorted(prev_files - new_files)

    removed = 0
    for rel in stale:
        dst = os.path.join(game_dir, rel.replace("/", os.sep))
        if os.path.isfile(dst):
            os.remove(dst)
            removed += 1
    if stale:
        _cleanup_empty_dirs(game_dir, stale)

    copied = 0
    skipped = 0
    for rel, src in sorted(game_files_map.items()):
        dst = os.path.join(game_dir, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isfile(dst):
            s_st, d_st = os.stat(src), os.stat(dst)
            if s_st.st_size == d_st.st_size and int(s_st.st_mtime) == int(d_st.st_mtime):
                skipped += 1
                continue
        shutil.copy2(src, dst)
        copied += 1

    if copied or skipped or removed:
        print(f"  Файлы игры (root/...): скопировано {copied}, уже актуальны {skipped}, удалено {removed}")
    return sorted(new_files)


def _remove_installed_game_files(game_dir):
    state = load_state()
    prev_files = list(state.get("installed_game_files") or [])
    if not prev_files:
        return 0
    removed = 0
    for rel in prev_files:
        dst = os.path.join(game_dir, rel.replace("/", os.sep))
        if os.path.isfile(dst):
            os.remove(dst)
            removed += 1
    _cleanup_empty_dirs(game_dir, prev_files)
    if removed:
        print(f"  Удалено {removed} внешних файлов модов из root/...")
    return removed


def cmd_install(game_dir, force=False):
    if is_game_running():
        raise SystemExit("ОШИБКА: сначала закройте RoadCraft!")
    res = prepare_and_build(game_dir, force=force)
    built_set = set(res["built_paks"])
    game_files_map = res.get("game_files") or {}

    if not built_set and not game_files_map:
        return cmd_uninstall(game_dir)

    print("\nУстановка собранных паков в игру и генерация .cache...")
    for name in PAK_RELPATHS:
        dst = game_pak_path(game_dir, name)
        dst_cache = dst + ".cache"
        if name in built_set:
            src = os.path.join(BUILD_DIR, name)
            shutil.copy2(src, dst)
            cache_bytes = pak_cache.build_cache(dst)
            with open(dst_cache, "wb") as f:
                f.write(cache_bytes)
            print(f"  Установлен {name} (+ .cache {len(cache_bytes)} байт)")
        else:
            bp = os.path.join(BACKUP_DIR, name)
            bc = bp + ".cache"
            if not files_same(dst, bp):
                shutil.copy2(bp, dst)
                if os.path.isfile(bc):
                    shutil.copy2(bc, dst_cache)
                else:
                    with open(dst_cache, "wb") as f:
                        f.write(pak_cache.build_cache(dst))
                print(f"  Восстановлен оригинал {name}")

    installed_game_files = _sync_game_files(game_dir, game_files_map)

    state = load_state()
    state["installed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    state["installed_mods"] = res["enabled_ids"]
    state["installed_game_files"] = installed_game_files
    save_state(state)
    print("\nГотово! Выбранные моды безопасно применены.")
    return 0


def cmd_uninstall(game_dir):
    if is_game_running():
        raise SystemExit("ОШИБКА: сначала закройте RoadCraft!")
    if not os.path.isdir(game_dir):
        raise SystemExit(f"ОШИБКА: папка игры не найдена: {game_dir}")

    info = inspect_all(game_dir)
    modded_flags = [d["game_modded"] for d in info.values()]
    if any(x is None for x in modded_flags):
        raise SystemExit("ОШИБКА: не все .pak-файлы найдены в папке игры.")

    state = load_state()
    has_game_files = bool(state.get("installed_game_files"))
    if not any(modded_flags) and not has_game_files:
        print("Моды уже не установлены (в игре оригинальные файлы). Откат не требуется, файлы игры не тронуты.")
        return 0

    if any(modded_flags):
        for name, d in info.items():
            if not d["backup_exists"]:
                raise SystemExit(f"ОШИБКА: не найден backup/{name}. Восстановите игру через проверку файлов в Steam.")
            if d["backup_modded"]:
                raise SystemExit(f"ОШИБКА: backup/{name} сам содержит моды! Восстановите игру через проверку файлов в Steam.")
            if not d["game_modded"] and not d["game_matches_backup"]:
                raise SystemExit(
                    f"ОШИБКА: {name} в игре уже обновлён, а другие паки с модами. "
                    "Восстановите игру через проверку файлов в Steam."
                )

        print("Восстановление оригинальных файлов из backup/...")
        for name in PAK_RELPATHS:
            bp = os.path.join(BACKUP_DIR, name)
            bc = bp + ".cache"
            gp = game_pak_path(game_dir, name)
            gc = gp + ".cache"
            shutil.copy2(bp, gp)
            if os.path.isfile(bc):
                shutil.copy2(bc, gc)
            else:
                with open(gc, "wb") as f:
                    f.write(pak_cache.build_cache(gp))
            print(f"  Восстановлен {name} (+ .cache)")

    _remove_installed_game_files(game_dir)

    state = load_state()
    state["installed_mods"] = []
    state["installed_game_files"] = []
    save_state(state)
    print("\nГотово! Все моды удалены, оригинальные файлы игры восстановлены.")
    return 0


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Универсальный менеджер модов для RoadCraft")
    p.add_argument("action", choices=["status", "check", "install", "update", "uninstall", "restore"])
    p.add_argument("--game", default=DEFAULT_GAME_DIR, help="Путь к папке игры RoadCraft")
    p.add_argument("--force", action="store_true", help="Принудительно пересобрать корпус и базу классов")
    args = p.parse_args()

    if args.action == "status":
        sys.exit(cmd_status(args.game))
    elif args.action == "check":
        sys.exit(cmd_check(args.game, force=args.force))
    elif args.action in ("install", "update"):
        sys.exit(cmd_install(args.game, force=args.force))
    elif args.action in ("uninstall", "restore"):
        sys.exit(cmd_uninstall(args.game))


if __name__ == "__main__":
    main()
