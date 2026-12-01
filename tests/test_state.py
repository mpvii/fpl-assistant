from __future__ import annotations

from fpl_assistant import state


def test_empty_when_no_file(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    loaded = state.load_state()
    assert loaded.free_transfers is None
    assert loaded.bank is None


def test_save_and_load_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    saved = state.save_state(free_transfers=3, bank=2.7, note="gw13")
    assert saved.free_transfers == 3
    assert saved.bank == 2.7

    loaded = state.load_state()
    assert loaded.free_transfers == 3
    assert loaded.bank == 2.7
    assert loaded.note == "gw13"
    assert loaded.updated is not None


def test_partial_update_keeps_other_fields(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    state.save_state(free_transfers=1, bank=5.0)
    state.save_state(free_transfers=4)
    loaded = state.load_state()
    assert loaded.free_transfers == 4
    assert loaded.bank == 5.0


def test_clear_removes_state(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    state.save_state(free_transfers=3)
    state.save_state(clear=True)
    assert state.load_state().free_transfers is None
    assert not state.state_path().exists()


def test_corrupt_file_degrades_to_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    state.state_path().write_text("{not json")
    assert state.load_state().free_transfers is None
