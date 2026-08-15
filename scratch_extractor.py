#!/usr/bin/env python3
"""Scratch file extractor.

Extracts Scratch project and sprite files into organized folder trees:
one folder per project, one subfolder per sprite and for the stage, with
costumes, sounds and readable script listings inside each one.

Supported formats:
  .sb, .sb2, .sb3, .sbx  Scratch 1.x, 2.0 and 3.0 projects
  .sjr                  ScratchJr projects
  .sprite, .sprite2, .sprite3  Scratch sprites

Usage:
  python3 scratch_extractor.py PROJECT_FILE [PROJECT_FILE ...] [--out DIR]
"""

import json
import os
import re
import sys
import zipfile

USAGE = """Usage:
  python3 scratch_extractor.py PROJECT_FILE [PROJECT_FILE ...] [--out DIR]

Supported files: .sb, .sb2, .sb3, .sbx, .sjr, .sprite, .sprite2, .sprite3
"""

MAX_MEDIA_BYTES = 200 * 1024 * 1024

MENU_NAMES = {
    "_random_": "random position",
    "_mouse_": "mouse pointer",
    "_myself_": "myself",
    "_stage_": "Stage",
    "_edge_": "edge",
    "_front_": "front",
    "_back_": "back",
    "_all_": "all",
}


def safe_name(name, fallback="unnamed", max_len=100):
    """Return a filesystem-safe version of a name."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name)).strip().strip(".")
    if not text:
        text = fallback
    if len(text) > max_len:
        text = text[:max_len].rstrip()
    return text or fallback


def unique_name(folder, name, taken):
    """Return name, or name (2), name (3), etc. when name is taken."""
    base, ext = os.path.splitext(name)
    candidate = name
    counter = 2
    while candidate in taken:
        candidate = "%s (%d)%s" % (base, counter, ext)
        counter += 1
    taken.add(candidate)
    return candidate


def sniff_extension(data):
    """Guess a media file extension from its first bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"GIF8":
        return ".gif"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:2] == b"BM":
        return ".bmp"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data[:4] == b"OggS":
        return ".ogg"
    if data[:4] == b"fLaC":
        return ".flac"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xfa"):
        return ".mp3"
    head = data[:512].lstrip()
    if head.startswith(b"<") or head.startswith(b"<?xml"):
        return ".svg"
    return ".bin"


def find_archive_entry(names, md5ext=None, md5=None, ident=None, prefer=None):
    """Find a media entry in an archive by md5, md5ext or numeric id."""
    candidates = [c for c in (md5ext, md5) if c]
    for cand in candidates:
        if cand in names:
            return cand
    for cand in candidates:
        base = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", cand)
        if base:
            for name in names:
                if name.startswith(base):
                    return name
    if ident is not None:
        pattern = r"^(?:.*/)?%s\." % re.escape(str(ident))
        matches = [n for n in names if re.match(pattern, n)]
        if matches:
            if prefer:
                for ext in prefer:
                    for n in matches:
                        if n.lower().endswith(ext):
                            return n
            return matches[0]
    for cand in candidates:
        head = cand[:8]
        for name in names:
            if head and head in name:
                return name
    return None


class Archive:
    """Holds a zip file or a standalone JSON file with its media."""

    def __init__(self, path):
        self.zip = None
        self.names = {}
        self.json_files = {}
        try:
            if zipfile.is_zipfile(path):
                self.zip = zipfile.ZipFile(path)
                self.names = {i.filename: i for i in self.zip.infolist()}
                for key in ("project.json", "sprite.json"):
                    if key in self.names:
                        try:
                            self.json_files[key] = json.loads(
                                self.zip.read(key).decode("utf-8", "replace"))
                        except ValueError:
                            pass
            else:
                with open(path, "rb") as fh:
                    raw = fh.read()
                try:
                    doc = json.loads(raw.decode("utf-8-sig", "replace"))
                except ValueError:
                    doc = None
                if isinstance(doc, dict):
                    self.json_files["standalone"] = doc
        except (OSError, zipfile.BadZipFile):
            pass

    def read(self, name):
        """Read one entry from the zip, or None when missing or too big."""
        if self.zip is None or name is None:
            return None
        info = self.names.get(name)
        if info is not None and info.file_size > MAX_MEDIA_BYTES:
            return None
        try:
            return self.zip.read(name)
        except (KeyError, OSError, RuntimeError):
            return None


def detect_kind(doc):
    """Identify which Scratch format a parsed JSON document uses."""
    if not isinstance(doc, dict):
        return None
    if "targets" in doc:
        return "sb3-project"
    if "scenes" in doc:
        return "sjr-project"
    if "blocks" in doc and "name" in doc:
        return "sb3-sprite"
    if "children" in doc:
        return "sb-project"
    if "objName" in doc or "scripts" in doc:
        return "sb-sprite"
    if "costumes" in doc:
        return "sb-sprite"
    return None


# ---------------------------------------------------------------------------
# Scratch 3.0 (.sb3) block rendering
# ---------------------------------------------------------------------------

def menu_label(value):
    """Pretty name for internal Scratch menu values."""
    return MENU_NAMES.get(value, value)


def sb3_fmt_shadow(inner):
    """Format an sb3 shadow value like [10, "text"] or [12, "var", ...]."""
    if not isinstance(inner, list) or not inner:
        return "?"
    kind = inner[0]
    if kind == 12:
        return str(inner[1]) if len(inner) > 1 else "?"
    if kind == 11:
        return str(inner[1]) if len(inner) > 1 else "?"
    if kind == 7:
        return menu_label(inner[1]) if len(inner) > 1 else "?"
    if kind == 10:
        return str(inner[1]) if len(inner) > 1 else "?"
    if len(inner) > 1:
        val = inner[1]
        if isinstance(val, list):
            return str(val[1]) if len(val) > 1 else str(val)
        return str(val)
    return "?"


def sb3_fmt_input(value, blocks):
    """Format one sb3 input value as a short string."""
    if not isinstance(value, list) or not value:
        return "?"
    kind = value[0]
    if kind in (2, 3):
        inner = value[1] if len(value) > 1 else None
        if isinstance(inner, str) and inner in blocks:
            return sb3_expr(blocks[inner], blocks)
        if isinstance(inner, list):
            return sb3_fmt_shadow(inner)
        return "?"
    if kind == 1:
        inner = value[1] if len(value) > 1 else None
        if isinstance(inner, list):
            return sb3_fmt_shadow(inner)
        if isinstance(inner, str) and inner in blocks:
            shadow = blocks[inner]
            if isinstance(shadow, dict):
                flds = shadow.get("fields") or {}
                if flds:
                    first = next(iter(flds.values()), None)
                    return menu_label(str(first[0])) if first else "?"
                return sb3_expr(shadow, blocks)
        return str(inner)
    return sb3_fmt_shadow(value)


def sb3_field(block, key, blocks=None):
    """Return a menu value: direct field, else the shadow block in inputs."""
    fld = (block.get("fields") or {}).get(key)
    if fld:
        return menu_label(str(fld[0]))
    blocks = blocks or {}
    value = (block.get("inputs") or {}).get(key)
    if isinstance(value, list) and value:
        if value[0] == 3 and isinstance(value[1], list):
            return sb3_fmt_shadow(value[1])
        for index in (1, 2):
            if index >= len(value):
                continue
            inner = value[index]
            if not (isinstance(inner, str) and inner in blocks):
                continue
            shadow = blocks[inner]
            if not isinstance(shadow, dict):
                continue
            sf = (shadow.get("fields") or {}).get(key)
            if sf:
                return menu_label(str(sf[0]))
            if shadow.get("shadow"):
                first = next(iter((shadow.get("fields") or {}).values()), None)
                if first:
                    return menu_label(str(first[0]))
            else:
                return sb3_expr(shadow, blocks)
    return "?"


def sb3_sub_id(block, key):
    """Return the block id stored in a substack-style input, or None."""
    value = (block.get("inputs") or {}).get(key)
    if isinstance(value, list) and len(value) > 1 and value[0] in (2, 3):
        return value[1] if isinstance(value[1], str) else None
    return None


