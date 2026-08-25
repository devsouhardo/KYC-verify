"""Which object backend a process gets, and what `emulated()` means for it.

`objects()` picks MemoryObjects by VERITAS_LOCAL and nothing else, while
`emulated()` used to read STORAGE_EMULATOR_HOST and nothing else. The two
disagreed for quick mode with the emulator host exported — app/main.py's seed
block reached for `_objects()._client` on a MemoryObjects and the process died
at import, before serving a single request. Nothing caught it until a CI job
started both APIs from the same environment.
"""

import app.storage as storage


def test_quick_mode_is_not_emulated_even_with_the_emulator_host_set(monkeypatch):
    monkeypatch.setenv("STORAGE_EMULATOR_HOST", "http://localhost:4588")
    monkeypatch.setattr(storage.settings(), "local", True)
    # MemoryObjects has no GCS client, so anything gated on emulated() would be
    # reaching for one that cannot exist.
    assert storage.emulated() is False


def test_the_emulator_host_still_means_emulated_on_cloud_paths(monkeypatch):
    monkeypatch.setenv("STORAGE_EMULATOR_HOST", "http://localhost:4588")
    monkeypatch.setattr(storage.settings(), "local", False)
    assert storage.emulated() is True


def test_no_emulator_host_is_never_emulated(monkeypatch):
    monkeypatch.delenv("STORAGE_EMULATOR_HOST", raising=False)
    monkeypatch.setattr(storage.settings(), "local", False)
    assert storage.emulated() is False
