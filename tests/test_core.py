"""Tests für die reine Logik (ohne Netzwerk, ohne Zugangsdaten)."""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import meta_replies
import meta_uploader
import publish
import youtube_uploader


def test_split_title_trennt_titel_und_beschreibung():
    title, desc = publish.split_title("\n\nMein Titel #Shorts\nZeile 1\n\n#a #b")
    assert title == "Mein Titel #Shorts"
    assert desc == "Zeile 1\n\n#a #b"


def test_split_title_leer():
    assert publish.split_title("   \n ") == ("", "")


def test_hashtags_werden_zu_tags_ohne_shorts_und_duplikate():
    tags = publish.hashtags_to_tags("#Shorts #Deutschlernen #deutschlernen #LearnGerman")
    assert tags == "Deutschlernen,LearnGerman"


def test_hashtags_begrenzt_auf_limit():
    text = " ".join(f"#tag{i}" for i in range(40))
    assert len(publish.hashtags_to_tags(text, limit=15).split(",")) == 15


def test_publish_at_berliner_zeit_wird_utc():
    iso, local = youtube_uploader.parse_publish_at("2030-01-15 08:30")
    assert iso == "2030-01-15T07:30:00Z"  # Winterzeit: UTC+1
    assert local.hour == 8


def test_publish_at_vergangenheit_wird_abgelehnt():
    with pytest.raises(SystemExit):
        youtube_uploader.parse_publish_at("2020-01-01 08:30")


def test_publish_at_ungueltiges_format():
    with pytest.raises(SystemExit):
        youtube_uploader.parse_publish_at("morgen früh")


def test_find_accounts_liest_ig_und_fb():
    env = {"IG_ONE_ID": "1", "IG_ONE_TOKEN": "t1", "FB_TWO_ID": "2", "FB_TWO_TOKEN": "t2", "IG_X_ID": "9"}
    assert meta_uploader.find_accounts(env, "IG") == {"one": ("1", "t1")}  # IG_X ohne Token wird ignoriert
    assert meta_uploader.find_accounts(env, "FB") == {"two": ("2", "t2")}


def test_page_key_ist_generisch():
    assert meta_uploader.page_key("Meine Seite – Test!") == "MEINE_SEITE_TEST"
    assert meta_uploader.page_key("###") == "PAGE"


def test_update_env_ersetzt_und_ergaenzt(tmp_path):
    env = tmp_path / ".env.meta"
    env.write_text("# Kommentar\nA=1\nB=2\n", encoding="utf-8")
    meta_uploader.update_env({"B": "neu", "C": "3"}, env)
    lines = env.read_text(encoding="utf-8").splitlines()
    assert lines == ["# Kommentar", "A=1", "B=neu", "C=3"]
    assert oct(env.stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize("text,erwartet", [
    ("🔥🔥🔥", True),
    ("Thank you so much", True),
    ("Danke!", True),
    ("Wie lange dauert das?", False),      # Frage: bleibt dem Menschen
    ("@freund schau mal", False),          # Erwähnung
    ("siehe https://example.org", False),  # Link
    ("Das ist ein ziemlich langer Kommentar mit vielen Wörtern drin", False),
    ("", False),
])
def test_einfache_kommentare_erkennen(text, erwartet):
    assert meta_replies.comment_is_simple(text) is erwartet
