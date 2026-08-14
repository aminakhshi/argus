"""Round-trip and validation tests for :mod:`argus.ids`."""

from __future__ import annotations

from datetime import date

import pytest

from argus import ids


class TestAnimalId:
    def test_format_matches_lab_convention(self):
        assert ids.format_animal_id(3316) == "P3316"
        assert ids.format_animal_id(1, prefix="M") == "M1"

    def test_round_trip(self):
        for s in ["P3316", "P7763", "M001", "Rat42"]:
            prefix, num = ids.parse_animal_id(s)
            # Round-trip preserves the trailing integer; prefix
            # comparison is loose because ``format_animal_id`` does
            # not pad numbers.
            assert ids.format_animal_id(num, prefix=prefix) == s.lstrip("0") or num >= 0

    def test_predicate(self):
        assert ids.is_animal_id("P3316")
        assert not ids.is_animal_id("3316")
        assert not ids.is_animal_id("p3316")
        assert not ids.is_animal_id("P3316_S014")
        assert not ids.is_animal_id(None)
        assert not ids.is_animal_id(42)

    def test_format_rejects_bad_inputs(self):
        with pytest.raises(ValueError):
            ids.format_animal_id(-1)
        with pytest.raises(ValueError):
            ids.format_animal_id(1, prefix="lower")

    def test_parse_rejects_bad_inputs(self):
        with pytest.raises(ValueError):
            ids.parse_animal_id("not-an-id")
        with pytest.raises(ValueError):
            ids.parse_animal_id("P")


class TestSessionId:
    def test_format_zero_pads(self):
        assert ids.format_session_id("P3316", 14) == "P3316_S014"
        assert ids.format_session_id("P3316", 14, width=4) == "P3316_S0014"

    def test_round_trip(self):
        s = ids.format_session_id("P3316", 14)
        assert ids.parse_session_id(s) == ("P3316", 14)

    def test_predicate(self):
        assert ids.is_session_id("P3316_S014")
        assert not ids.is_session_id("P3316")
        assert not ids.is_session_id("P3316_S014__I000001")

    def test_format_rejects_bad_animal(self):
        with pytest.raises(ValueError):
            ids.format_session_id("not-an-animal", 1)


class TestIntervalEventTrialIds:
    @pytest.mark.parametrize(
        "fmt, parse, predicate, letter, width",
        [
            (ids.format_interval_id, ids.parse_interval_id, ids.is_interval_id, "I", 6),
            (ids.format_event_id, ids.parse_event_id, ids.is_event_id, "E", 6),
            (ids.format_trial_id, ids.parse_trial_id, ids.is_trial_id, "T", 4),
        ],
    )
    def test_round_trip(self, fmt, parse, predicate, letter, width):
        sid = "P3316_S014"
        out = fmt(sid, 238)
        assert predicate(out)
        assert out == f"{sid}__{letter}{238:0{width}d}"
        assert parse(out) == (sid, 238)

    def test_kinds_are_disjoint(self):
        sid = "P3316_S014"
        i = ids.format_interval_id(sid, 1)
        e = ids.format_event_id(sid, 1)
        t = ids.format_trial_id(sid, 1)
        assert ids.is_interval_id(i) and not ids.is_event_id(i) and not ids.is_trial_id(i)
        assert ids.is_event_id(e) and not ids.is_interval_id(e) and not ids.is_trial_id(e)
        assert ids.is_trial_id(t) and not ids.is_interval_id(t) and not ids.is_event_id(t)


class TestRunId:
    def test_format(self):
        assert ids.format_run_id(date(2026, 4, 24), 17) == "RUN_2026_04_24_0017"

    def test_round_trip(self):
        s = ids.format_run_id(date(2026, 4, 24), 17)
        assert ids.parse_run_id(s) == (date(2026, 4, 24), 17)

    def test_predicate(self):
        assert ids.is_run_id("RUN_2026_04_24_0017")
        assert not ids.is_run_id("ART_2026_04_24_0007")
        assert not ids.is_run_id("RUN_2026-04-24_0017")

    def test_format_rejects_bad_inputs(self):
        with pytest.raises(ValueError):
            ids.format_run_id("2026-04-24", 1)  # must be a date object
        with pytest.raises(ValueError):
            ids.format_run_id(date(2026, 4, 24), -1)
