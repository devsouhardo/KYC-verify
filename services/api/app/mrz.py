"""MRZ parsing with check digits: TD3 (passport, 2x44) and TD1 (ID cards,
3x30, incl. BD smart NID back). Self-validating: a passing checksum is strong
evidence the read is character-exact, which is why tier 1 trusts it."""

import re

_WEIGHTS = (7, 3, 1)
_VALUES = {c: i for i, c in enumerate("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")}
_VALUES["<"] = 0


def check_digit(field: str) -> str:
    total = sum(_VALUES.get(c, 0) * _WEIGHTS[i % 3] for i, c in enumerate(field))
    return str(total % 10)


def _date(yyMMdd: str) -> str:
    yy, mm, dd = yyMMdd[:2], yyMMdd[2:4], yyMMdd[4:6]
    century = "19" if int(yy) > 30 else "20"  # ponytail: naive pivot, fine to 2030s docs
    return f"{century}{yy}-{mm}-{dd}"


def _name(raw: str) -> str:
    surname, _, given = raw.partition("<<")
    return " ".join((given.replace("<", " ").strip() + " " + surname.replace("<", " ").strip()).split())


def find_mrz_lines(text: str) -> list[str]:
    lines = [re.sub(r"\s", "", l) for l in text.upper().splitlines()]
    return [l for l in lines if len(l) in (30, 44) and re.fullmatch(r"[A-Z0-9<]+", l) and "<" in l]


def parse(text: str) -> dict | None:
    """Returns {fields, checks:{mrz_checksum}} or None when no MRZ is present."""
    lines = find_mrz_lines(text)
    td3 = [l for l in lines if len(l) == 44]
    td1 = [l for l in lines if len(l) == 30]

    if len(td3) >= 2:
        l1, l2 = td3[-2], td3[-1]
        ok = (
            check_digit(l2[0:9]) == l2[9]
            and check_digit(l2[13:19]) == l2[19]
            and check_digit(l2[21:27]) == l2[27]
        )
        return {
            "fields": {
                "full_name": _name(l1[5:44]),
                "id_number": l2[0:9].replace("<", ""),
                "date_of_birth": _date(l2[13:19]),
                "expires": _date(l2[21:27]),
                "nationality": l2[10:13].replace("<", ""),
            },
            "checks": {"mrz_checksum": "pass" if ok else "fail"},
        }

    if len(td1) >= 3:
        l1, l2, l3 = td1[-3], td1[-2], td1[-1]
        ok = (
            check_digit(l1[5:14]) == l1[14]
            and check_digit(l2[0:6]) == l2[6]
            and check_digit(l2[8:14]) == l2[14]
        )
        return {
            "fields": {
                "full_name": _name(l3),
                "id_number": l1[5:14].replace("<", ""),
                "date_of_birth": _date(l2[0:6]),
                "expires": _date(l2[8:14]),
                "nationality": l2[15:18].replace("<", ""),
            },
            "checks": {"mrz_checksum": "pass" if ok else "fail"},
        }
    return None


def cross_zone(mrz_fields: dict, visual_fields: dict) -> str:
    """Compare script-compatible fields only (spec: never Bangla-vs-Latin).
    pass / fail / not_applicable."""
    comparable = False
    for field in ("id_number", "date_of_birth", "expires"):
        m, v = mrz_fields.get(field), (visual_fields.get(field) or {}).get("value")
        if m and v:
            comparable = True
            if re.sub(r"\D", "", str(m)) != re.sub(r"\D", "", str(v)):
                return "fail"
    return "pass" if comparable else "not_applicable"