def sb3_expr(block, blocks):
    """Render one sb3 reporter block as a single line of text."""
    if not isinstance(block, dict):
        return "?"
    op = block.get("opcode", "?")

    def i(key):
        return sb3_fmt_input((block.get("inputs") or {}).get(key), blocks)

    def f(key):
        return sb3_field(block, key, blocks)

    if op in ("operator_add", "operator_subtract", "operator_multiply",
              "operator_divide"):
        symbol = {"operator_add": "+", "operator_subtract": "-",
                  "operator_multiply": "*", "operator_divide": "/"}[op]
        return "(%s %s %s)" % (i("NUM1"), symbol, i("NUM2"))
    if op == "operator_random":
        return "pick random (%s) to (%s)" % (i("FROM"), i("TO"))
    if op == "operator_gt":
        return "(%s) > (%s)" % (i("OPERAND1"), i("OPERAND2"))
    if op == "operator_lt":
        return "(%s) < (%s)" % (i("OPERAND1"), i("OPERAND2"))
    if op == "operator_equals":
        return "(%s) = (%s)" % (i("OPERAND1"), i("OPERAND2"))
    if op == "operator_and":
        return "(%s) and (%s)" % (i("OPERAND1"), i("OPERAND2"))
    if op == "operator_or":
        return "(%s) or (%s)" % (i("OPERAND1"), i("OPERAND2"))
    if op == "operator_not":
        return "not (%s)" % i("OPERAND")
    if op == "operator_join":
        return "join (%s) (%s)" % (i("STRING1"), i("STRING2"))
    if op == "operator_letter_of":
        return "letter (%s) of (%s)" % (i("LETTER"), i("STRING"))
    if op == "operator_length":
        return "length of (%s)" % i("STRING")
    if op == "operator_contains":
        return "(%s) contains (%s)?" % (i("STRING1"), i("STRING2"))
    if op == "operator_mod":
        return "(%s) mod (%s)" % (i("NUM1"), i("NUM2"))
    if op == "operator_round":
        return "round (%s)" % i("NUM")
    if op == "operator_mathop":
        return "(%s of (%s))" % (f("OPERATOR"), i("NUM"))
    if op == "sensing_touchingobject":
        return "touching [%s]?" % f("TOUCHINGOBJECTMENU")
    if op == "sensing_touchingcolor":
        return "touching color (%s)?" % i("COLOR")
    if op == "sensing_coloristouchingcolor":
        return "color (%s) touching color (%s)?" % (i("COLOR"), i("COLOR2"))
    if op == "sensing_distanceto":
        return "distance to [%s]" % f("DISTANCETOMENU")
    if op == "sensing_answer":
        return "answer"
    if op == "sensing_mousex":
        return "mouse x"
    if op == "sensing_mousey":
        return "mouse y"
    if op == "sensing_mousedown":
        return "mouse down?"
    if op == "sensing_keypressed":
        return "key [%s] pressed?" % f("KEY_OPTION")
    if op == "sensing_loudness":
        return "loudness"
    if op == "sensing_timer":
        return "timer"
    if op == "sensing_of":
        return "(%s of [%s])" % (f("PROPERTY"), i("OBJECT"))
    if op == "sensing_current":
        return "current [%s]" % f("CURRENTMENU")
    if op == "sensing_dayssince2000":
        return "days since 2000"
    if op == "sensing_username":
        return "username"
    if op == "sensing_userid":
        return "user id"
    if op == "motion_xposition":
        return "x position"
    if op == "motion_yposition":
        return "y position"
    if op == "motion_direction":
        return "direction"
    if op == "looks_costumenumbername":
        return "costume [%s]" % f("NUMBER_NAME")
    if op == "looks_backdropnumbername":
        return "backdrop [%s]" % f("NUMBER_NAME")
    if op == "looks_costume":
        return "costume [%s]" % f("COSTUME")
    if op == "looks_backdrops":
        return "backdrop [%s]" % f("BACKDROP")
    if op == "looks_size":
        return "size"
    if op == "sound_volume":
        return "volume"
    if op == "data_variable":
        return "variable [%s]" % f("VARIABLE")
    if op == "data_itemoflist":
        return "item (%s) of [%s]" % (i("INDEX"), f("LIST"))
    if op == "data_lengthoflist":
        return "length of [%s]" % f("LIST")
    if op == "data_listcontainsitem":
        return "[%s] contains (%s)?" % (f("LIST"), i("ITEM"))
    if op in ("argument_reporter_string_number", "argument_reporter_boolean"):
        return str((block.get("mutation") or {}).get("name", "argument"))
    if op == "procedures_call":
        mutation = block.get("mutation") or {}
        code = mutation.get("proccode", "")
        words = code.split()
        block_name = words[0] if words else "custom block"
        order = mutation.get("argumentids") or []
        if isinstance(order, str):
            try:
                order = json.loads(order)
            except ValueError:
                order = []
        parts = [sb3_fmt_input((block.get("inputs") or {}).get(key), blocks)
                 for key in order]
        if parts:
            return "%s (%s)" % (block_name, ") (".join(parts))
        return block_name
    pieces = [str(op)]
    for key, value in sorted((block.get("inputs") or {}).items()):
        pieces.append(sb3_fmt_input(value, blocks))
    if len(pieces) > 1:
        return "%s[%s]" % (pieces[0], " | ".join(pieces[1:]))
    return pieces[0]


def sb3_render_chain(start_id, blocks, depth):
    """Render a chain of sb3 blocks linked by next pointers."""
    out = []
    current = start_id
    seen = set()
    while isinstance(current, str) and current in blocks and current not in seen:
        seen.add(current)
        block = blocks[current]
        if not isinstance(block, dict):
            break
        out.extend(sb3_render_block(current, blocks, depth))
        if block.get("opcode") == "procedures_definition":
            break
        current = block.get("next")
    return out


