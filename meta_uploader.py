#!/usr/bin/env python3
"""
meta_uploader.py - Reels per offizieller Meta-API hochladen.

Instagram (Unified Login, Token aus Meta for Developers) und
Facebook-Seiten (Page-Token). Alle Schluessel stehen in .env.meta:

    IG_ENGLISH_ID=...      IG_ENGLISH_TOKEN=...
    IG_DEUTSCH_ID=...      IG_DEUTSCH_TOKEN=...
    FB_FRENCH_ID=...       FB_FRENCH_TOKEN=...      (Seiten-ID und Seiten-Token)

Der Name nach IG_ / FB_ ist der Kontoname (egal ob gross/klein).

Benutzung:
    python meta_uploader.py check
    python meta_uploader.py fb-setup        (Seiten-Tokens aus FB_SYSTEM_TOKEN holen, in .env.meta schreiben)
    python meta_uploader.py post --account english --video videos/clip.mp4 --caption-file videos/clip.txt
    python meta_uploader.py post --account english --video videos/clip.mp4 --caption "Text" --publish
    python meta_uploader.py post --platform fb --account french --video clip.mp4 --caption "Text" --publish
    (Facebook: Querformat wird automatisch als normales Video gepostet, Hochformat als Reel;
     mit --title "Titel" bekommt ein normales Video eine Ueberschrift)

Ohne --publish passiert nur ein Probelauf: es wird NICHTS hochgeladen.
Tokens werden nie ausgegeben und stehen nie in URLs.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

API_VERSION = "v26.0"
GRAPH = f"https://graph.facebook.com/{API_VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{API_VERSION}"

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env.meta"
STATE_FILE = BASE / "uploaded.json"
LOG_FILE = BASE / "logs" / "uploads.jsonl"

POLL_SECONDS = 5
POLL_TIMEOUT = 900  # 15 Minuten warten, bis Instagram das Video verarbeitet hat


class MetaError(Exception):
    def __init__(self, message, code=None, subcode=None):
        super().__init__(message)
        self.code = code
        self.subcode = subcode


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------

def load_env(path=ENV_FILE):
    if not path.exists():
        sys.exit(f"Datei {path.name} nicht gefunden in {path.parent}. Bitte anlegen (Vorlage: .env.example).")
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def find_accounts(env, prefix):
    """prefix = 'IG' oder 'FB' -> {name: (id, token)}"""
    accounts = {}
    for key, value in env.items():
        if key.startswith(prefix + "_") and key.endswith("_ID"):
            name = key[len(prefix) + 1:-3]
            token = env.get(f"{prefix}_{name}_TOKEN")
            if name and token and value:
                accounts[name.lower()] = (value, token)
    return accounts


def get_account(env, platform, name):
    prefix = "IG" if platform == "ig" else "FB"
    accounts = find_accounts(env, prefix)
    key = name.lower()
    if key not in accounts:
        known = ", ".join(sorted(accounts)) or "keines"
        sys.exit(f"Konto '{name}' ({prefix}) steht nicht in .env.meta. Vorhanden: {known}")
    return accounts[key]


def api(method, url, token, *, scheme="Bearer", params=None, data=None,
        headers=None, body=None, timeout=60):
    """Ein HTTP-Aufruf. Der Token geht nur in den Header, nie in die URL."""
    hdrs = {"Authorization": f"{scheme} {token}"}
    if headers:
        hdrs.update(headers)
    try:
        resp = requests.request(method, url, params=params, data=body if body is not None else data,
                                headers=hdrs, timeout=timeout)
    except requests.RequestException as exc:
        raise MetaError(f"Netzwerkfehler: {type(exc).__name__}") from None
    try:
        payload = resp.json()
    except ValueError:
        payload = {}
    if resp.status_code >= 400 or "error" in payload:
        err = payload.get("error", {})
        debug = payload.get("debug_info") or {}
        msg = (err.get("error_user_msg") or err.get("message") or debug.get("message")
               or (resp.text or "").strip()[:400] or f"HTTP {resp.status_code}")
        if err.get("message") is None and debug.get("type"):
            msg = f"{debug.get('type')}: {msg}"
        if not payload and not (resp.text or "").strip():
            keep = ("www-authenticate", "x-fb-trace-id", "x-fb-debug", "facebook-api-version", "content-type")
            hdr = "; ".join(f"{k}: {v}" for k, v in resp.headers.items() if k.lower() in keep)
            msg += f" (leere Serverantwort; Header: {hdr or 'keine'})"
        raise MetaError(f"HTTP {resp.status_code}: {msg}", err.get("code"), err.get("error_subcode"))
    return payload


def file_info(video):
    """Groesse, Aufloesung, Dauer (Dauer/Aufloesung nur, wenn ffprobe da ist)."""
    info = {"size": video.stat().st_size, "width": None, "height": None, "duration": None}
    if shutil.which("ffprobe"):
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height:format=duration",
                 "-of", "json", str(video)],
                capture_output=True, text=True, timeout=30).stdout
            data = json.loads(out)
            stream = (data.get("streams") or [{}])[0]
            info["width"] = stream.get("width")
            info["height"] = stream.get("height")
            dur = (data.get("format") or {}).get("duration")
            info["duration"] = float(dur) if dur else None
        except Exception:
            pass
    return info


def video_key(video):
    h = hashlib.sha1()
    with open(video, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def write_log(entry):
    LOG_FILE.parent.mkdir(exist_ok=True)
    entry = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def upload_file(upload_url, token, video, size):
    with open(video, "rb") as f:
        result = api("POST", upload_url, token, scheme="OAuth",
                     headers={"offset": "0", "file_size": str(size)},
                     body=f, timeout=1800)
    if result.get("success") is False:
        raise MetaError("Datei-Upload fehlgeschlagen: " + json.dumps(result)[:200])
    return result


# --------------------------------------------------------------------------
# Instagram
# --------------------------------------------------------------------------

def ig_profile(acc_id, token):
    return api("GET", f"{GRAPH}/{acc_id}", token,
               params={"fields": "username,followers_count,media_count"})


def ig_quota(acc_id, token):
    try:
        res = api("GET", f"{GRAPH}/{acc_id}/content_publishing_limit", token,
                  params={"fields": "quota_usage,config"})
        item = (res.get("data") or [{}])[0]
        total = (item.get("config") or {}).get("quota_total")
        return item.get("quota_usage"), total
    except MetaError:
        return None, None


def ig_publish_reel(acc_id, token, video, caption, ai_label, size):
    fields = {"media_type": "REELS", "upload_type": "resumable",
              "caption": caption, "share_to_feed": "true"}
    if ai_label:
        fields["is_ai_generated"] = "true"
    try:
        container = api("POST", f"{GRAPH}/{acc_id}/media", token, data=fields)
    except MetaError as exc:
        if ai_label and exc.code == 100:
            print("  ! KI-Kennzeichnung von der API nicht akzeptiert, versuche es ohne")
            fields.pop("is_ai_generated")
            container = api("POST", f"{GRAPH}/{acc_id}/media", token, data=fields)
        else:
            raise
    container_id = container["id"]
    upload_url = container.get("uri") or f"{RUPLOAD}/{container_id}"
    print(f"  Container erstellt: {container_id}")

    print("  lade Video hoch ...")
    upload_file(upload_url, token, video, size)

    print("  warte auf Verarbeitung durch Instagram ...", end="", flush=True)
    waited = 0
    while True:
        st = api("GET", f"{GRAPH}/{container_id}", token, params={"fields": "status_code,status"})
        code = st.get("status_code")
        if code == "FINISHED":
            print(" fertig")
            break
        if code in ("ERROR", "EXPIRED"):
            print()
            raise MetaError(f"Instagram hat das Video abgelehnt ({code}): {st.get('status')}")
        if waited >= POLL_TIMEOUT:
            print()
            raise MetaError("Instagram braucht zu lange für die Verarbeitung (Timeout)")
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        print(".", end="", flush=True)

    published = api("POST", f"{GRAPH}/{acc_id}/media_publish", token, data={"creation_id": container_id})
    media_id = published["id"]
    permalink = None
    try:
        permalink = api("GET", f"{GRAPH}/{media_id}", token, params={"fields": "permalink"}).get("permalink")
    except MetaError:
        pass
    return {"media_id": media_id, "container_id": container_id, "permalink": permalink}


# --------------------------------------------------------------------------
# Facebook-Seite (Reels)
# --------------------------------------------------------------------------

def fb_profile(page_id, token):
    return api("GET", f"{GRAPH}/{page_id}", token, params={"fields": "name,followers_count"})


def fb_finish(url, token, data, ai_label):
    """Abschluss-Aufruf; mit KI-Label, bei 'Invalid parameter' (100) ohne Label wiederholen."""
    if ai_label:
        try:
            res = api("POST", url, token, data={**data, "is_ai_generated": "true"}, timeout=300)
            res["_ai_label"] = True
            return res
        except MetaError as exc:
            if exc.code != 100:
                raise
            print("  ! Facebook hat die KI-Kennzeichnung beim Veröffentlichen abgelehnt, veröffentliche ohne")
    res = api("POST", url, token, data=data, timeout=300)
    res["_ai_label"] = False
    return res


def fb_label_after(video_id, token):
    """Nachtraeglich versuchen, das KI-Label zu setzen (Graph v27). Nur ein Versuch, Fehler sind nicht schlimm."""
    try:
        api("POST", f"https://graph.facebook.com/v27.0/{video_id}", token,
            data={"is_ai_generated": "true"}, timeout=60)
        return True
    except MetaError as exc:
        print(f"  ! KI-Kennzeichnung nachträglich nicht gesetzt: {exc} (Code {exc.code})")
        return False


def fb_publish_reel(page_id, token, video, caption, size, ai_label=True):
    start = api("POST", f"{GRAPH}/{page_id}/video_reels", token, data={"upload_phase": "start"})
    video_id = start["video_id"]
    upload_url = start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{API_VERSION}/{video_id}"
    print(f"  Upload-Sitzung erstellt: {video_id}")

    print("  lade Video hoch ...")
    upload_file(upload_url, token, video, size)

    finish = fb_finish(f"{GRAPH}/{page_id}/video_reels", token,
                       {"upload_phase": "finish", "video_id": video_id,
                        "video_state": "PUBLISHED", "description": caption}, ai_label)
    if finish.get("success") is False:
        raise MetaError("Facebook hat die Veröffentlichung nicht bestätigt: " + json.dumps(finish)[:200])
    labeled = finish["_ai_label"]
    if ai_label and not labeled:
        labeled = fb_label_after(video_id, token)
    return {"media_id": video_id, "container_id": video_id, "ai_label": labeled,
            "permalink": f"https://www.facebook.com/reel/{video_id}"}


def fb_publish_video(page_id, token, video, caption, title, size, ai_label=True):
    """Normaler Video-Beitrag auf einer Seite (z.B. Querformat), Upload in Teilen."""
    base = f"https://graph-video.facebook.com/{API_VERSION}/{page_id}/videos"
    start = api("POST", base, token, data={"upload_phase": "start", "file_size": str(size)}, timeout=120)
    session = start["upload_session_id"]
    video_id = start.get("video_id")
    lo, hi = int(start["start_offset"]), int(start["end_offset"])
    print("  lade Video hoch ...")
    with open(video, "rb") as f:
        while lo < hi:
            f.seek(lo)
            chunk = f.read(hi - lo)
            hdrs = {"Authorization": f"Bearer {token}"}
            try:
                resp = requests.post(base, headers=hdrs, timeout=1800,
                                     data={"upload_phase": "transfer", "upload_session_id": session,
                                           "start_offset": str(lo)},
                                     files={"video_file_chunk": ("chunk", chunk)})
                payload = resp.json()
            except (requests.RequestException, ValueError) as exc:
                raise MetaError(f"Fehler beim Hochladen eines Dateiteils: {type(exc).__name__}") from None
            if resp.status_code >= 400 or "error" in payload:
                err = payload.get("error", {})
                raise MetaError(err.get("message") or f"HTTP {resp.status_code}",
                                err.get("code"), err.get("error_subcode"))
            lo, hi = int(payload["start_offset"]), int(payload["end_offset"])
            print(f"  hochgeladen {min(lo, size) * 100 // size}%")
    data = {"upload_phase": "finish", "upload_session_id": session, "description": caption}
    if title:
        data["title"] = title
    finish = fb_finish(base, token, data, ai_label)
    if finish.get("success") is False:
        raise MetaError("Facebook hat die Veröffentlichung nicht bestätigt: " + json.dumps(finish)[:200])
    video_id = video_id or finish.get("video_id")
    labeled = finish["_ai_label"]
    if ai_label and not labeled and video_id:
        labeled = fb_label_after(video_id, token)
    return {"media_id": video_id, "container_id": video_id, "ai_label": labeled,
            "permalink": f"https://www.facebook.com/watch/?v={video_id}" if video_id else None}


# --------------------------------------------------------------------------
# Befehle
# --------------------------------------------------------------------------

def page_key(name):
    """Kontoname fuer .env.meta aus dem Seitennamen (nur Buchstaben/Ziffern, Grossbuchstaben)."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()
    return slug or "PAGE"


