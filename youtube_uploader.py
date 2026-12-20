#!/usr/bin/env python3
"""
youtube_uploader.py – Videos über die offizielle YouTube Data API auf mehrere Kanäle hochladen.

Befehle:
  login  --account NAME            einmalig: Google-Anmeldung, speichert das Token des Kanals
  check                            zeigt, welche Kanäle verbunden sind
  post   --account NAME --video F  Upload (Standard ist ein Testlauf, ohne --publish wird nichts gesendet)

Dateien (neben dem Skript):
  client_secret.json               Google-OAuth-Client (gemeinsam für alle Kanäle)
  client_secret_NAME.json          optional: eigener Client für den Kanal NAME (eigene Quota)
  tokens/youtube_NAME.json         Tokens der Kanäle (geheim, nie committen)
  youtube_uploaded.json            Schutz vor doppeltem Upload
  logs/youtube.jsonl               Protokoll
"""
import argparse, hashlib, json, os, stat, sys, time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
TOKENS = HERE / "tokens"
LOGS = HERE / "logs"
STATE = HERE / "youtube_uploaded.json"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",  # nur, um den Kanalnamen anzuzeigen
]
BERLIN = ZoneInfo("Europe/Berlin")


def die(msg, code=1):
    print(f"FEHLER: {msg}", file=sys.stderr)
    sys.exit(code)


def client_file(account):
    own = HERE / f"client_secret_{account}.json"
    return own if own.exists() else HERE / "client_secret.json"


def token_file(account):
    return TOKENS / f"youtube_{account}.json"


def log(entry):
    LOGS.mkdir(exist_ok=True)
    entry = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
    with open(LOGS / "youtube.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def file_hash(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_credentials(account):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    tf = token_file(account)
    if not tf.exists():
        die(f"kein Token für '{account}'. Zuerst: python youtube_uploader.py login --account {account}")
    creds = Credentials.from_authorized_user_file(str(tf), SCOPES)
    if not creds.valid:
        if creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                die(f"Token '{account}' konnte nicht erneuert werden ({e}). Bitte neu anmelden: login --account {account}")
            save_token(account, creds)
        else:
            die(f"Token '{account}' ist ungültig. Bitte neu anmelden: login --account {account}")
    return creds


def save_token(account, creds):
    TOKENS.mkdir(exist_ok=True)
    tf = token_file(account)
    tf.write_text(creds.to_json(), encoding="utf-8")
    os.chmod(tf, stat.S_IRUSR | stat.S_IWUSR)


def build_service(account):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=get_credentials(account), cache_discovery=False)


def channel_title(youtube):
    r = youtube.channels().list(part="snippet", mine=True).execute()
    items = r.get("items", [])
    if not items:
        return None
    return items[0]["snippet"]["title"]


# ---------------------------------------------------------------- Befehle

def cmd_login(a):
    from google_auth_oauthlib.flow import InstalledAppFlow
    cf = client_file(a.account)
    if not cf.exists():
        die(f"Datei {cf.name} fehlt im Ordner {HERE}")
    flow = InstalledAppFlow.from_client_secrets_file(str(cf), SCOPES)
    print(f"Anmeldung für Kanal '{a.account}'. Gleich erscheint ein Link: bitte im Browser öffnen.")
    print("WICHTIG: Bei Google genau den Kanal auswählen, der zu diesem Namen gehört.\n")
    creds = flow.run_local_server(port=a.port, open_browser=False, access_type="offline",
                                  prompt="consent",
                                  authorization_prompt_message="Diesen Link im Browser öffnen:\n{url}\n",
                                  success_message="Fertig, du kannst den Tab schließen und zum Terminal zurückkehren.")
    if not creds.refresh_token:
        die("Google hat kein Refresh-Token ausgegeben. Zugriff der App unter myaccount.google.com/permissions entfernen und wiederholen.")
    save_token(a.account, creds)
    from googleapiclient.discovery import build
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    title = channel_title(yt)
    print(f"\nVerbundener Kanal: {title or '(Name nicht abrufbar)'}")
    print(f"Token gespeichert: {token_file(a.account)}")
    log({"event": "login", "account": a.account, "channel": title})


