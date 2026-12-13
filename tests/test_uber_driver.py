"""tests/test_uber_driver.py -- gig_mobility/uber_driver.py on small synthetic exports (no real data)."""
from __future__ import annotations

import csv
import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gig_mobility import uber_driver as ud  # noqa: E402

TRIP_COLS = ["request_timestamp_local", "status", "is_completed", "product_type_name", "eta", "driver_upfront_fare_usd",
             "is_airport_trip", "is_surged", "trip_offer_type", "driver_cancellation_reason", "cancellation_fee_usd",
             "license_plate"]


def write(path, cols, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    return path


def trip(ts, status="completed", product="Comfort", eta=300, fare=20.0, airport="false", **kw):
    return {"request_timestamp_local": ts, "status": status, "is_completed": "true" if status == "completed" else "false",
            "product_type_name": product, "eta": str(eta), "driver_upfront_fare_usd": "" if fare is None else str(fare),
            "is_airport_trip": airport, "is_surged": "false", "trip_offer_type": "standard", "license_plate": "SECRET1", **kw}


def test_cancellations_and_driver_list(tmp_path):
    p = write(tmp_path / "t.csv", TRIP_COLS, [
        trip("2026-09-01 08:00:00"), trip("2026-09-01 09:00:00", "requester_canceled", eta=1200),
        trip("2026-09-02 17:00:00", "provider_canceled", fare=30, driver_cancellation_reason="42", airport="true"),
        trip("2026-08-01 10:00:00", "requester_canceled"),
    ])
    a = ud.uber_cancellation_analysis(p)
    assert a["requests"] == 4 and a["cancelled"] == 3 and a["rate"] == 0.75
    assert [b for b in a["by_eta"] if b["key"] == "15+ min"][0]["cancelled"] == 1
    assert len(a["driver_cancellations"]) == 1 and a["driver_cancellations"][0]["reason_code"] == "42"
    assert "SECRET1" not in str(a)
    import json; json.dumps(a)                                          # JSON-serialisable
    assert ud.uber_cancellation_analysis(p, since="2026-09-01")["requests"] == 3


def test_rerun_detection_matches_same_job_and_chains(tmp_path):
    p = write(tmp_path / "t.csv", TRIP_COLS, [
        trip("2026-09-05 10:00:00", "requester_canceled", fare=25.0),
        trip("2026-09-05 10:06:00", "requester_canceled", fare=26.0),     # re-offer, cancelled again
        trip("2026-09-05 10:15:00", "completed", fare=25.5),              # third offer, completed
        trip("2026-09-05 10:20:00", "completed", fare=60.0),              # different job (fare)
        trip("2026-09-06 12:00:00", "provider_canceled", fare=18.0),
        trip("2026-09-06 12:50:00", "completed", fare=18.0),              # outside the 30-min window
        trip("2026-09-07 12:00:00", "requester_canceled", fare=None),
        trip("2026-09-07 12:05:00", "completed", fare=None),              # matches on time/product only
    ])
    r = ud.uber_rerun_detection(p)
    assert r["cancelled_requests"] == 4 and r["followed_by_match"] == 3
    assert r["fare_checked_matches"] == 2
    assert r["chains"] == [{"requests": ["2026-09-05 10:00", "2026-09-05 10:06", "2026-09-05 10:15"], "length": 3}]
    assert all(m["next_local"] != "2026-09-05 10:20" for m in r["matches"])


def test_earnings_residual_by_week(tmp_path):
    t = write(tmp_path / "t.csv", TRIP_COLS, [trip("2026-09-01 08:00:00", fare=20), trip("2026-09-03 08:00:00", fare=30),
                                              trip("2026-09-04 08:00:00", "requester_canceled", fare=40)])
    pay = write(tmp_path / "p.csv", ["firstname", "week", "total_earnings", "total_number_trips"],
                [{"firstname": "NAME", "week": "2026-08-31 00:00:00", "total_earnings": "62.5", "total_number_trips": "2"}])
    e = ud.uber_earnings_residual(t, pay)
    assert e["weeks"] == [{"week": "2026-08-31", "statement_earnings": 62.5, "trips": 2, "upfront_fares": 50.0,
                           "residual_estimate": 12.5, "residual_share": 0.2}]
    assert "NAME" not in str(e)


def test_online_hours(tmp_path):
    o = write(tmp_path / "o.csv", ["earner_state", "begin_timestamp_local", "duration_ms"], [
        {"earner_state": "open", "begin_timestamp_local": "2026-09-01 08:00:00", "duration_ms": str(3 * 3.6e6)},
        {"earner_state": "ontrip", "begin_timestamp_local": "2026-09-01 11:00:00", "duration_ms": str(1 * 3.6e6)},
        {"earner_state": "offline", "begin_timestamp_local": "2026-09-01 12:00:00", "duration_ms": str(9 * 3.6e6)}])
    m = ud.uber_online_hours(o)["months"][0]
    assert m["online_h"] == 4.0 and m["utilisation"] == 0.25


def test_ratings_are_undated(tmp_path):
    p = write(tmp_path / "r.csv", ["five_star_rating"], [{"five_star_rating": v} for v in "55541"])
    r = ud.uber_ratings_summary(p)
    assert r["distribution"] == {"5": 3, "4": 1, "3": 0, "2": 0, "1": 1} and r["dated"] is False and r["mean"] == 4.0


def test_app_events_read_only_event_columns(tmp_path):
    cols = ["datestr", "time", "action_type", "event_name", "msg.location.lat", "msg.driver_app.device.ip_address"]
    p = write(tmp_path / "a.csv", cols, [
        {"datestr": "2026-11-01", "event_name": "marketplace_unified_offer_received", "msg.location.lat": "38.9", "msg.driver_app.device.ip_address": "10.9.9.9"},
        {"datestr": "2026-11-01", "event_name": "dx_unified_offer_focus_reject_tap"},
        {"datestr": "2026-11-02", "event_name": "driveroffersjobboard_offers_expirysuccess"},
        {"datestr": "2026-11-02", "event_name": "rating_raterider_shown"}])
    e = ud.uber_app_offer_events(p)
    assert e["totals"] == {"received": 1, "accepted": 0, "rejected": 1, "expired": 1}
    assert e["rating_events"] == {"rating_raterider_shown": 1}
    assert "38.9" not in str(e) and "10.9.9.9" not in str(e)
    bad = write(tmp_path / "b.csv", ["when", "what"], [{"when": "x", "what": "y"}])
    assert "error" in ud.uber_app_offer_events(bad)


def test_fingerprint_and_diff(tmp_path):
    def mk(path, header):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Uber Data/Driver/a.csv", header + "\nvalue1,value2\n")
            z.writestr("Uber Data/readme.html", "<p>x</p>")
        return path
    f1 = ud.uber_format_fingerprint(mk(tmp_path / "1.zip", "x,y"))
    f2 = ud.uber_format_fingerprint(mk(tmp_path / "2.zip", "x,z"))
    assert f1["file_count"] == 1 and f1["files"][0]["rows"] == 1 and "value1" not in str(f1)
    d = ud.uber_fingerprint_diff(f1, f2)
    assert d["changed_files"] == [{"file": "Driver/a.csv", "added": ["z"], "removed": ["y"], "reordered_only": False}]
    assert ud.uber_fingerprint_diff(f1, f1)["unchanged"] is True


def test_census_masks_card_data_and_free_text(tmp_path):
    z = tmp_path / "e.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Uber Data/Account and Profile/payment_methods-0.csv",
                    "payment_added,card_type,card_bin,card_brand,bank_name,is_disbursements\n2025-02-01,debit,411111,visa,Example Bank,true\n")
        zf.writestr("Uber Data/Account and Profile/communications_from_uber-0.csv",
                    "medium,content,direction,event_timestamp\n"
                    "push,Your rider tipped you $5.00 on card 4111111111111111,out,2026-09-03 10:00:00\n"
                    "sms,Your rating is 4.90 stars,out,2026-10-01 10:00:00\n")
        zf.writestr("Uber Data/Rider/rider_lifetime_trips-0.csv",
                    "card_number,payment_type,product_type_name\n4111111111111111,card,uberX\n")
    c = ud.uber_export_census(z)
    blob = str(c)
    for secret in ("411111", "4111111111111111", "tipped you"):
        assert secret not in blob, secret
    pm = {x["column"]: x for x in c["files"][1]["column_census"]}
    assert pm["card_brand"]["values"] == {"visa": 1} and pm["card_bin"]["masked"] is True and "values" not in pm["card_bin"]
    comm = next(f for f in c["files"] if f["file"].endswith("communications_from_uber-0.csv"))
    assert comm["topics_by_month"]["2026-09"]["tip"] == 1 and comm["topics_by_month"]["2026-09"]["card"] == 1
    assert comm["topics_by_month"]["2026-10"]["rating"] == 1
    assert comm["tip_usd_mentioned_by_month"] == {"2026-09": 5.0}
    assert comm["date_span"] == ["2026-09-03 10:00:00", "2026-10-01 10:00:00"]
    import json; json.dumps(c)


