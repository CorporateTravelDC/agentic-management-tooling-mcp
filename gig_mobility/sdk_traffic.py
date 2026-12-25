"""
gig_mobility/sdk_traffic.py -- which app sent how much, to whom, when, and while closed?

2026-12-24 (operator): monitor uploads per app and per SDK, not per one company's domains. The reader has a
stock phone (no root, no DNS filter on the phone). An app can send data low and slow, at times when the app is
closed, and hide it inside normal traffic to large shared services (video, streaming, large clouds). This module
gives the attribution by app (from the phone) and by SDK or destination owner (from host names). It marks a
shared-cloud destination as shared. It does not give that traffic to one owner.

Inputs (each one is optional; the format is found from the content):

  a. PCAPdroid connections CSV. The header that PCAPdroid writes is the string resource
     `connections_csv_fields` in app/src/main/res/values/strings.xml of https://github.com/emanuele-f/PCAPdroid
     (read 2026-12-24):
         IPProto,SrcIP,SrcPort,DstIp,DstPort,UID,App,PackageName,Proto,Status,Info,
         BytesSent,BytesRcvd,PktsSent,PktsRcvd,FirstSeen,LastSeen
     (and a Malicious column when malware detection is on). "Info" holds the host name (DNS, SNI or HTTP host).
     The row writer is ConnectionsAdapter.java in the same repository. The time format of FirstSeen / LastSeen
     was not confirmed from the source, so ISO 8601 text and epoch seconds or milliseconds are all accepted.
     Other tools that write a similar CSV are read through the alias table _ALIASES below. SrcIP and SrcPort
     (the phone's own address) are never read.
  b. TrackerControl: its README says that it can "Export as CSV", but the columns are not documented
     (checked 2026-12-24). There is no special parser. A TrackerControl CSV whose header matches the alias table
     is read as a generic flow CSV. Otherwise it is skipped and the report says so.
  c. Android `dumpsys netstats detail` text: per-UID buckets (ident, uid, set=DEFAULT or FOREGROUND, tag) with
     history lines `st= rb= rp= tb= tp=`. Only tag=0x0 rows are counted (tagged rows are subsets of them).
     `dumpsys package` text gives the uid -> package map. netstats has no host names, so it gives per-app totals
     by background / foreground and by Wi-Fi / mobile only. The subscriber and network ids in the ident are never
     read.
  d. A DNS query log CSV (time, client, domain, answer), for example from Pi-hole, plus a per-client byte
     counter CSV (time, client, dest_ip, bytes_up, bytes_down). The counters are joined to the newest DNS answer
     from the same client for that address. This gives per device and per SDK, but no app.

SDK map: gig_mobility/data/sdk_map.json (curated, one source URL or "unverified" for each entry). The longest
suffix wins. A host with no match is "unattributed". A flow with only an IP address is "no-hostname" (a
hard-coded address, or DNS that went around the resolver) and is listed separately. import_exodus() merges a
copy of the Exodus Privacy tracker list that the user downloads. This repository does not ship that list.

Privacy: counts only. No payload, no URL path or query string, no user identifier is kept. A host field is cut
to the bare host name. A DNS client address becomes a device label (caller map, else device-1, device-2, ...).
Destination addresses are kept only for no-hostname flows, because they are server addresses and the only lead.

Times: all keys are UTC. local_zone (an IANA name, through zoneinfo) adds local labels. input_zone sets the zone
of input times that carry no offset (default UTC). There are no hand-written offsets.

    rep = sdk_traffic_report(pcapdroid="conns.csv", netstats="netstats.txt", packages="package.txt",
                             local_zone="Europe/London")
    print(sdk_traffic_markdown(rep))
"""

from __future__ import annotations

import collections
import csv
import datetime
import fnmatch
import io
import ipaddress
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

MiB = 1024 * 1024
KiB = 1024
SDK_MAP_PATH = Path(__file__).resolve().parent / "data" / "sdk_map.json"
UTC = datetime.timezone.utc

DEFAULT_THRESHOLDS = {
    "sustained_up_bytes": 2 * MiB,        # an hour is "sustained upload" at or above this, when up > down
    "trickle_min_minutes": 30,            # a day with this many upload minutes is flagged as trickle
    "cover_min_upload_bytes": 256 * KiB,  # a shared-cloud upload of this size in an hour can be "covered"
    "cover_download_bytes": 50 * MiB,     # a heavy video / streaming download hour on the same device
    "dns_max_age_s": 6 * 3600,            # a DNS answer older than this does not name a counter row
    "max_flow_minutes": 1440,             # a flow longer than this counts only this many trickle minutes
}
COVER_CATEGORIES = ("video/voip", "streaming")
NO_HOST = "(no-hostname)"
UNATTRIBUTED = "(unattributed)"
NETSTATS_SDK = "(netstats: no hosts)"

