"""tests/test_sdk_traffic.py -- gig_mobility/sdk_traffic.py on small synthetic inputs (no real data, no network)."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gig_mobility import sdk_traffic as st  # noqa: E402

MiB = 1024 * 1024
PCAP_COLS = ["IPProto", "SrcIP", "SrcPort", "DstIp", "DstPort", "UID", "App", "PackageName", "Proto", "Status",
             "Info", "BytesSent", "BytesRcvd", "PktsSent", "PktsRcvd", "FirstSeen", "LastSeen"]


def write(path, cols, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    return path


def flow(first, last, info="", up=0, down=0, pkg="com.example.app", dst="203.0.113.5", **kw):
    return {"IPProto": "TCP", "SrcIP": "192.0.2.10", "SrcPort": "40000", "DstIp": dst, "DstPort": "443",
            "UID": "10123", "App": "Example", "PackageName": pkg, "Proto": "TLS", "Status": "CLOSED", "Info": info,
            "BytesSent": str(up), "BytesRcvd": str(down), "PktsSent": "1", "PktsRcvd": "1",
            "FirstSeen": first, "LastSeen": last, **kw}


NETSTATS = """Active interfaces:
Dev stats:
  Pending bytes: 0
  ident=[{type=1, ratType=COMBINED, metered=false, defaultNetwork=true}] uid=-1 set=ALL tag=0x0
    NetworkStatsHistory: bucketDuration=3600
      st=1798106400 rb=999 rp=1 tb=999999999 tp=1 op=0
UID stats:
  ident=[{type=1, ratType=COMBINED, metered=false, defaultNetwork=true}] uid=10123 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=3600
      st=1798106400 rb=1000 rp=2 tb=3145728 tp=3 op=0
      st=1798110000 rb=1000 rp=2 tb=3145728 tp=3 op=0
  ident=[{type=0, ratType=COMBINED, subscriberId=000000000000000, metered=true}] uid=10123 set=FOREGROUND tag=0x0
    NetworkStatsHistory: bucketDuration=3600
      st=1798106400 rb=5000 rp=2 tb=100 tp=3 op=0
  ident=[{type=1, ratType=COMBINED, metered=false}] uid=10124 set=DEFAULT tag=0x0
    NetworkStatsHistory: bucketDuration=3600
      st=1798106400 rb=10 rp=1 tb=20 tp=1 op=0
UID tag stats:
  ident=[{type=1, ratType=COMBINED, metered=false}] uid=10123 set=DEFAULT tag=0x10
    NetworkStatsHistory: bucketDuration=3600
      st=1798106400 rb=1 rp=1 tb=777777 tp=1 op=0
"""
PACKAGES = """Packages:
  Package [com.example.app] (0000001):
    userId=10123
  Package [com.example.video] (0000002):
    appId=10124