def test_redispatch_and_fare_honoring(tmp_path):
    cols = TRIP_COLS + ["ufp_type"]
    p = write(tmp_path / "t.csv", cols, [
        trip("2025-03-01 10:00:00", driver_cancellation_reason="12", ufp_type="ufp_not_honored", eta=600),
        trip("2025-03-02 10:00:00", ufp_type="ufp_honored"),
        trip("2026-03-01 10:00:00", ufp_type="ufp_honored"),
        trip("2026-03-02 10:00:00", "requester_canceled", driver_cancellation_reason="16")])
    r = ud.uber_redispatch_signals(p)
    assert r["completed"] == 3 and r["with_reason_code"] == 1 and r["codes"] == [{"code": "12", "count": 1}]
    u = ud.uber_upfront_fare_honoring(p)
    assert u["not_honored"] == 1 and u["first"] == u["last"] == "2025-03-01"
    assert [m["rate"] for m in u["by_month"]] == [0.5, 0.0]


def test_message_metrics_dedupes_tips_across_mediums(tmp_path):
    z = tmp_path / "m.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Uber Data/Account and Profile/communications_from_uber-0.csv",
                    "medium,content,direction,event_timestamp\n"
                    "push,A rider tipped you $5.00,out,2026-11-01 10:00:00\n"
                    "inbox,A rider tipped you $5.00,out,2026-11-01 10:05:00\n"
                    "inbox,A rider tipped you $3.00,out,2026-11-01 11:00:00\n"
                    "inbox,Your rating is 4.87,out,2026-11-02 09:00:00\n")
    m = ud.uber_message_metrics(z)
    assert m["tips_by_day"] == [{"date": "2026-11-01", "notices": 2, "usd": 8.0}] and m["tip_usd_total"] == 8.0
    assert m["rating_values_by_day"] == [{"date": "2026-11-02", "values": ["4.87"]}]
    assert "tipped you" not in str(m)


