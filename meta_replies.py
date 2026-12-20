#!/usr/bin/env python3
"""
meta_replies.py - auf einfache Kommentare bei Instagram mit Vorlagen antworten.

Benutzt dieselbe .env.meta wie meta_uploader.py (IG_<NAME>_ID und IG_<NAME>_TOKEN).

Benutzung:
    python meta_replies.py --account english            (Probelauf: zeigt nur, was geantwortet wuerde)
    python meta_replies.py --account english --publish  (Antworten wirklich senden)
    python meta_replies.py --account english --max 1 --publish
    python meta_replies.py --account english --like --publish        (liken UND antworten)
    python meta_replies.py --account english --only-like --max 5 --publish   (nur liken, nicht antworten)

Es wird nur auf Kommentare geantwortet, die aus Emojis oder kurzem Lob (ohne Frage) bestehen.
Alles andere bleibt fuer dich liegen. Tokens werden nie ausgegeben und stehen nie in URLs.
"""

import argparse
import json
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

API_VERSION = "v26.0"
GRAPH = f"https://graph.facebook.com/{API_VERSION}"

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env.meta"
STATE_FILE = BASE / "replied.json"
LOG_FILE = BASE / "logs" / "replies.jsonl"

# Vorlagen je Konto (hier bearbeiten). Zufaellig gewaehlt, nie zweimal hintereinander dieselbe.
REPLY_TEMPLATES = {
    "deutsch": ["Danke dir! 🙏", "Vielen Dank! 😊", "Danke fürs Zuschauen! 🎧", "Freut mich sehr! ✨", "Danke dir, schön dass du da bist! 🌙"],
    "english": ["Thank you! 🙏", "Thanks so much! 😊", "Thanks for watching! 🎧", "Glad you like it! ✨", "Appreciate it! 🌙"],
    "french":  ["Merci ! 🙏", "Merci beaucoup ! 😊", "Merci de regarder ! 🎧", "Ça fait plaisir ! ✨", "Merci à toi ! 🌙"],
    "spanish": ["¡Gracias! 🙏", "¡Muchas gracias! 😊", "¡Gracias por ver! 🎧", "¡Me alegra mucho! ✨", "¡Gracias a ti! 🌙"],
}

# Kurze Lobes-Woerter: nur Kommentare mit diesen Woertern (oder nur Emojis) bekommen eine Vorlage.
PRAISE_WORDS = (
    "thank", "love", "great", "nice", "amazing", "beautiful", "perfect", "awesome", "good",
    "danke", "super", "toll", "schön", "schon", "klasse", "genial", "liebe", "gut",
    "merci", "génial", "magnifique", "beau", "bravo", "top",
    "gracias", "excelente", "hermoso", "bonito", "bueno", "me encanta", "gran",
)


class MetaError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def load_env(path=ENV_FILE):
    if not path.exists():
        sys.exit(f"Datei {path.name} nicht gefunden in {path.parent}.")
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def get_account(env, name):
    acc_id = env.get(f"IG_{name.upper()}_ID")
    token = env.get(f"IG_{name.upper()}_TOKEN")
    if not acc_id or not token:
        known = sorted(k[3:-3].lower() for k in env if k.startswith("IG_") and k.endswith("_ID"))
        sys.exit(f"Konto '{name}' steht nicht in .env.meta. Vorhanden: {', '.join(known) or 'keines'}")
    return acc_id, token


def api(method, url, token, *, params=None, data=None, timeout=60):
    """Ein HTTP-Aufruf. Der Token geht nur in den Header, nie in die URL."""
    try:
        resp = requests.request(method, url, params=params, data=data, timeout=timeout,
                                headers={"Authorization": f"Bearer {token}"})
    except requests.RequestException as exc:
        raise MetaError(f"Netzwerkfehler: {type(exc).__name__}") from None
    try:
        payload = resp.json()
    except ValueError:
        payload = {}
    if resp.status_code >= 400 or "error" in payload:
        err = payload.get("error", {})
        raise MetaError(err.get("message") or f"HTTP {resp.status_code}", err.get("code"))
    return payload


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


def comment_is_simple(text):
    """True nur fuer reine Emojis/Symbole oder kurzes Lob (max. 4 Woerter) ohne Frage."""
    t = (text or "").strip()
    if not t or "?" in t or "@" in t or "http" in t.lower():
        return False
    if not any(ch.isalnum() for ch in t):  # nur Emojis/Zeichen (Buchstaben jeder Schrift zaehlen als Text)
        return True
    if len(t) > 30 or len(t.split()) > 4:  # nur kurze Kommentare (max. 4 Woerter)
        return False
    low = t.lower()
    return any(w in low for w in PRAISE_WORDS)


