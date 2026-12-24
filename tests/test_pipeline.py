"""Pipeline tests with a mocked model: capture, extract (validators drop bad cards), dedupe, digest, review, search."""

import json

import pytest

from tt import capture, db, digest, extract, llm, review, search

ARTICLE = (
    "The Great Emu War was a military operation undertaken in Australia in late 1932.\n\n"
    "Soldiers armed with Lewis guns tried to cull about 20,000 emus in the Campion district of Western Australia.\n\n"
    "After more than 2,500 rounds, Major G. P. W. Meredith withdrew and the emus had won."
)

GOOD = {"fact": "Soldiers tried to cull about 20,000 emus in Western Australia.",
        "quote": "tried to cull about 20,000 emus in the Campion district of Western Australia",
        "signals": ["surprising_number"], "area": "history"}
QUESTION = {"fact": "Which bird defeated the Australian army?", "quote": "the emus had won", "signals": [], "area": "history"}
INVENTED_QUOTE = {"fact": "The emus were led by a general.", "quote": "the emus were led by a general named Kevin",
                  "signals": [], "area": "history"}
WRONG_NUMBER = {"fact": "Major Meredith fired 9,000 rounds.", "quote": "After more than 2,500 rounds, Major G. P. W. Meredith withdrew",
                "signals": [], "area": "history"}


@pytest.fixture(autouse=True)
def tmp_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_HOME", str(tmp_path / "tt"))
    monkeypatch.setenv("TT_NO_WORKER", "1")


def fake_model(cards):
    def _chat(system, user, schema, model=None):
        assert "question" not in json.dumps(schema)  # the schema has no question field
        return {"cards": cards}, {"seconds": 0.1}
    return _chat


def test_capture_text_and_link():
    t = capture.capture("The Great Emu War happened in 1932.", hint="for the Jan 10 offsite")
    assert t["ok"] and t["kind"] == "text" and t["project"] == "Jan 10 offsite"
    u = capture.capture("https://example.com/emus for the Jan 10 offsite")
    assert u["kind"] == "article" and u["url"] == "https://example.com/emus"
    again = capture.capture("https://example.com/emus")
    assert again["duplicate"]


def test_extract_keeps_good_and_drops_bad(monkeypatch):
    monkeypatch.setattr(llm, "chat_json", fake_model([GOOD, QUESTION, INVENTED_QUOTE, WRONG_NUMBER]))
    rid = capture.capture(ARTICLE)["resource_id"]
    out = extract.extract_resource(rid)
    assert out["saved"] == 1 and out["dropped"] == 3
    con = db.connect()
    reasons = [json.loads(r["reasons"]) for r in con.execute("SELECT reasons FROM dropped")]
    flat = " | ".join(x for rs in reasons for x in rs)
    assert "question" in flat and "quote not found" in flat and "9000" in flat


def test_schema_retry_then_skip(monkeypatch):
    calls = {"n": 0}

    def broken(system, user, schema, model=None):
        calls["n"] += 1
        return {"cards": [{"fact": 1}]}, {"seconds": 0.1}

    monkeypatch.setattr(llm, "chat_json", broken)
    rid = capture.capture(ARTICLE)["resource_id"]
    out = extract.extract_resource(rid)
    assert calls["n"] == 2 and out["chunks_skipped"] == 1 and out["saved"] == 0


def test_duplicates_flagged_not_deleted(monkeypatch):
    monkeypatch.setattr(llm, "chat_json", fake_model([GOOD]))
    r1 = capture.capture(ARTICLE)["resource_id"]
    extract.extract_resource(r1)
    r2 = capture.capture(ARTICLE + "\n\nA second copy of the same story.")["resource_id"]
    out = extract.extract_resource(r2)
    assert out["saved"] == 1 and out["duplicates_flagged"] == 1
    con = db.connect()
    assert con.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 2


def test_digest_review_search_loop(monkeypatch):
    monkeypatch.setattr(llm, "chat_json", fake_model([GOOD]))
    rid = capture.capture(ARTICLE, hint="for the Jan 10 offsite")["resource_id"]
    extract.extract_resource(rid)
    d = digest.build()
    assert d["pending_total"] == 1 and "source-quoted, not independently verified" in d["text"]
    card_id = d["groups"][0]["cards"][0]["id"]
    res = review.apply_batch(f"{card_id}s")
    assert res["results"][0]["status"] == "starred" and res["results"][0]["project"] == "Jan 10 offsite"
    found = search.search(status="starred", area="history", project="offsite")
    assert found["count"] == 1
    review.apply(card_id, "used", "Jan 10 offsite")
    assert search.search(status="kept,starred,archived", unused_at="Jan 10 offsite")["count"] == 0
    assert digest.build()["pending_total"] == 0


def test_review_parser():
    assert review.parse_batch("3k 5s 7d 9n needs a visual") == [
        (3, "keep", None), (5, "star", None), (7, "discard", None), (9, "note", "needs a visual")]
    assert review.parse_batch("4,6k 8 d") == [(4, "keep", None), (6, "keep", None), (8, "discard", None)]
    assert review.parse_batch("hello there") == []