def test_run_all_and_synthesis_end_to_end(tmp_path):
    from gig_mobility import uber_report as ur
    z = tmp_path / "x.zip"
    trips = io.StringIO(); w = csv.DictWriter(trips, fieldnames=TRIP_COLS + ["original_fare_usd", "begintrip_timestamp_local", "ufp_type"]); w.writeheader()
    for r in (trip("2026-09-01 08:00:00", original_fare_usd="30", begintrip_timestamp_local="2026-09-01 08:05:00"),
              trip("2026-09-01 09:00:00", "requester_canceled", original_fare_usd="0")):
        w.writerow({**{c: "" for c in w.fieldnames}, **r})
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Uber Data/Driver/driver_lifetime_trips-0.csv", trips.getvalue())
        zf.writestr("Uber Data/Driver/driver_weekly_pay_statements-0.csv",
                    "firstname,week,total_earnings,total_number_trips,license_plate\nNAME,2026-08-31 00:00:00,25,1,PLATE9\n")
        zf.writestr("Uber Data/Driver/driver_lifetime_ratings_received-0.csv", "five_star_rating\n5\n4\n")
        zf.writestr("Uber Data/Account and Profile/payment_methods-0.csv", "profile_type,card_bin,is_collections\nGOOGLE_PAY,411111,true\n")
    res = ur.uber_run_all(z, tmp_path / "work", since="2026-09-01")
    assert res["normalize"]["record_count"] == 1 and res["cancel_all"]["cancelled"] == 1
    md = ur.uber_synthesis_markdown(res, "2026-11-25", "abc1234", previous_fingerprint=res["fingerprint"], mirror=True)
    for h in ("## 1. Account", "## 2. Export format", "## 6. Cancellations", "## 10. Payment methods",
              "## 12. Calls and watched files", "## 13. Provenance"):
        assert h in md
    assert "no call_transcripts file" in md
    tl = ud.uber_watch_timeline(ur.uber_timeline_entries([("2026-10-06", tmp_path / "missing.json")], "2026-11-25",
                                                         {"files": [{"file": "Account and Profile/call_transcripts-0.csv", "rows": 2}]}))
    md2 = ur.uber_synthesis_markdown(res, "2026-11-25", "abc1234", timeline=tl)
    assert "| `Account and Profile/call_transcripts-0.csv` | 2 | 2026-11-25 | no |" in md2
    assert "no format change" in md and "mirror_of:" in md and "411111" not in md and "PLATE9" not in md and "NAME" not in md