# Header aliases. A key is compared after lower-casing and removing every character that is not a letter or digit.
_ALIASES = {
    "app": ("app", "appname", "application", "label"),
    "package": ("packagename", "package", "pkg", "packageid", "bundleid"),
    "uid": ("uid", "appuid"),
    "dst_ip": ("dstip", "destip", "destinationip", "daddr", "destination", "remoteip", "serverip"),
    "dst_port": ("dstport", "destport", "destinationport", "port", "remoteport"),
    "host": ("info", "host", "hostname", "sni", "servername", "domain", "dnsname", "remotehost"),
    "up": ("bytessent", "sentbytes", "bytesup", "txbytes", "upload", "uploadbytes", "bytesout", "up", "sent"),
    "down": ("bytesrcvd", "bytesreceived", "receivedbytes", "bytesdown", "rxbytes", "download", "downloadbytes",
             "bytesin", "down", "received"),
    "first": ("firstseen", "start", "starttime", "begin", "time", "timestamp", "ts", "date"),
    "last": ("lastseen", "end", "endtime", "stop"),
    "state": ("appstate", "foreground", "background", "uistate"),
    "network": ("network", "networktype", "iface", "interface", "transport"),
    "client": ("client", "clientip", "device", "source", "srcclient"),
    "answer": ("answer", "reply", "response", "resolved", "ip"),
}
_PATH_SPLIT = re.compile(r"[/?#]")
_HOST_OK = re.compile(r"^[a-z0-9_*](?:[a-z0-9_*-]*[a-z0-9_*])?(?:\.[a-z0-9_*](?:[a-z0-9_*-]*[a-z0-9_*])?)*$")


# ── small helpers ────────────────────────────────────────────────────────────

def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _columns(header: list[str]) -> dict[str, str]:
    """Map the canonical field names to the real header names. Missing fields are not in the result."""
    found: dict[str, str] = {}
    normal = {_key(h): h for h in header if h is not None}
    for field, names in _ALIASES.items():
        for n in names:
            if n in normal:
                found[field] = normal[n]
                break
    return found


def _read_text(src) -> str:
    """src is a path, or the text itself (a str that holds a line break)."""
    if src is None:
        return ""
    if isinstance(src, Path) or ("\n" not in str(src) and Path(str(src)).is_file()):
        return Path(src).read_text(encoding="utf-8-sig", errors="replace")
    return str(src)


def _int(value) -> int:
    try:
        return max(0, int(float(str(value).replace(",", "").strip())))
    except (TypeError, ValueError):
        return 0


def _zone(name: str | None):
    return ZoneInfo(name) if name else UTC


def parse_time(value, input_zone: str | None = None) -> datetime.datetime | None:
    """Return an aware UTC datetime. Accepts epoch seconds or milliseconds and ISO 8601 text. Text with no
    offset is read in input_zone (default UTC)."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        num = float(s)
    except ValueError:
        num = None
    if num is not None:
        if num > 1e14:
            num /= 1e6
        elif num > 1e11:
            num /= 1e3
        return datetime.datetime.fromtimestamp(num, tz=UTC)
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_zone(input_zone))
    return dt.astimezone(UTC)


def is_ip(value) -> bool:
    try:
        ipaddress.ip_address(str(value).strip().strip("[]"))
        return True
    except ValueError:
        return False


def clean_host(value) -> str | None:
    """Cut any URL, host:port or host/path value to the bare, lower-case host name. The scheme, user part,
    port, path, query string and fragment are removed. An IP literal is returned as the address. A value that
    is not a host name gives None."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if "://" in s:
        s = s.split("://", 1)[1]
    s = _PATH_SPLIT.split(s, 1)[0]
    if "@" in s:
        s = s.rsplit("@", 1)[1]
    if s.startswith("["):                               # [2001:db8::1]:443
        s = s[1:].split("]", 1)[0]
        return s if is_ip(s) else None
    if s.count(":") == 1:                               # host:port (one colon: not an IPv6 literal)
        s = s.split(":", 1)[0]
    s = s.strip().rstrip(".")
    if is_ip(s):
        return s
    return s if s and "." in s and _HOST_OK.match(s) else None


def _network(value) -> str | None:
    s = str(value or "").strip().lower()
    if not s:
        return None
    if any(t in s for t in ("wifi", "wi-fi", "wlan")):
        return "wifi"
    if any(t in s for t in ("mobile", "cell", "rmnet", "lte", "5g", "4g", "3g")):
        return "mobile"
    return "other"


def _state(value) -> str | None:
    s = str(value or "").strip().lower()
    if s in ("background", "bg", "default", "false", "0", "closed"):
        return "background"
    if s in ("foreground", "fg", "true", "1", "open", "visible"):
        return "foreground"
    return None


