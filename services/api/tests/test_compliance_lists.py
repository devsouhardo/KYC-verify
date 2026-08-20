"""G5.1: the OFAC/UN/EU parsers and the daily refresh cron.

Fixtures are trimmed snippets of the three real downloads, kept in the shape
the sources actually publish — OFAC splits a name across elements, the UN
splits it across four, and the EU puts everything in attributes. A parser that
passes against a tidied-up fixture proves nothing."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest
from fastapi.testclient import TestClient

from app.compliance import lists
from app.compliance.names import normalize
from app.db import store
from app.main import app
from app.routers import internal

client = TestClient(app)

OFAC_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<sdnList xmlns="http://tempuri.org/sdnList.xsd">
  <publshInformation><Publish_Date>08/15/2026</Publish_Date><Record_Count>3</Record_Count></publshInformation>
  <sdnEntry>
    <uid>36</uid>
    <firstName>Ram\xc3\xb3n</firstName>
    <lastName>ABBAS</lastName>
    <sdnType>Individual</sdnType>
    <programList><program>SDGT</program><program>CYBER2</program></programList>
    <akaList>
      <aka><uid>1</uid><type>a.k.a.</type><category>strong</category><lastName>HUSHPUPPI</lastName></aka>
    </akaList>
    <dateOfBirthList>
      <dateOfBirthItem><uid>1</uid><dateOfBirth>15 Oct 1982</dateOfBirth><mainEntry>true</mainEntry></dateOfBirthItem>
    </dateOfBirthList>
    <nationalityList>
      <nationality><uid>1</uid><country>Nigeria</country><mainEntry>true</mainEntry></nationality>
    </nationalityList>
  </sdnEntry>
  <sdnEntry>
    <uid>500</uid>
    <lastName>BANCO DELTA ASIA</lastName>
    <sdnType>Entity</sdnType>
    <programList><program>NPWMD</program></programList>
  </sdnEntry>
  <sdnEntry>
    <uid>9001</uid>
    <lastName></lastName>
    <sdnType>Vessel</sdnType>
  </sdnEntry>
</sdnList>
"""

UN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<CONSOLIDATED_LIST dateGenerated="2026-08-15T00:00:00">
  <INDIVIDUALS>
    <INDIVIDUAL>
      <DATAID>6908347</DATAID>
      <FIRST_NAME>MOHAMMED</FIRST_NAME>
      <SECOND_NAME>OMAR</SECOND_NAME>
      <UN_LIST_TYPE>Taliban</UN_LIST_TYPE>
      <REFERENCE_NUMBER>TAi.004</REFERENCE_NUMBER>
      <NATIONALITY><VALUE>Afghanistan</VALUE></NATIONALITY>
      <INDIVIDUAL_ALIAS><QUALITY>Good</QUALITY><ALIAS_NAME>Mullah Mohammed Omar</ALIAS_NAME></INDIVIDUAL_ALIAS>
      <INDIVIDUAL_DATE_OF_BIRTH><TYPE_OF_DATE>APPROXIMATELY</TYPE_OF_DATE><YEAR>1960</YEAR></INDIVIDUAL_DATE_OF_BIRTH>
    </INDIVIDUAL>
    <INDIVIDUAL>
      <DATAID>7000001</DATAID>
      <FIRST_NAME>Владимир</FIRST_NAME>
      <SECOND_NAME>Петров</SECOND_NAME>
      <INDIVIDUAL_DATE_OF_BIRTH><DATE>1971-03-09</DATE></INDIVIDUAL_DATE_OF_BIRTH>
    </INDIVIDUAL>
  </INDIVIDUALS>
  <ENTITIES>
    <ENTITY>
      <DATAID>6908500</DATAID>
      <FIRST_NAME>HARAKAT-UL-MUJAHIDIN</FIRST_NAME>
      <UN_LIST_TYPE>Al-Qaida</UN_LIST_TYPE>
      <ENTITY_ALIAS><ALIAS_NAME>HUM</ALIAS_NAME></ENTITY_ALIAS>
    </ENTITY>
  </ENTITIES>