def test_price_spread_share_tiers_divergence_and_holiday(tmp_path):
    cols = TRIP_COLS + ["original_fare_usd", "trip_distance_miles", "surge_multiplier", "driver_surge_multiplier"]
    p = write(tmp_path / "t.csv", cols, [
        trip("2025-11-28 10:00:00", product="uberX", fare=15.0, original_fare_usd="20", trip_distance_miles="10",
             surge_multiplier="1.5", driver_surge_multiplier="1.2", is_surged="true"),          # Black Friday
        trip("2025-11-10 10:00:00", product="uberX", fare=15.0, original_fare_usd="20", trip_distance_miles="10",
             surge_multiplier="1.0", driver_surge_multiplier="1.0"),
        trip("2025-11-11 10:00:00", product="Wait More & Save More", fare=6.0, original_fare_usd="15",
             trip_distance_miles="10", surge_multiplier="1.0", driver_surge_multiplier="1.0"),
        trip("2025-11-12 10:00:00", "requester_canceled", product="uberX", fare=15.0, original_fare_usd="20"),
    ])
    a = ud.uber_price_spread(p)
    assert a["trips"] == 3 and a["rider_usd"] == 55 and a["driver_usd"] == 36
    assert a["uber_share"] == round(1 - 36 / 55, 3)
    w = [t for t in a["wait_tiers_vs_uberx"] if t["product"] == "Wait More & Save More"][0]
    assert w["rider_vs_uberx"] == 0.75 and w["driver_vs_uberx"] == 0.4      # rider saves 25%, driver loses 60%
    assert a["surge_divergence"]["trips"] == 1 and a["surge_divergence"]["rider_higher"] == 1
    hol = {b["key"]: b["trips"] for b in a["by_holiday"]}
    assert hol == {"thanksgiving week": 1, "other": 2}
    assert "SECRET1" not in str(a)
    import json; json.dumps(a)
    assert ud.uber_price_spread(p, since="2025-11-20")["trips"] == 1
def _calls_zip(path, rows):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Uber Data/Account and Profile/call_transcripts-0.csv",
                    "conversation_id,start_time,participant_type,transcript_detail\n" + "".join(rows))
    return path


def test_call_transcripts_counts_only(tmp_path):
    z = _calls_zip(tmp_path / "c.zip", [
        'conv-a,2026-11-25 14:44:31,customer,"Hello, my trip was wrong."\n',
        'conv-a,2026-11-25 14:44:40,agent,"Sorry to hear that."\n',
        'conv-b,2026-12-02 09:00:00,customer,"Second call."\n'])
    c = ud.uber_call_transcripts(z)
    assert c["present"] and c["conversations"] == 2 and c["utterances"] == 3
    assert c["by_participant"] == {"customer": 2, "agent": 1}
    assert c["conversations_by_month"] == {"2026-11": 1, "2026-12": 1}
    assert c["first"] == "2026-11-25 14:44:31" and c["last"] == "2026-12-02 09:00:00"
    blob = str(c)
    for word in ("trip was wrong", "Sorry", "Second call", "conv-a"):
        assert word not in blob, word
    census = ud.uber_export_census(z)
    f = census["files"][0]
    td = next(x for x in f["column_census"] if x["column"] == "transcript_detail")
    assert td["free_text"] is True and "values" not in td and "trip was wrong" not in str(census)
    assert f["date_column"] == "start_time" and f["date_span"] == ["2026-11-25 14:44:31", "2026-12-02 09:00:00"]
    with zipfile.ZipFile(tmp_path / "none.zip", "w") as zf:
        zf.writestr("Uber Data/Driver/driver_agreements-0.csv", "a\n1\n")
    assert ud.uber_call_transcripts(tmp_path / "none.zip")["present"] is False