def update_env(updates, path=ENV_FILE):
    """Ersetzt/ergaenzt Zeilen KEY=VALUE in .env.meta, alles andere bleibt erhalten."""
    lines = path.read_text(encoding="utf-8").splitlines()
    done = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in updates:
            out.append(f"{key}={updates[key]}")
            done.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in done:
            out.append(f"{key}={value}")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def cmd_fb_setup(args):
    env = load_env()
    system_token = env.get("FB_SYSTEM_TOKEN")
    if not system_token:
        sys.exit("In .env.meta fehlt FB_SYSTEM_TOKEN.")
    pages = []
    url = f"{GRAPH}/me/accounts"
    params = {"fields": "id,name,access_token", "limit": 100}
    try:
        while url:
            res = api("GET", url, system_token, params=params)
            pages += res.get("data", [])
            url = res.get("paging", {}).get("next")
            params = None
            if url:  # next-URL enthaelt keinen Token, nur Cursor
                pass
    except MetaError as exc:
        sys.exit(f"Seiten konnten nicht abgerufen werden: {exc} (Code {exc.code})")
    if not pages:
        sys.exit("Keine Seiten gefunden. Bitte prüfen, ob dem Systemnutzer Seiten zugewiesen sind "
                 "und das Token die Berechtigung pages_show_list hat.")
    updates = {}
    for page in pages:
        if not page.get("access_token"):
            print(f"  ! Seite «{page.get('name')}» hat kein Token, übersprungen")
            continue
        key = page_key(page["name"])
        if f"FB_{key}_ID" in updates:
            key = f"{key}_{page['id'][-4:]}"
        updates[f"FB_{key}_ID"] = page["id"]
        updates[f"FB_{key}_TOKEN"] = page["access_token"]
        print(f"OK   Seite «{page['name']}» -> Konto '{key.lower()}'")
    update_env(updates)
    print(f"\nGeschrieben in {ENV_FILE.name}: {len(updates) // 2} Seiten. Als Nächstes: python meta_uploader.py check")