def sb3_render_block(bid, blocks, depth):
    """Render one sb3 block (with its substacks) into text lines."""
    block = blocks.get(bid)
    if not isinstance(block, dict):
        return ["?"]
    op = block.get("opcode", "?")
    ind = "    " * depth
    out = []

    def i(key):
        return sb3_fmt_input((block.get("inputs") or {}).get(key), blocks)

    def f(key):
        return sb3_field(block, key, blocks)

    def substack(key):
        sid = sb3_sub_id(block, key)
        if sid is None:
            return []
        return sb3_render_chain(sid, blocks, depth + 1)

    if op == "event_whenflagclicked":
        out.append(ind + "when green flag clicked")
    elif op == "event_whenkeypressed":
        out.append(ind + "when [%s] key pressed" % f("KEY_OPTION"))
    elif op == "event_whenthisspriteclicked":
        out.append(ind + "when this sprite clicked")
    elif op == "event_whenstageclicked":
        out.append(ind + "when stage clicked")
    elif op == "event_whenbroadcastreceived":
        out.append(ind + "when I receive [%s]" % f("BROADCAST_OPTION"))
    elif op == "event_whenbackdropswitchesto":
        out.append(ind + "when backdrop switches to [%s]" % f("BACKDROP"))
    elif op == "event_whengreaterthan":
        out.append(ind + "when [%s] > (%s)" % (f("WHENGREATERTHANMENU"), i("VALUE")))
    elif op in ("event_whenstartedasclone", "control_start_as_clone"):
        out.append(ind + "when I start as a clone")
    elif op == "event_whentouchingobject":
        out.append(ind + "when touching [%s]" % f("TOUCHINGOBJECTMENU"))
    elif op == "event_broadcast":
        out.append(ind + "broadcast [%s]" % i("BROADCAST_INPUT"))
    elif op == "event_broadcastandwait":
        out.append(ind + "broadcast [%s] and wait" % i("BROADCAST_INPUT"))
    elif op == "control_wait":
        out.append(ind + "wait (%s) seconds" % i("DURATION"))
    elif op == "control_wait_until":
        out.append(ind + "wait until <%s>" % i("CONDITION"))
        out.extend(substack("SUBSTACK"))
    elif op == "control_forever":
        out.append(ind + "forever")
        out.extend(substack("SUBSTACK"))
    elif op == "control_repeat":
        out.append(ind + "repeat (%s)" % i("TIMES"))
        out.extend(substack("SUBSTACK"))
    elif op == "control_repeat_until":
        out.append(ind + "repeat until <%s>" % i("CONDITION"))
        out.extend(substack("SUBSTACK"))
    elif op == "control_while":
        out.append(ind + "while <%s>" % i("CONDITION"))
        out.extend(substack("SUBSTACK"))
    elif op == "control_if":
        out.append(ind + "if <%s> then" % i("CONDITION"))
        out.extend(substack("SUBSTACK"))
    elif op == "control_if_else":
        out.append(ind + "if <%s> then" % i("CONDITION"))
        out.extend(substack("SUBSTACK"))
        out.append(ind + "else")
        out.extend(substack("SUBSTACK2"))
    elif op == "control_for_each":
        out.append(ind + "for each [%s] in (%s)" % (f("VARIABLE"), i("VALUE")))
        out.extend(substack("SUBSTACK"))
    elif op == "control_all_at_once":
        out.append(ind + "run all at once")
        out.extend(substack("SUBSTACK"))
    elif op == "control_stop":
        out.append(ind + "stop [%s]" % f("STOP_OPTION"))
    elif op == "control_create_clone_of":
        out.append(ind + "create clone of [%s]" % i("CLONE_OPTION"))
    elif op == "control_delete_this_clone":
        out.append(ind + "delete this clone")
    elif op == "motion_movesteps":
        out.append(ind + "move (%s) steps" % i("STEPS"))
    elif op == "motion_turnright":
        out.append(ind + "turn right (%s) degrees" % i("DEGREES"))
    elif op == "motion_turnleft":
        out.append(ind + "turn left (%s) degrees" % i("DEGREES"))
    elif op == "motion_gotoxy":
        out.append(ind + "go to x: (%s) y: (%s)" % (i("X"), i("Y")))
    elif op == "motion_goto":
        out.append(ind + "go to [%s]" % f("TO"))
    elif op == "motion_glidesecstoxy":
        out.append(ind + "glide (%s) secs to x: (%s) y: (%s)"
                   % (i("SECS"), i("X"), i("Y")))
    elif op == "motion_glideto":
        out.append(ind + "glide (%s) secs to [%s]" % (i("SECS"), f("TO")))
    elif op == "motion_pointindirection":
        out.append(ind + "point in direction (%s)" % i("DIRECTION"))
    elif op == "motion_pointtowards":
        out.append(ind + "point towards [%s]" % f("TOWARDS"))
    elif op == "motion_changexby":
        out.append(ind + "change x by (%s)" % i("DX"))
    elif op == "motion_setx":
        out.append(ind + "set x to (%s)" % i("X"))
    elif op == "motion_changeyby":
        out.append(ind + "change y by (%s)" % i("DY"))
    elif op == "motion_sety":
        out.append(ind + "set y to (%s)" % i("Y"))
    elif op == "motion_ifonedgebounce":
        out.append(ind + "if on edge, bounce")
    elif op == "motion_setrotationstyle":
        out.append(ind + "set rotation style [%s]" % f("STYLE"))
    elif op == "looks_say":
        out.append(ind + "say (%s)" % i("MESSAGE"))
    elif op == "looks_sayforsecs":
        out.append(ind + "say (%s) for (%s) seconds" % (i("MESSAGE"), i("SECS")))
    elif op == "looks_think":
        out.append(ind + "think (%s)" % i("MESSAGE"))
    elif op == "looks_thinkforsecs":
        out.append(ind + "think (%s) for (%s) seconds" % (i("MESSAGE"), i("SECS")))
    elif op == "looks_switchcostumeto":
        out.append(ind + "switch costume to [%s]" % f("COSTUME"))
    elif op == "looks_nextcostume":
        out.append(ind + "next costume")
    elif op == "looks_nextbackdrop":
        out.append(ind + "next backdrop")
    elif op == "looks_switchbackdropto":
        out.append(ind + "switch backdrop to [%s]" % f("BACKDROP"))
    elif op == "looks_switchbackdroptoandwait":
        out.append(ind + "switch backdrop to [%s] and wait" % f("BACKDROP"))
    elif op == "looks_changesizeby":
        out.append(ind + "change size by (%s)" % i("CHANGE"))
    elif op == "looks_setsizeto":
        out.append(ind + "set size to (%s)" % i("SIZE"))
    elif op == "looks_changeeffectby":
        out.append(ind + "change [%s] effect by (%s)" % (f("EFFECT"), i("CHANGE")))
    elif op == "looks_seteffectto":
        out.append(ind + "set [%s] effect to (%s)" % (f("EFFECT"), i("VALUE")))
    elif op == "looks_cleargraphiceffects":
        out.append(ind + "clear graphic effects")
    elif op == "looks_gotofrontback":
        out.append(ind + "go to %s layer" % f("FRONT_BACK"))
    elif op == "looks_goforwardbackwardlayers":
        out.append(ind + "go %s (%s) layers" % (f("FORWARD_BACKWARD"), i("NUM")))
    elif op == "looks_show":
        out.append(ind + "show")
    elif op == "looks_hide":
        out.append(ind + "hide")
    elif op == "sound_play":
        out.append(ind + "start sound [%s]" % f("SOUND_MENU"))
    elif op == "sound_playuntildone":
        out.append(ind + "play sound [%s] until done" % f("SOUND_MENU"))
    elif op == "sound_stopallsounds":
        out.append(ind + "stop all sounds")
    elif op == "sound_setvolumeto":
        out.append(ind + "set volume to (%s)" % i("VOLUME"))
    elif op == "sound_changevolumeby":
        out.append(ind + "change volume by (%s)" % i("VOLUME"))
    elif op == "sound_seteffectto":
        out.append(ind + "set [%s] effect to (%s)" % (f("EFFECT"), i("VALUE")))
    elif op == "sound_changeeffectby":
        out.append(ind + "change [%s] effect by (%s)" % (f("EFFECT"), i("VALUE")))
    elif op == "sound_cleareffects":
        out.append(ind + "clear sound effects")
    elif op == "sensing_askandwait":
        out.append(ind + "ask (%s) and wait" % i("QUESTION"))
    elif op == "sensing_setdragmode":
        out.append(ind + "set drag mode [%s]" % f("DRAG_MODE"))
    elif op == "sensing_resettimer":
        out.append(ind + "reset timer")
    elif op == "data_setvariableto":
        out.append(ind + "set [%s] to (%s)" % (f("VARIABLE"), i("VALUE")))
    elif op == "data_changevariableby":
        out.append(ind + "change [%s] by (%s)" % (f("VARIABLE"), i("VALUE")))
    elif op == "data_showvariable":
        out.append(ind + "show variable [%s]" % f("VARIABLE"))
    elif op == "data_hidevariable":
        out.append(ind + "hide variable [%s]" % f("VARIABLE"))
    elif op == "data_addtolist":
        out.append(ind + "add (%s) to [%s]" % (i("ITEM"), f("LIST")))
    elif op == "data_deleteoflist":
        out.append(ind + "delete (%s) of [%s]" % (i("INDEX"), f("LIST")))
    elif op == "data_deletealloflist":
        out.append(ind + "delete all of [%s]" % f("LIST"))
    elif op == "data_insertatlist":
        out.append(ind + "insert (%s) at (%s) of [%s]"
                   % (i("ITEM"), i("INDEX"), f("LIST")))
    elif op == "data_replaceitemoflist":
        out.append(ind + "replace item (%s) of [%s] with (%s)"
                   % (i("INDEX"), f("LIST"), i("ITEM")))
    elif op == "data_showlist":
        out.append(ind + "show list [%s]" % f("LIST"))
    elif op == "data_hidelist":
        out.append(ind + "hide list [%s]" % f("LIST"))
    elif op == "pen_down":
        out.append(ind + "pen down")
    elif op == "pen_up":
        out.append(ind + "pen up")
    elif op == "pen_eraseall":
        out.append(ind + "erase all")
    elif op == "pen_stamp":
        out.append(ind + "stamp")
    elif op == "pen_setcolorto":
        out.append(ind + "set pen color to (%s)" % i("COLOR"))
    elif op == "pen_changecolorb":
        out.append(ind + "change pen color by (%s)" % i("COLOR"))
    elif op == "pen_setcolorparam":
        out.append(ind + "set pen [%s] to (%s)" % (f("colorParam"), i("COLOR")))
    elif op == "pen_changecolorparam":
        out.append(ind + "change pen [%s] by (%s)" % (f("colorParam"), i("COLOR")))
    elif op == "pen_setpensizeto":
        out.append(ind + "set pen size to (%s)" % i("SIZE"))
    elif op == "pen_changepensizeby":
        out.append(ind + "change pen size by (%s)" % i("SIZE"))
    elif op == "procedures_definition":
        pid = sb3_sub_id(block, "custom_block")
        proto = blocks.get(pid) if isinstance(pid, str) else None
        if not isinstance(proto, dict):
            proto = None
        mutation = ((proto or block).get("mutation")) or {}
        code = mutation.get("proccode", "define")
        words = code.split()
        block_name = words[0] if words else "define"
        argnames = mutation.get("argumentnames") or []
        if isinstance(argnames, str):
            try:
                argnames = json.loads(argnames)
            except ValueError:
                argnames = []
        params = "".join(" (%s)" % a for a in argnames)
        out.append(ind + "define %s%s" % (block_name, params))
        body_id = sb3_sub_id(block, "SUBSTACK")
        if body_id is None and proto is not None:
            proto_sub = (proto.get("inputs") or {}).get("SUBSTACK")
            if isinstance(proto_sub, list) and len(proto_sub) > 1 and \
                    proto_sub[0] in (2, 3):
                body_id = proto_sub[1] if isinstance(proto_sub[1], str) else None
        if body_id is None and isinstance(block.get("next"), str):
            body_id = block.get("next")
        if body_id is None and proto is not None:
            body_id = proto.get("next")
        if isinstance(body_id, str):
            out.extend(sb3_render_chain(body_id, blocks, depth + 1))
    elif op == "procedures_call":
        out.append(ind + sb3_expr(block, blocks))
    elif op == "procedures_prototype":
        mutation = block.get("mutation") or {}
        code = mutation.get("proccode", "define")
        words = code.split()
        block_name = words[0] if words else "define"
        argnames = mutation.get("argumentnames") or []
        if isinstance(argnames, str):
            try:
                argnames = json.loads(argnames)
            except ValueError:
                argnames = []
        out.append(ind + "define %s%s"
                   % (block_name, "".join(" (%s)" % a for a in argnames)))
    else:
        out.append(ind + str(op))
        for key in sorted(block.get("inputs") or {}):
            sid = sb3_sub_id(block, key)
            if sid is not None:
                out.extend(sb3_render_chain(sid, blocks, depth + 1))
            else:
                out.append(ind + "    %s: %s"
                           % (key, sb3_fmt_input(block["inputs"][key], blocks)))
        for key in sorted(block.get("fields") or {}):
            out.append(ind + "    field %s: %s" % (key, f(key)))
    return out