def cmd_check(a):
    accounts = sorted(p.stem.replace("youtube_", "", 1) for p in TOKENS.glob("youtube_*.json")) if TOKENS.exists() else []
    if not accounts:
        print("Noch kein Kanal verbunden. Beginne mit: login --account de")
        return
    for acc in accounts:
        try:
            title = channel_title(build_service(acc))
            print(f"{acc:10} OK   Kanal: {title}")
        except SystemExit:
            print(f"{acc:10} FEHLER (neue Anmeldung nötig)")
        except Exception as e:
            print(f"{acc:10} FEHLER: {str(e)[:120]}")


def parse_publish_at(text):
    """'2026-12-21 08:30' = Berliner Zeit oder volles ISO-Format mit Zeitzone. Gibt einen UTC-String für die API zurück."""
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        die("--publish-at: Format '2026-12-21 08:30' (Berliner Zeit) oder ISO mit Zeitzone")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BERLIN)
    dt = dt.astimezone(timezone.utc)
    if dt <= datetime.now(timezone.utc):
        die("--publish-at: Zeitpunkt liegt in der Vergangenheit")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.astimezone(BERLIN)


def cmd_post(a):
    video = Path(a.video).expanduser()
    if not video.is_file():
        die(f"Datei nicht gefunden: {video}")
    if a.description_file:
        description = Path(a.description_file).expanduser().read_text(encoding="utf-8").strip()
    else:
        description = (a.description or "").strip()
    title = (a.title or "").strip()
    if not title:
        die("--title fehlt")
    if len(title) > 100:
        die(f"Titel hat {len(title)} Zeichen, maximal 100")
    if len(description.encode("utf-8")) > 5000:
        die("Beschreibung länger als 5000 Bytes")
    if "<" in title or ">" in title:
        die("Im Titel sind die Zeichen < und > nicht erlaubt")
    tags = [t.strip() for t in (a.tags or "").split(",") if t.strip()]
    if sum(len(t) + 1 for t in tags) > 480:
        die("Tag-Liste zu lang (maximal etwa 500 Zeichen)")

    publish_at = None
    if a.publish_at:
        publish_at, local = parse_publish_at(a.publish_at)
        privacy = "private"  # für geplante Veröffentlichung verlangt YouTube den Status private
    else:
        privacy = a.privacy

    h = file_hash(video)
    key = f"{a.account}:{h}"
    state = load_state()
    if key in state and not a.force:
        die(f"dieses Video wurde bereits auf '{a.account}' hochgeladen ({state[key].get('url')}). Nochmal: --force")

    size_mb = video.stat().st_size / 1e6
    print(f"Kanal:       {a.account}")
    print(f"Datei:       {video.name} ({size_mb:.1f} MB)")
    print(f"Titel:       {title}")
    print(f"Beschreibung: {len(description)} Zeichen, Tags: {len(tags)}")
    print(f"Sichtbarkeit: {privacy}" + (f", Veröffentlichung {local:%d.%m.%Y %H:%M} (Berlin)" if publish_at else ""))
    print(f"KI-Kennzeichnung: {'ja' if a.ai_label else 'nein'}")
    if not a.publish:
        print("\nTESTLAUF: Es wurde nichts gesendet. Für den echten Upload --publish angeben")
        return

    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    yt = build_service(a.account)

    def make_body(with_ai):
        status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
        if publish_at:
            status["publishAt"] = publish_at
        if with_ai:
            status["containsSyntheticMedia"] = True
        snippet = {"title": title, "description": description, "categoryId": str(a.category)}
        if tags:
            snippet["tags"] = tags
        if a.lang:
            snippet["defaultLanguage"] = a.lang
            snippet["defaultAudioLanguage"] = a.lang
        return {"snippet": snippet, "status": status}

    def upload(with_ai):
        media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True)
        req = yt.videos().insert(part="snippet,status", body=make_body(with_ai), media_body=media)
        resp, last = None, -1
        while resp is None:
            st, resp = req.next_chunk(num_retries=5)
            if st:
                p = int(st.progress() * 100)
                if p != last:
                    print(f"  Upload: {p}%")
                    last = p
        return resp

    ai_set = a.ai_label
    try:
        try:
            resp = upload(a.ai_label)
        except HttpError as e:
            if a.ai_label and e.resp.status == 400 and "containsSyntheticMedia" in str(e):
                print("  API hat die KI-Kennzeichnung abgelehnt, lade ohne sie hoch (bitte manuell in YouTube Studio setzen)")
                ai_set = False
                resp = upload(False)
            else:
                raise
    except HttpError as e:
        reason = ""
        try:
            reason = json.loads(e.content.decode())["error"]["errors"][0]["reason"]
        except Exception:
            pass
        if reason in ("quotaExceeded", "dailyLimitExceeded"):
            die("Tageskontingent der YouTube-API erschöpft (Zurücksetzung gegen 09:00 Uhr Berliner Zeit). Bitte später erneut versuchen.")
        if reason == "uploadLimitExceeded":
            die("Upload-Limit des Kanals für heute erreicht. Bitte später erneut versuchen.")
        log({"event": "error", "account": a.account, "file": video.name, "status": e.resp.status, "reason": reason})
        die(f"YouTube antwortete mit Fehler {e.resp.status} ({reason or 'ohne Grund'})")

    vid = resp["id"]
    url = f"https://youtu.be/{vid}"
    state[key] = {"id": vid, "url": url, "file": video.name, "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    log({"event": "upload", "account": a.account, "file": video.name, "id": vid, "privacy": privacy, "publishAt": publish_at, "ai_label": ai_set})
    print(f"\nFERTIG. ID: {vid}\n{url}")
    print(f"KI-Kennzeichnung: {'gesetzt' if ai_set else 'NICHT gesetzt'}")

    if a.thumbnail:
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(Path(a.thumbnail).expanduser()))).execute()
            print("Vorschaubild: hochgeladen")
        except Exception as e:
            print(f"Vorschaubild nicht hochgeladen ({str(e)[:100]}). Der Kanal muss dafür per Telefon verifiziert sein.")


