"""The header text on a real old-format NID (space + composed Bengali as DocAI
emits it) must pass the wrong-document check for both NID types."""

from app.extraction_docai import _wrong_document

REAL_NID_HEADER = "গণপ্রজাতন্ত্রী বাংলাদেশ সরকার\nGovernment of the People's Republic of Bangladesh\nNational ID Card/ জাতীয় পরিচয় পত্র\nID NO: 1508755442"


def test_real_nid_header_accepted_for_both_nid_types():
    assert _wrong_document(REAL_NID_HEADER, "bd_nid_old") is False
    assert _wrong_document(REAL_NID_HEADER, "bd_nid_smart") is False


def test_non_nid_card_rejected():
    assert _wrong_document("Government of Testland\nName: TEST PERSON", "bd_nid_old") is True