def sb3_render_target(blocks):
    """Render all top-level scripts of an sb3 target."""
    tops = []
    for bid, block in blocks.items():
        if not isinstance(block, dict):
            continue
        if block.get("topLevel") or block.get("parent") is None:
            tops.append((block.get("x") or 0, block.get("y") or 0, bid))
    tops.sort(key=lambda item: (item[0], item[1]))
    return [sb3_render_chain(bid, blocks, 0) for _, _, bid in tops]


# ---------------------------------------------------------------------------
# Scratch 1.x / 2.0 (.sb, .sb2, .sbx) block rendering
# ---------------------------------------------------------------------------

def is_substack(value):
    """True when a list looks like an sb2/sjr substack (list of blocks)."""
    return isinstance(value, list) and (not value or isinstance(value[0], list))


def fmt_sb2_arg(value):
    """Format one sb2/sb1 block argument as a short string."""
    if isinstance(value, list):
        return inline_sb2(value)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if text.startswith("r:") or text.startswith("c:"):
        return "color(%s)" % text[2:]
    return text


def inline_sb2(arr):
    """Render one nested sb2/sb1 reporter block as a single line."""
    if not isinstance(arr, list) or not arr:
        return "?"
    if len(arr) == 1:
        return fmt_sb2_arg(arr[0])
    op = arr[0] if isinstance(arr[0], str) else "?"
    args = [inline_sb2(x) if isinstance(x, list) else fmt_sb2_arg(x)
            for x in arr[1:]]

    def g(index, default="?"):
        return args[index] if index < len(args) else default

    if op == "+":
        return "(%s + %s)" % (g(0), g(1))
    if op == "-":
        return "(%s - %s)" % (g(0), g(1))
    if op == "*":
        return "(%s * %s)" % (g(0), g(1))
    if op == "/":
        return "(%s / %s)" % (g(0), g(1))
    if op == "randomFrom:to:":
        return "pick random (%s) to (%s)" % (g(0), g(1))
    if op == "<":
        return "(%s) < (%s)" % (g(0), g(1))
    if op == ">":
        return "(%s) > (%s)" % (g(0), g(1))
    if op == "=":
        return "(%s) = (%s)" % (g(0), g(1))
    if op == "&":
        return "(%s) and (%s)" % (g(0), g(1))
    if op == "|":
        return "(%s) or (%s)" % (g(0), g(1))
    if op == "not":
        return "not (%s)" % g(0)
    if op == "concatenate:with:":
        return "join (%s) (%s)" % (g(0), g(1))
    if op == "letter:of:":
        return "letter (%s) of (%s)" % (g(0), g(1))
    if op == "stringLength:":
        return "length of (%s)" % g(0)
    if op == "abs":
        return "abs of (%s)" % g(0)
    if op == "sqrt":
        return "sqrt of (%s)" % g(0)
    if op == "computeFunction:of:":
        return "(%s of (%s))" % (g(0), g(1))
    if op == "touching:":
        return "touching [%s]?" % g(0)
    if op == "touchingColor:":
        return "touching color (%s)?" % g(0)
    if op == "color:sees:":
        return "color (%s) sees (%s)?" % (g(0), g(1))
    if op == "keyPressed:":
        return "key [%s] pressed?" % g(0)
    if op == "answer":
        return "answer"
    if op == "mouseX":
        return "mouse x"
    if op == "mouseY":
        return "mouse y"
    if op == "timer":
        return "timer"
    if op == "loudness":
        return "loudness"
    if op == "distanceTo:":
        return "distance to [%s]" % g(0)
    if op == "sensor:":
        return "(%s sensor value)" % g(0)
    if op == "sensorPressed:":
        return "[%s] sensor pressed?" % g(0)
    if op == "getLine:ofList:":
        return "item (%s) of [%s]" % (g(0), g(1))
    if op == "lineCountOfList:":
        return "length of [%s]" % g(0)
    if op == "list:contains:":
        return "[%s] contains (%s)?" % (g(1), g(0))
    if op == "getParam":
        return "parameter (%s)" % g(0)
    if op in ("timeAndDate", "date"):
        return "current [%s]" % g(0)
    if op == "xpos:":
        return "x position"
    if op == "ypos:":
        return "y position"
    if op == "heading:":
        return "direction"
    if op == "volume:":
        return "volume"
    if op == "tempo:":
        return "tempo"
    if op == "lookLike:":
        return "costume name"
    if op == "scale:":
        return "size"
    if op == "instrument:":
        return "instrument"
    if op == "costumeIndex":
        return "costume #"
    if op == "sceneName":
        return "backdrop name"
    if op == "backgroundIndex":
        return "backdrop #"
    return "[%s%s]" % (op, (" " + " ".join(args)) if args else "")


