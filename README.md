# social-publisher

Ein kleines Python-Werkzeug, das **ein Video mit einem Befehl** auf **YouTube**, **Instagram** und **Facebook** veröffentlicht – über die offiziellen Schnittstellen (YouTube Data API v3, Meta Graph API), ohne Browser-Automatisierung.

*English summary: see [README.en.md](README.en.md).*

## Warum?

Wer mehrere Kanäle in verschiedenen Sprachen betreibt, lädt dasselbe Video jedes Mal mehrfach hoch: Titel, Beschreibung, Hashtags, KI-Kennzeichnung, Zeitplan. Das Projekt automatisiert genau diesen Schritt – mit Sicherheitsnetzen, damit nichts doppelt oder versehentlich veröffentlicht wird.

## Aufbau

```
                 publish.py            (fragt Kanal, Video, Texte, Zeitpunkt;
                     |                  zeigt erst einen Testlauf, dann Bestätigung)
          +----------+-----------+
          |                      |
 youtube_uploader.py      meta_uploader.py        meta_replies.py (optional)
 YouTube Data API v3      Instagram-Reels +       Vorlagen-Antworten auf
 mehrere Kanäle           Facebook-Seiten         einfache Kommentare
```

Die drei Uploader sind **bewusst eigenständige Dateien**: Sie importieren sich nicht gegenseitig. `publish.py` startet sie als getrennte Prozesse. Fällt ein Dienst aus (Token abgelaufen, Quota erschöpft), laufen die anderen weiter, und am Ende steht eine Übersicht pro Plattform.

## Funktionen

- **Testlauf als Standard:** Ohne `--publish` wird nichts hochgeladen, es werden nur Eingaben geprüft und der Plan angezeigt.
- **Mehrere Kanäle/Konten** pro Plattform, je ein eigenes Token.
- **Schutz vor Doppel-Uploads:** Prüfsumme (SHA-1) des Videos pro Konto; Wiederholung nur mit `--force`.
- **KI-Kennzeichnung** (synthetische Inhalte) wird gesetzt, soweit die API es erlaubt; Rückfall ohne Abbruch, mit klarer Meldung.
- **YouTube:** geplante Veröffentlichung (`--publish-at`, Berliner Zeit), Tags aus Hashtags, fortsetzbarer Upload mit Wiederholungen, verständliche Meldung bei erschöpfter Quota.
- **Facebook:** Reels (Hochformat) oder normales Video (Querformat) automatisch nach Seitenverhältnis.
- **Geheimnisse bleiben draußen:** Tokens stehen nur in `.env.meta` bzw. `tokens/`, werden nie ausgegeben und nie in URLs gesendet.
- **Tests** für die reine Logik (`pytest`), laufen automatisch in GitHub Actions.

## Status

YouTube-Upload und Facebook-Upload sind im Praxiseinsatz getestet. Instagram-Reels sind nach dem offiziellen Ablauf (Container, Upload, Veröffentlichung) implementiert; der Praxistest läuft.

## Einrichtung

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env.meta        # echte Werte eintragen (Datei ist in .gitignore)
```

**Meta (Instagram/Facebook):** Token und IDs der Konten in `.env.meta` eintragen. Für Facebook-Seiten genügt das Token eines Systemnutzers; `python meta_uploader.py fb-setup` holt dann alle Seiten-Tokens automatisch.

**YouTube:** In der Google Cloud Console den *YouTube Data API v3* aktivieren, einen OAuth-Client vom Typ *Desktop-App* anlegen und die JSON-Datei als `client_secret.json` neben die Skripte legen. Danach pro Kanal einmal anmelden:

```bash
python youtube_uploader.py login --account de
python youtube_uploader.py check
```

Die Kanalnamen (`de`, `en`, …) werden in `publish.py` im Wörterbuch `ACCOUNTS` zugeordnet.

## Benutzung

Alles auf einmal (interaktiv):

```bash
python publish.py
```

Einzeln:

```bash
python youtube_uploader.py post --account de --video clip.mp4 --title "Titel #Shorts" \
    --description-file beschreibung.txt --lang de --publish-at "2026-12-21 08:30"        # Testlauf
python youtube_uploader.py post ... --publish                                            # echt senden

python meta_uploader.py post --platform ig --account de --video clip.mp4 --caption-file text.txt
python meta_uploader.py post --platform fb --account en --video clip.mp4 --caption-file text.txt --title "Titel"
```

## Grenzen (bewusst nicht enthalten)

- Keine Warteschlange und keine Oberfläche – es ist ein Kommandozeilenwerkzeug.
- Instagram/Facebook veröffentlichen sofort; ein Zeitplan ist nur für YouTube umgesetzt.
- Persönliche Facebook-Profile sind über die API nicht erreichbar, nur Seiten.
- YouTube-Quota: ein Upload kostet 1600 Einheiten, Standard-Tageskontingent 10 000 pro Google-Cloud-Projekt (gilt für alle Kanäle dieses Projekts gemeinsam).

## Sicherheit

`.env.meta`, `client_secret*.json`, `tokens/`, Logs und Zustandsdateien stehen in `.gitignore`. Vor dem ersten Push sollte ein Secret-Scanner (z. B. `gitleaks detect`) laufen. Ein einmal veröffentlichtes Token gilt als kompromittiert und muss erneuert werden.

## Tests

```bash
pip install pytest && pytest -q
```

## Lizenz

Alle Rechte vorbehalten, siehe [LICENSE](LICENSE). Einsicht zu Informations- und Bewerbungszwecken ist erlaubt.