</CONSOLIDATED_LIST>
""".encode()

EU_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<export xmlns="http://eu.europa.ec/fpi/fsd/export" generationDate="2026-08-15">
  <sanctionEntity logicalId="13" designationDate="2003-06-27">
    <regulation regulationType="council Regulation" numberTitle="1210/2003" publicationDate="2003-07-08"/>
    <subjectType code="person" classificationCode="P"/>
    <nameAlias firstName="Saddam" middleName="Hussein" lastName="Al-Tikriti"
               wholeName="Saddam Hussein Al-Tikriti" strong="true" logicalId="101"/>
    <nameAlias wholeName="Abu Ali" strong="false" logicalId="102"/>
    <birthdate birthdate="1937-04-28" year="1937" month="4" day="28" circa="false"
               city="Tikrit" countryIso2Code="IQ" logicalId="201"/>
    <citizenship countryIso2Code="IQ" logicalId="301"/>
  </sanctionEntity>
  <sanctionEntity logicalId="14">
    <subjectType code="enterprise" classificationCode="E"/>
    <nameAlias firstName="" middleName="" lastName="Iraqi Airways Company" logicalId="103"/>
  </sanctionEntity>
</export>
"""

FIXTURES = {"ofac": OFAC_XML, "un": UN_XML, "eu": EU_XML}


def _by_id(rows: list[dict], entry_id: str) -> dict:
    return next(r for r in rows if r["entry_id"] == entry_id)


# ---------- parsers ----------

def test_ofac_individual_carries_normalized_names_dob_and_provenance():
    row = _by_id(lists.parse_ofac(OFAC_XML), "36")
    assert row["names"][0] == "ramon abbas"          # first + last, accent folded
    assert "hushpuppi" in row["names"]               # the a.k.a. is matchable too
    assert row["dob"] == "1982-10-15"                # "15 Oct 1982"
    assert row["meta"]["primary_name"] == "Ramón ABBAS"   # raw, for the operator
    assert row["meta"]["type"] == "individual"
    assert row["meta"]["programs"] == ["SDGT", "CYBER2"]
    assert row["meta"]["nationalities"] == ["Nigeria"]


def test_ofac_entity_puts_the_whole_name_in_last_name():
    row = _by_id(lists.parse_ofac(OFAC_XML), "500")
    assert row["names"] == ["banco delta asia"]
    assert row["meta"]["type"] == "entity"
    assert row["dob"] == ""


def test_entries_without_a_usable_name_are_dropped():
    """A nameless row can never match and would only inflate the freshness
    count, so it never reaches the table."""
    assert [r["entry_id"] for r in lists.parse_ofac(OFAC_XML)] == ["36", "500"]


def test_un_reads_both_individuals_and_entities():
    rows = lists.parse_un(UN_XML)
    individual = _by_id(rows, "6908347")
    assert individual["names"][0] == "mohammed omar"       # FIRST_NAME + SECOND_NAME
    assert "mullah mohammed omar" in individual["names"]
    assert individual["dob"] == "1960"                     # year-only is kept, not discarded
    assert individual["meta"]["programs"] == ["Taliban", "TAi.004"]

    entity = _by_id(rows, "6908500")
    assert entity["meta"]["type"] == "entity"
    assert entity["names"][0] == "harakat ul mujahidin"    # hyphens split into tokens
    assert "hum" in entity["names"]


def test_un_transliterates_non_latin_names():
    """A Cyrillic entry has to land in the same alphabet as the passport name
    it will be screened against, or the two can never meet (G5.2)."""
    row = _by_id(lists.parse_un(UN_XML), "7000001")
    assert row["names"] == [normalize("Владимир Петров")]
    assert row["names"][0] == "vladimir petrov"
    assert row["dob"] == "1971-03-09"


def test_eu_reads_attributes_and_treats_the_first_alias_as_primary():
    rows = lists.parse_eu(EU_XML)
    person = _by_id(rows, "13")
    assert person["names"][0] == "saddam hussein al tikriti"
    assert "abu ali" in person["names"]
    assert person["dob"] == "1937-04-28"
    assert person["meta"]["type"] == "individual"
    assert person["meta"]["programs"] == ["1210/2003"]
    assert person["meta"]["nationalities"] == ["IQ"]

    company = _by_id(rows, "14")
    assert company["meta"]["type"] == "entity"
    assert company["names"] == ["iraqi airways company"]   # wholeName absent, parts joined