def sb2_render_script(script, depth=0):
    """Render one sb2/sb1 script array into text lines."""
    if not isinstance(script, list) or not script:
        return ["?"]
    op = script[0] if isinstance(script[0], str) else "?"
    args = script[1:]
    ind = "    " * depth
    out = []

    def g(index, default="?"):
        return fmt_sb2_arg(args[index]) if index < len(args) else default

    def substack(index):
        lines = []
        if index < len(args) and is_substack(args[index]):
            for sub in args[index]:
                lines.extend(sb2_render_script(sub, depth + 1))
        return lines

    if op == "whenGreenFlag":
        out.append(ind + "when green flag clicked")
    elif op == "whenCloned":
        out.append(ind + "when I start as a clone")
    elif op == "whenSceneStarts":
        out.append(ind + "when scene starts")
    elif op == "whenClicked":
        out.append(ind + "when this sprite clicked")
    elif op == "whenKeyPressed":
        out.append(ind + "when [%s] key pressed" % g(0, "space"))
    elif op == "whenIReceive":
        out.append(ind + "when I receive [%s]" % g(0))
    elif op == "whenSensorGreaterThan":
        out.append(ind + "when [%s] > (%s)" % (g(0), g(1)))
    elif op == "broadcast:":
        out.append(ind + "broadcast [%s]" % g(0))
    elif op == "doBroadcastAndWait":
        out.append(ind + "broadcast [%s] and wait" % g(0))
    elif op == "doAsk":
        out.append(ind + "ask (%s) and wait" % g(0))
    elif op == "wait:elapsed:from:":
        out.append(ind + "wait (%s) seconds" % g(0))
    elif op == "doWaitUntil":
        out.append(ind + "wait until <%s>" % g(0))
    elif op == "doIf":
        out.append(ind + "if <%s> then" % g(0))
        out.extend(substack(1))
    elif op == "doIfElse":
        out.append(ind + "if <%s> then" % g(0))
        out.extend(substack(1))
        out.append(ind + "else")
        out.extend(substack(2))
    elif op == "doForever":
        out.append(ind + "forever")
        out.extend(substack(0))
    elif op == "doRepeat":
        out.append(ind + "repeat (%s)" % g(0))
        out.extend(substack(1))
    elif op == "doUntil":
        out.append(ind + "repeat until <%s>" % g(0))
        out.extend(substack(1))
    elif op == "foreverIf":
        out.append(ind + "forever if <%s>" % g(0))
        out.extend(substack(1))
    elif op == "stopAll":
        out.append(ind + "stop all")
    elif op == "stopScripts":
        out.append(ind + "stop this script")
    elif op == "createCloneOf":
        out.append(ind + "create clone of [%s]" % g(0))
    elif op == "deleteClone":
        out.append(ind + "delete this clone")
    elif op == "forward:":
        out.append(ind + "move (%s) steps" % g(0))
    elif op == "turnRight:":
        out.append(ind + "turn right (%s) degrees" % g(0))
    elif op == "turnLeft:":
        out.append(ind + "turn left (%s) degrees" % g(0))
    elif op == "heading:":
        out.append(ind + "point in direction (%s)" % g(0))
    elif op == "pointTowards:":
        out.append(ind + "point towards [%s]" % g(0))
    elif op == "gotoX:y:":
        out.append(ind + "go to x: (%s) y: (%s)" % (g(0), g(1)))
    elif op == "gotoSpriteOrMouse:":
        out.append(ind + "go to [%s]" % g(0))
    elif op == "glideSecs:toX:y:elapsed:from:":
        out.append(ind + "glide (%s) secs to x: (%s) y: (%s)"
                   % (g(0), g(1), g(2)))
    elif op == "changeXposBy:":
        out.append(ind + "change x by (%s)" % g(0))
    elif op == "setXposTo:":
        out.append(ind + "set x to (%s)" % g(0))
    elif op == "xpos:":
        out.append(ind + ("set x to (%s)" % g(0) if args else "x position"))
    elif op == "changeYposBy:":
        out.append(ind + "change y by (%s)" % g(0))
    elif op == "setYposTo:":
        out.append(ind + "set y to (%s)" % g(0))
    elif op == "ypos:":
        out.append(ind + ("set y to (%s)" % g(0) if args else "y position"))
    elif op == "bounceOffEdge":
        out.append(ind + "if on edge, bounce")
    elif op == "setRotationStyle":
        out.append(ind + "set rotation style [%s]" % g(0))
    elif op == "say:":
        out.append(ind + "say (%s)" % g(0))
    elif op == "say:duration:elapsed:from:":
        out.append(ind + "say (%s) for (%s) seconds" % (g(0), g(1)))
    elif op == "think:":
        out.append(ind + "think (%s)" % g(0))
    elif op == "think:duration:elapsed:from:":
        out.append(ind + "think (%s) for (%s) seconds" % (g(0), g(1)))
    elif op == "show":
        out.append(ind + "show")
    elif op == "hide":
        out.append(ind + "hide")
    elif op == "lookLike:":
        out.append(ind + ("switch costume to [%s]" % g(0) if args
                          else "costume name"))
    elif op == "nextCostume":
        out.append(ind + "next costume")
    elif op == "startScene":
        out.append(ind + "switch scene to [%s]" % g(0))
    elif op == "startSceneAndWait":
        out.append(ind + "switch scene to [%s] and wait" % g(0))
    elif op == "switchToBackground:":
        out.append(ind + "switch backdrop to [%s]" % g(0))
    elif op == "nextBackground":
        out.append(ind + "next backdrop")
    elif op == "nextScene":
        out.append(ind + "next scene")
    elif op == "changeGraphicEffect:by:":
        out.append(ind + "change [%s] effect by (%s)" % (g(0), g(1)))
    elif op == "setGraphicEffect:to:":
        out.append(ind + "set [%s] effect to (%s)" % (g(0), g(1)))
    elif op == "filterReset":
        out.append(ind + "clear graphic effects")
    elif op == "setFilter:to:":
        out.append(ind + "set [%s] filter to (%s)" % (g(0), g(1)))
    elif op == "changeFilterBy:":
        out.append(ind + "change [%s] filter by (%s)" % (g(0), g(1)))
    elif op == "changeSizeBy:":
        out.append(ind + "change size by (%s)" % g(0))
    elif op == "setSizeTo:":
        out.append(ind + "set size to (%s)" % g(0))
    elif op == "comeToFront":
        out.append(ind + "go to front layer")
    elif op == "goBackByLayers:":
        out.append(ind + "go back (%s) layers" % g(0))
    elif op == "changeCostumeShadeBy:":
        out.append(ind + "change costume shade by (%s)" % g(0))
    elif op == "setCostumeShadeTo:":
        out.append(ind + "set costume shade to (%s)" % g(0))
    elif op == "playSound:":
        out.append(ind + "start sound [%s]" % g(0))
    elif op == "doPlaySoundAndWait":
        out.append(ind + "play sound [%s] until done" % g(0))
    elif op == "stopAllSounds":
        out.append(ind + "stop all sounds")
    elif op == "playDrum":
        out.append(ind + "play drum (%s) for (%s) beats" % (g(0), g(1)))
    elif op == "rest:elapsed:from:":
        out.append(ind + "rest for (%s) beats" % g(0))
    elif op == "noteOn:duration:elapsed:from:":
        out.append(ind + "play note (%s) for (%s) beats" % (g(0), g(1)))
    elif op == "instrument:":
        out.append(ind + "set instrument to (%s)" % g(0))
    elif op == "changeVolumeBy:":
        out.append(ind + "change volume by (%s)" % g(0))
    elif op == "setVolumeTo:":
        out.append(ind + "set volume to (%s)" % g(0))
    elif op == "volume:":
        out.append(ind + ("set volume to (%s)" % g(0) if args else "volume"))
    elif op == "changeTempoBy:":
        out.append(ind + "change tempo by (%s)" % g(0))
    elif op == "setTempoTo:":
        out.append(ind + "set tempo to (%s)" % g(0))
    elif op == "tempo:":
        out.append(ind + ("set tempo to (%s)" % g(0) if args else "tempo"))
    elif op == "setVar:to:":
        out.append(ind + "set [%s] to (%s)" % (g(0), g(1)))
    elif op == "changeVar:by:":
        out.append(ind + "change [%s] by (%s)" % (g(0), g(1)))
    elif op == "showVariable:":
        out.append(ind + "show variable [%s]" % g(0))
    elif op == "hideVariable:":
        out.append(ind + "hide variable [%s]" % g(0))
    elif op == "append:toList:":
        out.append(ind + "add (%s) to [%s]" % (g(0), g(1)))
    elif op == "deleteLine:ofList:":
        out.append(ind + "delete (%s) of [%s]" % (g(0), g(1)))
    elif op == "insert:at:ofList:":
        out.append(ind + "insert (%s) at (%s) of [%s]" % (g(0), g(1), g(2)))
    elif op == "setLine:ofList:to:":
        out.append(ind + "replace item (%s) of [%s] with (%s)"
                   % (g(0), g(1), g(2)))
    elif op == "showList:":
        out.append(ind + "show list [%s]" % g(0))
    elif op == "hideList:":
        out.append(ind + "hide list [%s]" % g(0))
    elif op == "clearPenTrails":
        out.append(ind + "erase all")
    elif op == "putPenDown":
        out.append(ind + "pen down")
    elif op == "putPenUp":
        out.append(ind + "pen up")
    elif op == "penColor:":
        out.append(ind + "set pen color to (%s)" % g(0))
    elif op == "setPenHueTo:":
        out.append(ind + "set pen hue to (%s)" % g(0))
    elif op == "changePenHueBy:":
        out.append(ind + "change pen hue by (%s)" % g(0))
    elif op == "setPenShadeTo:":
        out.append(ind + "set pen shade to (%s)" % g(0))
    elif op == "changePenShadeBy:":
        out.append(ind + "change pen shade by (%s)" % g(0))
    elif op == "setPenSizeTo:":
        out.append(ind + "set pen size to (%s)" % g(0))
    elif op == "changePenSizeBy:":
        out.append(ind + "change pen size by (%s)" % g(0))
    elif op == "stampCostume":
        out.append(ind + "stamp")
    elif op == "procDef":
        spec = str(args[0]) if args else ""
        block_name = spec.replace("%s", "").replace("%n", "").strip() or "define"
        params = "".join(" (%s)" % fmt_sb2_arg(n) for n in args[1:-1])
        out.append(ind + "define %s%s" % (block_name, params))
        out.extend(substack(len(args) - 1))
    elif op == "call":
        name = g(0, "custom block")
        name = name.replace("%s", "").replace("%n", "").strip() or name
        rest = ") (".join(fmt_sb2_arg(x) for x in args[1:])
        out.append(ind + ("%s (%s)" % (name, rest) if rest else name))
    elif op == "doReturn":
        out.append(ind + "stop this script")
    elif op == "warpSpeed":
        out.append(ind + "run without screen refresh")
        out.extend(substack(0))
    else:
        text = str(op)
        parts = [fmt_sb2_arg(x) for x in args if not is_substack(x)]
        if parts:
            text += " " + " ".join(parts)
        out.append(ind + text)
        for x in args:
            if is_substack(x):
                for sub in x:
                    out.extend(sb2_render_script(sub, depth + 1))
    return out


# ---------------------------------------------------------------------------
# ScratchJr (.sjr) block rendering
# ---------------------------------------------------------------------------

SJR_SIMPLE = {
    "whenGreenFlag": "when green flag tapped",
    "whenTapped": "when this character is tapped",
    "whenTouchStart": "when this character is touched",
    "whenStart": "when project starts",
    "whenBump": "when bumped",
    "forward": "move right",
    "left": "move left",
    "jump": "jump",
    "home": "go home",
    "hop": "hop",
    "goToUser": "go to start",
    "bump": "bump",
    "edgeHop": "hop at edge",
    "turnLeft": "turn left",
    "turnRight": "turn right",
    "show": "show",
    "hide": "hide",
    "grow": "grow",
    "shrink": "shrink",
    "restoreSize": "reset size",
    "recordSound": "record sound",
    "stop": "stop sounds",
    "turnVolumeUp": "volume up",
    "turnVolumeDown": "volume down",
    "stopScript": "stop script",
    "stopAll": "stop everything",
    "sendStartMessage": "send start message",
    "sendStartMessageWithWait": "send start message and wait",
}


def fmt_sj_arg(value):
    """Format one ScratchJr block argument as a short string."""
    if isinstance(value, list):
        return inline_sjr(value)
    return str(value)