def test_watch_timeline_flags_new_and_climbing_files():
    fp = lambda **rows: {"files": [{"file": k.replace("__", "/"), "rows": v} for k, v in rows.items()]}
    t = ud.uber_watch_timeline([
        {"export": "2026-10-06", "fingerprint": fp(Driver__driver_lifetime_trips=900)},
        {"export": "2026-11-25", "fingerprint": fp(Driver__driver_lifetime_trips=1000, Rider__rider_app_analytics=10)},
        {"export": "2026-12-12", "fingerprint": fp(Driver__driver_lifetime_trips=1025, Rider__rider_app_analytics=5,
                                                   **{"Account and Profile__call_transcripts-0.csv": 1})},
    ])
    w = {x["file"]: x for x in t["watched"]}
    assert "Driver/driver_lifetime_trips" not in w           # present from the first export, not recording-like
    calls = w["Account and Profile/call_transcripts-0.csv"]
    assert calls["recording_like"] and calls["new_in_latest"] and calls["first_seen"] == "2026-12-12" and not calls["climbing"]
    ra = w["Rider/rider_app_analytics"]
    assert ra["first_seen"] == "2026-11-25" and ra["climbing"] is False and [s["rows"] for s in ra["series"]] == [None, 10, 5]
    t2 = ud.uber_watch_timeline([{"export": "a", "fingerprint": fp(**{"x__call_transcripts-0.csv": 1})},
                                 {"export": "b", "fingerprint": fp(**{"x__call_transcripts-0.csv": 4})}])
    assert t2["watched"][0]["climbing"] is True


def _zip(path, files):
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in files.items():
            zf.writestr("Uber Data/" + name, text)
    return path


def test_backtest_tells_relabel_backfill_rewrite_and_moves(tmp_path):
    old = _zip(tmp_path / "old.zip", {
        "Driver/online-0.csv": "timestamp,city_id,status\n2026-10-01 01:00,7,online\n2026-10-02 01:00,7,offline\n"
                               "2026-11-01 01:00,8,online\n2026-11-02 01:00,8,online\n",
        "Driver/payments-0.csv": "timestamp,trip_ref,amount\n" + "".join(f"2026-10-0{i} 00:00,ref-{i},1{i}\n" for i in range(1, 8)),
    })
    new = _zip(tmp_path / "new.zip", {
        "Driver/online-0.csv": "timestamp,city_name,status,vehicle_ref\n2026-10-01 01:00,alpha,online,veh-a\n"
                               "2026-10-02 01:00,alpha,offline,veh-a\n2026-11-01 01:00,beta,online,\n2026-11-02 01:00,beta,online,\n"
                               "2026-12-01 01:00,beta,online,veh-a\n",
        "Driver/statements-0.csv": "week,trip_ref\n" + "".join(f"2026-10-0{i},ref-{i}\n" for i in range(1, 8)),
    })
    b = ud.uber_backtest(old, new)
    f = b["files"][0]
    assert f["file"] == "Driver/online-0.csv" and f["added_columns"] == ["city_name", "vehicle_ref"] and f["removed_columns"] == ["city_id"]
    assert f["overlap_kept_share"] == 1.0 and [m["dropped"] for m in f["months"]] == [0, 0]
    assert f["added_column_fill_by_month"]["vehicle_ref"] == {"2026-10": 1.0, "2026-11": 0.0, "2026-12": 1.0}
    rl = {(r["removed"], r["added"]): r for r in f["relabel_tests"]}
    assert rl[("city_id", "city_name")]["one_to_one_share"] == 1.0
    mv = {m["file"]: m for m in b["file_moves"]}
    assert mv["Driver/statements-0.csv"]["direction"] == "appeared"
    assert mv["Driver/statements-0.csv"]["matches"][0] == {"column": "trip_ref", "found_in": "Driver/payments-0.csv :: trip_ref", "share_of_values": 1.0}
    assert mv["Driver/payments-0.csv"]["direction"] == "disappeared"
    for secret in ("alpha", "beta", "ref-1", "veh-a"):
        assert secret not in str(b), secret