def parse_ts(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


def main():
    parser = argparse.ArgumentParser(description="Vorlagen-Antworten auf einfache Instagram-Kommentare")
    parser.add_argument("--account", required=True, help="Kontoname aus .env.meta, z. B. english")
    parser.add_argument("--publish", action="store_true", help="Antworten wirklich senden (ohne das nur Anzeige)")
    parser.add_argument("--like", action="store_true", help="zusätzlich zur Antwort den Kommentar liken")
    parser.add_argument("--only-like", action="store_true", help="nur Kommentare liken, keine Antworten")
    parser.add_argument("--max", type=int, default=5, help="Antworten pro Lauf (Standard 5)")
    parser.add_argument("--days", type=int, default=7, help="Kommentare höchstens N Tage alt (Standard 7)")
    parser.add_argument("--media", type=int, default=10, help="wie viele der letzten Reels durchsucht werden (Standard 10)")
    args = parser.parse_args()

    env = load_env()
    acc_id, token = get_account(env, args.account)
    templates = REPLY_TEMPLATES.get(args.account.lower())
    if not templates:
        sys.exit(f"Für das Konto '{args.account}' gibt es keine Vorlagen in REPLY_TEMPLATES (am Dateianfang).")

    try:
        prof = api("GET", f"{GRAPH}/{acc_id}", token, params={"fields": "username"})
    except MetaError as exc:
        sys.exit(f"Token funktioniert nicht: {exc} (Code {exc.code})")
    own = (prof.get("username") or "").lower()
    print(f"Konto: @{own}  |  {'SENDEN' if args.publish else 'TESTLAUF (es wird nichts gesendet)'}"
          f"  |  höchstens {args.max} Antworten, letzte {args.days} Tage")

    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    state = load_state()
    try:
        media = api("GET", f"{GRAPH}/{acc_id}/media", token,
                    params={"fields": "id,timestamp,permalink", "limit": args.media})["data"]
    except MetaError as exc:
        sys.exit(f"Reels konnten nicht abgerufen werden: {exc} (Code {exc.code})")

    candidates, skipped = [], 0
    for m in media:
        try:
            res = api("GET", f"{GRAPH}/{m['id']}/comments", token,
                      params={"fields": "id,text,username,timestamp,replies{username}", "limit": 50})
        except MetaError as exc:
            print(f"  ! Kommentare von Reel {m['id']}: {exc} (Code {exc.code})")
            continue
        for c in res.get("data", []):
            ts = parse_ts(c.get("timestamp"))
            if ts and ts < since:
                continue
            if (c.get("username") or "").lower() == own:
                continue
            if args.only_like:
                if f"like:{args.account.lower()}:{c['id']}" in state:
                    continue
            else:
                if f"{args.account.lower()}:{c['id']}" in state:
                    continue
                replied = [r.get("username", "").lower() for r in c.get("replies", {}).get("data", [])]
                if own in replied:
                    continue
            if comment_is_simple(c.get("text")):
                c["_link"] = m.get("permalink") or m["id"]
                candidates.append(c)
            else:
                skipped += 1

    print(f"Passend für eine Vorlage: {len(candidates)}  |  übersprungen (Fragen/lange Texte, bleiben dir): {skipped}")
    last = None
    sent = 0
    liked = 0
    batch = candidates[:args.max]
    do_like = args.like or args.only_like
    for n, c in enumerate(batch):
        text = None if args.only_like else random.choice([t for t in templates if t != last] or templates)
        last = text or last
        action = "Like" if args.only_like else ("Like + Antwort" if args.like else "Antwort")
        print(f"  @{c.get('username')}: {c.get('text')!r}  ->  {action}" + (f": {text}" if text else ""))
        print(f"      Reel: {c['_link']}")
        if not args.publish:
            continue
        if do_like:
            try:
                api("POST", f"{GRAPH}/{acc_id}/likes", token, data={"comment_id": c["id"]})
                state[f"like:{args.account.lower()}:{c['id']}"] = {
                    "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                save_state(state)
                write_log({"ok": True, "kind": "like", "account": args.account, "comment": c["id"]})
                liked += 1
            except MetaError as exc:
                print(f"    ! Like nicht gesetzt: {exc} (Code {exc.code})")
                write_log({"ok": False, "kind": "like", "account": args.account, "comment": c["id"],
                           "error": str(exc), "code": exc.code})
        if text:
            try:
                api("POST", f"{GRAPH}/{c['id']}/replies", token, data={"message": text})
            except MetaError as exc:
                print(f"    ! nicht gesendet: {exc} (Code {exc.code})")
                write_log({"ok": False, "account": args.account, "comment": c["id"], "error": str(exc), "code": exc.code})
                continue
            state[f"{args.account.lower()}:{c['id']}"] = {
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": text}
            save_state(state)
            write_log({"ok": True, "account": args.account, "comment": c["id"], "text": text})
            sent += 1
        if n < len(batch) - 1:
            time.sleep(random.uniform(15, 45) if text else random.uniform(5, 15))

    if not args.publish:
        print("\nTESTLAUF: Es wurde nichts gesendet. Für echte Antworten --publish angeben")
    else:
        print(f"\nGesendete Antworten: {sent}  |  gesetzte Likes: {liked}")


if __name__ == "__main__":
    main()
