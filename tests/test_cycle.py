"""Cycle tracking records: what is kept, how a record can change, and what the action returns.

Plain tests on cycle.py and history.py; the action itself is in test_cycle_action.py.
"""

import json
from datetime import date
from zoneinfo import ZoneInfo

from custom_components.life_dashboard.cycle import (
    CYCLE_KINDS,
    clean_cycle,
    cycle_records,
    has_cycle_records,
)
from custom_components.life_dashboard.history import Ledger, apply_payload, prune
from custom_components.life_dashboard.payload import APP_PACKAGE, HEALTH_ARRAYS

AMS = ZoneInfo("Europe/Amsterdam")
CYCLE_APP = "com.example.cycleapp"

# Amsterdam is two hours ahead in October, so local midnight is 22:00 UTC the day before.
# The period and the flow day sit on that edge: locally the period starts on the 1st and the
# flow day is the 2nd, while in UTC they are the 30th and the 1st.
PERIOD = {
    "start_time": "2026-09-30T22:00:00Z",
    "end_time": "2026-10-04T22:00:00Z",
    "uuid": "period-1",
    "source": CYCLE_APP,
}
FLOW = {"flow": "medium", "time": "2026-10-01T22:00:00Z", "uuid": "flow-1", "source": CYCLE_APP}
BLEEDING = {"time": "2026-10-10T08:00:00Z", "uuid": "bleeding-1", "source": CYCLE_APP}
TEST = {"result": "positive", "time": "2026-10-14T06:00:00Z", "uuid": "test-1", "source": CYCLE_APP}
# Without a source, so the entry the action returns has none either.
MUCUS = {
    "appearance": "egg_white",
    "sensation": "medium",
    "time": "2026-10-13T06:00:00Z",
    "uuid": "m",
}

PERIOD_LISTED = {
    "start": "2026-10-01T00:00:00+02:00",
    "end": "2026-10-05T00:00:00+02:00",
    "source": CYCLE_APP,
}
FLOW_LISTED = {"time": "2026-10-02T00:00:00+02:00", "flow": "medium", "source": CYCLE_APP}


def _payload(timestamp: str = "2026-10-14T12:00:00Z", **extra) -> dict:
    return {"timestamp": timestamp, "source": "health_connect", **extra}


def _listed(ledger: Ledger, **window) -> dict[str, list[dict]]:
    return cycle_records(ledger.cycle, tz=AMS, **window)


def _flows(ledger: Ledger) -> list[str]:
    return [row["flow"] for row in _listed(ledger)["flow"]]


def _deleted(*uuids: str, kind: str = "menstruation_flow") -> list[dict]:
    return [{"type": kind, "uuid": uuid} for uuid in uuids]


# --- What is kept, and how it is returned ----------------------------------

# The first two tests leave keep_cycle at its default, off, as Keep cycle tracking records is
# until it is turned on. Every test after them that folds a payload passes keep_cycle=True.


def test_nothing_is_kept_unless_the_option_is_on() -> None:
    """Keep cycle tracking records is off by default: the records go, as they always did."""
    ledger = Ledger()
    change = apply_payload(
        ledger,
        _payload(
            menstruation_period=[PERIOD],
            menstruation_flow=[FLOW],
        ),
        tz=AMS,
    )
    assert change.cycle is False
    assert ledger.cycle == {}
    assert "cycle" not in ledger.to_dict()


def test_with_the_option_off_a_deletion_leaves_no_trace_either() -> None:
    """With the option on, a deletion is remembered even for a record that isn't kept, so an
    older copy can't bring it back (cycle.py). With it off, nothing is remembered: the file
    must not show that the phone tracks a cycle at all."""
    ledger = Ledger()
    change = apply_payload(ledger, _payload(deleted_records=_deleted("flow-0")), tz=AMS)
    assert change.cycle is False
    assert ledger.cycle == {}
    assert "cycle" not in ledger.to_dict()