def test_backtest_flags_rewritten_history(tmp_path):
    old = _zip(tmp_path / "o.zip", {"Driver/t-0.csv": "timestamp,fare\n2026-10-01 01:00,10\n2026-10-02 01:00,12\n"})
    new = _zip(tmp_path / "n.zip", {"Driver/t-0.csv": "timestamp,fare\n2026-10-01 01:00,10\n2026-10-02 01:00,13\n"})
    m = ud.uber_backtest(old, new)["files"][0]["months"][0]
    assert (m["kept"], m["dropped"], m["added"]) == (1, 1, 1)


def test_app_versions_by_day(tmp_path):
    z = _zip(tmp_path / "a.zip", {"Driver/driver_app_analytics-0.csv":
        "time,msg.driver_app.version,msg.driver_app.device.os_version,msg.driver_app.device.ip_address,event_name\n"
        "2026-11-11 10:00:00,4.605.10002,17,192.0.2.10,x\n2026-11-12 10:00:00,4.605.10002,17,192.0.2.10,x\n"
        "2026-11-14 10:00:00,4.606.10000,17,192.0.2.10,x\n"})
    v = ud.uber_app_versions(z)["Driver/driver_app_analytics-0.csv"]
    assert v["versions"]["msg.driver_app.version"]["4.605.10002"] == {"first": "2026-11-11", "last": "2026-11-12", "events": 2}
    assert v["app_version_first_days"] == ["2026-11-11", "2026-11-14"]
    assert "192.0.2.10" not in str(v)


def test_backtest_counts_repeated_rows(tmp_path):
    z = _zip(tmp_path / "r.zip", {"Driver/driver_lifetime_ratings_received-0.csv": "rating\n5\n5\n5\n4\n"})
    f = ud.uber_backtest(z, z)["files"][0]
    assert f["overlap_kept_share"] == 1.0 and f["months"][0]["kept"] == 4


def test_app_versions_flag_a_rollback(tmp_path):
    z = _zip(tmp_path / "b.zip", {"Driver/driver_app_analytics-0.csv":
        "time,msg.driver_app.version,event_name\n2026-12-10 08:00:00,4.609.10001,x\n2026-12-10 09:00:00,4.610.10000,x\n"
        "2026-12-11 20:00:00,4.609.10002,x\n2026-12-11 21:00:00,4.609.10002,x\n"})
    v = ud.uber_app_versions(z)["Driver/driver_app_analytics-0.csv"]
    assert v["rollbacks"] == [{"day": "2026-12-11", "older": "4.609.10002", "after": "4.610.10000", "events": 2}]
    clean = _zip(tmp_path / "c.zip", {"Driver/driver_app_analytics-0.csv":
        "time,msg.driver_app.version,event_name\n2026-12-10 08:00:00,4.609.10001,x\n2026-12-10 09:00:00,4.610.10000,x\n"})
    assert ud.uber_app_versions(clean)["Driver/driver_app_analytics-0.csv"]["rollbacks"] == []


def test_event_states_places_recording_events_in_driver_state(tmp_path):
    online = write(tmp_path / "o.csv", ["earner_state", "begin_timestamp_utc", "end_timestamp_utc"], [
        {"earner_state": "offline", "begin_timestamp_utc": "2026-11-27T10:00:00.000Z", "end_timestamp_utc": "2026-11-27T14:00:00.000Z"},
        {"earner_state": "open", "begin_timestamp_utc": "2026-11-27T14:00:00.000Z", "end_timestamp_utc": "2026-11-27T15:00:00.000Z"},
        {"earner_state": "ontrip", "begin_timestamp_utc": "2026-11-27T15:00:00.000Z", "end_timestamp_utc": "2026-11-27T16:00:00.000Z"},
    ])
    ana = write(tmp_path / "a.csv", ["time", "event_name", "msg.driver_app.device.ip_address"], [
        {"time": "2026-11-27 14:10:00", "event_name": "marketplace_unified_offer_received", "msg.driver_app.device.ip_address": "192.0.2.10"},
        {"time": "2026-11-27 14:20:00", "event_name": "rmr_start_recording_validation_event"},
        {"time": "2026-11-27 15:30:00", "event_name": "audio_record_upload_worker_lifetime"},
        {"time": "2026-11-27 11:00:00", "event_name": "safety_audio_recording_state_machine_state_change_event_event"},
        {"time": "2026-11-27 18:00:00", "event_name": "rmr_start_recording_validation_event"},
        {"time": "2026-11-27 14:30:00", "event_name": "driver_motionstash_buffer_full"},
    ])
    r = ud.uber_event_states(online, ana)
    assert r["time_basis"] == "utc" and r["offer_events_inside_online"]["as_utc"] == 1.0
    rec = r["families"]["recording"]
    assert rec["total"] == 4 and rec["by_state"] == {"open": 1, "ontrip": 1, "offline": 1, "no_state": 1}
    day = rec["days"][0]
    assert day["day"] == "2026-11-27" and day["online_h"] == 2.0 and day["per_online_h"] == 2.0 and day["offline"] == 1
    assert r["families"]["motion"]["by_state"] == {"open": 1}
    assert "192.0.2.10" not in str(r)