def _hour(dt: datetime.datetime) -> datetime.datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _iso(dt: datetime.datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def _spread(start, end, total: int, step_s: int) -> dict:
    """Split total bytes over the step-sized buckets that [start, end] covers, in proportion to the time in each.
    A record with no length puts all of it in the bucket of its start."""
    if total <= 0 or start is None:
        return {}
    step = datetime.timedelta(seconds=step_s)
    first = datetime.datetime.fromtimestamp(int(start.timestamp()) // step_s * step_s, tz=UTC)
    if end is None or end <= start:
        return {first: total}
    span = (end - start).total_seconds()
    out, given, cur = {}, 0, first
    while cur < end:
        nxt = cur + step
        part = (min(nxt, end) - max(cur, start)).total_seconds()
        if part > 0:
            out[cur] = int(total * part / span)
            given += out[cur]
        cur = nxt
    last = max(out)
    out[last] += total - given
    return out


# ── SDK map ──────────────────────────────────────────────────────────────────

def _index(entries: list[dict]) -> dict:
    """pattern -> entry. The first entry that names a pattern keeps it, so the caller's entries go first."""
    idx: dict[str, dict] = {}
    for e in entries:
        for d in e.get("domains", []):
            d = str(d).strip().lower().lstrip(".")
            if d and d not in idx:
                idx[d] = e
    return idx


def load_sdk_map(path: str | Path | None = None, extra_map=None, exodus: str | Path | None = None) -> dict:
    """Load the shipped map (or path). extra_map (a list of entries, a {"entries": [...]} dict, or a JSON path)
    goes first and wins on an equal pattern. exodus is the path of a downloaded Exodus tracker list."""
    base = json.loads(Path(path or SDK_MAP_PATH).read_text(encoding="utf-8"))
    entries = list(base.get("entries", []))
    stats = {"curated": len(entries), "extra": 0, "exodus": 0}
    if extra_map:
        if isinstance(extra_map, (str, Path)):
            extra_map = json.loads(Path(extra_map).read_text(encoding="utf-8"))
        extra = extra_map.get("entries", []) if isinstance(extra_map, dict) else list(extra_map)
        stats["extra"] = len(extra)
        entries = list(extra) + entries
    m = {"entries": entries, "stats": stats}
    if exodus:
        m = import_exodus(exodus, m)
    m["_index"] = _index(m["entries"])
    return m


_EXODUS_CATEGORY = {"analytics": "analytics", "advertisement": "ads", "ads": "ads", "crash reporting": "crash",
                    "identification": "attribution", "profiling": "analytics", "location": "maps"}


def _exodus_suffixes(signature: str) -> tuple[list[str], int]:
    """Turn an Exodus network_signature (a regular expression) into plain domain suffixes. A part that is not a
    plain domain after the escapes are removed is skipped and counted."""
    keep, skipped = [], 0
    for part in str(signature or "").split("|"):
        p = part.strip().strip("^$()").replace("\\.", ".").lstrip(".")
        if p and "." in p and re.fullmatch(r"[a-z0-9.-]+", p.lower()):
            keep.append(p.lower())
        elif p:
            skipped += 1
    return keep, skipped


def import_exodus(path: str | Path, sdk_map: dict | None = None) -> dict:
    """Merge a downloaded Exodus Privacy tracker list into sdk_map (the shipped map when None) at run time.

    The file is the JSON that the Exodus API endpoint GET /api/trackers returns ({"trackers": {id: {name,
    network_signature, code_signature, website, categories, ...}}}); a bare list of tracker objects is also
    read. The Exodus API documentation (doc/api.md in https://github.com/Exodus-Privacy/exodus, read
    2026-12-24) says that this endpoint needs an API key. The same repository states that the database is
    under the Open Database License (ODbL 1.0) and its contents under the Database Contents License (DbCL 1.0).
    This repository ships no copy. Curated and caller entries win on an equal suffix."""
    if sdk_map is None:
        sdk_map = load_sdk_map()
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    trackers = raw.get("trackers", raw) if isinstance(raw, dict) else raw
    items = trackers.items() if isinstance(trackers, dict) else enumerate(trackers)
    added, skipped_parts = [], 0
    for tid, t in items:
        if not isinstance(t, dict):
            continue
        suffixes, skipped = _exodus_suffixes(t.get("network_signature", ""))
        skipped_parts += skipped
        if not suffixes:
            continue
        cats = [str(c).lower() for c in t.get("categories") or []]
        category = next((_EXODUS_CATEGORY[c] for c in cats if c in _EXODUS_CATEGORY), "analytics")
        added.append({"id": f"exodus:{t.get('id', tid)}", "name": str(t.get("name", tid)),
                      "owner": str(t.get("name", tid)), "category": category, "shared": False,
                      "domains": suffixes, "source": "exodus-privacy (user copy)"})
    entries = list(sdk_map.get("entries", [])) + added
    stats = dict(sdk_map.get("stats", {}))
    stats.update({"exodus": len(added), "exodus_skipped_patterns": skipped_parts})
    return {"entries": entries, "stats": stats, "_index": _index(entries)}


def _match(host: str, pattern: str) -> bool:
    hl, pl = host.split("."), pattern.split(".")
    if len(hl) < len(pl):
        return False
    return all(fnmatch.fnmatchcase(h, p) for h, p in zip(hl[-len(pl):], pl))


def attribute_host(host: str | None, sdk_map: dict) -> dict:
    """Return the SDK fields for one host. The longest pattern (most labels, then most literal characters)
    wins. An IP-only destination is no-hostname; a host with no match is unattributed."""
    if not host or is_ip(host):
        return {"sdk": NO_HOST, "name": NO_HOST, "owner": None, "category": None, "shared": None, "matched": None}
    cache = sdk_map.setdefault("_cache", {})
    if host in cache:
        return cache[host]
    idx = sdk_map.get("_index")
    if idx is None:
        idx = sdk_map["_index"] = _index(sdk_map.get("entries", []))
    if "_globs" not in sdk_map or sdk_map.get("_globs_for") is not idx:
        sdk_map["_globs"] = [(p, e) for p, e in idx.items() if "*" in p or "?" in p]
        sdk_map["_globs_for"] = idx
    labels = host.split(".")
    candidates = [(".".join(labels[i:]), idx[".".join(labels[i:])]) for i in range(len(labels))
                  if ".".join(labels[i:]) in idx]
    candidates += [(p, e) for p, e in sdk_map["_globs"] if _match(host, p)]
    if not candidates:
        out = {"sdk": UNATTRIBUTED, "name": UNATTRIBUTED, "owner": None, "category": None, "shared": None,
               "matched": None}
    else:
        pattern, e = max(candidates, key=lambda pe: (pe[0].count(".") + 1, len(pe[0].replace("*", ""))))
        out = {"sdk": e["id"], "name": e.get("name", e["id"]), "owner": e.get("owner"),
               "category": e.get("category"), "shared": bool(e.get("shared")), "matched": pattern}
    cache[host] = out
    return out


# ── parsers ──────────────────────────────────────────────────────────────────

def _csv_rows(text: str) -> tuple[list[str], list[dict]]:
    reader = csv.DictReader(io.StringIO(text))
    return list(reader.fieldnames or []), list(reader)


def detect_format(src) -> str:
    """Return pcapdroid, flow_csv, netstats, packages, dns_log, byte_counters or unknown."""
    text = _read_text(src)
    head = text[:20000]
    if "ident=" in head and re.search(r"\bst=\d+", text):
        return "netstats"
    if re.search(r"Package \[[^\]]+\]", head) and re.search(r"\b(userId|appId)=\d+", head):
        return "packages"
    first = head.splitlines()[0] if head else ""
    keys = {_key(h) for h in next(csv.reader([first]), [])}
    if {"bytessent", "bytesrcvd"} <= keys and ("info" in keys or "dstip" in keys):
        return "pcapdroid"
    cols = _columns(list(next(csv.reader([first]), [])))
    has_bytes = "up" in cols or "down" in cols
    if has_bytes and "client" in cols and "dst_ip" in cols and not ({"app", "package", "uid"} & cols.keys()):
        return "byte_counters"
    if "client" in cols and "host" in cols and not has_bytes:
        return "dns_log"
    if has_bytes and ({"app", "package", "uid"} & cols.keys()) and ({"host", "dst_ip"} & cols.keys()):
        return "flow_csv"
    return "unknown"


def parse_flow_csv(src, device: str = "phone", input_zone: str | None = None, source: str = "pcapdroid") -> list[dict]:
    """PCAPdroid CSV, or any flow CSV that the alias table can read. One record for each row."""
    header, rows = _csv_rows(_read_text(src))
    c = _columns(header)
    out = []
    for r in rows:
        g = lambda f: r.get(c[f]) if f in c else None          # noqa: E731
        raw_host = g("host")
        host = clean_host(raw_host)
        ip = clean_host(g("dst_ip"))
        if host and is_ip(host):
            ip, host = ip or host, None
        start = parse_time(g("first"), input_zone)
        end = parse_time(g("last"), input_zone)
        pkg = (g("package") or "").strip() or None
        app = pkg or (g("app") or "").strip() or (f"uid:{g('uid')}" if g("uid") not in (None, "") else None)
        out.append({"start": start, "end": end, "device": device, "app": app, "host": host,
                    "ip": ip if ip and is_ip(ip) else None, "up": _int(g("up")), "down": _int(g("down")),
                    "network": _network(g("network")), "state": _state(g("state")), "source": source,
                    "minutes": True})
    return out


def parse_package_uids(src) -> dict[int, str]:
    """`dumpsys package` text -> {app uid: package}. Reads `Package [name] (...)` and the next userId= / appId=."""
    out: dict[int, str] = {}
    pkg = None
    for line in _read_text(src).splitlines():
        m = re.search(r"Package \[([^\]]+)\]", line)
        if m:
            pkg = m.group(1).strip()
            continue
        m = re.search(r"\b(?:userId|appId)=(\d+)", line)
        if m and pkg:
            out.setdefault(int(m.group(1)), pkg)
            pkg = None
    return out


_IDENT = re.compile(r"ident=\[(?P<ident>.*?)\]\s+uid=(?P<uid>-?\d+)\s+set=(?P<set>\w+)\s+tag=(?P<tag>0x[0-9a-fA-F]+)")
_HIST = re.compile(r"\bst=(?P<st>\d+)\s+rb=(?P<rb>\d+)\s+rp=\d+\s+tb=(?P<tb>\d+)")


def _ident_network(ident: str) -> str | None:
    m = re.search(r"type=(\w+)", ident)
    if not m:
        return None
    t = m.group(1).upper()
    return {"WIFI": "wifi", "1": "wifi", "MOBILE": "mobile", "0": "mobile"}.get(t, "other")


def parse_netstats(src, uid_map: dict[int, str] | None = None, device: str = "phone") -> list[dict]:
    """`dumpsys netstats detail` text -> one record per history bucket (tag=0x0, uid >= 0, set DEFAULT or
    FOREGROUND). set=DEFAULT is background, set=FOREGROUND is foreground. The ident text is used only for the
    network type; no subscriber or network id is kept."""
    uid_map = uid_map or {}
    out, cur, bucket_s = [], None, 3600
    in_uid_section, saw_sections = True, False
    for line in _read_text(src).splitlines():
        s = line.strip()
        sec = re.match(r"^(Dev|Xt|UID|Uid)( tag)? stats:", s)
        if sec:
            saw_sections = True
            in_uid_section = sec.group(1).lower() == "uid" and not sec.group(2)
            cur = None
            continue
        m = re.search(r"bucketDuration=(\d+)", s)
        if m:
            bucket_s = int(m.group(1))
            if bucket_s > 10**6:                         # milliseconds in some builds
                bucket_s //= 1000
        m = _IDENT.search(s)
        if m:
            uid = int(m.group("uid"))
            ok = (in_uid_section or not saw_sections) and int(m.group("tag"), 16) == 0 and uid >= 0 \
                and m.group("set").upper() in ("DEFAULT", "FOREGROUND")
            cur = None
            if ok:
                app_uid = uid % 100000
                cur = {"app": uid_map.get(uid) or uid_map.get(app_uid) or f"uid:{uid}",
                       "network": _ident_network(m.group("ident")),
                       "state": "foreground" if m.group("set").upper() == "FOREGROUND" else "background"}
            continue
        m = _HIST.search(s)
        if m and cur:
            start = parse_time(m.group("st"))
            out.append({"start": start, "end": start + datetime.timedelta(seconds=bucket_s), "device": device,
                        "app": cur["app"], "host": None, "ip": None, "up": int(m.group("tb")),
                        "down": int(m.group("rb")), "network": cur["network"], "state": cur["state"],
                        "source": "netstats", "minutes": False, "bucket_s": bucket_s})
    return out


class _Devices:
    def __init__(self, labels: dict | None):
        self.labels, self.auto = dict(labels or {}), {}

    def __call__(self, client: str) -> str:
        client = (client or "").strip()
        if client in self.labels:
            return self.labels[client]
        if client not in self.auto:
            self.auto[client] = f"device-{len(self.auto) + 1}"
        return self.auto[client]


def parse_dns_and_counters(dns_src, counter_src, device_labels: dict | None = None, input_zone: str | None = None,
                           max_age_s: int = DEFAULT_THRESHOLDS["dns_max_age_s"]) -> list[dict]:
    """Join byte counter rows to the newest DNS answer from the same client, at or before the row time and not
    older than max_age_s. A row with no such answer is no-hostname. The client address never leaves this
    function: it becomes a device label."""
    answers: dict[tuple, list] = collections.defaultdict(list)
    if dns_src is not None:
        h, rows = _csv_rows(_read_text(dns_src))
        c = _columns(h)
        for r in rows:
            ts = parse_time(r.get(c.get("first", ""), ""), input_zone)
            host = clean_host(r.get(c.get("host", ""), ""))
            ans = clean_host(r.get(c.get("answer", ""), ""))
            if ts and host and ans and is_ip(ans) and not is_ip(host):
                answers[((r.get(c.get("client", ""), "") or "").strip(), ans)].append((ts, host))
    for v in answers.values():
        v.sort()
    dev = _Devices(device_labels)
    out = []
    if counter_src is None:
        return out
    h, rows = _csv_rows(_read_text(counter_src))
    c = _columns(h)
    for r in rows:
        client = (r.get(c.get("client", ""), "") or "").strip()
        ip = clean_host(r.get(c.get("dst_ip", ""), ""))
        ts = parse_time(r.get(c.get("first", ""), ""), input_zone)
        host = None
        for ats, ahost in reversed(answers.get((client, ip), [])):
            if ts and ats <= ts and (ts - ats).total_seconds() <= max_age_s:
                host = ahost
                break
        out.append({"start": ts, "end": None, "device": dev(client), "app": None, "host": host,
                    "ip": ip if ip and is_ip(ip) else None, "up": _int(r.get(c.get("up", ""))),
                    "down": _int(r.get(c.get("down", ""))), "network": None, "state": None,
                    "source": "dns+counters", "minutes": True})
    return out


# ── report ───────────────────────────────────────────────────────────────────

def _labels(dt, tz):
    d = {"hour_utc": _iso(dt)}
    if tz is not None:
        d["hour_local"] = dt.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")
    return d


def _runs(hours: list[datetime.datetime]) -> list[tuple]:
    hours = sorted(set(hours))
    runs, start, prev = [], None, None
    for h in hours:
        if start is None:
            start = prev = h
        elif h - prev == datetime.timedelta(hours=1):
            prev = h
        else:
            runs.append((start, prev))
            start = prev = h
    if start is not None:
        runs.append((start, prev))
    return runs


def sdk_traffic_report(pcapdroid=None, netstats=None, packages=None, dns_log=None, byte_counters=None,
                       flow_csv=None, paths: list | None = None, sdk_map: dict | None = None, extra_map=None,
                       exodus=None, device: str = "phone", device_labels: dict | None = None,
                       input_zone: str | None = None, local_zone: str | None = None,
                       thresholds: dict | None = None) -> dict:
    """Build the per app x per SDK x per hour report. Each input is a path or the text. paths is a list of
    files whose format is found by detect_format(). Every value in the result is a count, a label or a UTC
    time string, so the result can go to JSON as it is."""
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    tz = ZoneInfo(local_zone) if local_zone else None
    m = sdk_map or load_sdk_map(extra_map=extra_map, exodus=exodus)
    srcs = {"pcapdroid": [pcapdroid] if pcapdroid else [], "flow_csv": [flow_csv] if flow_csv else [],
            "netstats": [netstats] if netstats else [], "packages": [packages] if packages else [],
            "dns_log": [dns_log] if dns_log else [], "byte_counters": [byte_counters] if byte_counters else []}
    skipped = []
    for p in paths or []:
        kind = detect_format(p)
        if kind == "unknown":
            skipped.append({"input": Path(str(p)).name if "\n" not in str(p) else "(text)",
                            "reason": "format not recognised (a TrackerControl CSV with undocumented columns "
                                      "is one case)"})
        else:
            srcs[kind].append(p)
    uid_map: dict[int, str] = {}
    for p in srcs["packages"]:
        uid_map.update(parse_package_uids(p))
    records = []
    for p in srcs["pcapdroid"]:
        records += parse_flow_csv(p, device, input_zone, "pcapdroid")
    for p in srcs["flow_csv"]:
        records += parse_flow_csv(p, device, input_zone, "flow_csv")
    for p in srcs["netstats"]:
        records += parse_netstats(p, uid_map, device)
    dns_list, ctr_list = srcs["dns_log"], srcs["byte_counters"]
    for i, ctr in enumerate(ctr_list):
        dsrc = dns_list[i] if i < len(dns_list) else (dns_list[0] if dns_list else None)
        records += parse_dns_and_counters(dsrc, ctr, device_labels, input_zone, th["dns_max_age_s"])
    records = [r for r in records if r["start"] is not None]
    counts = collections.Counter(r["source"] for r in records)

    hourly = collections.defaultdict(lambda: [0, 0])           # (basis, device, app, sdk, hour) -> [up, down]
    minutes = collections.defaultdict(set)                     # (device, app, sdk, day) -> {minute}
    no_host = collections.defaultdict(lambda: [0, 0, 0])       # (device, app, ip, day) -> [up, down, records]
    unattr = collections.defaultdict(lambda: [0, 0, 0])        # host -> [up, down, records]
    background = collections.defaultdict(lambda: [0, 0])       # (source, device, app, day, network) -> [up, down]
    ns_apps = collections.defaultdict(lambda: [0, 0])          # (device, app, network, state) -> [up, down]
    sdk_info = {}
    for r in records:
        basis = "netstats" if r["source"] == "netstats" else "host"
        if basis == "netstats":
            sdk = NETSTATS_SDK
            ns_apps[(r["device"], r["app"], r["network"], r["state"])][0] += r["up"]
            ns_apps[(r["device"], r["app"], r["network"], r["state"])][1] += r["down"]
        else:
            a = attribute_host(r["host"], m)
            sdk = a["sdk"]
            sdk_info.setdefault(sdk, a)
            day = r["start"].date().isoformat()
            if sdk == NO_HOST:
                v = no_host[(r["device"], r["app"], r["ip"] or "(none)", day)]
                v[0] += r["up"]; v[1] += r["down"]; v[2] += 1
            elif sdk == UNATTRIBUTED:
                v = unattr[r["host"]]
                v[0] += r["up"]; v[1] += r["down"]; v[2] += 1
        key = (basis, r["device"], r["app"], sdk)
        for h, b in _spread(r["start"], r["end"], r["up"], 3600).items():
            hourly[key + (h,)][0] += b
        for h, b in _spread(r["start"], r["end"], r["down"], 3600).items():
            hourly[key + (h,)][1] += b
        if r["state"] == "background" and r["up"] > 0:
            for h, b in _spread(r["start"], r["end"], r["up"], 86400).items():
                v = background[(r["source"], r["device"], r["app"], h.date().isoformat(), r["network"])]
                v[0] += b
            for h, b in _spread(r["start"], r["end"], r["down"], 86400).items():
                background[(r["source"], r["device"], r["app"], h.date().isoformat(), r["network"])][1] += b
        if r["minutes"] and r["up"] > 0 and basis == "host":
            first = r["start"].replace(second=0, microsecond=0)
            last = (r["end"] or r["start"]).replace(second=0, microsecond=0)
            n = min(int((last - first).total_seconds() // 60), th["max_flow_minutes"] - 1)
            for i in range(max(n, 0) + 1):
                t = first + datetime.timedelta(minutes=i)
                minutes[(r["device"], r["app"], sdk, t.date().isoformat())].add(t)

    def info(sdk):
        a = sdk_info.get(sdk, {})
        return {"sdk": sdk, "owner": a.get("owner"), "category": a.get("category"), "shared": a.get("shared")}

    sdk_hourly, sustained, by_series = [], [], collections.defaultdict(list)
    for (basis, dev_, app, sdk, h), (up, down) in sorted(hourly.items(), key=lambda kv: (str(kv[0][:4]), kv[0][4])):
        row = {"basis": basis, "device": dev_, "app": app, **info(sdk), **_labels(h, tz), "up": up, "down": down}
        sdk_hourly.append(row)
        if up >= th["sustained_up_bytes"] and up > down:
            sustained.append(row)
            by_series[(basis, dev_, app, sdk)].append(h)
    runs = []
    for (basis, dev_, app, sdk), hs in sorted(by_series.items(), key=lambda kv: str(kv[0])):
        for a, b in _runs(hs):
            n = int((b - a).total_seconds() // 3600) + 1
            up = sum(hourly[(basis, dev_, app, sdk, a + datetime.timedelta(hours=i))][0] for i in range(n))
            runs.append({"basis": basis, "device": dev_, "app": app, **info(sdk), "start_utc": _iso(a),
                         "end_utc": _iso(b + datetime.timedelta(hours=1)), "hours": n, "up": up,
                         **({"start_local": a.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")} if tz else {})})
    runs.sort(key=lambda r: (-r["hours"], -r["up"]))

    max_hour_up = collections.defaultdict(list)
    for (basis, dev_, app, sdk, h), (up, _down) in hourly.items():
        if basis == "host":
            max_hour_up[(dev_, app, sdk, h.date().isoformat())].append(up)
    trickle = []
    for (dev_, app, sdk, day), mins in sorted(minutes.items(), key=lambda kv: str(kv[0])):
        hours_here = max_hour_up.get((dev_, app, sdk, day), [0])
        trickle.append({"device": dev_, "app": app, **info(sdk), "day_utc": day, "minutes_with_upload": len(mins),
                        "hours_with_upload": len({t.replace(minute=0) for t in mins}),
                        "max_hour_up": max(hours_here),
                        "flag": len(mins) >= th["trickle_min_minutes"]})
    trickle.sort(key=lambda r: -r["minutes_with_upload"])

    daily = collections.defaultdict(lambda: [0, 0])
    shared = collections.defaultdict(lambda: collections.Counter())
    for (basis, dev_, app, sdk, h), (up, down) in hourly.items():
        d = daily[(basis, dev_, app, h.date().isoformat())]
        d[0] += up; d[1] += down
        if basis == "host":
            s = shared[(dev_, app)]
            s["up_total"] += up
            if sdk_info.get(sdk, {}).get("shared"):
                s["up_shared"] += up
                s["sdk:" + sdk] += up
            if sdk == NO_HOST:
                s["up_no_hostname"] += up
    daily_rows = [{"basis": b, "device": dv, "app": ap, "day_utc": dy, "up": u, "down": dn,
                   "up_down_ratio": round(u / dn, 3) if dn else None}
                  for (b, dv, ap, dy), (u, dn) in sorted(daily.items(), key=lambda kv: str(kv[0]))]
    shared_rows = []
    for (dv, ap), s in sorted(shared.items(), key=lambda kv: str(kv[0])):
        tot = s["up_total"]
        shared_rows.append({"device": dv, "app": ap, "up_total": tot, "up_shared": s["up_shared"],
                            "share_shared": round(s["up_shared"] / tot, 3) if tot else None,
                            "up_no_hostname": s["up_no_hostname"],
                            "by_shared_sdk": {k[4:]: v for k, v in s.items() if k.startswith("sdk:")}})

    cover = []
    stream_down = collections.Counter()
    for (basis, dev_, app, sdk, h), (up, down) in hourly.items():
        if basis == "host" and sdk_info.get(sdk, {}).get("category") in COVER_CATEGORIES:
            stream_down[(dev_, h)] += down
    for (basis, dev_, app, sdk, h), (up, down) in sorted(hourly.items(), key=lambda kv: str(kv[0])):
        if basis != "host" or not sdk_info.get(sdk, {}).get("shared"):
            continue
        heavy = stream_down.get((dev_, h), 0)
        if up >= th["cover_min_upload_bytes"] and heavy >= th["cover_download_bytes"]:
            cover.append({"device": dev_, "app": app, **info(sdk), **_labels(h, tz), "up": up,
                          "streaming_down_same_hour": heavy,
                          "note": "upload to a shared cloud in the same hour as a heavy video / streaming download "
                                  "on this device; the large download can hide it in a usage total"})

    bg_rows = [{"source": s, "device": dv, "app": ap, "day_utc": dy, "network": nw, "up": u, "down": dn}
               for (s, dv, ap, dy, nw), (u, dn) in sorted(background.items(), key=lambda kv: str(kv[0]))]
    ns_rows = [{"device": dv, "app": ap, "network": nw, "state": st, "up": u, "down": dn}
               for (dv, ap, nw, st), (u, dn) in sorted(ns_apps.items(), key=lambda kv: str(kv[0]))]
    nh_rows = [{"device": dv, "app": ap, "dest_ip": ip, "day_utc": dy, "up": u, "down": dn, "records": n}
               for (dv, ap, ip, dy), (u, dn, n) in sorted(no_host.items(), key=lambda kv: -kv[1][0])]
    un_rows = [{"host": h, "up": u, "down": dn, "records": n}
               for h, (u, dn, n) in sorted(unattr.items(), key=lambda kv: -kv[1][0])]
    notes = [
        "Encrypted content is never read. Only byte counts, times and host names are used.",
        "A shared cloud or CDN host does not prove who runs the service; such rows have shared: true.",
        "SNI can disappear with Encrypted Client Hello; those flows show as no-hostname or unattributed.",
        "netstats has no host names; its rows use the sdk label '%s'." % NETSTATS_SDK,
        "Trickle minutes from a long flow count every minute the flow was open, so they are an upper bound.",
    ]
    if any(r.get("bucket_s", 3600) > 3600 for r in records):
        notes.append("netstats buckets are longer than one hour here; bytes are spread evenly over the hours "
                     "of each bucket, so an hourly flag from netstats is an estimate.")
    if not srcs["pcapdroid"] and not srcs["flow_csv"] and not srcs["dns_log"] and not srcs["byte_counters"]:
        notes.append("No host-level input: per-SDK attribution is not available.")
    if not any(r["state"] for r in records if r["source"] != "netstats"):
        notes.append("The flow inputs carry no foreground signal; background upload comes from netstats only.")
    return {
        "generated_utc": _iso(datetime.datetime.now(tz=UTC)),
        "local_zone": local_zone,
        "thresholds": th,
        "inputs": dict(counts),
        "skipped_inputs": skipped,
        "sdk_map": {k: v for k, v in m.get("stats", {}).items()},
        "sdk_hourly": sdk_hourly,
        "sustained_upload": sustained,
        "sustained_runs": runs,
        "trickle": trickle,
        "background_upload": bg_rows,
        "daily": daily_rows,
        "shared_cloud": shared_rows,
        "no_hostname": nh_rows,
        "unattributed": un_rows,
        "cover_traffic": cover,
        "netstats_apps": ns_rows,
        "notes": notes,
    }


def _b(n) -> str:
    n = n or 0
    for unit, size in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n} B"


def _table(head: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join("" if c is None else str(c).replace("|", "/") for c in r) + " |" for r in rows]
    return out


def sdk_traffic_markdown(report: dict, top: int = 20) -> str:
    """Render the report as Markdown. Each table shows at most `top` rows."""
    th = report["thresholds"]
    L = ["# Upload report: by app, SDK and hour", "",
         f"Generated {report['generated_utc']}. Times are UTC"
         + (f", with local labels in {report['local_zone']}." if report.get("local_zone") else "."),
         f"Inputs: {', '.join(f'{k} {v}' for k, v in report['inputs'].items()) or 'none'}.", ""]
    if report["skipped_inputs"]:
        L += ["Skipped inputs:", ""] + [f"- {s['input']}: {s['reason']}" for s in report["skipped_inputs"]] + [""]
    L += [f"## Sustained upload (hour with up >= {_b(th['sustained_up_bytes'])} and up > down)", ""]
    L += _table(["basis", "device", "app", "sdk", "shared", "start (UTC)", "hours", "up"],
                [[r["basis"], r["device"], r["app"], r["sdk"], r["shared"], r["start_utc"], r["hours"], _b(r["up"])]
                 for r in report["sustained_runs"][:top]]) + [""]
    L += ["## Trickle (minutes with any upload, per day)", ""]
    L += _table(["device", "app", "sdk", "day (UTC)", "minutes", "hours", "max hour up", "flag"],
                [[r["device"], r["app"], r["sdk"], r["day_utc"], r["minutes_with_upload"], r["hours_with_upload"],
                  _b(r["max_hour_up"]), "yes" if r["flag"] else ""] for r in report["trickle"][:top]]) + [""]
    L += ["## Upload while the app was in the background", ""]
    L += _table(["source", "device", "app", "day (UTC)", "network", "up", "down"],
                [[r["source"], r["device"], r["app"], r["day_utc"], r["network"], _b(r["up"]), _b(r["down"])]
                 for r in sorted(report["background_upload"], key=lambda r: -r["up"])[:top]]) + [""]
    L += ["## Share of upload to shared clouds", ""]
    L += _table(["device", "app", "up total", "to shared", "share", "no-hostname"],
                [[r["device"], r["app"], _b(r["up_total"]), _b(r["up_shared"]), r["share_shared"],
                  _b(r["up_no_hostname"])] for r in report["shared_cloud"][:top]]) + [""]
    L += ["## No-hostname uploads (hard-coded address or DNS bypass)", ""]
    L += _table(["device", "app", "dest ip", "day (UTC)", "up", "down", "records"],
                [[r["device"], r["app"], r["dest_ip"], r["day_utc"], _b(r["up"]), _b(r["down"]), r["records"]]
                 for r in report["no_hostname"][:top]]) + [""]
    L += ["## Cover traffic", ""]
    if report["cover_traffic"]:
        L += _table(["device", "app", "sdk", "hour (UTC)", "up", "streaming down"],
                    [[r["device"], r["app"], r["sdk"], r["hour_utc"], _b(r["up"]), _b(r["streaming_down_same_hour"])]
                     for r in report["cover_traffic"][:top]]) + [""]
    else:
        L += ["No shared-cloud upload hour overlaps a heavy video / streaming download hour.", ""]
    L += ["## Daily up / down", ""]
    L += _table(["basis", "device", "app", "day (UTC)", "up", "down", "up/down"],
                [[r["basis"], r["device"], r["app"], r["day_utc"], _b(r["up"]), _b(r["down"]), r["up_down_ratio"]]
                 for r in sorted(report["daily"], key=lambda r: -r["up"])[:top]]) + [""]
    L += ["## Unattributed hosts", ""]
    L += _table(["host", "up", "down", "records"],
                [[r["host"], _b(r["up"]), _b(r["down"]), r["records"]] for r in report["unattributed"][:top]]) + [""]
    L += ["## Limits", ""] + [f"- {n}" for n in report["notes"]] + [""]
    return "\n".join(L)
