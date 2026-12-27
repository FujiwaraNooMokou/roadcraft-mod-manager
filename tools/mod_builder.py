"""Generic RoadCraft pak & dynamic SSL mod builder.

Builds build/default_other.pak (and, when any ssl_patch mod is active,
build/default_ssl.pak + build/resources.pak) from clean vanilla backups,
applying enabled file-overlay mods in load order and then dynamically patching
any enabled ssl_patch mods on top.
"""
import json
import os
import struct
import sys
import zipfile

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS_DIR)
sys.path.insert(0, TOOLS_DIR)

import sslbin_canon
import sslc
from pak_patch import rebuild
from sslbin_classdb import class_entries
from sslbin_model import Module

KEYMAP = "ssl/input/keymap_project.sso"
TRUCKS = "ssl/autogen_designer_wizard/trucks/"


def module_name(rel):
    return rel.rsplit(".", 1)[0].replace("/", ".")


def resource_of(res_names, module):
    base = "ssl/" + module.replace(".", "/")
    for ext in ("ssc", "ssl"):
        if f"{base}.{ext}.resource" in res_names:
            return f"{base}.{ext}.resource"
    raise SystemExit(f"no descriptor for imported module {module}")


def descriptor(module, base, ext, links):
    lines = [
        "__configurations: []", "__display_modes: []", "__launch_modes: []", "__platforms: []",
        "__type: res_desc_ssl", "isClientReplicaModule: false", "isServerReplicaModule: false", "links:",
    ]
    lines += [f"- {l}" for l in links]
    lines += [
        f"moduleName: {module}", "replicas: []", "spdbDebug: ''", "spdbProfile: ''", "spdbRelease: ''",
        f"ssl: {base}.{ext}", f"sslbinDebug: {base}_debug.sslbin", f"sslbinProfile: {base}_profile.sslbin",
        f"sslbinRelease: {base}_release.sslbin",
    ]
    return ("\r\n".join(lines) + "\r\n").encode()


def add_links(desc, links):
    lines = desc.decode().split("\r\n")
    i = lines.index("links:") + 1
    j = i
    while lines[j].startswith("- "):
        j += 1
    lines[i:j] = [f"- {l}" for l in sorted(set(l[2:] for l in lines[i:j]) | set(links))]
    return "\r\n".join(lines).encode()


def check_patched(rel, body, orig, allowed):
    """Verify patched module keeps identical class layout and only changes allowed functions."""
    a = sslbin_canon.canon(sslbin_canon.from_bytes(body))
    b = sslbin_canon.canon(sslbin_canon.from_bytes(orig))
    if a["classes"] != b["classes"]:
        for p, x, y in sslbin_canon.diff(a["classes"], b["classes"]):
            print(f"   {p}: ours {x} | orig {y}")
        raise SystemExit(f"{rel}: class layout differs from the original")
    if len(a["funcs"]) != len(b["funcs"]):
        raise SystemExit(f"{rel}: function count differs")
    changed = []
    for fa, fb in zip(a["funcs"], b["funcs"]):
        if fa != fb:
            if fa[0] not in allowed:
                for p, x, y in sslbin_canon.diff(fa, fb):
                    print(f"   {p}: ours {x} | orig {y}")
                raise SystemExit(f"{rel}: unexpected change in {fa[0]}")
            changed.append(fa[0])
    return changed