def test_flagged_new_names_and_report_section(tmp_path):
    prev = {"families": {"recording": {"event_names": {"rmr_start_recording_validation_event": 3}}}}
    cur = {"families": {"recording": {"event_names": {"rmr_start_recording_validation_event": 1, "rmr_new_upload": 2}},
                        "dashcam": {"event_names": {"dashcam_edit_button": 1}}}}
    assert ud.uber_flagged_new_names(prev, cur) == {"recording": ["rmr_new_upload"], "dashcam": ["dashcam_edit_button"]}
    assert ud.uber_flagged_new_names(cur, cur) == {}
    from gig_mobility import uber_report as ur
    res = {"flagged": {"time_basis": "utc", "offer_events_inside_online": {"as_utc": 1.0}, "state_data_ends": "x",
                       "families": {"recording": {"total": 4, "by_state": {"open": 2, "offline": 1, "no_state": 1},
                                                  "days": [{"per_online_h": 3.0, "online_h": 1.0}], "event_names": {"rmr_new_upload": 4}}}}}
    md = ur.uber_synthesis_markdown(res, "2026-12-12", "abc1234", previous_flagged=prev)
    assert "| recording | 4 | 2 | 0 | 0 | **1** | 1 | 3.0 |" in md and "New event names since the previous export" in md


def test_lookup_states_by_state_beacon_and_phase(tmp_path):
    online = write(tmp_path / "o.csv", ["earner_state", "begin_timestamp_utc", "end_timestamp_utc"], [
        {"earner_state": "offline", "begin_timestamp_utc": "2026-11-27T00:00:00.000Z", "end_timestamp_utc": "2026-11-27T12:00:00.000Z"},
        {"earner_state": "open", "begin_timestamp_utc": "2026-11-27T12:00:00.000Z", "end_timestamp_utc": "2026-11-27T14:00:00.000Z"},
    ])
    base = 1795780800.0                       # 2026-11-27T12:00:00Z
    beacon = [[base - 3600 + 300 * i, "tc.example.com", "A", "answered", 1] for i in range(24)]   # every 5 min
    beacon.append([base + 3 * 3600, "late.example.com", "A", "answered", 1])   # window runs to 15:00Z
    bursty = [[base + d, "api.example.com", "A", "answered", 2] for d in (10, 12, 15, 2000, 2003, 6000)]
    r = ud.uber_lookup_states(online, beacon + bursty, phases={"p1": [0, base], "p2": [base, base * 2]})
    tc, api = r["names"]["tc.example.com"], r["names"]["api.example.com"]
    assert r["online_hours_in_window"] == 2.0
    assert tc["by_state"] == {"offline": 12, "open": 12} and tc["offline_share"] == 0.5 and tc["median_gap_s"] == 300.0
    assert tc["gap_cv"] == 0.0 and tc["by_phase"] == {"p1": 12, "p2": 12}
    assert api["by_state"] == {"open": 6} and api["by_device"] == {"2": 6} and api["gap_cv"] > 1