"""


def test_clean_host_strips_scheme_path_query_and_port():
    assert st.clean_host("https://user:pw@API.Example.com:8443/v1/track?id=secret#x") == "api.example.com"
    assert st.clean_host("cdn.example.com/path/file.bin") == "cdn.example.com"
    assert st.clean_host("example.com.") == "example.com"
    assert st.clean_host("[2001:db8::1]:443") == "2001:db8::1"
    assert st.clean_host("192.0.2.10") == "192.0.2.10"
    assert st.clean_host("not a host") is None and st.clean_host("") is None


def test_longest_suffix_wins_and_shared_flag():
    m = st.load_sdk_map(extra_map=[{"id": "example-first-party", "name": "Example", "owner": "Example",
                                    "category": "first-party", "domains": ["example.com"], "source": "unverified"}])
    a = lambda h: st.attribute_host(h, m)                               # noqa: E731
    assert a("storage.googleapis.com")["sdk"] == "gcs" and a("storage.googleapis.com")["shared"] is True
    assert a("other.googleapis.com")["sdk"] == "google-apis" and a("other.googleapis.com")["shared"] is True
    assert a("maps.googleapis.com")["sdk"] == "google-maps" and a("maps.googleapis.com")["shared"] is False
    assert a("bucket.s3.us-east-1.amazonaws.com")["sdk"] == "aws-s3"   # glob label beats amazonaws.com
    assert a("s3.amazonaws.com")["sdk"] == "aws-s3"
    assert a("host.compute.amazonaws.com")["sdk"] == "aws-other"
    assert a("acct.blob.core.windows.net")["sdk"] == "azure-blob"
    assert a("api-js.mixpanel.com")["sdk"] == "mixpanel"
    assert a("mixpanel.com.example.net")["sdk"] == st.UNATTRIBUTED     # a suffix is a whole label run
    assert a("telemetry.example.com")["sdk"] == "example-first-party"
    assert a("unknown.example.org")["sdk"] == st.UNATTRIBUTED
    assert a("198.51.100.7")["sdk"] == st.NO_HOST and a(None)["sdk"] == st.NO_HOST


def test_pcapdroid_parse_detect_and_query_string_stripped(tmp_path):
    p = write(tmp_path / "c.csv", PCAP_COLS, [
        flow("2026-12-24T10:05:00Z", "2026-12-24T10:06:00Z", "https://api.mixpanel.com/track?user=secretvalue",
             up=5000, down=100),
    ])
    assert st.detect_format(p) == "pcapdroid"
    recs = st.parse_flow_csv(p)
    assert recs[0]["host"] == "api.mixpanel.com" and recs[0]["app"] == "com.example.app"
    rep = st.sdk_traffic_report(paths=[p])
    text = json.dumps(rep)
    assert "secretvalue" not in text and "/track" not in text
    assert "192.0.2.10" not in text                                   # SrcIP (the phone) is never read
    assert rep["sdk_hourly"][0]["sdk"] == "mixpanel" and rep["sdk_hourly"][0]["up"] == 5000


def test_missing_columns_are_tolerated(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("package,host,bytes_up,time\ncom.example.app,api.mixpanel.com,10,2026-12-24 10:00:00\n")
    assert st.detect_format(p) == "flow_csv"
    rep = st.sdk_traffic_report(paths=[p])
    assert rep["sdk_hourly"][0]["up"] == 10 and rep["sdk_hourly"][0]["down"] == 0


def test_no_hostname_listed_separately(tmp_path):
    p = write(tmp_path / "c.csv", PCAP_COLS, [
        flow("2026-12-24T10:00:00Z", "2026-12-24T10:01:00Z", "", up=4096, dst="198.51.100.7"),
        flow("2026-12-24T10:00:00Z", "2026-12-24T10:01:00Z", "203.0.113.5", up=1024),
    ])
    rep = st.sdk_traffic_report(pcapdroid=p)
    ips = {r["dest_ip"]: r["up"] for r in rep["no_hostname"]}
    assert ips == {"198.51.100.7": 4096, "203.0.113.5": 1024}
    assert rep["shared_cloud"][0]["up_no_hostname"] == 5120


def test_sustained_upload_and_runs(tmp_path):
    rows = [flow(f"2026-12-24T{h:02d}:00:00Z", f"2026-12-24T{h:02d}:59:00Z", "bkt.storage.googleapis.com",
                 up=3 * MiB, down=1000) for h in (10, 11, 12, 14)]
    rows.append(flow("2026-12-24T16:00:00Z", "2026-12-24T16:30:00Z", "bkt.storage.googleapis.com",
                     up=3 * MiB, down=4 * MiB))                        # up < down: not sustained
    p = write(tmp_path / "c.csv", PCAP_COLS, rows)
    rep = st.sdk_traffic_report(pcapdroid=p)
    assert len(rep["sustained_upload"]) == 4
    assert [r["hours"] for r in rep["sustained_runs"]] == [3, 1]
    run = rep["sustained_runs"][0]
    assert run["start_utc"] == "2026-12-24T10:00Z" and run["end_utc"] == "2026-12-24T13:00Z" and run["shared"]
    rep2 = st.sdk_traffic_report(pcapdroid=p, thresholds={"sustained_up_bytes": 4 * MiB})
    assert rep2["sustained_upload"] == []


def test_flow_over_two_hours_is_spread(tmp_path):
    p = write(tmp_path / "c.csv", PCAP_COLS, [
        flow("2026-12-24T10:30:00Z", "2026-12-24T11:30:00Z", "api.mixpanel.com", up=1000)])
    rep = st.sdk_traffic_report(pcapdroid=p)
    assert [(r["hour_utc"], r["up"]) for r in rep["sdk_hourly"]] == [("2026-12-24T10:00Z", 500),
                                                                     ("2026-12-24T11:00Z", 500)]


def test_trickle_minutes(tmp_path):
    rows = [flow(f"2026-12-24T{10 + i // 20:02d}:{(i % 20) * 3:02d}:10Z",
                 f"2026-12-24T{10 + i // 20:02d}:{(i % 20) * 3:02d}:20Z", "sdk.iad-01.braze.com", up=512)
            for i in range(40)]
    p = write(tmp_path / "c.csv", PCAP_COLS, rows)
    rep = st.sdk_traffic_report(pcapdroid=p)
    t = rep["trickle"][0]
    assert t["sdk"] == "braze" and t["minutes_with_upload"] == 40 and t["hours_with_upload"] == 2
    assert t["flag"] is True and t["max_hour_up"] == 20 * 512
    assert rep["sustained_upload"] == []                              # low and slow: never over the hour bar


def test_netstats_background_foreground_tags_and_uids(tmp_path):
    ns, pk = tmp_path / "netstats.txt", tmp_path / "package.txt"
    ns.write_text(NETSTATS)
    pk.write_text(PACKAGES)
    assert st.detect_format(ns) == "netstats" and st.detect_format(pk) == "packages"
    assert st.parse_package_uids(pk) == {10123: "com.example.app", 10124: "com.example.video"}
    rep = st.sdk_traffic_report(paths=[ns, pk])
    apps = {(r["app"], r["network"], r["state"]): r["up"] for r in rep["netstats_apps"]}
    assert apps[("com.example.app", "wifi", "background")] == 2 * 3145728   # tag=0x10 row not added
    assert apps[("com.example.app", "mobile", "foreground")] == 100
    assert ("com.example.video", "wifi", "background") in apps
    assert not any(a.startswith("uid:-1") for a, _, _ in apps)           # Dev stats are skipped
    bg = [r for r in rep["background_upload"] if r["app"] == "com.example.app"]
    assert bg and bg[0]["source"] == "netstats" and bg[0]["up"] == 2 * 3145728
    sus = [r for r in rep["sustained_runs"] if r["basis"] == "netstats"]
    assert sus and sus[0]["hours"] == 2 and sus[0]["sdk"] == st.NETSTATS_SDK
    assert "000000000000000" not in json.dumps(rep)                    # no subscriber id is kept


def test_cover_traffic_note(tmp_path):
    rows = [flow("2026-12-24T20:05:00Z", "2026-12-24T20:50:00Z", "acct.blob.core.windows.net", up=300 * 1024),
            flow("2026-12-24T20:00:00Z", "2026-12-24T20:59:00Z", "rr1.googlevideo.com", down=60 * MiB,
                 pkg="com.example.video")]
    p = write(tmp_path / "c.csv", PCAP_COLS, rows)
    rep = st.sdk_traffic_report(pcapdroid=p, local_zone="Asia/Tokyo")
    assert len(rep["cover_traffic"]) == 1
    c = rep["cover_traffic"][0]
    assert c["app"] == "com.example.app" and c["sdk"] == "azure-blob" and c["streaming_down_same_hour"] == 60 * MiB
    assert c["hour_local"].startswith("2026-12-25 05:00")             # zoneinfo, no hand offset
    p2 = write(tmp_path / "c2.csv", PCAP_COLS, rows[:1])
    assert st.sdk_traffic_report(pcapdroid=p2)["cover_traffic"] == []


def test_dns_log_and_counters_join(tmp_path):
    dns = tmp_path / "dns.csv"
    dns.write_text("time,client,domain,answer\n"
                   "2026-12-24T09:00:00Z,192.0.2.20,bkt.storage.googleapis.com,198.51.100.7\n"
                   "2026-12-24T09:00:00Z,192.0.2.21,api.mixpanel.com,198.51.100.7\n"
                   "2026-12-23T00:00:00Z,192.0.2.20,old.example.org,203.0.113.5\n")
    ctr = tmp_path / "bytes.csv"
    ctr.write_text("time,client,dest_ip,bytes_up,bytes_down\n"
                   "2026-12-24T09:10:00Z,192.0.2.20,198.51.100.7,2000,10\n"
                   "2026-12-24T09:10:00Z,192.0.2.20,203.0.113.5,700,0\n")
    assert st.detect_format(dns) == "dns_log" and st.detect_format(ctr) == "byte_counters"
    rep = st.sdk_traffic_report(paths=[dns, ctr])
    row = [r for r in rep["sdk_hourly"] if r["sdk"] == "gcs"][0]
    assert row["device"] == "device-1" and row["app"] is None and row["up"] == 2000
    assert rep["no_hostname"][0]["dest_ip"] == "203.0.113.5"          # answer older than dns_max_age_s
    assert "192.0.2.20" not in json.dumps(rep)                        # client address became a label
    rep2 = st.sdk_traffic_report(dns_log=dns, byte_counters=ctr, device_labels={"192.0.2.20": "dev-0000000001"})
    assert rep2["sdk_hourly"][0]["device"] == "dev-0000000001"


def test_exodus_import_merges_at_runtime(tmp_path):
    ex = tmp_path / "trackers.json"
    ex.write_text(json.dumps({"trackers": {
        "1": {"id": 1, "name": "Example Tracker", "categories": ["Analytics"],
              "network_signature": "\\.tracker\\.example\\.com|^cdn\\.tracker\\.example\\.net$|evil[0-9]+\\.example\\.org"},
        "2": {"id": 2, "name": "Shadow", "categories": ["Advertisement"], "network_signature": "\\.mixpanel\\.com"},
        "3": {"id": 3, "name": "Code only", "network_signature": "", "code_signature": "com.example.sdk"}}}))
    m = st.import_exodus(ex)
    assert m["stats"]["exodus"] == 2 and m["stats"]["exodus_skipped_patterns"] == 1
    a = st.attribute_host("x.tracker.example.com", m)
    assert a["sdk"] == "exodus:1" and a["category"] == "analytics"
    assert st.attribute_host("cdn.tracker.example.net", m)["sdk"] == "exodus:1"
    assert st.attribute_host("api.mixpanel.com", m)["sdk"] == "mixpanel"     # curated wins on an equal suffix
    rep = st.sdk_traffic_report(flow_csv="package,host,bytes_up,time\ncom.example.app,a.tracker.example.com,9,"
                                         "2026-12-24 10:00:00\n", exodus=ex)
    assert rep["sdk_hourly"][0]["sdk"] == "exodus:1" and rep["sdk_map"]["exodus"] == 2


def test_shipped_map_has_source_or_unverified():
    d = json.loads(st.SDK_MAP_PATH.read_text())
    ids = [e["id"] for e in d["entries"]]
    assert len(ids) == len(set(ids)) and len(ids) >= 30
    for e in d["entries"]:
        assert e["source"] == "unverified" or e["source"].startswith("https://"), e["id"]
        assert e["category"] in d["categories"], e["id"]
        assert isinstance(e["shared"], bool) and e["domains"], e["id"]
        assert all(dom == dom.lower() and "/" not in dom for dom in e["domains"]), e["id"]
    shared = {e["id"] for e in d["entries"] if e["shared"]}
    assert {"aws-s3", "gcs", "azure-blob", "akamai", "fastly", "aws-cloudfront"} <= shared


def test_report_json_markdown_and_unknown_input(tmp_path):
    junk = tmp_path / "notes.csv"
    junk.write_text("a,b\n1,2\n")
    p = write(tmp_path / "c.csv", PCAP_COLS, [
        flow("2026-12-24T10:00:00Z", "2026-12-24T10:10:00Z", "bkt.storage.googleapis.com", up=1000, down=500)])
    rep = st.sdk_traffic_report(paths=[p, junk], local_zone="Asia/Tokyo")
    json.dumps(rep)
    assert rep["skipped_inputs"][0]["input"] == "notes.csv"
    d = rep["daily"][0]
    assert d["up"] == 1000 and d["up_down_ratio"] == 2.0
    assert rep["shared_cloud"][0]["share_shared"] == 1.0
    md = st.sdk_traffic_markdown(rep)
    assert "## Sustained upload" in md and "## Cover traffic" in md and "## Limits" in md
    assert "SNI can disappear" in md