def apply_entry_hooks(vanilla_src, hooks):
    """Apply declarative entry_hooks onto a vanilla game .ssc source string."""
    lines = vanilla_src.replace("\r\n", "\n").split("\n")
    for h in hooks:
        imp_mod = h.get("import")
        if imp_mod:
            imp_line = f"import {imp_mod}"
            if imp_line not in lines:
                imp_indices = [i for i, l in enumerate(lines) if l.startswith("import ")]
                if not imp_indices:
                    raise SystemExit(f"entry_hook: import block not found in {h['target']}")
                inserted = False
                for idx in imp_indices:
                    if lines[idx] > imp_line:
                        lines.insert(idx, imp_line)
                        inserted = True
                        break
                if not inserted:
                    lines.insert(imp_indices[-1] + 1, imp_line)
        fn_name = h["function"]
        code_line = h["insert_before_end"]
        fn_sig = f"func {fn_name}("
        fn_idx = next((i for i, l in enumerate(lines) if l.strip().startswith(fn_sig)), None)
        if fn_idx is None:
            raise SystemExit(f"entry_hook: function {fn_name} not found in {h['target']}")
        end_idx = next((i for i in range(fn_idx + 1, len(lines)) if lines[i].strip() == "end"), None)
        if end_idx is None:
            raise SystemExit(f"entry_hook: end of {fn_name} not found in {h['target']}")
        lines.insert(end_idx, code_line)
    return "\r\n".join(lines)


def add_keymap_commands(data, commands):
    """Insert keymap commands as the first entries of Game/EagleCamera."""
    if not commands:
        return data
    lines = data.decode("utf-8").split("\r\n")
    at = [
        n for n in range(len(lines) - 2)
        if lines[n] == "         EagleCamera   =   {"
        and lines[n + 1].strip() == 'sslModule   =   "extensions.keymap.keymap_objects"'
        and lines[n + 2] == "            commands   =   {"
    ]
    if len(at) != 1:
        raise SystemExit("keymap: EagleCamera section not found")
    for name, device, key in reversed(commands):
        if any(l.strip().startswith(name + " ") for l in lines):
            raise SystemExit(f"keymap already has {name}")
        cmd = [
            f"{name}   =   {{",
            '   sslModule   =   "ssl.classes.input_actions"',
            "   cmd   =   {",
            "      multiDeviceShortcuts   =   [",
            "         {",
            "            shortcuts   =   [",
            "               {",
            "                  keys   =   [",
            f"                     {key}",
            "                  ]",
            f'                  deviceType   =   "{device}"',
            "               }",
            "            ]",
            "         }",
            "      ]",
            "   }",
            '   __type   =   "InputActionHold"',
            "}",
        ]
        lines[at[0] + 3:at[0] + 3] = [" " * 15 + l for l in cmd]
    return "\r\n".join(lines).encode("utf-8")


def truck_cls(truck, base=False):
    name = f"auto_base_{truck}" if base else f"auto_{truck}"
    return f"{TRUCKS}{'base/' if base else ''}{name}/{name}.cls"