def test_partial_and_messy_dates_degrade_to_a_year():
    assert lists._date("15 Oct 1982") == "1982-10-15"
    assert lists._date("circa 1955") == "1955"
    assert lists._date("1960 to 1962") == "1960"
    assert lists._date("1937-04-28") == "1937-04-28"
    assert lists._date("unknown") == ""


def test_version_changes_with_the_normalizer_not_just_the_payload():
    """A normalizer bump has to invalidate the stored rows: they were folded
    under the old rules and would quietly stop matching."""
    assert lists.version_of(b"a") != lists.version_of(b"b")
    assert lists.version_of(OFAC_XML).startswith(lists.NORMALIZER_VERSION + "-")


# ---------- the cron ----------

@pytest.fixture()
def sources(monkeypatch):
    """Hand the refresh fixture bytes instead of letting it reach the network."""
    by_url = {url: FIXTURES[name] for name, (url, _) in lists.SOURCES.items()}
    monkeypatch.setattr(internal, "_fetch", lambda url, timeout=0: by_url[url])
    return by_url


def test_cron_reports_row_counts_per_list(sources):
    out = client.post("/internal/cron/watchlist-refresh").json()

    counts = {row["list"]: row["rows"] for row in out["lists"]}
    assert counts == {"ofac": 2, "un": 3, "eu": 2}
    assert all(row["reloaded"] for row in out["lists"])
    assert store().get("watchlistEntries", "ofac:36")["names"][0] == "ramon abbas"


def test_reloading_the_same_version_does_not_duplicate(sources):
    client.post("/internal/cron/watchlist-refresh")
    before = {r["list"]: r["rows"] for r in store().watchlist_status()}

    out = client.post("/internal/cron/watchlist-refresh").json()

    assert {r["list"]: r["rows"] for r in store().watchlist_status()} == before
    assert not any(row["reloaded"] for row in out["lists"]), "unchanged download reloaded anyway"


def test_a_changed_download_replaces_the_list_rather_than_appending(sources):
    """A delisting has to actually disappear — an upsert would leave the old
    row on the table forever."""
    client.post("/internal/cron/watchlist-refresh")
    shrunk = OFAC_XML.replace(b"<lastName>BANCO DELTA ASIA</lastName>", b"<lastName>BANCO DELTA</lastName>")
    sources[lists.OFAC_URL] = shrunk

    client.post("/internal/cron/watchlist-refresh")

    assert store().get("watchlistEntries", "ofac:500")["names"] == ["banco delta"]
    assert {r["list"]: r["rows"] for r in store().watchlist_status()}["ofac"] == 2


def test_one_failing_source_does_not_block_the_others(sources, monkeypatch):
    def flaky(url, timeout=0):
        if url == lists.UN_URL:
            raise RuntimeError("502 from the UN")
        return sources[url]

    monkeypatch.setattr(internal, "_fetch", flaky)
    out = client.post("/internal/cron/watchlist-refresh").json()

    rows = {row["list"]: row for row in out["lists"]}
    assert rows["ofac"]["rows"] == 2 and rows["eu"]["rows"] == 2


def test_a_never_loaded_list_reports_as_infinitely_stale(monkeypatch):
    """The staleness alert reads one gauge; a list that has never loaded must
    show up in it rather than being silently absent."""
    monkeypatch.setattr(internal, "_fetch", lambda url, timeout=0: (_ for _ in ()).throw(RuntimeError("no network")))
    monkeypatch.setattr(store(), "watchlist_status", lambda: [])

    out = client.post("/internal/cron/watchlist-refresh").json()

    assert {row["age_hours"] for row in out["lists"]} == {internal.NEVER_LOADED_AGE_H}


def test_freshness_age_is_reported_for_a_fresh_load(sources):
    out = client.post("/internal/cron/watchlist-refresh").json()

    assert all(0 <= row["age_hours"] < 1 for row in out["lists"]), out