def main():
    p = argparse.ArgumentParser(description="Upload auf YouTube (mehrere Kanäle)")
    sub = p.add_subparsers(dest="cmd", required=True)
    l = sub.add_parser("login", help="anmelden und Token des Kanals speichern")
    l.add_argument("--account", required=True)
    l.add_argument("--port", type=int, default=0, help="0 = freien Port automatisch wählen")
    sub.add_parser("check", help="welche Kanäle verbunden sind")
    q = sub.add_parser("post", help="Video hochladen")
    q.add_argument("--account", required=True)
    q.add_argument("--video", required=True)
    q.add_argument("--title")
    q.add_argument("--description")
    q.add_argument("--description-file")
    q.add_argument("--tags", help="durch Komma getrennt")
    q.add_argument("--publish-at", help="'2026-12-21 08:30' Berliner Zeit; das Video bleibt bis dahin private")
    q.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    q.add_argument("--lang", default=None, help="Sprache des Videos, z. B. de, en, fr, es")
    q.add_argument("--category", type=int, default=27, help="27 = Bildung")
    q.add_argument("--thumbnail")
    q.add_argument("--no-ai-label", dest="ai_label", action="store_false")
    q.add_argument("--publish", action="store_true", help="wirklich senden (sonst Testlauf)")
    q.add_argument("--force", action="store_true", help="auch hochladen, wenn dieses Video schon hochgeladen wurde")
    q.set_defaults(ai_label=True)
    a = p.parse_args()
    {"login": cmd_login, "check": cmd_check, "post": cmd_post}[a.cmd](a)


if __name__ == "__main__":
    main()