def test_ad_id_check_flags_a_stored_copy_after_the_clear(tmp_path):
    old_id, new_id, zeros = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", "00000000-0000-0000-0000-000000000000"
    import hashlib
    fp = hashlib.sha256(old_id.encode()).hexdigest()[:8]
    cols = ["time", "event_name", "msg.driver_app.device.google_advertising_id"]
    pins = {"ad_id": {"old_fingerprints": [fp], "cleared_by_utc": "2026-12-12T14:19Z"}}
    before = [{"time": "2026-12-11 10:00:00", "event_name": "x", "msg.driver_app.device.google_advertising_id": old_id}]
    ok = write(tmp_path / "ok.csv", cols, before + [{"time": "2026-12-13 10:00:00", "event_name": "x", "msg.driver_app.device.google_advertising_id": zeros},
                                                    {"time": "2026-12-13 10:01:00", "event_name": "x", "msg.driver_app.device.google_advertising_id": ""}])
    r = ud.uber_ad_id_check(ok, pins)
    assert r["verdict"].startswith("ok") and r["after_clear"] == {"zeros": 1, "blank": 1} and r["fingerprints"][fp]["pinned"]
    stored = write(tmp_path / "s.csv", cols, before + [{"time": "2026-12-13 10:00:00", "event_name": "x", "msg.driver_app.device.google_advertising_id": old_id}])
    assert ud.uber_ad_id_check(stored, pins)["verdict"].startswith("FLAG: the old")
    fresh = write(tmp_path / "n.csv", cols, before + [{"time": "2026-12-13 10:00:00", "event_name": "x", "msg.driver_app.device.google_advertising_id": new_id}])
    r = ud.uber_ad_id_check(fresh, pins)
    assert r["verdict"].startswith("FLAG: a new") and old_id not in str(r) and new_id not in str(r)


def test_call_channel_check_reads_voip_vs_help_call(tmp_path):
    def mk(name, calls, events):
        z = tmp_path / name
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("Uber Data/Account and Profile/call_transcripts-0.csv",
                        "conversation_id,start_time,participant_type,transcript_detail\n"
                        + "".join(f"{c},{t},customer,words\n" for c, t in calls))
            zf.writestr("Uber Data/Driver/driver_app_analytics-0.csv",
                        "time,event_name\n" + "".join(f"{t},{e}\n" for t, e in events))
        return z
    cell = ud.uber_call_channel_check(mk("a.zip", [("conv-a", "2026-11-25 14:44:31")],
                                         [("2026-11-25 14:43:42", "co_help_phone_call_summary_call_us_button"),
                                          ("2026-11-25 23:57:17", "voip_library_twilio_register")]))
    assert cell["calls"][0]["verdict"].startswith("phone network") and cell["voip_days"] == ["2026-11-25"]
    data = ud.uber_call_channel_check(mk("b.zip", [("conv-b", "2026-12-01 10:00:05")],
                                         [("2026-12-01 09:59:50", "voip_library_twilio_register")]))
    assert data["calls"][0]["verdict"].startswith("in-app")
    none = ud.uber_call_channel_check(mk("c.zip", [("conv-c", "2026-12-02 10:00:00")], []))
    assert none["calls"][0]["verdict"] == "unknown" and "words" not in str(cell) and "conv-a" not in str(cell)


def test_ratings_delta_window_and_one_to_one(tmp_path):
    def mk(name, stars, trips):
        z = tmp_path / name
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("Uber Data/Driver/driver_lifetime_ratings_received-0.csv", "five_star_rating\n" + "".join(f"{s}\n" for s in stars))
            zf.writestr("Uber Data/Driver/driver_lifetime_trips-0.csv", "request_timestamp_local,status\n"
                        + "".join(f"{t},{st}\n" for t, st in trips))
        return z
    trips = [("2026-11-20 10:00:00", "completed"), ("2026-11-26 09:00:00", "completed"),
             ("2026-11-28 18:00:00", "completed"), ("2026-11-29 08:00:00", "requester_canceled")]
    prev = mk("p.zip", [5, 5, 4], trips[:1])
    cur = mk("c.zip", [5, 5, 4, 1, 5], trips)
    d = ud.uber_ratings_delta(prev, cur, "2026-11-25", "2026-12-12")["driver"]
    assert d["order"] == "appended" and d["new"] == 2 and d["new_stars"] == {"1": 1, "5": 1}
    assert d["completed_trips_in_window"] == 2
    assert d["one_to_one"] == [{"trip_requested": "2026-11-26 09:00:00", "stars": "1"},
                               {"trip_requested": "2026-11-28 18:00:00", "stars": "5"}]
    cur2 = mk("c2.zip", [5, 5, 4, 1], trips)
    d2 = ud.uber_ratings_delta(prev, cur2, "2026-11-25", "2026-12-12")["driver"]
    assert "one_to_one" not in d2 and "cannot be paired" in d2["one_to_one_note"]
    assert ud.uber_ratings_delta(prev, cur, "2026-11-25", "2026-12-12")["rider"] == {"present": False}
