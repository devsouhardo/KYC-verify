"""G3.5: the decision table, exhaustively.

Every DECLINES row is exercised alone and against a row above it (to prove
first-match-wins names the cause, not a list); every REVIEWS row is exercised
alone and in combination (to prove they accumulate); and the clean vector is
proved to approve. The table is the policy, so an untested row is an untested
policy."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest

from app.decisions import DECLINES, DEFAULT_THRESHOLDS, REVIEWS, decide

CLEAN_FACE = {"liveness": 0.97, "match": 0.90}
CLEAN_FIELDS = {"full_name": {"value": "X", "confidence": 0.99, "edited": False}}


def call(*, fields=None, checks=None, face=None, thresholds=None, edited=0, tamper=None, risk=None):
    return decide(
        {"fields": CLEAN_FIELDS if fields is None else fields, "checks": checks or {}},
        {**CLEAN_FACE, **(face or {})}, thresholds or {}, edited, tamper, risk,
    )


def test_a_clean_session_approves():
    assert call() == ("approved", [])


# Each row: the one thing wrong, and the single reason it must produce.
DECLINE_CASES = [
    ("forged document", {"tamper": {"probability": 0.85}}, "document_integrity"),
    ("expired document", {"checks": {"doc_expiry": "fail"}}, "document_expired"),
    ("liveness floor", {"face": {"liveness": 0.2}}, "liveness_failed"),
    ("match floor", {"face": {"match": 0.05}}, "face_match_failed"),
    ("aggregate risk, once a customer enables it",
     {"risk": {"risk_score": 0.97}, "thresholds": {"risk_decline": 0.95}}, "high_risk"),
]


@pytest.mark.parametrize("name,kwargs,reason", DECLINE_CASES, ids=[c[0] for c in DECLINE_CASES])
def test_every_decline_row_fires_alone(name, kwargs, reason):
    assert call(**kwargs) == ("declined", [reason])


def test_every_decline_row_is_covered():
    """A row added to the table without a case here would sail through."""
    assert {c[2] for c in DECLINE_CASES} == {reason for reason, _ in DECLINES}


def test_first_match_wins_so_the_reason_is_the_cause():
    """A forged document that also fails liveness and match declines as a
    forgery — whether the face matches a forgery is moot."""
    assert call(
        tamper={"probability": 0.9}, checks={"doc_expiry": "fail"},
        face={"liveness": 0.1, "match": 0.01}, risk={"risk_score": 1.0},
    ) == ("declined", ["document_integrity"])
    # And with the forgery removed, the next row down names itself.
    assert call(checks={"doc_expiry": "fail"}, face={"liveness": 0.1}) == ("declined", ["document_expired"])


def test_aggregate_risk_never_declines_by_default():
    """The weights have never been calibrated against real fraud. A score that
    high must route to a human, not reject an applicant, until a customer
    explicitly lowers the bar."""
    outcome, reasons = call(risk={"risk_score": 0.99})
    assert outcome == "review" and reasons == ["elevated_risk"]
    assert DEFAULT_THRESHOLDS["risk_decline"] == 1.0


REVIEW_CASES = [
    ("liveness borderline", {"face": {"liveness": 0.7}}, ["liveness_borderline"]),
    ("match borderline", {"face": {"match": 0.40}}, ["face_match_borderline"]),
    ("weak portrait crop", {"face": {"match": 0.05, "portrait_px": 64}},
     ["face_match_borderline", "doc_portrait_low_quality"]),
    ("no usable selfie frames", {"face": {"match": 0.05, "eligible_frames": 0}},
     ["face_match_borderline", "selfie_quality_low"]),
    ("old document portrait", {"face": {"match": 0.30},
                               "fields": {"expires": {"value": "2028-01-01", "confidence": 0.99, "edited": False}}},
     ["face_match_borderline", "old_document_portrait"]),
    ("cross-zone mismatch", {"checks": {"cross_zone": "fail"}}, ["cross_zone_mismatch"]),
    ("ghost portrait mismatch", {"checks": {"ghost_portrait": "fail"}}, ["doc_portrait_mismatch"]),
    ("low-confidence doc type", {"checks": {"classification": "fail"}}, ["classification_low_confidence"]),
    ("issuer nobody listed", {"checks": {"issuer": "fail"}}, ["issuer_unrecognised"]),
    ("applicant edited fields", {"edited": 1}, ["fields_edited"]),
    ("low OCR confidence",
     {"fields": {"full_name": {"value": "X", "confidence": 0.4, "edited": False}}},
     ["extraction_low_confidence"]),
    ("elevated aggregate risk", {"risk": {"risk_score": 0.6}}, ["elevated_risk"]),
]


@pytest.mark.parametrize("name,kwargs,reasons", REVIEW_CASES, ids=[c[0] for c in REVIEW_CASES])
def test_every_review_row_fires_alone(name, kwargs, reasons):
    assert call(**kwargs) == ("review", reasons)


def test_every_review_row_is_covered():
    covered = {r for c in REVIEW_CASES for r in c[2]}
    assert covered == {reason for reason, _ in REVIEWS}


def test_review_reasons_accumulate_in_table_order():
    """A human resolving this needs every reason at once, not the first one."""
    outcome, reasons = call(
        face={"liveness": 0.7, "match": 0.40},
        checks={"cross_zone": "fail", "classification": "fail"},
        edited=2, risk={"risk_score": 0.8},
    )
    assert outcome == "review"
    assert reasons == [
        "liveness_borderline", "face_match_borderline", "cross_zone_mismatch",
        "classification_low_confidence", "fields_edited", "elevated_risk",
    ]


def test_the_table_is_config_driven_per_level():
    """Same evidence, two levels, two answers — no deploy in between."""
    strict = {"liveness_min": 0.99, "match_min": 0.95, "risk_review": 0.1}
    assert call() == ("approved", [])
    outcome, reasons = call(thresholds=strict, risk={"risk_score": 0.2})
    assert outcome == "review"
    assert reasons == ["liveness_borderline", "face_match_borderline", "elevated_risk"]
    # And a level that trusts its applicants more can widen the bands back.
    assert call(face={"liveness": 0.6, "match": 0.25}, thresholds={"liveness_min": 0.5, "match_min": 0.2}) == ("approved", [])