def inline_sjr(arr):
    """Render one nested ScratchJr reporter block as a single line."""
    if not isinstance(arr, list) or not arr:
        return "?"
    if len(arr) == 1:
        return fmt_sj_arg(arr[0])
    op = arr[0] if isinstance(arr[0], str) else "?"
    args = [inline_sjr(x) if isinstance(x, list) else str(x) for x in arr[1:]]

    def g(index, default="?"):
        return args[index] if index < len(args) else default

    if op == "greaterThan":
        return "(%s) > (%s)" % (g(0), g(1))
    if op == "lessThan":
        return "(%s) < (%s)" % (g(0), g(1))
    if op == "equal":
        return "(%s) = (%s)" % (g(0), g(1))
    if op == "random":
        return "pick random (%s) to (%s)" % (g(0), g(1))
    if op == "and":
        return "(%s) and (%s)" % (g(0), g(1))
    if op == "or":
        return "(%s) or (%s)" % (g(0), g(1))
    if op == "not":
        return "not (%s)" % g(0)
    return "[%s%s]" % (op, (" " + " ".join(args)) if args else "")


def sjr_render(arr, depth=0):
    """Render one ScratchJr block array into text lines."""
    if not isinstance(arr, list) or not arr:
        return ["?"]
    op = arr[0] if isinstance(arr[0], str) else "?"
    args = arr[1:]
    ind = "    " * depth
    out = []

    def g(index, default="?"):
        return fmt_sj_arg(args[index]) if index < len(args) else default

    def substack(index):
        lines = []
        if index < len(args) and is_substack(args[index]):
            for sub in args[index]:
                lines.extend(sjr_render(sub, depth + 1))
        return lines

    if op == "whenMessage":
        out.append(ind + "when I receive [%s] message" % g(0))
    elif op == "whenTouchMove":
        out.append(ind + "when touched anywhere")
    elif op == "setX":
        out.append(ind + "set x to (%s)" % g(0))
    elif op == "changeX":
        out.append(ind + "change x by (%s)" % g(0))
    elif op == "setY":
        out.append(ind + "set y to (%s)" % g(0))
    elif op == "changeY":
        out.append(ind + "change y by (%s)" % g(0))
    elif op == "setSize":
        out.append(ind + "set size to (%s)" % g(0))
    elif op == "changeSize":
        out.append(ind + "change size by (%s)" % g(0))
    elif op == "setSpeed":
        out.append(ind + "set speed to [%s]" % g(0))
    elif op == "wait":
        out.append(ind + "wait (%s)" % g(0))
    elif op == "repeat":
        out.append(ind + "repeat (%s)" % g(0))
        out.extend(substack(1))
    elif op == "forever":
        out.append(ind + "forever")
        out.extend(substack(0))
    elif op == "sendMessage":
        out.append(ind + "send [%s] message" % g(0))
    elif op == "sendMessageWithWait":
        out.append(ind + "send [%s] message and wait" % g(0))
    elif op == "playRecorded":
        out.append(ind + "play recorded sound #%s" % g(0))
    elif op == "playSound":
        out.append(ind + "play sound [%s]" % g(0))
    elif op in SJR_SIMPLE:
        out.append(ind + SJR_SIMPLE[op])
    else:
        text = str(op)
        parts = [fmt_sj_arg(x) for x in args if not is_substack(x)]
        if parts:
            text += " " + " ".join(parts)
        out.append(ind + text)
        for x in args:
            if is_substack(x):
                for sub in x:
                    out.extend(sjr_render(sub, depth + 1))
    return out


def sjr_scripts(sprite):
    """Collect rendered ScratchJr scripts from a sprite dict."""
    scripts = []
    for entry in sprite.get("scripts") or []:
        if not isinstance(entry, list):
            continue
        block_list = None
        for element in entry:
            if isinstance(element, list) and element and \
                    isinstance(element[0], list):
                block_list = element
                break
        if block_list is None:
            continue
        # One entry is one script: a trigger block followed by its body.
        # A new trigger block starts a new script.
        current = []
        for block in block_list:
            if not isinstance(block, list) or not block:
                continue
            op = block[0] if isinstance(block[0], str) else ""
            if op.startswith("when") and current:
                scripts.append(current)
                current = []
            current.extend(sjr_render(block, 0))
        if current:
            scripts.append(current)
    return scripts


# ---------------------------------------------------------------------------
# File writers
# ---------------------------------------------------------------------------

def script_stem(first_line):
    """Short safe name for a script file, derived from its first line."""
    text = re.sub(r"[^a-zA-Z0-9]+", "_", (first_line or "").lower()).strip("_")
    return text[:40] or "script"