BILLION_LAUGHS = b"""<?xml version="1.0"?>
<!DOCTYPE sdnList [
 <!ENTITY lol "lol">
 <!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
 <!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;">
]>
<sdnList><sdnEntry><uid>1</uid><lastName>&lol2;</lastName></sdnEntry></sdnList>"""


def test_a_download_declaring_a_dtd_is_refused():
    """ElementTree refuses external entities but expands internal ones, so a
    few hundred bytes of nested declarations can exhaust the container. The
    downloads are a trust boundary; no real list ships a DTD."""
    with pytest.raises(ValueError, match="DTD"):
        lists.parse_ofac(BILLION_LAUGHS)


def test_the_dtd_guard_only_looks_at_the_prolog(sources):
    """A literal <!DOCTYPE inside character data is not a declaration, and
    rejecting it would let one poisoned alias blank an entire list."""
    payload = OFAC_XML.replace(b"<lastName>BANCO DELTA ASIA</lastName>",
                               b"<lastName><![CDATA[<!DOCTYPE evil>]]></lastName>")
    assert len(lists.parse_ofac(payload)) == 2


def test_a_poisoned_source_leaves_the_others_loaded(sources, monkeypatch):
    """The DTD guard raises, the per-list fail-soft catches it, and the other
    two lists still refresh — the poisoned one simply keeps ageing, which is
    what eventually trips the staleness alert."""
    def poisoned(url, timeout=0):
        return BILLION_LAUGHS if url == lists.OFAC_URL else sources[url]

    monkeypatch.setattr(internal, "_fetch", poisoned)
    rows = {r["list"]: r for r in client.post("/internal/cron/watchlist-refresh").json()["lists"]}

    assert rows["ofac"]["reloaded"] is False
    assert rows["un"]["rows"] == 3 and rows["eu"]["rows"] == 2


# ---------- the DTD guard, hardened ----------

def _bomb(prefix: bytes = b"", encoding: str = "") -> bytes:
    body = BILLION_LAUGHS.decode()
    return prefix + (body.encode(encoding) if encoding else BILLION_LAUGHS)


@pytest.mark.parametrize("label, payload", [
    ("plain", _bomb()),
    ("utf-8 bom", _bomb(b"\xef\xbb\xbf")),
    ("utf-16-le bom", _bomb(b"\xff\xfe", "utf-16-le")),
    ("utf-16-be bom", _bomb(b"\xfe\xff", "utf-16-be")),
    ("utf-32-le bom", _bomb(b"\xff\xfe\x00\x00", "utf-32-le")),
    ("utf-32-be bom", _bomb(b"\x00\x00\xfe\xff", "utf-32-be")),
    ("comment first", b"<!-- hello -->" + BILLION_LAUGHS),
    ("processing instruction first", b"<?pi x?>" + BILLION_LAUGHS),
    ("bom then comment", b"\xef\xbb\xbf<!-- c -->" + BILLION_LAUGHS),
    ("lowercase doctype", BILLION_LAUGHS.replace(b"<!DOCTYPE", b"<!doctype")),
])
def test_no_prefix_smuggles_a_dtd_past_the_guard(label, payload):
    """A byte-order mark is not whitespace, so an anchored pattern silently
    stops matching the moment one is present. A guard that fails open is worse
    than no guard, because it is trusted."""
    with pytest.raises(ValueError, match="DTD"):
        lists.parse_ofac(payload)


CLEAN_SDN = (b'<?xml version="1.0"?><sdnList><sdnEntry><uid>7</uid>'
             b"<lastName>CLEAN CO</lastName><sdnType>Entity</sdnType></sdnEntry></sdnList>")


@pytest.mark.parametrize("label, payload", [
    ("plain", CLEAN_SDN),
    ("utf-8 bom", b"\xef\xbb\xbf" + CLEAN_SDN),
    ("utf-16-le bom", b"\xff\xfe" + CLEAN_SDN.decode().encode("utf-16-le")),
])
def test_a_legitimate_download_still_parses_whatever_its_bom(label, payload):
    """The other half of the guard: hardening it must not start refusing the
    real lists, which do ship with byte-order marks."""
    assert [r["names"] for r in lists.parse_ofac(payload)] == [["clean co"]]


