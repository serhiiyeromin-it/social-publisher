#!/usr/bin/env python3
"""
publish.py – ein Aufruf: das Video geht auf YouTube, Instagram (und auf die Facebook-Seite, falls vorhanden).

Start:    python publish.py
Danach fragt das Skript: Kanal, Video, Text für YouTube, Text für Instagram/Facebook, Zeitpunkt.
Es zeigt zuerst einen Testlauf beider Uploader und sendet erst nach deinem "j" wirklich.

Die Dateien youtube_uploader.py und meta_uploader.py müssen daneben liegen.
"""
import argparse, re, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable

# Wohin das Video je Kanal geht. fb = None: dieser Kanal hat keine Facebook-Seite,
# dorthin gelangt es über die automatische Weitergabe von Instagram (Konten-Center).
# Beispiel-Konfiguration: Namen an die eigenen Konten anpassen (siehe README).
# yt = Kanalname für youtube_uploader.py, ig/fb = Kontoname in .env.meta, lang = Videosprache.
ACCOUNTS = {
    "de": {"yt": "de", "ig": "de", "fb": None, "lang": "de"},
    "en": {"yt": "en", "ig": "en", "fb": "en", "lang": "en"},
    "fr": {"yt": "fr", "ig": "fr", "fb": "fr", "lang": "fr"},
    "es": {"yt": "es", "ig": "es", "fb": "es", "lang": "es"},
}


def ask(prompt, default=None):
    s = input(f"{prompt}" + (f" [{default}]" if default else "") + ": ").strip()
    return s or default


def read_block(title):
    print(f"\n{title}")
    print("(Text komplett einfügen, dann in einer neuen Zeile END schreiben und Enter drücken)")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line.strip() == "END":
            break
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def split_title(text):
    """erste nicht leere Zeile = Titel, der Rest = Beschreibung"""
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return "", ""
    return lines[0].strip(), "\n".join(lines[1:]).strip()


def hashtags_to_tags(text, limit=15):
    seen, out = set(), []
    for t in re.findall(r"#(\w+)", text):
        if t.lower() in ("shorts",) or t.lower() in seen:
            continue
        seen.add(t.lower())
        out.append(t)
    return ",".join(out[:limit])


def pick_video(arg):
    if arg:
        p = Path(arg.strip().strip("'\"")).expanduser()
    else:
        vids = sorted((HERE / "videos").glob("*.mp4"), key=lambda f: f.stat().st_mtime, reverse=True) \
            if (HERE / "videos").exists() else []
        default = str(vids[0]) if vids else None
        p = Path(ask("Pfad zum Video (Datei ins Fenster ziehen geht auch)", default) or "").expanduser()
        p = Path(str(p).strip("'\""))
    if not p.is_file():
        sys.exit(f"Datei nicht gefunden: {p}")
    return p


def run(cmd):
    print("\n$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd[1:]).replace(str(HERE) + "/", ""))
    return subprocess.run(cmd, cwd=HERE).returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", help="Kanalname, z. B. de / en / fr / es")
    ap.add_argument("--video")
    ap.add_argument("--only", choices=["yt", "meta"], help="nur YouTube oder nur Meta")
    ap.add_argument("--force", action="store_true", help="erneuten Upload desselben Videos erlauben")
    a = ap.parse_args()

    account = a.account or ask(f"Kanal ({'/'.join(ACCOUNTS)})", "de")
    if account not in ACCOUNTS:
        sys.exit(f"Unbekannter Kanal: {account}")
    cfg = ACCOUNTS[account]
    video = pick_video(a.video)

    yt_text = meta_text = ""
    if a.only != "meta":
        yt_text = read_block("TEXT FÜR YOUTUBE (erste Zeile = Titel, danach Beschreibung)")
        if not yt_text:
            sys.exit("Text für YouTube ist leer")
    if a.only != "yt":
        meta_text = read_block("TEXT FÜR INSTAGRAM / FACEBOOK (erste Zeile = Titel, danach Beschreibung)")
        if not meta_text:
            if not yt_text:
                sys.exit("Text für Meta ist leer")
            print("Kein Text für Meta eingegeben: verwende den YouTube-Text.")
            meta_text = yt_text

    publish_at = None
    if a.only != "meta":
        publish_at = ask("\nWann auf YouTube veröffentlichen? Enter = sofort, oder Berliner Zeit, z. B. 2026-12-21 08:30")
        if publish_at:
            print("Achtung: Instagram und Facebook werden sofort nach deiner Bestätigung veröffentlicht.")

    tmp = Path(tempfile.mkdtemp(prefix="publish_"))
    steps = []
    force = ["--force"] if a.force else []

    if yt_text:
        title, desc = split_title(yt_text)
        (tmp / "yt_desc.txt").write_text(desc, encoding="utf-8")
        cmd = [PY, str(HERE / "youtube_uploader.py"), "post", "--account", cfg["yt"], "--video", str(video),
               "--title", title, "--description-file", str(tmp / "yt_desc.txt"), "--lang", cfg["lang"]]
        tags = hashtags_to_tags(yt_text)
        if tags:
            cmd += ["--tags", tags]
        cmd += ["--publish-at", publish_at] if publish_at else ["--privacy", "public"]
        steps.append(("YouTube", cmd + force))

    if meta_text:
        title, desc = split_title(meta_text)
        (tmp / "meta_caption.txt").write_text(meta_text, encoding="utf-8")
        base = [PY, str(HERE / "meta_uploader.py"), "post", "--video", str(video),
                "--caption-file", str(tmp / "meta_caption.txt")]
        steps.append(("Instagram", base + ["--platform", "ig", "--account", cfg["ig"]] + force))
        if cfg["fb"]:
            steps.append(("Facebook", base + ["--platform", "fb", "--account", cfg["fb"], "--title", title] + force))
        else:
            print("\nFacebook: für diesen Kanal gibt es keine eigene Seite, das Video gelangt nur "
                  "über die automatische Weitergabe von Instagram dorthin (falls im Konten-Center aktiviert).")

    print("\n" + "=" * 60 + "\nTESTLAUF (es wird nichts gesendet)\n" + "=" * 60)
    for name, cmd in steps:
        print(f"\n--- {name} ---")
        run(cmd)

    if (ask("\nWirklich senden? (j/n)", "n") or "n").lower() not in ("j", "ja", "y", "yes"):
        print("Abgebrochen, nichts wurde gesendet.")
        return

    results = []
    for name, cmd in steps:
        print(f"\n{'=' * 60}\nSENDEN: {name}\n{'=' * 60}")
        results.append((name, run(cmd + ["--publish"])))

    print("\n" + "=" * 60 + "\nERGEBNIS")
    for name, rc in results:
        print(f"  {name:10} {'OK' if rc == 0 else 'FEHLER (siehe Meldungen oben)'}")
    if any(rc != 0 for _, rc in results):
        print("Was mit OK durchging, muss nicht wiederholt werden: die Uploader schützen vor Doppelposts.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