def test_with_the_option_on_every_kind_is_kept_and_returned_in_its_own_list() -> None:
    ledger = Ledger()
    change = apply_payload(
        ledger,
        _payload(
            menstruation_period=[PERIOD],
            menstruation_flow=[FLOW],
            intermenstrual_bleeding=[BLEEDING],
            ovulation_test=[TEST],
            cervical_mucus=[MUCUS],
        ),
        tz=AMS,
        keep_cycle=True,
    )
    assert change.cycle is True
    # Nothing for the statistics: only the ledger is written.
    assert change.is_empty

    assert _listed(ledger) == {
        "periods": [PERIOD_LISTED],
        "flow": [FLOW_LISTED],
        "intermenstrual_bleeding": [{"time": "2026-10-10T10:00:00+02:00", "source": CYCLE_APP}],
        "ovulation_tests": [
            {"time": "2026-10-14T08:00:00+02:00", "result": "positive", "source": CYCLE_APP}
        ],
        "cervical_mucus": [
            {"time": "2026-10-13T08:00:00+02:00", "appearance": "egg_white", "sensation": "medium"}
        ],
    }


def test_every_list_is_there_before_anything_is_kept() -> None:
    assert _listed(Ledger()) == {kind.listed: [] for kind in CYCLE_KINDS}
    assert set(_listed(Ledger())) == {
        "periods",
        "flow",
        "intermenstrual_bleeding",
        "ovulation_tests",
        "cervical_mucus",
    }


def test_every_cycle_kind_is_a_payload_array() -> None:
    """What is kept is what the apps send; sexual activity is the one left out."""
    kept = {kind.key for kind in CYCLE_KINDS}
    assert kept <= HEALTH_ARRAYS
    assert "sexual_activity" not in kept


def test_sexual_activity_is_not_kept() -> None:
    ledger = Ledger()
    change = apply_payload(
        ledger,
        _payload(sexual_activity=[{"protection_used": "protected", "time": FLOW["time"]}]),
        tz=AMS,
        keep_cycle=True,
    )
    assert change.cycle is False
    assert not has_cycle_records(ledger.cycle)
    assert "cycle" not in ledger.to_dict()


def test_each_list_is_oldest_first() -> None:
    ledger = Ledger()
    later = {**FLOW, "uuid": "flow-2", "flow": "light", "time": "2026-10-03T22:00:00Z"}
    earlier = {**FLOW, "uuid": "flow-0", "flow": "heavy", "time": "2026-09-30T22:00:00Z"}
    apply_payload(
        ledger, _payload(menstruation_flow=[later, FLOW, earlier]), tz=AMS, keep_cycle=True
    )
    assert _flows(ledger) == ["heavy", "medium", "light"]


def test_a_value_the_apps_do_not_send_reads_as_unknown() -> None:
    """No text of a payload is kept but the values the apps send, and the source."""
    ledger = Ledger()
    records = [
        {**FLOW, "uuid": "a", "flow": "spotting"},
        {**FLOW, "uuid": "b", "flow": None},
        {key: value for key, value in FLOW.items() if key != "flow"} | {"uuid": "c"},
        {**FLOW, "uuid": "d", "flow": " Heavy "},
        {**FLOW, "uuid": "e", "flow": 3},
    ]
    apply_payload(ledger, _payload(menstruation_flow=records), tz=AMS, keep_cycle=True)
    assert sorted(_flows(ledger)) == ["heavy", "unknown", "unknown", "unknown", "unknown"]
    assert "spotting" not in json.dumps(ledger.to_dict())


def test_a_record_that_cannot_be_read_is_skipped() -> None:
    ledger = Ledger()
    apply_payload(
        ledger,
        _payload(
            menstruation_period=[
                {**PERIOD, "end_time": "2026-09-29T22:00:00Z"},  # ends before it starts
                {**PERIOD, "start_time": None},
                "not a record",
            ],
            menstruation_flow=[
                {**FLOW, "time": "2026-10-02T00:00:00"},  # no time zone
                {**FLOW, "time": "yesterday"},
            ],
            ovulation_test={"not": "a list"},
        ),
        tz=AMS,
        keep_cycle=True,
    )
    assert not has_cycle_records(ledger.cycle)


def test_records_the_app_wrote_itself_are_skipped() -> None:
    ledger = Ledger()
    apply_payload(
        ledger,
        _payload(menstruation_flow=[{**FLOW, "source": APP_PACKAGE}]),
        tz=AMS,
        keep_cycle=True,
    )
    assert _flows(ledger) == []