def find_block(text, key, start=0):
    i = text.find(key + "   =   {", start)
    if i < 0:
        return None
    depth = 0
    for k in range(text.index("{", i), len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return text.rfind("\n", 0, i) + 1, k + 1


def route_donors(zo, custom_donors=None, skip_prefixes=None):
    custom_donors = custom_donors or {}
    skip_prefixes = tuple(skip_prefixes or ())
    donors, need = {}, {}
    for n in zo.namelist():
        parts = n[len(TRUCKS):].split("/")
        if not n.startswith(TRUCKS) or len(parts) != 2 or parts[1] != parts[0] + ".cls":
            continue
        truck = parts[0][len("auto_"):]
        if truck.startswith(("wheel_", "preview_", "trailer_")):
            continue
        text = zo.read(n).decode("utf-8", "replace")
        kind = text.split('truckType   =   "', 1)[1].split('"', 1)[0] if 'truckType   =   "' in text else None
        if kind is None:
            continue
        kind = "truck_light" if kind == "default" else kind
        routing = text.find("prop_route_following   =   {")
        if routing >= 0 and find_block(text, "MOVE_BY_POINTS", routing):
            donors.setdefault(kind, []).append(truck)
        elif not truck.startswith(skip_prefixes):
            need[truck] = kind

    def common(a, b):
        k = 0
        for x, y in zip(a.split("_"), b.split("_")):
            if x != y:
                break
            k += 1
        return k

    return {
        t: custom_donors.get(t) or max(sorted(donors[kind]), key=lambda d: common(t, d))
        for t, kind in sorted(need.items())
    }


def add_move_by_points(text, donor):
    def behaviours(t):
        b = find_block(t, "supportedBehivours", t.index("prop_route_following   =   {"))
        if b is None:
            raise SystemExit("supportedBehivours not found")
        return b

    ds, de = behaviours(donor)
    ms, me = find_block(donor[ds:de], "MOVE_BY_POINTS")
    move = donor[ds + ms:ds + me]
    rs, re_ = find_block(text, "prop_truck_rb")
    rb = text[rs:re_]
    ts, te = find_block(move, "truckSettings")
    settings = move[ts:te]
    for field in ("maxSteerSpeed", "backSteerSpeed"):
        key = f"\r\n      {field}   =   "
        val = rb.split(key, 1)[1].split("\r\n", 1)[0] if key in rb else "1"
        lines = [l for l in settings.split("\r\n") if l.strip().split(" ")[0] != field]
        lines.insert(-2, f"{' ' * 15}{field}   =   {val}")
        settings = "\r\n".join(lines)
    move = move[:ts] + settings + move[te:]
    if "prop_route_following   =   {" not in text:
        prop = (
            "   prop_route_following   =   {\r\n      isBaseTruck   =   False\r\n"
            f"      supportedBehivours   =   {{\r\n{move}\r\n      }}\r\n   }}\r\n"
        )
        return text[:re_ + 2] + prop + text[re_ + 2:]
    bs, be = behaviours(text)
    if find_block(text[bs:be], "MOVE_BY_POINTS"):
        return text
    close = text.rfind("\r\n", bs, be - 1) + 2
    return text[:close] + move + "\r\n" + text[close:]


def add_route_unit(sso):
    if "RouteFollowingUnit" in sso:
        return sso
    at = sso.find("\r\n   TruckPhantomModeUnit   =   {")
    if at < 0:
        at = sso.index("\r\n}\r\nisUnsecureMigration")
    return sso[:at] + "\r\n   RouteFollowingUnit   =   {\r\n   }" + sso[at:]


def find_ai_route_marker_template(zo, read_other):
    for n in zo.namelist():
        if not n.startswith(TRUCKS) or "/base/" in n or "/preview/" in n or not n.endswith(".cls"):
            continue
        t = read_other(n).decode("utf-8", "replace")
        pm = t.find("prop_markers   =   {")
        if pm < 0:
            continue
        b = find_block(t, "AiTruckOnRoute", pm)
        if b is not None:
            return t[b[0]:b[1]]
    return None


def add_ai_route_marker(text, ai_marker_block):
    if "AiTruckOnRoute   =   {" in text:
        return text
    pm = text.find("prop_markers   =   {")
    if pm >= 0:
        mb = find_block(text, "markers", pm)
        if mb is None:
            return text
        close = text.rfind("\r\n", mb[0], mb[1] - 1) + 2
        return text[:close] + ai_marker_block + "\r\n" + text[close:]
    anchor = find_block(text, "prop_route_following") or find_block(text, "prop_truck_rb")
    if anchor is None:
        return text
    block = (
        "   prop_markers   =   {\r\n"
        "      markers   =   {\r\n"
        f"{ai_marker_block}\r\n"
        "      }\r\n"
        "   }\r\n"
    )
    return text[:anchor[1] + 2] + block + text[anchor[1] + 2:]


def predict_ssl_patch_paths(orig_other, mod_meta):
    """Predict which internal paths inside default_other.pak an ssl_patch mod dynamically touches."""
    paths = []
    if mod_meta.get("keymap_commands"):
        paths.append(KEYMAP)
    tr = mod_meta.get("truck_routing") or {}
    if tr.get("enabled") and orig_other and os.path.isfile(orig_other):
        with zipfile.ZipFile(orig_other, "r") as zo:
            names = set(zo.namelist())
            donors = route_donors(zo, tr.get("route_donors"), tr.get("route_skip"))
            for target in donors:
                for path in (truck_cls(target), truck_cls(target, base=True)):
                    if path not in names:
                        continue
                    text = zo.read(path).decode("utf-8", "replace")
                    if "prop_route_following   =   {" not in text:
                        if "/base/" in path:
                            continue
                        sso = path[:-len(".cls")] + "_replicated.sso"
                        if sso in names:
                            paths.append(sso)
                    paths.append(path)
    return sorted(set(paths))


def build_paks(orig_ssl, orig_res, orig_other, out_dir, other_overlay=None,
               ssl_patch_mods=None, dbpath=None, ssl_src_dir=None, pak_overlays=None):
    """Build modified paks into out_dir. Returns list of built pak names."""
    os.makedirs(out_dir, exist_ok=True)
    ssl_patch_mods = list(ssl_patch_mods or [])
    overlays = {
        "default_ssl.pak": dict((pak_overlays or {}).get("default_ssl.pak") or {}),
        "resources.pak": dict((pak_overlays or {}).get("resources.pak") or {}),
        "default_other.pak": dict((pak_overlays or {}).get("default_other.pak") or {}),
    }
    if other_overlay:
        overlays["default_other.pak"].update(other_overlay)
    built = []

    # 1. Build default_ssl.pak and/or resources.pak (file overlays + dynamic ssl_patch)
    has_ssl_patch = any(m.get("new_modules") or m.get("entry_hooks") for m in ssl_patch_mods)
    ssl_overlay = overlays["default_ssl.pak"]
    res_overlay = overlays["resources.pak"]

    if has_ssl_patch or ssl_overlay or res_overlay:
        zs = zipfile.ZipFile(orig_ssl)
        zr = zipfile.ZipFile(orig_res)
        ssl_names = set(zs.namelist())
        res_names = set(zr.namelist())
        ssl_add, ssl_repl, res_add, res_repl = {}, {}, {}, {}

        for rel, data in ssl_overlay.items():
            if rel in ssl_names:
                ssl_repl[rel] = data
            else:
                ssl_add[rel] = data
        if ssl_overlay:
            print(f"overlay default_ssl.pak: {len(ssl_repl)} replaced, {len(ssl_add)} added from external mods")

        for rel, data in res_overlay.items():
            if rel in res_names:
                res_repl[rel] = data
            else:
                res_add[rel] = data
                res_names.add(rel)
        if res_overlay:
            print(f"overlay resources.pak: {len(res_repl)} replaced, {len(res_add)} added from external mods")

        if has_ssl_patch:
            db = json.load(open(dbpath, encoding="utf-8"))
            new_resources = {}
            hooks_by_target = {}

            for m in ssl_patch_mods:
                mod_dir = m["_dir"]
                for rel in m.get("new_modules", []):
                    src_path = os.path.join(mod_dir, "ssl", rel.replace("/", os.sep))
                    src = open(src_path, encoding="utf-8").read()
                    modname = module_name(rel)
                    body = sslc.compile_source(src, modname, db)
                    mod = Module("<new>", sslc.wrap(body))
                    for name, entry in class_entries(mod, modname):
                        if name in db:
                            raise SystemExit(f"{rel}: class {name} already exists in the game")
                        db[name] = entry
                    base = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                    path = "ssl/" + rel.rsplit(".", 1)[0]
                    for cfg in ("release", "profile"):
                        ssl_add[f"{path}_{cfg}.sslbin"] = sslc.wrap(body)
                    ext = rel.rsplit(".", 1)[1]
                    links = ["res://spdb/full.spdb.resource"] + [
                        "res://" + resource_of(res_names | set(new_resources.values()), imp)
                        for imp in sslc.P.parse(src).imports
                    ]
                    desc = f"{path}.{ext}.resource"
                    res_add[desc] = descriptor(modname, base, ext, sorted(links))
                    new_resources[modname] = desc
                    res_names.add(desc)
                    print(f"new     [{m['name']}] {rel}: {len(body)} bytes, classes {[n for n, _ in class_entries(mod, modname)]}")

                for h in m.get("entry_hooks", []):
                    hooks_by_target.setdefault(h["target"], []).append(h)

            for rel, hooks in hooks_by_target.items():
                vanilla_path = os.path.join(ssl_src_dir, "ssl", rel.replace("/", os.sep))
                if not os.path.isfile(vanilla_path):
                    raise SystemExit(f"entry_hook: vanilla source not found: {vanilla_path}")
                vanilla_src = open(vanilla_path, encoding="utf-8").read()
                patched_src = apply_entry_hooks(vanilla_src, hooks)
                modname = module_name(rel)
                body = sslc.compile_source(patched_src, modname, db)
                path = "ssl/" + rel.rsplit(".", 1)[0]
                orig = zs.read(f"{path}_release.sslbin")
                allowed = {h["function"] for h in hooks}
                changed = check_patched(rel, body, orig[16:], allowed)
                for cfg in ("release", "profile"):
                    hdr = zs.read(f"{path}_{cfg}.sslbin")[:16]
                    ssl_repl[f"{path}_{cfg}.sslbin"] = hdr[:12] + struct.pack("<I", len(body)) + body
                imports = sslc.P.parse(patched_src).imports
                desc = f"{path}.{rel.rsplit('.', 1)[1]}.resource"
                base_desc = res_repl.get(desc) or zr.read(desc)
                res_repl[desc] = add_links(
                    base_desc,
                    ["res://" + new_resources[im] for im in imports if im in new_resources],
                )
                print(f"patched {rel}: changed {changed}")

        zs.close()
        zr.close()
        if ssl_repl or ssl_add:
            print("wrote", rebuild(orig_ssl, os.path.join(out_dir, "default_ssl.pak"), ssl_repl, ssl_add), "build/default_ssl.pak")
            built.append("default_ssl.pak")
        if res_repl or res_add:
            print("wrote", rebuild(orig_res, os.path.join(out_dir, "resources.pak"), res_repl, res_add), "build/resources.pak")
            built.append("resources.pak")

    # 2. Build default_other.pak (file overlays + dynamic ssl_patch edits)
    overlay = overlays["default_other.pak"]
    has_other_patch = bool(overlay) or any(
        m.get("keymap_commands") or (m.get("truck_routing") or {}).get("enabled")
        for m in ssl_patch_mods
    )
    if orig_other and has_other_patch:
        zo = zipfile.ZipFile(orig_other)
        zo_names = set(zo.namelist())
        other_repl = {k: v for k, v in overlay.items() if k in zo_names}
        other_add = {k: v for k, v in overlay.items() if k not in zo_names}
        if overlay:
            print(f"overlay default_other.pak: {len(other_repl)} replaced, {len(other_add)} added from file mods")

        def read_other(p):
            if p in other_repl:
                return other_repl[p]
            if p in other_add:
                return other_add[p]
            return zo.read(p)

        for m in ssl_patch_mods:
            cmds = m.get("keymap_commands")
            if cmds:
                other_repl[KEYMAP] = add_keymap_commands(read_other(KEYMAP), cmds)
            tr = m.get("truck_routing") or {}
            if tr.get("enabled"):
                marker_template = find_ai_route_marker_template(zo, read_other) if tr.get("add_ai_marker") else None
                for target, donor in route_donors(zo, tr.get("route_donors"), tr.get("route_skip")).items():
                    donor_cls = read_other(truck_cls(donor)).decode("utf-8")
                    paths = [p for p in (truck_cls(target), truck_cls(target, base=True)) if p in zo_names]
                    for path in paths:
                        text = read_other(path).decode("utf-8")
                        if "prop_route_following   =   {" not in text:
                            if "/base/" in path:
                                continue
                            sso = path[:-len(".cls")] + "_replicated.sso"
                            other_repl[sso] = add_route_unit(read_other(sso).decode("utf-8")).encode("utf-8")
                        patched = add_move_by_points(text, donor_cls)
                        if "/base/" not in path and marker_template:
                            patched = add_ai_route_marker(patched, marker_template)
                        other_repl[path] = patched.encode("utf-8")
                        print(f"route   {path.rsplit('/', 1)[1]}: MOVE_BY_POINTS from {donor}")
        zo.close()
        print("wrote", rebuild(orig_other, os.path.join(out_dir, "default_other.pak"), other_repl, other_add),
              "build/default_other.pak")
        built.append("default_other.pak")

    return built
