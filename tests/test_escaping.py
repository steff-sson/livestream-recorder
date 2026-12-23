"""Fremdtext (Name, Fehlertext, Transkript, ...) erscheint nur als Text, nie als Markup."""

from html.parser import HTMLParser

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app as webapp
from models import Base, Clip, Recording, Segment

BOESE = """<script>alert("x")</script> ' " onmouseover="y" &"""


class _Seite(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags, self.attribute, self.text = [], [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attribute += attrs

    def handle_data(self, data):
        self.text.append(data)


def _pruefe(html):
    seite = _Seite(html)
    assert "alert(" not in "".join(v or "" for k, v in seite.attribute if k.startswith("on"))
    assert not any(k == "onmouseover" for k, _ in seite.attribute)
    assert "<script>alert" not in html
    # nichts doppelt escaped, Theme-Macros liefern weiter Markup
    assert "&amp;lt;" not in html and "&amp;#3" not in html and "&amp;amp;" not in html
    assert "&lt;button" not in html and "&lt;div" not in html and "&lt;svg" not in html
    assert {"button", "svg", "form"} <= set(seite.tags)
    return seite


def test_user_text_is_escaped(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'escape.db'}"
    monkeypatch.setattr(webapp, "DATABASE_URL", url)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        fehler = Recording(name=BOESE, url=BOESE, trigger_words=BOESE, status="error", error_message=BOESE)
        fertig = Recording(name=BOESE, url=BOESE, status="transcribed")
        s.add_all([fehler, fertig])
        s.commit()
        s.add(Segment(recording_id=fertig.id, start_sec=0, end_sec=1, text=BOESE))
        s.add(Clip(recording_id=fertig.id, trigger_word=BOESE, start_sec=0, end_sec=1,
                   start_display=BOESE, end_display=BOESE, status="proposed", llm_reason=BOESE))
        s.commit()
        ids = fehler.id, fertig.id
    engine.dispose()

    client = TestClient(webapp.app)  # ohne "with": kein Scheduler
    for path in ("/", f"/recordings/{ids[0]}", f"/recordings/{ids[1]}"):
        seite = _pruefe(client.get(path).text)
        assert any(BOESE in t for t in seite.text), path  # steht vollständig als Text da

    fertig_seite = _pruefe(client.get(f"/recordings/{ids[1]}").text)
    assert ("value", BOESE) in fertig_seite.attribute

    # ?error= kommt direkt aus der Adresszeile
    seite = _pruefe(client.get("/config", params={"error": BOESE}).text)
    assert BOESE in seite.text