def test_a_test_payload_keeps_nothing() -> None:
    ledger = Ledger()
    change = apply_payload(
        ledger, _payload(test=True, menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    assert change.cycle is False
    assert _flows(ledger) == []


def test_a_returned_list_cannot_change_what_is_kept() -> None:
    ledger = Ledger()
    apply_payload(ledger, _payload(menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True)
    _listed(ledger)["flow"][0]["flow"] = "heavy"
    assert _flows(ledger) == ["medium"]


# --- A window of days ------------------------------------------------------


def test_a_window_takes_each_record_by_its_local_day() -> None:
    ledger = Ledger()
    # 23:30 in UTC on 2 October is 01:30 on 3 October in Amsterdam.
    late = {**FLOW, "uuid": "late", "flow": "light", "time": "2026-10-02T23:30:00Z"}
    apply_payload(ledger, _payload(menstruation_flow=[FLOW, late]), tz=AMS, keep_cycle=True)

    def flows(**window) -> list[str]:
        return [row["flow"] for row in _listed(ledger, **window)["flow"]]

    assert flows(start=date(2026, 10, 3)) == ["light"]
    assert flows(end=date(2026, 10, 2)) == ["medium"]
    assert flows(start=date(2026, 10, 2), end=date(2026, 10, 2)) == ["medium"]
    assert flows(start=date(2026, 10, 4)) == []


def test_a_period_is_in_a_window_when_any_of_its_days_is() -> None:
    """So one that began before the window, or is still going at its end, is in it."""
    ledger = Ledger()
    apply_payload(ledger, _payload(menstruation_period=[PERIOD]), tz=AMS, keep_cycle=True)

    def periods(start: date, end: date) -> list[dict]:
        return _listed(ledger, start=start, end=end)["periods"]

    assert periods(date(2026, 10, 3), date(2026, 10, 31)) == [PERIOD_LISTED]
    assert periods(date(2026, 9, 1), date(2026, 10, 1)) == [PERIOD_LISTED]
    assert periods(date(2026, 10, 2), date(2026, 10, 3)) == [PERIOD_LISTED]
    assert periods(date(2026, 9, 1), date(2026, 9, 30)) == []
    assert periods(date(2026, 10, 6), date(2026, 10, 31)) == []


# --- Repeats, edits and deletions ------------------------------------------


def test_a_repeat_changes_nothing() -> None:
    ledger = Ledger()
    payload = _payload(menstruation_period=[PERIOD], menstruation_flow=[FLOW])
    assert apply_payload(ledger, payload, tz=AMS, keep_cycle=True).cycle is True
    before = json.dumps(ledger.to_dict(), sort_keys=True)
    assert apply_payload(ledger, payload, tz=AMS, keep_cycle=True).cycle is False
    # Also from a later payload: the same record is the same record.
    assert (
        apply_payload(
            ledger, {**payload, "timestamp": "2026-10-15T12:00:00Z"}, tz=AMS, keep_cycle=True
        ).cycle
        is False
    )
    assert json.dumps(ledger.to_dict(), sort_keys=True) == before


def test_a_record_without_a_uuid_counts_once() -> None:
    ledger = Ledger()
    bare = {key: value for key, value in FLOW.items() if key != "uuid"}
    apply_payload(ledger, _payload(menstruation_flow=[bare]), tz=AMS, keep_cycle=True)
    apply_payload(ledger, _payload(menstruation_flow=[bare]), tz=AMS, keep_cycle=True)
    assert _flows(ledger) == ["medium"]


def test_an_edit_replaces_the_record() -> None:
    """A period that grows by a day comes again under the same uuid."""
    ledger = Ledger()
    apply_payload(ledger, _payload(menstruation_period=[PERIOD]), tz=AMS, keep_cycle=True)
    longer = {**PERIOD, "end_time": "2026-10-05T22:00:00Z"}
    change = apply_payload(
        ledger,
        _payload("2026-10-15T12:00:00Z", menstruation_period=[longer]),
        tz=AMS,
        keep_cycle=True,
    )
    assert change.cycle is True
    assert [row["end"] for row in _listed(ledger)["periods"]] == ["2026-10-06T00:00:00+02:00"]


def test_a_deletion_takes_the_record_of_its_kind_away() -> None:
    ledger = Ledger()
    apply_payload(
        ledger, _payload(menstruation_flow=[FLOW], cervical_mucus=[MUCUS]), tz=AMS, keep_cycle=True
    )
    # The uuid of the flow, named for another kind, leaves it alone.
    apply_payload(
        ledger,
        _payload("2026-10-15T12:00:00Z", deleted_records=_deleted("flow-1", kind="sleep")),
        tz=AMS,
        keep_cycle=True,
    )
    assert _flows(ledger) == ["medium"]

    change = apply_payload(
        ledger,
        _payload("2026-10-15T12:05:00Z", deleted_records=_deleted("flow-1")),
        tz=AMS,
        keep_cycle=True,
    )
    assert change.cycle is True
    assert _flows(ledger) == []
    assert len(_listed(ledger)["cervical_mucus"]) == 1


def test_an_older_payload_cannot_bring_a_deleted_record_back() -> None:
    """A payload that waited in the outbox arrives after the deletion made later."""
    ledger = Ledger()
    apply_payload(
        ledger, _payload("2026-10-14T12:00:00Z", menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    apply_payload(
        ledger,
        _payload("2026-10-14T14:00:00Z", deleted_records=_deleted("flow-1")),
        tz=AMS,
        keep_cycle=True,
    )
    apply_payload(
        ledger, _payload("2026-10-14T13:00:00Z", menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    assert _flows(ledger) == []

    # Written again after the deletion, as an app that rewrites its records does: kept.
    apply_payload(
        ledger, _payload("2026-10-14T15:00:00Z", menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    assert _flows(ledger) == ["medium"]
    assert ledger.cycle["gone"] == {}


def test_a_deletion_that_overtakes_its_record_still_counts() -> None:
    ledger = Ledger()
    apply_payload(
        ledger,
        _payload("2026-10-14T14:00:00Z", deleted_records=_deleted("flow-1")),
        tz=AMS,
        keep_cycle=True,
    )
    apply_payload(
        ledger, _payload("2026-10-14T13:00:00Z", menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    assert _flows(ledger) == []


def test_an_older_version_does_not_undo_an_edit() -> None:
    ledger = Ledger()
    heavy = {**FLOW, "flow": "heavy"}
    apply_payload(
        ledger, _payload("2026-10-14T14:00:00Z", menstruation_flow=[heavy]), tz=AMS, keep_cycle=True
    )
    change = apply_payload(
        ledger, _payload("2026-10-14T13:00:00Z", menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    assert change.cycle is False
    assert _flows(ledger) == ["heavy"]


def test_an_older_deletion_does_not_undo_a_newer_record() -> None:
    ledger = Ledger()
    apply_payload(
        ledger, _payload("2026-10-14T14:00:00Z", menstruation_flow=[FLOW]), tz=AMS, keep_cycle=True
    )
    apply_payload(
        ledger,
        _payload("2026-10-14T13:00:00Z", deleted_records=_deleted("flow-1")),
        tz=AMS,
        keep_cycle=True,
    )
    assert _flows(ledger) == ["medium"]


def test_a_record_and_its_deletion_in_one_payload_keep_the_record() -> None:
    """An older Android app names a record as deleted in the payload that carries it."""
    ledger = Ledger()
    apply_payload(
        ledger,
        _payload(menstruation_flow=[FLOW], deleted_records=_deleted("flow-1")),
        tz=AMS,
        keep_cycle=True,
    )
    assert _flows(ledger) == ["medium"]


def test_without_the_moment_of_a_payload_the_last_one_wins() -> None:
    ledger = Ledger()
    untimed = {"source": "health_connect"}
    apply_payload(ledger, {**untimed, "menstruation_flow": [FLOW]}, tz=AMS, keep_cycle=True)
    apply_payload(
        ledger,
        {**untimed, "menstruation_flow": [{**FLOW, "flow": "light"}]},
        tz=AMS,
        keep_cycle=True,
    )
    assert _flows(ledger) == ["light"]
    apply_payload(
        ledger, {**untimed, "deleted_records": _deleted("flow-1")}, tz=AMS, keep_cycle=True
    )
    assert _flows(ledger) == []
    # Nothing to order by, so nothing to remember.
    assert not has_cycle_records(ledger.cycle)


# --- The ledger ------------------------------------------------------------


def test_the_records_are_written_and_read_back() -> None:
    ledger = Ledger()
    apply_payload(
        ledger,
        _payload(menstruation_period=[PERIOD], menstruation_flow=[FLOW], cervical_mucus=[MUCUS]),
        tz=AMS,
        keep_cycle=True,
    )
    apply_payload(
        ledger,
        _payload("2026-10-15T12:00:00Z", deleted_records=_deleted("never-kept")),
        tz=AMS,
        keep_cycle=True,
    )
    data = json.loads(json.dumps(ledger.to_dict()))
    again = Ledger.from_dict(data)
    assert again.cycle == ledger.cycle
    assert _listed(again) == _listed(ledger)
    assert set(data["cycle"]["gone"]["menstruation_flow"]) == {"never-kept"}


def test_a_ledger_without_records_writes_none() -> None:
    assert "cycle" not in Ledger().to_dict()
    assert Ledger.from_dict({"days": {}}).cycle == {}


def test_a_row_that_cannot_be_read_is_left_out() -> None:
    """One bad row in the file must not make every later payload fail."""
    good = {"time": 1_790_000_000.0, "flow": "medium"}
    store = clean_cycle(
        {
            "records": {
                "menstruation_flow": {
                    "good": good,
                    "no-time": {"flow": "medium"},
                    "odd-value": {"time": 1_790_000_000.0, "flow": "spotting"},
                    "not-a-row": [1, 2],
                },
                "menstruation_period": {"backwards": {"start": 2.0, "end": 1.0}},
                "sexual_activity": {"x": {"time": 1.0}},
            },
            "gone": {"menstruation_flow": {"a": 1.0, "b": "later"}, "nope": {"c": 1.0}},
        }
    )
    assert store == {
        "records": {"menstruation_flow": {"good": good}},
        "gone": {"menstruation_flow": {"a": 1.0}},
    }
    assert clean_cycle(None) == {}
    assert clean_cycle({"records": "nonsense"}) == {"records": {}, "gone": {}}


def test_pruning_lets_old_records_and_old_deletions_go() -> None:
    ledger = Ledger()
    old_period = {
        **PERIOD,
        "uuid": "period-0",
        "start_time": "2024-12-30T23:00:00Z",
        "end_time": "2025-01-03T23:00:00Z",
    }
    old_flow = {**FLOW, "uuid": "flow-0", "time": "2024-12-31T23:00:00Z"}
    apply_payload(
        ledger,
        _payload(menstruation_period=[old_period, PERIOD], menstruation_flow=[old_flow, FLOW]),
        tz=AMS,
        keep_cycle=True,
    )
    apply_payload(
        ledger,
        _payload("2025-06-01T12:00:00Z", deleted_records=_deleted("never-kept")),
        tz=AMS,
        keep_cycle=True,
    )
    assert prune(ledger, before=date(2024, 12, 31), tz=AMS) is False

    assert prune(ledger, before=date(2026, 1, 1), tz=AMS) is True
    assert _listed(ledger)["periods"] == [PERIOD_LISTED]
    assert _listed(ledger)["flow"] == [FLOW_LISTED]
    assert ledger.cycle["gone"] == {}
    assert prune(ledger, before=date(2026, 1, 1), tz=AMS) is False


def test_a_period_still_going_at_the_cutoff_is_kept() -> None:
    ledger = Ledger()
    across = {**PERIOD, "start_time": "2025-12-30T23:00:00Z", "end_time": "2026-01-02T23:00:00Z"}
    apply_payload(ledger, _payload(menstruation_period=[across]), tz=AMS, keep_cycle=True)
    assert prune(ledger, before=date(2026, 1, 1), tz=AMS) is False
    assert len(_listed(ledger)["periods"]) == 1


def test_a_prune_of_a_taken_over_history_still_prunes_the_records() -> None:
    """Its kept_from is the day the old phone stopped, which says nothing about them."""
    ledger = Ledger()
    old_flow = {**FLOW, "uuid": "flow-0", "time": "2024-12-31T23:00:00Z"}
    apply_payload(ledger, _payload(menstruation_flow=[old_flow]), tz=AMS, keep_cycle=True)
    ledger.kept_from = "2026-10-01"
    assert prune(ledger, before=date(2026, 1, 1), tz=AMS) is True
    assert _flows(ledger) == []


# --- An iPhone ---------------------------------------------------------------

# Apple Health has no record for a period. The iPhone app sends the flow days with
# HealthKit's uuids and the name of the app as source, and builds each period from them,
# under a uuid derived from its first day, so the period keeps it while it grows. Its end is
# the end of the last flow day, which for a day logged in Apple Health is that day's start.
IPHONE_APP = "Cycle App"
IPHONE_PERIOD = "306D9EAF-B128-58ED-BDAB-DD39EF5F157B"


def _iphone_flow(uuid: str, time: str, flow: str = "medium") -> dict:
    return {"flow": flow, "time": time, "uuid": uuid, "source": IPHONE_APP}


def _iphone_period(start: str, end: str) -> dict:
    return {"start_time": start, "end_time": end, "uuid": IPHONE_PERIOD, "source": IPHONE_APP}


def _iphone(timestamp: str, **extra) -> dict:
    return {"timestamp": timestamp, "source": "healthkit_ios", **extra}


def test_an_iphone_period_grows_with_its_flow_days() -> None:
    ledger = Ledger()
    first = _iphone_flow("F1", "2026-09-30T22:00:00Z", "heavy")
    second = _iphone_flow("F2", "2026-10-01T22:00:00Z")
    third = _iphone_flow("F3", "2026-10-02T22:00:00Z", "light")
    apply_payload(
        ledger,
        _iphone(
            "2026-10-02T20:00:00Z",
            menstruation_flow=[first, second],
            menstruation_period=[_iphone_period(first["time"], second["time"])],
        ),
        tz=AMS,
        keep_cycle=True,
    )
    # The next sync reads the day just logged, and sends the period with it again, longer.
    apply_payload(
        ledger,
        _iphone(
            "2026-10-03T20:00:00Z",
            menstruation_flow=[third],
            menstruation_period=[_iphone_period(first["time"], third["time"])],
        ),
        tz=AMS,
        keep_cycle=True,
    )

    listed = _listed(ledger)
    assert listed["periods"] == [
        {
            "start": "2026-10-01T00:00:00+02:00",
            "end": "2026-10-03T00:00:00+02:00",
            "source": IPHONE_APP,
        }
    ]
    assert [(row["time"][:10], row["flow"]) for row in listed["flow"]] == [
        ("2026-10-01", "heavy"),
        ("2026-10-02", "medium"),
        ("2026-10-03", "light"),
    ]
    # The end is the start of the last day, and that day is still the period's.
    assert _listed(ledger, start=date(2026, 10, 3))["periods"] == listed["periods"]
    # A day on its own is a period that starts and ends at once.
    single = _iphone_period("2026-10-30T23:00:00Z", "2026-10-30T23:00:00Z")
    apply_payload(
        ledger,
        _iphone("2026-10-31T20:00:00Z", menstruation_period=[{**single, "uuid": "P2"}]),
        tz=AMS,
        keep_cycle=True,
    )
    assert [row["start"][:10] for row in _listed(ledger)["periods"]] == [
        "2026-10-01",
        "2026-10-31",
    ]


def test_an_iphone_names_a_deleted_flow_day_but_never_a_period() -> None:
    """The flow day goes; the period keeps the days it had, as the docs say."""
    ledger = Ledger()
    first = _iphone_flow("F1", "2026-09-30T22:00:00Z")
    second = _iphone_flow("F2", "2026-10-01T22:00:00Z")
    apply_payload(
        ledger,
        _iphone(
            "2026-10-02T20:00:00Z",
            menstruation_flow=[first, second],
            menstruation_period=[_iphone_period(first["time"], second["time"])],
        ),
        tz=AMS,
        keep_cycle=True,
    )
    apply_payload(
        ledger,
        _iphone("2026-10-03T20:00:00Z", deleted_records=_deleted("F2")),
        tz=AMS,
        keep_cycle=True,
    )
    assert [row["time"][:10] for row in _listed(ledger)["flow"]] == ["2026-10-01"]
    assert [row["end"][:10] for row in _listed(ledger)["periods"]] == ["2026-10-02"]