def cmd_check(args):
    env = load_env()
    found = False
    for platform, prefix, fn in (("Instagram", "IG", ig_profile), ("Facebook", "FB", fb_profile)):
        for name, (acc_id, token) in sorted(find_accounts(env, prefix).items()):
            found = True
            try:
                res = fn(acc_id, token)
                label = res.get("username") or res.get("name")
                print(f"OK   {platform:9} {name:10} -> {label}, Follower: {res.get('followers_count')}")
            except MetaError as exc:
                print(f"FAIL {platform:9} {name:10} -> {exc} (Code {exc.code})")
    if not found:
        print("In .env.meta ist kein Konto eingetragen (erwartet: IG_<NAME>_ID und IG_<NAME>_TOKEN).")


def cmd_post(args):
    env = load_env()
    platform = args.platform
    acc_id, token = get_account(env, platform, args.account)

    video = Path(args.video).expanduser()
    if not video.is_absolute() and not video.exists():
        video = BASE / video
    if not video.is_file():
        sys.exit(f"Video nicht gefunden: {args.video}")

    caption = args.caption or ""
    if args.caption_file:
        cf = Path(args.caption_file).expanduser()
        if not cf.is_absolute() and not cf.exists():
            cf = BASE / cf
        if not cf.is_file():
            sys.exit(f"Textdatei nicht gefunden: {args.caption_file}")
        caption = cf.read_text(encoding="utf-8").strip()

    info = file_info(video)
    mb = info["size"] / 1024 / 1024
    fmt = args.format
    if platform == "fb":
        if fmt == "auto":
            fmt = "video" if (info["width"] and info["height"] and info["width"] > info["height"]) else "reel"
    print(f"Plattform: {'Instagram' if platform == 'ig' else 'Facebook-Seite'}  |  Konto: {args.account}"
          + (f"  |  Format: {'normales Video' if fmt == 'video' else 'Reel'}" if platform == "fb" else ""))
    print(f"Video: {video.name}  |  {mb:.1f} MB", end="")
    if info["width"]:
        print(f"  |  {info['width']}x{info['height']}", end="")
    if info["duration"]:
        print(f"  |  {info['duration']:.0f} s", end="")
    print()
    print(f"Text ({len(caption)} Zeichen): {caption[:120]}{'...' if len(caption) > 120 else ''}")

    warnings = []
    if video.suffix.lower() not in (".mp4", ".mov"):
        warnings.append("Format ist nicht mp4/mov, empfohlen wird mp4")
    if fmt != "video" and info["width"] and info["height"] and abs(info["width"] / info["height"] - 9 / 16) > 0.05:
        warnings.append("Video ist nicht im Hochformat 9:16, im Reel kann es beschnitten werden")
    if fmt != "video" and info["duration"] and info["duration"] > 900:
        warnings.append("länger als 15 Minuten, Reels werden eventuell nicht akzeptiert")
    if platform == "ig" and len(caption) > 2200:
        warnings.append("Text länger als 2200 Zeichen, Instagram lehnt ihn ab")
    for w in warnings:
        print(f"  ! {w}")

    state = load_state()
    key = f"{platform}:{args.account.lower()}:{video_key(video)}"
    if key in state and not args.force:
        prev = state[key]
        sys.exit(f"Dieses Video wurde auf diesem Konto bereits veröffentlicht ({prev.get('time')}): "
                 f"{prev.get('permalink') or prev.get('media_id')}\n"
                 f"Zum erneuten Veröffentlichen --force angeben")

    try:
        if platform == "ig":
            prof = ig_profile(acc_id, token)
            used, total = ig_quota(acc_id, token)
            print(f"Token funktioniert: @{prof.get('username')}, Veröffentlichungslimit: {used}/{total} in 24 Stunden")
        else:
            prof = fb_profile(acc_id, token)
            print(f"Token funktioniert: Seite «{prof.get('name')}»")
    except MetaError as exc:
        sys.exit(f"Token funktioniert nicht: {exc} (Code {exc.code}). Bitte ein neues erzeugen.")

    if not args.publish:
        print("\nTESTLAUF: Es wurde nichts hochgeladen oder veröffentlicht.")
        print("Zum echten Veröffentlichen --publish angeben")
        return

    print("\nVeröffentliche ...")
    try:
        if platform == "ig":
            result = ig_publish_reel(acc_id, token, video, caption, not args.no_ai_label, info["size"])
        else:
            if fmt == "video":
                result = fb_publish_video(acc_id, token, video, caption, args.title, info["size"], not args.no_ai_label)
            else:
                result = fb_publish_reel(acc_id, token, video, caption, info["size"], not args.no_ai_label)
    except MetaError as exc:
        write_log({"ok": False, "platform": platform, "account": args.account,
                   "video": video.name, "error": str(exc), "code": exc.code})
        sys.exit(f"\nMeta-API-Fehler (Code {exc.code}, Subcode {exc.subcode}): {exc}")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state[key] = {"time": now, "media_id": result["media_id"], "permalink": result["permalink"],
                  "video": video.name}
    save_state(state)
    write_log({"ok": True, "platform": platform, "account": args.account,
               "video": video.name, **result})
    print(f"\nFERTIG. ID: {result['media_id']}")
    if result["permalink"]:
        print(f"Link: {result['permalink']}")
    if platform == "fb" and not args.no_ai_label:
        if result.get("ai_label"):
            print("KI-Kennzeichnung: gesetzt")
        else:
            print("KI-Kennzeichnung: per API NICHT gesetzt. Bitte manuell in den Video-Einstellungen auf Facebook aktivieren.")