def test_the_dtd_guard_cannot_be_made_to_hang():
    """The obvious regex for a prolog nests a quantified alternation inside a
    quantifier, so input that ends WITHOUT a doctype makes the engine try every
    partition: 202 bytes of comments took 1.9s, growing ~16x per four more.
    That turns a guard against a hostile download into a way to pin the CPU
    with one."""
    import time

    payload = b"<!--x-->" * 4000 + b"<sdnList/>"     # minutes under the old pattern
    started = time.time()
    assert lists._declares_dtd(payload) is False
    assert time.time() - started < 1.0, "the prolog scan is not linear"


def test_an_unterminated_prolog_construct_is_not_a_dtd():
    assert lists._declares_dtd(b"<!--never closed") is False
    assert lists._declares_dtd(b"<?xml never closed") is False


# ---------- a bad refresh must not empty a live list ----------

def _entries(n: int, start: int = 0) -> list[dict]:
    return [{"entry_id": str(i), "names": [f"name {i}"], "dob": "", "meta": {}}
            for i in range(start, start + n)]


def test_a_parse_that_yields_nothing_cannot_empty_a_loaded_list():
    """The failure this is really about: a source moves its schema, the parser
    matches nothing, the list is replaced with zero rows, and screening then
    answers "checked, clean" for everyone on it -- while the freshness gauge
    reports a healthy load, because one did happen."""
    store().load_watchlist("guard", "v1", _entries(100))

    with pytest.raises(ValueError, match="refusing to shrink"):
        store().load_watchlist("guard", "v2-empty", [])

    assert {r["list"]: r["rows"] for r in store().watchlist_status()}["guard"] == 100


def test_a_partial_parse_is_refused_too():
    """Zero is the obvious case and the least likely one. A namespace change on
    one element type yields a handful of rows, which is the same lie told
    quietly."""
    store().load_watchlist("partial", "v1", _entries(100))

    with pytest.raises(ValueError, match="from 100 to 5"):
        store().load_watchlist("partial", "v2-truncated", _entries(5))

    assert {r["list"]: r["rows"] for r in store().watchlist_status()}["partial"] == 100


def test_an_ordinary_delisting_still_lands():
    """The guard must not block the thing the whole replace-not-upsert design
    exists for. Lists shrink a little all the time."""
    store().load_watchlist("shrink", "v1", _entries(100))

    store().load_watchlist("shrink", "v2", _entries(80))

    assert {r["list"]: r["rows"] for r in store().watchlist_status()}["shrink"] == 80


def test_a_first_load_into_an_empty_list_is_never_refused():
    store().load_watchlist("fresh", "v1", _entries(3))
    assert {r["list"]: r["rows"] for r in store().watchlist_status()}["fresh"] == 3


def test_a_repeated_entry_id_is_deduped_rather_than_left_to_the_backend():
    """A dict keyed by id silently keeps one row; Postgres raises on the primary
    key and aborts the entire load. Sources do repeat an id, so the two stores
    have to agree on what happens before either of them sees it."""
    rows = [{"entry_id": "7", "names": ["first"], "dob": "", "meta": {}},
            {"entry_id": "7", "names": ["second"], "dob": "", "meta": {}}]

    result = store().load_watchlist("dupes", "v1", rows)

    assert result == {"rows": 1, "reloaded": True}
    assert store().get("watchlistEntries", "dupes:7")["names"] == ["first"]   # first wins


def test_the_cron_reports_a_refused_list_as_stale_rather_than_loaded(sources, monkeypatch):
    """Fail-soft catches the refusal, the list keeps its previous rows, and it
    goes on ageing -- which is what eventually trips the staleness alert."""
    client.post("/internal/cron/watchlist-refresh")
    monkeypatch.setattr(internal, "_fetch",
                        lambda url, timeout=0: b'<?xml version="1.0"?><sdnList></sdnList>'
                        if url == lists.OFAC_URL else sources[url])

    out = {r["list"]: r for r in client.post("/internal/cron/watchlist-refresh").json()["lists"]}

    assert out["ofac"]["reloaded"] is False
    assert out["ofac"]["rows"] == 2, "the previous list did not survive the refusal"