def write_script_files(rendered, folder):
    """Write rendered scripts as numbered text files."""
    os.makedirs(folder, exist_ok=True)
    taken = set()
    for idx, script in enumerate(rendered, 1):
        lines = [ln for ln in script if ln.strip()]
        if not lines:
            continue
        stem = script_stem(lines[0])
        fname = unique_name(folder, "%02d_%s.txt" % (idx, stem), taken)
        with open(os.path.join(folder, fname), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def write_info(folder, name, is_stage, script_count, costume_count, sound_count,
               missing_assets=0, extra=None):
    """Write a per-sprite info.txt summary file."""
    lines = [
        "Name: %s" % name,
        "Type: %s" % ("stage" if is_stage else "sprite"),
        "Scripts: %d" % script_count,
        "Costumes: %d" % costume_count,
        "Sounds: %d" % sound_count,
    ]
    if missing_assets:
        lines.append("Missing assets: %d" % missing_assets)
    if extra:
        lines.extend(extra)
    with open(os.path.join(folder, "info.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def sb2_vars(sprite):
    """Collect variables and lists from an sb2/sb1 sprite."""
    variables = []
    for entry in sprite.get("variables") or []:
        if isinstance(entry, dict):
            variables.append((str(entry.get("name", "?")), entry.get("value")))
    lists = []
    for entry in sprite.get("lists") or []:
        if isinstance(entry, dict):
            lists.append((str(entry.get("listName", "?")), entry.get("contents")))
    return variables, lists


def sb3_vars(target):
    """Collect variables and lists from an sb3 target."""
    variables = []
    for entry in (target.get("variables") or {}).values():
        if isinstance(entry, list) and entry:
            variables.append((str(entry[0]), entry[1] if len(entry) > 1 else None))
    lists = []
    for entry in (target.get("lists") or {}).values():
        if isinstance(entry, list) and entry:
            lists.append((str(entry[0]), entry[1] if len(entry) > 1 else []))
    return variables, lists


def write_vars_file(variables, lists, folder):
    """Write variables.txt, returns True when anything was written."""
    if not variables and not lists:
        return False
    lines = ["Variables:"]
    if not variables:
        lines.append("  (none)")
    else:
        for name, value in variables:
            lines.append("  %s = %s" % (name, value))
    lines.append("Lists:")
    if not lists:
        lines.append("  (none)")
    else:
        for name, contents in lists:
            lines.append("  %s: %s" % (name, json.dumps(contents, ensure_ascii=False)))
    with open(os.path.join(folder, "variables.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return True


def make_dir(parent, name):
    """Create parent/name, appending a number when it already exists."""
    candidate = os.path.join(parent, name)
    counter = 2
    while os.path.exists(candidate):
        candidate = os.path.join(parent, "%s (%d)" % (name, counter))
        counter += 1
    os.makedirs(candidate)
    return candidate


def write_json_copy(arch, key, doc, folder, out_name):
    """Write the original project or sprite JSON into the output folder."""
    raw = arch.read(key)
    if raw is not None:
        with open(os.path.join(folder, out_name), "wb") as fh:
            fh.write(raw)
    elif doc is not None:
        with open(os.path.join(folder, out_name), "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
            fh.write("\n")


def build_manifest(project_name, path, label, extra_head=None, sections=None,
                   sprite_count=None):
    """Build the manifest.txt text for one extracted project."""
    lines = [
        "Scratch project manifest",
        "Project: %s" % project_name,
        "Source file: %s" % os.path.basename(path),
        "Format: %s" % label,
    ]
    if extra_head:
        lines.extend(extra_head)
    sections = sections or []
    total_scripts = sum(s.get("scripts", 0) for s in sections)
    total_costumes = sum(s.get("costumes", 0) + s.get("backdrops", 0)
                         for s in sections)
    total_sounds = sum(s.get("sounds", 0) for s in sections)
    if sprite_count is None:
        sprite_count = len([s for s in sections if not s.get("stage")])
    lines.append("Sprites: %d" % sprite_count)
    lines.append("Total scripts: %d" % total_scripts)
    lines.append("Total costumes/backdrops: %d" % total_costumes)
    lines.append("Total sounds: %d" % total_sounds)
    lines.append("")
    for section in sections:
        head = section["title"]
        if section.get("dirname"):
            head += " -> %s/" % section["dirname"]
        lines.append(head)
        for key, label_key in (("backdrops", "Backdrops"), ("scripts", "Scripts"),
                               ("costumes", "Costumes"), ("sounds", "Sounds")):
            if key in section:
                lines.append("  %s: %d" % (label_key, section[key]))
        if section.get("missing_assets"):
            lines.append("  Missing assets: %d" % section["missing_assets"])
    return "\n".join(lines) + "\n"


def write_media_sb3(arch, items, out_dir):
    """Write sb3 costumes or sounds into out_dir."""
    taken = set()
    written = 0
    missing = 0
    if not items:
        return 0, 0
    os.makedirs(out_dir, exist_ok=True)
    for idx, item in enumerate(items, 1):
        md5ext = item.get("md5ext")
        asset_id = item.get("assetId")
        data_format = item.get("dataFormat")
        display = str(item.get("name") or item.get("costumeName")
                      or item.get("soundName") or ("asset%d" % idx))
        entry = find_archive_entry(arch.names, md5ext=md5ext, md5=md5ext)
        if entry is None and asset_id is not None:
            entry = find_archive_entry(arch.names, ident=asset_id)
        data = arch.read(entry) if entry else None
        if data is None:
            missing += 1
            continue
        ext = os.path.splitext(entry)[1]
        if not ext:
            ext = sniff_extension(data)
        if not ext and data_format:
            ext = "." + str(data_format).lower()
        fname = unique_name(out_dir, "%02d_%s%s"
                            % (idx, safe_name(display, "asset"), ext or ".bin"), taken)
        with open(os.path.join(out_dir, fname), "wb") as fh:
            fh.write(data)
        written += 1
    return written, missing


def write_media_sb2(arch, items, out_dir, kind):
    """Write sb2/sb1 costumes or sounds into out_dir."""
    taken = set()
    written = 0
    missing = 0
    if not items:
        return 0, 0
    os.makedirs(out_dir, exist_ok=True)
    for idx, item in enumerate(items, 1):
        if kind == "sound":
            raw = item.get("md5")
            display = str(item.get("soundName") or item.get("name")
                          or ("sound%d" % idx))
        else:
            raw = item.get("baseLayerMD5") or item.get("md5")
            display = str(item.get("costumeName") or item.get("name")
                          or ("costume%d" % idx))
        entry = find_archive_entry(arch.names, md5ext=raw, md5=raw)
        data = arch.read(entry) if entry else None
        if data is None:
            if kind == "costume" and item.get("text") is not None:
                prefix = ""
                if item.get("fontName"):
                    prefix = "[text costume, font: %s]\n\n" % item["fontName"]
                data = (prefix + str(item["text"])).encode("utf-8", "replace")
                ext = ".txt"
            else:
                missing += 1
                continue
        else:
            ext = os.path.splitext(entry)[1]
            if not ext:
                ext = sniff_extension(data)
        fname = unique_name(out_dir, "%02d_%s%s"
                            % (idx, safe_name(display, "asset"), ext or ".bin"), taken)
        with open(os.path.join(out_dir, fname), "wb") as fh:
            fh.write(data)
        written += 1
    return written, missing


def write_media_sjr(arch, items, out_dir, prefer=None):
    """Write ScratchJr costumes, sounds or backgrounds into out_dir."""
    taken = set()
    written = 0
    missing = 0
    if not items:
        return 0, 0
    os.makedirs(out_dir, exist_ok=True)
    for idx, item in enumerate(items, 1):
        ident = item.get("id")
        display = str(item.get("name") or ("asset%d" % idx))
        fmt_hint = item.get("format")
        entry = find_archive_entry(arch.names, ident=ident, prefer=prefer)
        if entry is None and display:
            lowered = safe_name(display).lower()
            for name in arch.names:
                base = os.path.splitext(os.path.basename(name))[0].lower()
                if lowered and lowered in base:
                    entry = name
                    break
        data = arch.read(entry) if entry else None
        if data is None:
            missing += 1
            continue
        ext = os.path.splitext(entry)[1]
        if not ext:
            ext = sniff_extension(data)
        if not ext and fmt_hint:
            ext = "." + str(fmt_hint).lower()
        fname = unique_name(out_dir, "%02d_%s%s"
                            % (idx, safe_name(display, "asset"), ext or ".bin"), taken)
        with open(os.path.join(out_dir, fname), "wb") as fh:
            fh.write(data)
        written += 1
    return written, missing


# ---------------------------------------------------------------------------
# Target and project writers
# ---------------------------------------------------------------------------

def write_sb3_target(arch, target, folder, is_stage):
    """Write one sb3 target (stage or sprite) folder."""
    os.makedirs(folder, exist_ok=True)
    name = str(target.get("name") or ("Stage" if is_stage else "Sprite"))
    blocks = {k: v for k, v in (target.get("blocks") or {}).items()
              if isinstance(v, dict)}
    rendered = sb3_render_target(blocks)
    scripts = [s for s in rendered if any(ln.strip() for ln in s)]
    costumes = [c for c in (target.get("costumes") or []) if isinstance(c, dict)]
    sounds = [s for s in (target.get("sounds") or []) if isinstance(s, dict)]
    media_dir = os.path.join(folder, "backdrops" if is_stage else "costumes")
    _, cm = write_media_sb3(arch, costumes, media_dir)
    _, sm = write_media_sb3(arch, sounds, os.path.join(folder, "sounds"))
    if scripts:
        write_script_files(scripts, os.path.join(folder, "scripts"))
    variables, lists = sb3_vars(target)
    extra = None
    if write_vars_file(variables, lists, folder):
        extra = ["Variables file: variables.txt"]
    write_info(folder, name, is_stage, len(scripts), len(costumes), len(sounds),
               cm + sm, extra)
    return {"scripts": len(scripts), "costumes": len(costumes),
            "sounds": len(sounds), "missing_assets": cm + sm}


def write_sb2_target(arch, sprite, folder, is_stage):
    """Write one sb2/sb1 sprite (or stage) folder."""
    os.makedirs(folder, exist_ok=True)
    name = str(sprite.get("objName") or sprite.get("name")
               or ("Stage" if is_stage else "Sprite"))
    rendered = [sb2_render_script(s)
                for s in (sprite.get("scripts") or []) if isinstance(s, list)]
    scripts = [s for s in rendered if any(ln.strip() for ln in s)]
    costumes = [c for c in (sprite.get("costumes") or []) if isinstance(c, dict)]
    sounds = [s for s in (sprite.get("sounds") or []) if isinstance(s, dict)]
    media_dir = os.path.join(folder, "backdrops" if is_stage else "costumes")
    _, cm = write_media_sb2(arch, costumes, media_dir, "costume")
    _, sm = write_media_sb2(arch, sounds, os.path.join(folder, "sounds"), "sound")
    if scripts:
        write_script_files(scripts, os.path.join(folder, "scripts"))
    variables, lists = sb2_vars(sprite)
    extra = None
    if write_vars_file(variables, lists, folder):
        extra = ["Variables file: variables.txt"]
    write_info(folder, name, is_stage, len(scripts), len(costumes), len(sounds),
               cm + sm, extra)
    return {"scripts": len(scripts), "costumes": len(costumes),
            "sounds": len(sounds), "missing_assets": cm + sm}


def write_manifest_file(project_dir, manifest):
    with open(os.path.join(project_dir, "manifest.txt"), "w",
              encoding="utf-8") as fh:
        fh.write(manifest)


def extract_sb3_project(arch, doc, doc_key, path, out_root):
    """Extract an sb3 project zip into a project folder."""
    project_name = safe_name(os.path.splitext(os.path.basename(path))[0],
                             "scratch_project")
    project_dir = make_dir(out_root, project_name)
    write_json_copy(arch, doc_key, doc, project_dir, "project.json")
    stage = None
    sprites = []
    for target in doc.get("targets") or []:
        if isinstance(target, dict):
            if target.get("isStage"):
                stage = target
            else:
                sprites.append(target)
    sections = []
    if stage is not None:
        stats = write_sb3_target(arch, stage, os.path.join(project_dir, "stage"),
                                 True)
        stats["backdrops"] = stats.pop("costumes")
        stats["title"] = "Stage"
        stats["stage"] = True
        stats["dirname"] = "stage"
        print("  Stage: %d script(s), %d backdrop(s)"
              % (stats["scripts"], stats["backdrops"]))
        sections.append(stats)
    taken = set(os.listdir(project_dir))
    for target in sprites:
        name = str(target.get("name") or "Sprite")
        folder_name = unique_name(project_dir, safe_name(name, "sprite"), taken)
        stats = write_sb3_target(arch, target,
                                 os.path.join(project_dir, folder_name), False)
        stats["title"] = name
        stats["dirname"] = folder_name
        print("  %s: %d script(s), %d costume(s), %d sound(s)"
              % (name, stats["scripts"], stats["costumes"], stats["sounds"]))
        sections.append(stats)
    write_manifest_file(project_dir, build_manifest(
        project_name, path, "Scratch 3.0 project", sections=sections))
    print("  Extracted to %s" % project_dir)
    return project_dir


def extract_sb3_sprite(arch, doc, doc_key, path, out_root):
    """Extract an sb3 sprite (sprite3 or single-target json)."""
    name = safe_name(doc.get("name")
                     or os.path.splitext(os.path.basename(path))[0], "sprite")
    project_dir = make_dir(out_root, name)
    write_json_copy(arch, doc_key, doc, project_dir, "sprite.json")
    is_stage = bool(doc.get("isStage"))
    stats = write_sb3_target(arch, doc, project_dir, is_stage)
    if is_stage:
        stats["backdrops"] = stats.pop("costumes")
    stats["title"] = "Stage" if is_stage else name
    stats["stage"] = is_stage
    write_manifest_file(project_dir, build_manifest(
        name, path, "Scratch sprite", sections=[stats], sprite_count=0))
    print("  Extracted to %s" % project_dir)
    return project_dir


def extract_sb2(arch, doc, doc_key, path, out_root, kind):
    """Extract an sb2/sb1 project or sprite."""
    if kind == "sb-sprite":
        sprite_name = safe_name(
            str(doc.get("objName") or doc.get("name")
                or os.path.splitext(os.path.basename(path))[0]), "sprite")
        project_dir = make_dir(out_root, sprite_name)
        write_json_copy(arch, doc_key, doc, project_dir, "sprite.json")
        stats = write_sb2_target(arch, doc, project_dir, False)
        stats["title"] = sprite_name
        write_manifest_file(project_dir, build_manifest(
            sprite_name, path, "Scratch sprite", sections=[stats],
            sprite_count=0))
        print("  Extracted to %s" % project_dir)
        return project_dir

    project_name = safe_name(os.path.splitext(os.path.basename(path))[0],
                             "scratch_project")
    project_dir = make_dir(out_root, project_name)
    write_json_copy(arch, doc_key, doc, project_dir, "project.json")
    children = [c for c in (doc.get("children") or []) if isinstance(c, dict)]
    stage = None
    sprites = []
    if doc.get("scripts") or doc.get("costumes"):
        # sb2 style: the top level object is the stage itself
        stage = doc
        sprites = children
    elif children:
        # sb1 style: children[0] is the stage and holds its own sprites
        first = children[0]
        if str(first.get("objName", "")).lower() == "stage" or "children" in first:
            stage = first
            sprites = [c for c in (first.get("children") or [])
                       if isinstance(c, dict)]
        sprites.extend(children[1:])
    sections = []
    if stage is not None:
        stats = write_sb2_target(arch, stage, os.path.join(project_dir, "stage"),
                                 True)
        stats["backdrops"] = stats.pop("costumes")
        stats["title"] = "Stage"
        stats["stage"] = True
        stats["dirname"] = "stage"
        print("  Stage: %d script(s), %d backdrop(s)"
              % (stats["scripts"], stats["backdrops"]))
        sections.append(stats)
    taken = set(os.listdir(project_dir))
    for child in sprites:
        name = str(child.get("objName") or child.get("name") or "Sprite")
        folder_name = unique_name(project_dir, safe_name(name, "sprite"), taken)
        stats = write_sb2_target(arch, child,
                                 os.path.join(project_dir, folder_name), False)
        stats["title"] = name
        stats["dirname"] = folder_name
        print("  %s: %d script(s), %d costume(s), %d sound(s)"
              % (name, stats["scripts"], stats["costumes"], stats["sounds"]))
        sections.append(stats)
    extra_head = None
    author = (doc.get("info") or {}).get("author")
    if author:
        extra_head = ["Author: %s" % author]
    write_manifest_file(project_dir, build_manifest(
        project_name, path, "Scratch project (SB/SB2/SBX)",
        extra_head=extra_head, sections=sections))
    print("  Extracted to %s" % project_dir)
    return project_dir


def extract_sjr(arch, doc, doc_key, path, out_root):
    """Extract a ScratchJr project into a scenes folder tree."""
    project_name = safe_name(os.path.splitext(os.path.basename(path))[0],
                             "scratchjr_project")
    project_dir = make_dir(out_root, project_name)
    write_json_copy(arch, doc_key, doc, project_dir, "project.json")
    scenes_root = os.path.join(project_dir, "scenes")
    os.makedirs(scenes_root, exist_ok=True)
    scene_taken = set()
    sections = []
    total_sprites = 0
    for index, scene in enumerate(doc.get("scenes") or [], 1):
        if not isinstance(scene, dict):
            continue
        scene_name = str(scene.get("name") or ("scene%d" % index))
        scene_dir = os.path.join(
            scenes_root,
            unique_name(scenes_root, safe_name(scene_name, "scene"), scene_taken))
        os.makedirs(scene_dir, exist_ok=True)
        backgrounds = [b for b in (scene.get("backgrounds") or [])
                       if isinstance(b, dict)]
        _, bm = write_media_sjr(arch, backgrounds,
                                os.path.join(scene_dir, "backdrops"),
                                prefer=(".png", ".svg", ".jpg"))
        taken = set(os.listdir(scene_dir))
        scene_stats = {
            "title": "Scene: %s" % scene_name,
            "dirname": os.path.join("scenes", os.path.basename(scene_dir)),
            "backdrops": len(backgrounds), "scripts": 0, "costumes": 0,
            "sounds": 0, "missing_assets": bm,
        }
        for sprite in scene.get("sprites") or []:
            if not isinstance(sprite, dict):
                continue
            sprite_name = str(sprite.get("name") or "Sprite")
            sprite_dir = os.path.join(
                scene_dir,
                unique_name(scene_dir, safe_name(sprite_name, "sprite"), taken))
            os.makedirs(sprite_dir, exist_ok=True)
            scripts = sjr_scripts(sprite)
            if scripts:
                write_script_files(scripts, os.path.join(sprite_dir, "scripts"))
            costumes = [c for c in (sprite.get("costumes") or [])
                        if isinstance(c, dict)]
            sounds = [s for s in (sprite.get("sounds") or [])
                      if isinstance(s, dict)]
            _, cm = write_media_sjr(arch, costumes,
                                    os.path.join(sprite_dir, "costumes"),
                                    prefer=(".png", ".svg", ".jpg"))
            _, sm = write_media_sjr(arch, sounds,
                                    os.path.join(sprite_dir, "sounds"),
                                    prefer=(".m4a", ".wav", ".mp3"))
            write_info(sprite_dir, sprite_name, False, len(scripts),
                       len(costumes), len(sounds), cm + sm)
            scene_stats["scripts"] += len(scripts)
            scene_stats["costumes"] += len(costumes)
            scene_stats["sounds"] += len(sounds)
            scene_stats["missing_assets"] += cm + sm
        total_sprites += len([s for s in (scene.get("sprites") or [])
                              if isinstance(s, dict)])
        sections.append(scene_stats)
    write_manifest_file(project_dir, build_manifest(
        project_name, path, "ScratchJr project", sections=sections,
        sprite_count=total_sprites))
    print("  Extracted to %s" % project_dir)
    return project_dir


def extract_file(path, out_root):
    """Extract a single Scratch file."""
    print("Extracting %s ..." % os.path.basename(path))
    arch = Archive(path)
    doc = None
    doc_key = None
    for key in ("project.json", "sprite.json", "standalone"):
        if key in arch.json_files:
            doc = arch.json_files[key]
            doc_key = key
            break
    if doc is None:
        print("  Skipped: no Scratch project data found")
        return None
    kind = detect_kind(doc)
    if kind is None:
        print("  Skipped: unrecognized Scratch format")
        return None
    if kind == "sb3-project":
        return extract_sb3_project(arch, doc, doc_key, path, out_root)
    if kind == "sb3-sprite":
        return extract_sb3_sprite(arch, doc, doc_key, path, out_root)
    if kind in ("sb-project", "sb-sprite"):
        return extract_sb2(arch, doc, doc_key, path, out_root, kind)
    return extract_sjr(arch, doc, doc_key, path, out_root)


def parse_args(argv):
    """Split argv into input files and an optional output directory."""
    inputs = []
    out_root = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("-o", "--out"):
            index += 1
            if index < len(argv):
                out_root = argv[index]
        elif arg.startswith("--out="):
            out_root = arg.split("=", 1)[1]
        else:
            inputs.append(arg)
        index += 1
    return inputs, out_root


def main(argv):
    inputs, out_root = parse_args(argv)
    if not inputs:
        print(USAGE)
        return 1
    if out_root is None:
        out_root = os.getcwd()
    os.makedirs(out_root, exist_ok=True)
    for path in inputs:
        if not os.path.isfile(path):
            print("File not found: %s" % path)
            continue
        try:
            extract_file(path, out_root)
        except Exception as exc:
            print("  Failed: %s" % exc)
    return 0


if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    sys.exit(main(sys.argv[1:]))