def main():
    parser = argparse.ArgumentParser(description="Reels über die offizielle Meta-API veröffentlichen")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="alle Tokens aus .env.meta prüfen (veröffentlicht nichts)")

    sub.add_parser("fb-setup", help="Seiten-Tokens aus FB_SYSTEM_TOKEN holen und in .env.meta schreiben")

    post = sub.add_parser("post", help="Reel veröffentlichen (ohne --publish nur Testlauf)")
    post.add_argument("--platform", choices=["ig", "fb"], default="ig")
    post.add_argument("--account", required=True, help="Kontoname aus .env.meta, z. B. english")
    post.add_argument("--video", required=True)
    post.add_argument("--caption", default="")
    post.add_argument("--caption-file")
    post.add_argument("--title", default="", help="Titel (nur Facebook, normales Video)")
    post.add_argument("--format", choices=["auto", "reel", "video"], default="auto",
                      help="Facebook: reel (hochkant) oder video (normaler Beitrag); auto = nach Seitenverhältnis")
    post.add_argument("--publish", action="store_true", help="wirklich veröffentlichen")
    post.add_argument("--no-ai-label", action="store_true", help="keine KI-Kennzeichnung setzen")
    post.add_argument("--force", action="store_true", help="dasselbe Video erneut veröffentlichen")

    args = parser.parse_args()
    if args.cmd == "check":
        cmd_check(args)
    elif args.cmd == "fb-setup":
        cmd_fb_setup(args)
    else:
        cmd_post(args)


if __name__ == "__main__":
    main()