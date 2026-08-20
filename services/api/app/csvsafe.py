"""CSV cell escaping, in one place.

A cell beginning =, +, -, @, tab or CR is executed as a formula when the file is
opened in Excel, Sheets or LibreOffice, so free text a third party controls —
a reviewer's note, a name off a sanctions list — becomes code on the auditor's
machine. Prefixing an apostrophe makes it text again.

One module rather than a copy per exporter: a security guard that lives in two
places gets fixed in one of them."""

_FORMULA_LEADS = frozenset("=+-@\t\r")


def cell(v):
    return f"'{v}" if isinstance(v, str) and v[:1] in _FORMULA_LEADS else v
