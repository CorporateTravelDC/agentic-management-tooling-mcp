"""
gig_mobility/uber_driver.py -- driver-side analyses of Uber's "Download your data" export.

2026-11-25 (operator): added beside gig_analysis.py so every export is analysed by the same code and each
report can be compared with the last (a longitudinal archive), and so a change in Uber's own formats shows up
as a changed fingerprint instead of a silently wrong number. gig_analysis.gig_normalize_export stays the trip
normaliser; these read the other driver files it does not:

  uber_format_fingerprint      every CSV in the export: rows, columns, header hash, column list (names only)
  uber_cancellation_analysis   cancelled / unfulfilled requests vs completed, by ETA, hour, day, product, offer
                               type, airport, surge, fare band and month; the driver's own cancellations listed
  uber_rerun_detection         a cancelled request followed soon after by a matching request (same product, same
                               airport flag, upfront fare within a tolerance): the same job re-offered
  uber_earnings_residual       weekly statement earnings minus the upfront fares of that week's completed trips:
                               an ESTIMATE of tips + incentives + adjustments (the export has no tip column)
  uber_online_hours            hours per earner state per month, utilisation and statement earnings per online hour
  uber_ratings_summary         distribution of ratings received (the file has no dates: nothing here is dated)
  uber_app_offer_events        daily offer received / accepted / rejected / expired counts from the app analytics
                               file, reading ONLY its time and event columns (never location or device columns)
  uber_price_spread            rider charge vs driver upfront fare on completed trips: Uber's share, per-mile price
                               spread, rider-vs-driver surge divergence, wait-tier products against uberX, and
                               Thanksgiving week against the rest (2026-11-28)

Privacy: no function returns a name, licence plate, coordinate, device id, IP address or message text. Times are
the export's local wall-clock times (America/New_York for a DC driver), labelled as local.
"""

from __future__ import annotations

import collections
import csv
import datetime
import hashlib
import io
import statistics
import zipfile
from pathlib import Path

csv.field_size_limit(1 << 30)

_DOW = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_APP_COLUMNS = ("datestr", "time", "action_type", "event_name")
_OFFER_EVENTS = {
    "received": ("marketplace_unified_offer_received", "marketplace_offer_received"),
    "accepted": ("dx_unified_offer_focus_accept_tap", "upfront_offer_accept_button",
                 "carbon_upfront_offer_view_v2_accept_button", "marketplace_offer_acknowledgesuccess"),
    "rejected": ("dx_unified_offer_focus_reject_tap", "driveroffersjobboard_offers_rejectsuccess",
                 "marketplace_offer_declinesuccess"),
    "expired": ("driveroffersjobboard_offers_expirysuccess",),
}


def _rows(path: str | Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _num(value) -> float | None:
    try:
        return float(str(value).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _ts(value) -> datetime.datetime | None:
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(str(value).strip()[:19])
    except ValueError:
        return None


def _since(value: str | None) -> datetime.datetime | None:
    return datetime.datetime.fromisoformat(value) if value else None


def _completed(row: dict) -> bool:
    return row.get("is_completed") == "true" or row.get("status") == "completed"


def _eta_band(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    m = seconds / 60
    return "<5 min" if m < 5 else "5-10 min" if m < 10 else "10-15 min" if m < 15 else "15+ min"


def _fare_band(usd: float | None) -> str:
    if not usd:
        return "no upfront fare"
    return "<$15" if usd < 15 else "$15-25" if usd < 25 else "$25-40" if usd < 40 else "$40+"


# ---------------------------------------------------------------------------
# Format fingerprint
# ---------------------------------------------------------------------------

def uber_format_fingerprint(zip_path: str | Path) -> dict:
    """Per-CSV rows, column count, SHA-256 of the header and the column names. Reads no values."""
    files = []
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(n for n in z.namelist() if n.lower().endswith(".csv")):
            with z.open(name) as f:
                reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
                header = next(reader, [])
                rows = sum(1 for _ in reader)
            files.append({
                "file": name.split("/", 1)[1] if name.startswith("Uber Data/") else name,
                "rows": rows,
                "columns": len(header),
                "header_sha256": hashlib.sha256(",".join(header).encode()).hexdigest()[:12],
                "column_names": header,
            })
    return {"file_count": len(files), "files": files}


def uber_fingerprint_diff(previous: dict, current: dict) -> dict:
    """Compare two fingerprints: files added/removed, and per file the columns added/removed."""
    p = {f["file"]: f for f in previous.get("files", [])}
    c = {f["file"]: f for f in current.get("files", [])}
    changed = []
    for name in sorted(set(p) & set(c)):
        if p[name]["header_sha256"] != c[name]["header_sha256"]:
            a, b = set(p[name]["column_names"]), set(c[name]["column_names"])
            changed.append({"file": name, "added": sorted(b - a), "removed": sorted(a - b),
                            "reordered_only": a == b})
    return {"added_files": sorted(set(c) - set(p)), "removed_files": sorted(set(p) - set(c)),
            "changed_files": changed, "unchanged": not (set(c) ^ set(p)) and not changed}


# ---------------------------------------------------------------------------
# Cancellations
# ---------------------------------------------------------------------------

def uber_cancellation_analysis(trips_csv: str | Path, since: str | None = None) -> dict:
    """
    Cancelled and unfulfilled requests against all requests, broken down by the fields the export keeps on a
    cancelled row (it keeps no distance for those). Rates are cancelled / all requests in that bucket.
    """
    start = _since(since)
    rows = [r for r in _rows(trips_csv) if _ts(r.get("request_timestamp_local"))
            and (start is None or _ts(r["request_timestamp_local"]) >= start)]
    if not rows:
        return {"error": "No requests in range."}

    def bucket(key_fn):
        tot, cx = collections.Counter(), collections.Counter()
        for r in rows:
            k = key_fn(r)
            tot[k] += 1
            if not _completed(r):
                cx[k] += 1
        return [{"key": k, "requests": tot[k], "cancelled": cx[k],
                 "rate": round(cx[k] / tot[k], 3)} for k in sorted(tot, key=lambda x: str(x))]

    ts = lambda r: _ts(r["request_timestamp_local"])
    cancelled = [r for r in rows if not _completed(r)]
    own = [r for r in cancelled if r.get("status") == "provider_canceled"]
    eta_c = [_num(r.get("eta")) / 60 for r in cancelled if _num(r.get("eta")) is not None]
    eta_k = [_num(r.get("eta")) / 60 for r in rows if _completed(r) and _num(r.get("eta")) is not None]
    return {
        "since": since,
        "requests": len(rows),
        "cancelled": len(cancelled),
        "by_status": dict(collections.Counter(r.get("status", "") for r in cancelled)),
        "rate": round(len(cancelled) / len(rows), 3),
        "median_eta_min": {"cancelled": round(statistics.median(eta_c), 1) if eta_c else None,
                           "completed": round(statistics.median(eta_k), 1) if eta_k else None},
        "cancellation_fees_usd": round(sum(_num(r.get("cancellation_fee_usd")) or 0 for r in cancelled), 2),
        "paid_cancellations": sum(1 for r in cancelled if (_num(r.get("cancellation_fee_usd")) or 0) > 0),
        "reason_codes": [{"status": k[0], "code": k[1], "count": v} for k, v in collections.Counter(
            (r.get("status", ""), r.get("driver_cancellation_reason") or "(none)") for r in cancelled).most_common()],
        "by_eta": bucket(lambda r: _eta_band(_num(r.get("eta")))),
        "by_hour": bucket(lambda r: ts(r).hour),
        "by_day": sorted(bucket(lambda r: ts(r).strftime("%A")), key=lambda b: _DOW.index(b["key"])),
        "by_product": bucket(lambda r: r.get("product_type_name") or "unknown"),
        "by_offer_type": bucket(lambda r: r.get("trip_offer_type") or "unknown"),
        "by_airport": bucket(lambda r: "airport" if r.get("is_airport_trip") == "true" else "not airport"),
        "by_surge": bucket(lambda r: "surged" if r.get("is_surged") == "true" else "not surged"),
        "by_fare_band": bucket(lambda r: _fare_band(_num(r.get("driver_upfront_fare_usd")))),
        "by_month": bucket(lambda r: ts(r).strftime("%Y-%m")),
        "driver_cancellations": [{
            "request_local": r["request_timestamp_local"][:16],
            "day": ts(r).strftime("%A"),
            "product": r.get("product_type_name"),
            "offer_type": r.get("trip_offer_type"),
            "eta_min": round(_num(r.get("eta")) / 60, 1) if _num(r.get("eta")) is not None else None,
            "upfront_fare_usd": _num(r.get("driver_upfront_fare_usd")),
            "airport": r.get("is_airport_trip") == "true",
            "surged": r.get("is_surged") == "true",
            "reason_code": r.get("driver_cancellation_reason") or None,
            "cancellation_fee_usd": _num(r.get("cancellation_fee_usd")),
        } for r in sorted(own, key=lambda r: r["request_timestamp_local"])],
    }


def uber_rerun_detection(trips_csv: str | Path, window_min: float = 30, fare_tolerance: float = 0.15,
                         since: str | None = None) -> dict:
    """
    A cancelled request followed, within window_min, by another request for the same product with the same
    airport flag and (when both carry one) an upfront fare within fare_tolerance: most likely the same job
    offered again. Requests without a fare on either side match on product, airport flag and time only, and are
    marked `fare_checked: false`. Each later request is used by at most one match.
    """
    start = _since(since)
    rows = sorted((r for r in _rows(trips_csv) if _ts(r.get("request_timestamp_local"))
                   and (start is None or _ts(r["request_timestamp_local"]) >= start)),
                  key=lambda r: r["request_timestamp_local"])
    used, matches = set(), []
    for i, c in enumerate(rows):
        if _completed(c):
            continue
        tc, fc = _ts(c["request_timestamp_local"]), _num(c.get("driver_upfront_fare_usd")) or 0
        for j in range(i + 1, len(rows)):
            n = rows[j]
            gap = (_ts(n["request_timestamp_local"]) - tc).total_seconds() / 60
            if gap > window_min:
                break
            if j in used or n.get("product_type_name") != c.get("product_type_name") \
                    or n.get("is_airport_trip") != c.get("is_airport_trip"):
                continue
            fn = _num(n.get("driver_upfront_fare_usd")) or 0
            checked = fc > 0 and fn > 0
            if checked and abs(fn - fc) / max(fn, fc) > fare_tolerance:
                continue
            used.add(j)
            matches.append({
                "cancelled_local": c["request_timestamp_local"][:16], "cancelled_status": c.get("status"),
                "next_local": n["request_timestamp_local"][:16], "gap_min": round(gap, 1),
                "next_outcome": n.get("status"), "product": c.get("product_type_name"),
                "airport": c.get("is_airport_trip") == "true",
                "fare_cancelled_usd": fc or None, "fare_next_usd": fn or None, "fare_checked": checked,
            })
            break
    by_c = collections.Counter(m["cancelled_status"] for m in matches)
    total_cx = sum(1 for r in rows if not _completed(r))
    return {
        "window_min": window_min, "fare_tolerance": fare_tolerance, "since": since,
        "cancelled_requests": total_cx, "followed_by_match": len(matches),
        "share": round(len(matches) / total_cx, 3) if total_cx else None,
        "fare_checked_matches": sum(m["fare_checked"] for m in matches),
        "by_cancelled_status": dict(by_c),
        "next_outcomes": dict(collections.Counter(m["next_outcome"] for m in matches)),
        "chains": _chains(matches),
        "matches": matches,
    }


def _chains(matches: list[dict]) -> list[dict]:
    """Link matches where a re-offer was itself cancelled and re-offered again (cancel, re-offer, cancel...)."""
    nxt = {m["cancelled_local"]: m for m in matches}
    starts = {m["cancelled_local"] for m in matches} - {m["next_local"] for m in matches}
    out = []
    for s in sorted(starts):
        chain, cur = [s], nxt.get(s)
        while cur:
            chain.append(cur["next_local"])
            cur = nxt.get(cur["next_local"])
        if len(chain) > 2:
            out.append({"requests": chain, "length": len(chain)})
    return out


# ---------------------------------------------------------------------------
# Earnings, hours, ratings
# ---------------------------------------------------------------------------

def uber_earnings_residual(trips_csv: str | Path, pay_csv: str | Path, since: str | None = None) -> dict:
    """
    Per statement week: earnings and trips from the weekly pay statement, the summed upfront fares of that week's
    completed trips, and the difference. The export has no tip column, so the difference is an ESTIMATE of tips,
    incentives and adjustments together, never tips alone. Weeks start Monday, local time.
    """
    start = _since(since)
    fares = collections.defaultdict(float)
    for r in _rows(trips_csv):
        t = _ts(r.get("request_timestamp_local"))
        if t and _completed(r):
            monday = (t - datetime.timedelta(days=t.weekday())).date().isoformat()
            fares[monday] += _num(r.get("driver_upfront_fare_usd")) or 0
    weeks = collections.defaultdict(lambda: {"earnings": 0.0, "trips": 0})
    for r in _rows(pay_csv):
        w = str(r.get("week", ""))[:10]
        weeks[w]["earnings"] += _num(r.get("total_earnings")) or 0
        weeks[w]["trips"] += int(_num(r.get("total_number_trips")) or 0)
    out = []
    for w in sorted(weeks):
        if start and datetime.datetime.fromisoformat(w) < start - datetime.timedelta(days=6):
            continue
        e, f = weeks[w]["earnings"], fares.get(w, 0.0)
        out.append({"week": w, "statement_earnings": round(e, 2), "trips": weeks[w]["trips"],
                    "upfront_fares": round(f, 2), "residual_estimate": round(e - f, 2),
                    "residual_share": round((e - f) / e, 3) if e else None})
    te = sum(x["statement_earnings"] for x in out); tf = sum(x["upfront_fares"] for x in out)
    return {"since": since, "weeks": out, "statement_earnings": round(te, 2), "upfront_fares": round(tf, 2),
            "residual_estimate": round(te - tf, 2), "residual_share": round((te - tf) / te, 3) if te else None,
            "note": "residual = tips + incentives + adjustments, estimated; the export has no tip column"}


def uber_online_hours(online_csv: str | Path, pay_csv: str | Path | None = None, since: str | None = None) -> dict:
    """Hours per earner state per month (local), utilisation (on-trip / online) and earnings per online hour."""
    start = _since(since)
    hrs = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in _rows(online_csv):
        t = _ts(r.get("begin_timestamp_local"))
        if t and (start is None or t >= start):
            hrs[t.strftime("%Y-%m")][r.get("earner_state", "")] += (_num(r.get("duration_ms")) or 0) / 3.6e6
    pay = collections.defaultdict(float)
    if pay_csv:
        for r in _rows(pay_csv):
            w = str(r.get("week", ""))[:10]
            if w and (start is None or datetime.datetime.fromisoformat(w) >= start - datetime.timedelta(days=6)):
                pay[w[:7]] += _num(r.get("total_earnings")) or 0
    months = []
    for m in sorted(hrs):
        h = hrs[m]
        online = h["open"] + h["enroute"] + h["ontrip"]
        months.append({"month": m, "online_h": round(online, 1), "ontrip_h": round(h["ontrip"], 1),
                       "enroute_h": round(h["enroute"], 1), "open_h": round(h["open"], 1),
                       "utilisation": round(h["ontrip"] / online, 3) if online else None,
                       "earnings": round(pay[m], 2) if pay_csv else None,
                       "earnings_per_online_h": round(pay[m] / online, 2) if pay_csv and online else None})
    return {"since": since, "months": months,
            "note": "online = open + enroute + ontrip; statement weeks counted in the month they start"}


def uber_ratings_summary(ratings_csv: str | Path) -> dict:
    """Ratings received: counts per star and mean. The export gives no date or trip per rating."""
    vals = [int(v) for v in (r.get("five_star_rating") for r in _rows(ratings_csv)) if str(v).strip().isdigit()]
    if not vals:
        return {"error": "No ratings."}
    c = collections.Counter(vals)
    return {"ratings": len(vals), "mean": round(sum(vals) / len(vals), 3),
            "distribution": {str(k): c.get(k, 0) for k in range(5, 0, -1)},
            "below_five": len(vals) - c.get(5, 0), "dated": False,
            "note": "the ratings file has one column (the star value); no date or trip, so no trend can be dated"}


def uber_app_offer_events(analytics_csv: str | Path) -> dict:
    """
    Daily counts of offers received / accepted / rejected / expired, plus rating-screen events, from the app
    analytics file. Only the time and event columns are read; location, device and network columns never are.
    """
    names = {e: k for k, evs in _OFFER_EVENTS.items() for e in evs}
    days = collections.defaultdict(collections.Counter)
    rating_events = collections.Counter()
    with open(analytics_csv, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, [])
        idx = {c: header.index(c) for c in _APP_COLUMNS if c in header}
        if "event_name" not in idx or "datestr" not in idx:
            return {"error": "analytics file has no datestr/event_name column (format changed?)",
                    "columns": len(header)}
        for row in reader:
            ev, day = row[idx["event_name"]], row[idx["datestr"]]
            if ev in names:
                days[day][names[ev]] += 1
            elif ev.startswith(("rating_", "post_ratings_")):
                rating_events[ev] += 1
    per_day = [{"date": d, **{k: days[d].get(k, 0) for k in _OFFER_EVENTS}} for d in sorted(days)]
    tot = {k: sum(x[k] for x in per_day) for k in _OFFER_EVENTS}
    return {"first_day": per_day[0]["date"] if per_day else None, "last_day": per_day[-1]["date"] if per_day else None,
            "totals": tot, "per_day": per_day, "rating_events": dict(rating_events),
            "note": "event counts only; an offer may raise more than one event, so totals are not distinct offers"}


# ---------------------------------------------------------------------------
# Census: every file, every column (the SWIM-feed census, for an Uber export)
# ---------------------------------------------------------------------------
# 2026-11-25 (operator): "a census-style run of everything in the Uber file". One pass over every CSV: fill rate,
# distinct count, type, range and (for safe low-cardinality columns) the value counts. Card columns are
# MASKED: only filled / distinct / type are reported, never a value. Free-text columns (message bodies) are never
# returned either: only their length and how many rows mention each topic, per month.

import re as _re

# 2026-11-25 (operator): the only values never reported are card data -- the card number and its BIN (the BIN is
# the number's first six digits). Card type, brand, bank and dates stay, for payment-method analysis.
_SENSITIVE = _re.compile(r"(^|[._ ])(card_number|card_bin|card_num|card_exp\w*|cvv|cvc)$", _re.I)
# 2026-12-12: + transcript columns (call_transcripts-0.csv, first seen in the 2026-12-12 export: transcript_detail is
# what was said on a support call, so it is free text: length and topic counts only, never the words).
_TEXT = _re.compile(r"(^|[._ ])(?<!pronoun_)(content|message|subject|body|description|transcript\w*)$", _re.I)
_TOPICS = {
    "tip": r"\btip(s|ped)?\b", "rating": r"\brat(ing|ed)\b|\bstars?\b", "cancel": r"\bcancel",
    "fare_adjustment": r"\badjust|\brefund|\boverpa|\bfare review", "account_status": r"deactivat|suspend|waitlist|reactivat",
    "incentive": r"\bquest\b|\bbonus|\bincentive|\bpromotion|\bsurge|\bboost", "airport": r"\bairport|\bqueue|\bdca\b|\biad\b|\bbwi\b",
    "card": r"\bcard\b|\bdebit\b|\bcredit\b|\bvisa\b|\bmastercard\b|\bamex\b|\bbank\b",
    "safety": r"\bsafety|\bincident|\baccident|\bcollision", "documents": r"\binsurance|\binspection|\bregistration|\bdocument|\bbackground check",
    "pay": r"\bpay(ment|out)?\b|\bcash ?out|\bearning|\binstant pay",
}
_TOPIC_RX = {k: _re.compile(v, _re.I) for k, v in _TOPICS.items()}
_MONEY = _re.compile(r"\$\s?(\d{1,4}(?:\.\d{2})?)")
_DISTINCT_CAP = 50_000


def _kind(v: str) -> str:
    s = v.strip()
    if s.lower() in ("true", "false"):
        return "bool"
    if _re.fullmatch(r"-?\d+", s):
        return "int"
    if _re.fullmatch(r"-?\d*\.\d+(e-?\d+)?", s, _re.I):
        return "float"
    if _re.match(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2})?", s):
        return "timestamp"
    return "text"


def uber_export_census(zip_path: str | Path, enum_max: int = 30) -> dict:
    """Census of every CSV in the export. Returns per file: rows, date span, and per column: filled, fill_rate,
    distinct, kind, masked/free_text flags, min/max (non-masked), value counts (safe columns with <= enum_max
    distinct values), and for free text: length stats plus topic counts per month (and, for 'tip' rows, the summed
    dollar amounts mentioned, per month). No masked or free-text value is ever returned."""
    files = []
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(n for n in z.namelist() if n.lower().endswith(".csv")):
            with z.open(name) as f:
                reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
                header = next(reader, [])
                stats = [{"filled": 0, "values": collections.Counter(), "capped": False, "kinds": collections.Counter(),
                          "lens": []} for _ in header]
                text_cols = [i for i, c in enumerate(header) if _TEXT.search(c)]
                ts_col = next((i for i, c in enumerate(header) if "timestamp" in c.lower() or c.lower() in ("date", "datestr", "week", "date created")), None)
                if ts_col is None:   # 2026-12-12: start_time (call transcripts), Event_Time_UTC (rider analytics); fallback only
                    ts_col = next((i for i, c in enumerate(header) if c.lower() in ("start_time", "event_time_utc")), None)
                topics = collections.defaultdict(collections.Counter)
                tip_usd = collections.defaultdict(float)
                rows = 0
                for row in reader:
                    rows += 1
                    month = (row[ts_col][:7] if ts_col is not None and ts_col < len(row) else "") or "unknown"
                    for i, v in enumerate(row[:len(header)]):
                        if v == "":
                            continue
                        st = stats[i]
                        st["filled"] += 1
                        if len(st["kinds"]) < 6 or st["filled"] % 50 == 0:
                            st["kinds"][_kind(v)] += 1
                        if i in text_cols:
                            st["lens"].append(len(v))
                            hit = [k for k, rx in _TOPIC_RX.items() if rx.search(v)]
                            for k in hit:
                                topics[month][k] += 1
                            if "tip" in hit:
                                tip_usd[month] += sum(float(m) for m in _MONEY.findall(v))
                        elif not st["capped"]:
                            st["values"][v] += 1
                            if len(st["values"]) > _DISTINCT_CAP:
                                st["capped"] = True
            cols = []
            for i, c in enumerate(header):
                st = stats[i]
                masked, text = bool(_SENSITIVE.search(c)), i in text_cols
                kind = st["kinds"].most_common(1)[0][0] if st["kinds"] else "empty"
                col = {"column": c, "filled": st["filled"], "fill_rate": round(st["filled"] / rows, 3) if rows else 0,
                       "distinct": None if text else (f">{_DISTINCT_CAP}" if st["capped"] else len(st["values"])),
                       "kind": kind, "masked": masked, "free_text": text}
                if text and st["lens"]:
                    col["length"] = {"median": statistics.median(st["lens"]), "max": max(st["lens"])}
                elif not masked and st["values"] and not st["capped"]:
                    keys = list(st["values"])
                    if kind in ("int", "float"):
                        nums = [float(k) for k in keys if _re.fullmatch(r"-?\d*\.?\d+(e-?\d+)?", k, _re.I)]
                        if nums:
                            col["min"], col["max"] = min(nums), max(nums)
                    elif kind == "timestamp" and "dob" not in c.lower():
                        col["min"], col["max"] = min(keys), max(keys)
                    if len(keys) <= enum_max:
                        col["values"] = dict(st["values"].most_common())
                cols.append(col)
            span = None
            if ts_col is not None:
                tc = next(x for x in cols if x["column"] == header[ts_col])
                span = [tc.get("min"), tc.get("max")]
            entry = {"file": name.split("/", 1)[1] if name.startswith("Uber Data/") else name, "rows": rows,
                     "columns": len(header), "date_column": header[ts_col] if ts_col is not None else None,
                     "date_span": span, "column_census": cols}
            if text_cols:
                entry["topics_by_month"] = {m: dict(v) for m, v in sorted(topics.items())}
                entry["tip_usd_mentioned_by_month"] = {m: round(v, 2) for m, v in sorted(tip_usd.items())}
            files.append(entry)
    return {"file_count": len(files), "files": files,
            "note": "masked columns: filled/distinct/kind only; free text: length and topic counts only"}


# ---------------------------------------------------------------------------
# Signals found by the 2026-11-25 census
# ---------------------------------------------------------------------------

def uber_redispatch_signals(trips_csv: str | Path) -> dict:
    """
    Completed trips that still carry a driver_cancellation_reason code. Uber does not document the codes; a code on
    a COMPLETED trip most likely means the job was cancelled by an earlier driver and re-dispatched (an inference,
    labelled as such). Compared with all completed trips by pickup ETA, airport share and month.
    """
    rows = [r for r in _rows(trips_csv) if _completed(r) and _ts(r.get("request_timestamp_local"))]
    coded = [r for r in rows if r.get("driver_cancellation_reason")]
    eta = lambda rs: round(statistics.median(_num(r["eta"]) / 60 for r in rs if _num(r.get("eta")) is not None), 1) if rs else None
    month = collections.Counter(r["request_timestamp_local"][:7] for r in coded)
    total = collections.Counter(r["request_timestamp_local"][:7] for r in rows)
    return {"completed": len(rows), "with_reason_code": len(coded),
            "codes": [{"code": k, "count": v} for k, v in collections.Counter(r["driver_cancellation_reason"] for r in coded).most_common()],
            "median_eta_min": {"with_code": eta(coded), "all_completed": eta(rows)},
            "airport_share": {"with_code": round(sum(r.get("is_airport_trip") == "true" for r in coded) / len(coded), 3) if coded else None,
                              "all_completed": round(sum(r.get("is_airport_trip") == "true" for r in rows) / len(rows), 3) if rows else None},
            "by_month": [{"month": m, "with_code": month.get(m, 0), "completed": total[m]} for m in sorted(total)],
            "note": "codes are undocumented; 're-dispatched after another driver cancelled' is an inference"}


def uber_upfront_fare_honoring(trips_csv: str | Path) -> dict:
    """Completed trips per month whose upfront fare was not honoured (ufp_type = ufp_not_honored)."""
    rows = [r for r in _rows(trips_csv) if _completed(r) and _ts(r.get("request_timestamp_local"))]
    m = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        k = r["request_timestamp_local"][:7]
        m[k][0] += 1
        m[k][1] += r.get("ufp_type") == "ufp_not_honored"
    nh = sorted(r["request_timestamp_local"][:10] for r in rows if r.get("ufp_type") == "ufp_not_honored")
    return {"completed": len(rows), "not_honored": len(nh), "first": nh[0] if nh else None, "last": nh[-1] if nh else None,
            "by_month": [{"month": k, "not_honored": v[1], "completed": v[0], "rate": round(v[1] / v[0], 3) if v[0] else None}
                         for k, v in sorted(m.items())]}


def uber_message_metrics(zip_path: str | Path) -> dict:
    """
    From Uber's messages to the driver (communications_from_uber): tip notices per day (count and the dollar amounts
    they mention; the same day + amount seen in more than one medium is counted once) and rating values quoted per
    day. Returns numbers and dates only, never message text.
    """
    name = next((n for n in zipfile.ZipFile(zip_path).namelist() if n.endswith("communications_from_uber-0.csv")), None)
    if not name:
        return {"error": "no communications_from_uber file (format changed?)"}
    with zipfile.ZipFile(zip_path) as z:
        rows = list(csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline="")))
    tip_rx, rat_rx = _TOPIC_RX["tip"], _TOPIC_RX["rating"]
    seen, tips = set(), collections.defaultdict(lambda: {"notices": 0, "usd": 0.0})
    ratings = collections.defaultdict(set)
    for r in rows:
        text, day = r.get("content", ""), str(r.get("event_timestamp", ""))[:10]
        if tip_rx.search(text):
            amounts = tuple(sorted(_MONEY.findall(text)))
            if (day, amounts) in seen and amounts:
                continue
            seen.add((day, amounts))
            tips[day]["notices"] += 1
            tips[day]["usd"] = round(tips[day]["usd"] + sum(float(a) for a in amounts), 2)
        if rat_rx.search(text):
            for v in _re.findall(r"\b([1-5]\.\d{1,2})\b", text):
                ratings[day].add(v)
    days = sorted(str(r.get("event_timestamp", ""))[:10] for r in rows if r.get("event_timestamp"))
    return {"first_day": days[0] if days else None, "last_day": days[-1] if days else None, "messages": len(rows),
            "tips_by_day": [{"date": d, **v} for d, v in sorted(tips.items())],
            "tip_usd_total": round(sum(v["usd"] for v in tips.values()), 2),
            "rating_values_by_day": [{"date": d, "values": sorted(v)} for d, v in sorted(ratings.items())],
            "note": "tip amounts are those the notices state; the window is only what the export's message file covers"}


# ---------------------------------------------------------------------------
# Rider charge vs driver fare (2026-11-28)
# ---------------------------------------------------------------------------

_WAIT_TIERS = ("Wait More & Save More", "UberX Saver")
_X_TIERS = ("uberX", "UberX Priority")


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))], 2)


def _thanksgiving_week(d: datetime.datetime) -> bool:
    """Wednesday before US Thanksgiving through the Sunday after (Black Friday weekend)."""
    nov1 = datetime.date(d.year, 11, 1)
    tg = nov1 + datetime.timedelta(days=(3 - nov1.weekday()) % 7 + 21)
    return tg - datetime.timedelta(days=1) <= d.date() <= tg + datetime.timedelta(days=3)


def uber_price_spread(trips_csv: str | Path, since: str | None = None, divergence_tol: float = 0.05) -> dict:
    """
    Completed trips with both a rider charge (original_fare_usd) and a driver upfront fare. Per group: trips, rider
    and driver totals, Uber's share of the rider charge (1 - driver/rider, from the totals) and its per-trip median,
    rider and driver $/mile. Surge divergence: trips whose rider surge_multiplier and driver_surge_multiplier differ
    by more than divergence_tol. The rider charge includes booking fee, tolls and taxes the driver fare may not, so
    "Uber's share" is an upper bound on the platform take, not the take itself.
    """
    lo = _since(since)
    trips = []
    for r in _rows(trips_csv):
        t = _ts(r.get("request_timestamp_local"))
        rider, driver = _num(r.get("original_fare_usd")), _num(r.get("driver_upfront_fare_usd"))
        if not (_completed(r) and t and rider and driver and rider > 0) or (lo and t < lo):
            continue
        miles = _num(r.get("trip_distance_miles"))
        trips.append({"t": t, "product": r.get("product_type_name") or "unknown", "rider": rider, "driver": driver,
                      "miles": miles if miles and miles > 0.2 else None, "surged": r.get("is_surged") == "true",
                      "rs": _num(r.get("surge_multiplier")), "ds": _num(r.get("driver_surge_multiplier"))})

    def summary(ts: list[dict]) -> dict:
        rider, driver = sum(x["rider"] for x in ts), sum(x["driver"] for x in ts)
        rpm = [x["rider"] / x["miles"] for x in ts if x["miles"]]
        dpm = [x["driver"] / x["miles"] for x in ts if x["miles"]]
        return {"trips": len(ts), "rider_usd": round(rider, 2), "driver_usd": round(driver, 2),
                "uber_share": round(1 - driver / rider, 3) if rider else None,
                "uber_share_median": round(statistics.median(1 - x["driver"] / x["rider"] for x in ts), 3) if ts else None,
                "rider_per_mile": {"p10": _pct(rpm, .1), "p50": _pct(rpm, .5), "p90": _pct(rpm, .9)},
                "driver_per_mile": {"p10": _pct(dpm, .1), "p50": _pct(dpm, .5), "p90": _pct(dpm, .9)}}

    def by(key) -> list[dict]:
        g = collections.defaultdict(list)
        for x in trips:
            g[key(x)].append(x)
        return [{"key": k, **summary(v)} for k, v in sorted(g.items())]

    div = [x for x in trips if x["rs"] is not None and x["ds"] is not None and abs(x["rs"] - x["ds"]) > divergence_tol]
    x_rider = statistics.median([x["rider"] / x["miles"] for x in trips if x["product"] == "uberX" and x["miles"]] or [0]) or None
    x_driver = statistics.median([x["driver"] / x["miles"] for x in trips if x["product"] == "uberX" and x["miles"]] or [0]) or None
    tiers = []
    for p in _WAIT_TIERS + _X_TIERS:
        ts = [x for x in trips if x["product"] == p and x["miles"]]
        if not ts:
            continue
        rpm = statistics.median(x["rider"] / x["miles"] for x in ts)
        dpm = statistics.median(x["driver"] / x["miles"] for x in ts)
        tiers.append({"product": p, "trips": len(ts), "rider_per_mile_p50": round(rpm, 2), "driver_per_mile_p50": round(dpm, 2),
                      "rider_vs_uberx": round(rpm / x_rider, 3) if x_rider else None,
                      "driver_vs_uberx": round(dpm / x_driver, 3) if x_driver else None})
    return {"since": since, **summary(trips),
            "by_product": by(lambda x: x["product"]),
            "by_month": by(lambda x: x["t"].strftime("%Y-%m")),
            "by_surge": by(lambda x: "surged" if x["surged"] else "not surged"),
            "by_holiday": by(lambda x: "thanksgiving week" if _thanksgiving_week(x["t"]) else "other"),
            "wait_tiers_vs_uberx": tiers,
            "surge_divergence": {"tolerance": divergence_tol, "trips": len(div),
                                 "rider_higher": sum(x["rs"] > x["ds"] for x in div),
                                 "driver_higher": sum(x["ds"] > x["rs"] for x in div),
                                 "by_product": dict(collections.Counter(x["product"] for x in div).most_common()),
                                 "median_rider_minus_driver": round(statistics.median(x["rs"] - x["ds"] for x in div), 2) if div else None},
            "note": "rider charge includes booking fee, tolls and taxes; uber_share is an upper bound on the platform take"}
# Calls and watched files (operator 2026-12-12)
# ---------------------------------------------------------------------------
# The 2026-12-12 export carried a new file, Account and Profile/call_transcripts-0.csv: one row per utterance of a
# support call (conversation_id, start_time, participant_type, transcript_detail). Operator: "track if that call
# transcripts climbs as it is likely the calls and or record my ride". These two functions count it, and follow
# every recording-like or newly appeared file across exports. Counts and dates only; never a word of a transcript.

_CALLS_FILE = "call_transcripts"
_WATCH_RX = _re.compile(r"transcript|record|audio|video|voice|call|recording", _re.I)


def uber_call_transcripts(zip_path: str | Path) -> dict:
    """Count the export's call transcripts: rows (utterances), distinct conversations, by participant type, by month
    of start_time, first/last start_time, and transcript length (characters). Every file whose name contains
    call_transcripts is read. Never returns transcript text or a conversation id."""
    rows = 0
    convs: dict = {}
    by_party = collections.Counter()
    by_month = collections.Counter()
    conv_month: dict = {}
    chars = 0
    times: list = []
    files = []
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(n for n in z.namelist() if _CALLS_FILE in n.lower() and n.lower().endswith(".csv")):
            files.append(name.split("/", 1)[1] if name.startswith("Uber Data/") else name)
            with z.open(name) as f:
                for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline="")):
                    rows += 1
                    cid = r.get("conversation_id") or f"row{rows}"
                    convs[cid] = convs.get(cid, 0) + 1
                    by_party[(r.get("participant_type") or "unknown").strip().lower()] += 1
                    t = (r.get("start_time") or "").strip()
                    if t:
                        times.append(t)
                        by_month[t[:7]] += 1
                        conv_month.setdefault(cid, t[:7])
                    chars += len(r.get("transcript_detail") or "")
    per_conv = sorted(convs.values())
    return {"files": files, "present": bool(files), "utterances": rows, "conversations": len(convs),
            "utterances_per_conversation": ({"median": statistics.median(per_conv), "max": per_conv[-1]} if per_conv else None),
            "by_participant": dict(by_party.most_common()),
            "utterances_by_month": dict(sorted(by_month.items())),
            "conversations_by_month": dict(sorted(collections.Counter(conv_month.values()).items())),
            "first": min(times) if times else None, "last": max(times) if times else None,
            "transcript_chars": chars,
            "note": "counts only; start_time carries no zone label in the export"}


def uber_watch_timeline(entries: list[dict]) -> dict:
    """Follow files across exports. `entries`: oldest first, each {"export": date, "fingerprint": <uber_format_fingerprint>}.
    Watched: every file whose name looks like a recording (transcript, record, audio, video, voice, call) and every
    file absent from the first export. Per watched file: rows per export (None = not in that export), the export it
    first appeared in, and `climbing` (its latest row count is above the previous export that had it)."""
    names: set = set()
    per: list = []
    for e in entries:
        rows = {f["file"]: f["rows"] for f in (e.get("fingerprint") or {}).get("files", [])}
        per.append((e["export"], rows))
        names |= set(rows)
    first = per[0][1] if per else {}
    watched = sorted(n for n in names if _WATCH_RX.search(n.rsplit("/", 1)[-1]) or n not in first)
    out = []
    for n in watched:
        series = [{"export": ex, "rows": rows.get(n)} for ex, rows in per]
        present = [s for s in series if s["rows"] is not None]
        climbing = len(present) >= 2 and present[-1]["rows"] > present[-2]["rows"]
        out.append({"file": n, "series": series, "first_seen": present[0]["export"] if present else None,
                    "recording_like": bool(_WATCH_RX.search(n.rsplit("/", 1)[-1])), "climbing": climbing,
                    "new_in_latest": bool(per) and per[-1][1].get(n) is not None and all(r.get(n) is None for _, r in per[:-1])})
    return {"exports": [ex for ex, _ in per], "watched": out,
            "all_files": {n: [rows.get(n) for _, rows in per] for n in sorted(names)}}


# ---------------------------------------------------------------------------
# Backtest: new data or moved data? App versions by day (operator 2026-12-12)
# ---------------------------------------------------------------------------
# Operator: "correlate a way to backtest data that's either being added or just being moved around (to make it harder
# to actually correlate)" and "when that also happens to be with major version changes". Two exports are compared
# row by row on the columns they share (hashed, never returned), month by month over the window both cover, so a
# format change can be told apart from a change in the data itself:
#   - rows kept / dropped / added per month: history rewritten or trimmed, not only extended;
#   - each added column's fill rate by month: filled back through old months = a backfill (data Uber already held,
#     newly exported); filled only recently = newly collected;
#   - a removed and an added column in the same file, read on the same rows: if one maps to the other value for
#     value, it is a relabel (moved), not new data;
#   - a file that appeared or disappeared: its columns' distinct values (hashed) are looked for in every column of
#     the other export: a high overlap means the data moved between files.
# Every output is a count, a ratio, a month or a column/file name. No value leaves this function.

def _date_col(header: list) -> int | None:
    i = next((i for i, c in enumerate(header) if "timestamp" in c.lower() or c.lower() in ("date", "datestr", "week", "date created")), None)
    if i is None:
        i = next((i for i, c in enumerate(header) if c.lower() in ("start_time", "event_time_utc", "time")), None)
    return i


def _h(parts) -> bytes:
    return hashlib.sha256("\x1f".join(parts).encode()).digest()[:12]


def _read_csvs(zip_path) -> dict:
    out = {}
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(n for n in z.namelist() if n.lower().endswith(".csv")):
            key = name.split("/", 1)[1] if name.startswith("Uber Data/") else name
            out[key] = name
    return out


def _iter_rows(zip_path, name):
    with zipfile.ZipFile(zip_path) as z, z.open(name) as f:
        reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
        header = next(reader, [])
        yield header
        for row in reader:
            yield row


def _value_sets(zip_path, name, min_distinct=5, cap=200_000) -> dict:
    rows = _iter_rows(zip_path, name)
    header = next(rows)
    sets = [set() for _ in header]
    for row in rows:
        for i, v in enumerate(row[:len(header)]):
            if v != "" and len(sets[i]) < cap:
                sets[i].add(_h([v]))
    return {c: s for c, s in zip(header, sets) if len(s) >= min_distinct and not _SENSITIVE.search(c)}


def uber_backtest(zip_old: str | Path, zip_new: str | Path, skip_rows_over: int = 400_000) -> dict:
    """Compare two exports' contents (see the block comment above). Files with more than skip_rows_over rows are
    compared by counts and fill only, not row hashes."""
    old, new = _read_csvs(zip_old), _read_csvs(zip_new)
    files = []
    for key in sorted(set(old) & set(new)):
        ro, rn = _iter_rows(zip_old, old[key]), _iter_rows(zip_new, new[key])
        ho, hn = next(ro), next(rn)
        shared = [c for c in ho if c in hn]
        io_, in_ = [ho.index(c) for c in shared], [hn.index(c) for c in shared]
        do, dn = _date_col(ho), _date_col(hn)
        added = [c for c in hn if c not in ho]
        removed = [c for c in ho if c not in hn]
        add_idx = {c: hn.index(c) for c in added}
        rem_idx = {c: ho.index(c) for c in removed}
        mo, mn = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)   # multisets: repeated rows count
        co, cn = collections.Counter(), collections.Counter()
        fill = {c: collections.Counter() for c in added}
        rem_by_key: dict = {}
        pairs: dict = {}
        n_old = n_new = 0
        for row in ro:
            n_old += 1
            m = (row[do][:7] if do is not None and do < len(row) else "") or "undated"
            co[m] += 1
            k = _h([row[i] if i < len(row) else "" for i in io_])
            if n_old <= skip_rows_over:
                mo[m][k] += 1
            if removed and len(rem_by_key) < skip_rows_over:
                rem_by_key[k] = tuple(row[rem_idx[c]] if rem_idx[c] < len(row) else "" for c in removed)
        for row in rn:
            n_new += 1
            m = (row[dn][:7] if dn is not None and dn < len(row) else "") or "undated"
            cn[m] += 1
            k = _h([row[i] if i < len(row) else "" for i in in_])
            if n_new <= skip_rows_over:
                mn[m][k] += 1
            for c, i in add_idx.items():
                if i < len(row) and row[i] != "":
                    fill[c][m] += 1
            if removed and added and k in rem_by_key:
                ov = rem_by_key[k]
                for ri, rc in enumerate(removed):
                    for ac, ai in add_idx.items():
                        nv = row[ai] if ai < len(row) else ""
                        if ov[ri] and nv:
                            pairs.setdefault((rc, ac), collections.defaultdict(set))[_h([ov[ri]])].add(_h([nv]))
        both = sorted(set(co) & set(cn))
        hashed = n_old <= skip_rows_over and n_new <= skip_rows_over
        months = []
        for m in both:
            e = {"month": m, "old_rows": co[m], "new_rows": cn[m]}
            if hashed:
                e.update(kept=sum((mo[m] & mn[m]).values()), dropped=sum((mo[m] - mn[m]).values()), added=sum((mn[m] - mo[m]).values()))
            months.append(e)
        relabel = []
        for (rc, ac), mp in pairs.items():
            one = sum(1 for v in mp.values() if len(v) == 1)
            relabel.append({"removed": rc, "added": ac, "matched_values": len(mp),
                            "one_to_one_share": round(one / len(mp), 3) if mp else None})
        kept_total = sum(e.get("kept", 0) for e in months)
        old_total = sum(e["old_rows"] for e in months)
        files.append({
            "file": key, "old_rows": n_old, "new_rows": n_new, "shared_columns": len(shared),
            "added_columns": added, "removed_columns": removed, "overlap_months": len(both),
            "row_hashes_compared": hashed,
            "overlap_kept_share": round(kept_total / old_total, 3) if hashed and old_total else None,
            "months": months,
            "added_column_fill_by_month": {c: {m: round(fill[c][m] / cn[m], 3) for m in sorted(cn) if cn[m]} for c in added},
            "relabel_tests": relabel,
        })
    moved = []
    for direction, src_zip, src, dst_zip, dst in (("appeared", zip_new, set(new) - set(old), zip_old, old),
                                                  ("disappeared", zip_old, set(old) - set(new), zip_new, new)):
        if not src:
            continue
        other = {k: _value_sets(dst_zip, dst[k]) for k in dst}
        for key in sorted(src):
            mine = _value_sets(src_zip, (new if direction == "appeared" else old)[key])
            best = []
            for c, s in mine.items():
                hit = max(((len(s & t) / len(s), ok, oc) for ok, cols in other.items() for oc, t in cols.items()),
                          default=(0, None, None))
                if hit[0] > 0:
                    best.append({"column": c, "found_in": f"{hit[1]} :: {hit[2]}", "share_of_values": round(hit[0], 3)})
            moved.append({"file": key, "direction": direction, "columns_checked": len(mine),
                          "matches": sorted(best, key=lambda b: -b["share_of_values"])})
    return {"files": files, "file_moves": moved,
            "note": "hashes compared in memory and discarded; counts, ratios and names only"}


def uber_app_versions(zip_path: str | Path) -> dict:
    """From the app-analytics files: each app / OS / Play-services version with its first and last day and event
    count, and the days a new app version first appeared. Event and version columns only."""
    out = {}
    with zipfile.ZipFile(zip_path) as z:
        for name in sorted(n for n in z.namelist() if "app_analytics" in n and n.endswith(".csv")):
            with z.open(name) as f:
                rd = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))
                cols = rd.fieldnames or []
                tcol = next((c for c in cols if c.lower() in ("time", "event_time_utc")), None)
                vcols = [c for c in cols if c.lower().endswith(("app.version", "device.os_version", "google_play_services_version"))]
                seen = {c: {} for c in vcols}
                acol = next((c for c in vcols if c.lower().endswith("app.version")), None)
                stamps = []   # (time, app version) for the rollback check
                for r in rd:
                    if acol and tcol and r.get(acol) and r.get(tcol):
                        stamps.append((r[tcol], r[acol]))
                    day = (r.get(tcol) or "")[:10] if tcol else ""
                    for c in vcols:
                        v = r.get(c) or ""
                        if not v or not day:
                            continue
                        e = seen[c].setdefault(v, {"first": day, "last": day, "events": 0})
                        e["first"], e["last"] = min(e["first"], day), max(e["last"], day)
                        e["events"] += 1
            # 2026-12-12 (operator: the beta app "reverting to an older release"): any event on an OLDER app build after
            # a newer one was already seen, by day. Versions compare as numbers part by part (4.609.10002 < 4.610.10000).
            vkey = lambda v: tuple(int(p) if p.isdigit() else 0 for p in v.split("."))
            hi, back = None, collections.Counter()
            for t, v in sorted(stamps):
                if hi and vkey(v) < vkey(hi):
                    back[(t[:10], v, hi)] += 1
                if not hi or vkey(v) > vkey(hi):
                    hi = v
            key = name.split("/", 1)[1] if name.startswith("Uber Data/") else name
            out[key] = {"rollbacks": [{"day": d, "older": o, "after": n, "events": c} for (d, o, n), c in sorted(back.items())],
                        "time_column": tcol, "versions": {c: dict(sorted(v.items(), key=lambda kv: kv[1]["first"])) for c, v in seen.items()},
                        "app_version_first_days": sorted({e["first"] for c, v in seen.items() if c.lower().endswith("app.version") for e in v.values()})}
    return out


# ---------------------------------------------------------------------------
# Recording-feature events against online state (operator 2026-12-12)
# ---------------------------------------------------------------------------
# Operator: Record My Ride is demonstrably not enabled on the phone (Set up still offered), yet the app logs recording
# events every driving day; a trade show this week reported it being silently enabled in some cities. Operator:
# "determine how often per day online time the requests happened". Each analytics event in a family below is placed
# in the driver's state at that instant (offline / open / enroute / ontrip, from driver_online_offline's UTC
# intervals), and counted per day (America/New_York) against online hours. Events while OFFLINE are the telling ones.
# The analytics `time` column has no zone label: the basis (UTC or local) is chosen by which one puts more offer
# events inside online time, and both shares are reported. Event names and times only; no other column is read.

import bisect as _bisect

_EVENT_FAMILIES = {
    "recording": _re.compile(r"^rmr_|record|safety_media|safety_audio|audio_record|audio_recording", _re.I),
    "mic_camera_permission": _re.compile(r"audio_camera_permission|microphone|mic_permission", _re.I),
    "dashcam": _re.compile(r"dashcam", _re.I),
    "motion": _re.compile(r"motionstash", _re.I),
}
_ONLINE = ("open", "enroute", "ontrip")


def _utc(v: str) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00")).astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def uber_event_states(online_csv: str | Path, analytics_csv: str | Path, tz: str = "America/New_York") -> dict:
    """Per day and per event family: events, how many fell in each driver state, online hours, events per online
    hour, and events while offline. Events after the last online/offline interval are counted as `no_state`."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(tz)
    iv = []
    for r in _rows(online_csv):
        b, e = _utc(r.get("begin_timestamp_utc", "")), _utc(r.get("end_timestamp_utc", ""))
        if b and e and e >= b:
            iv.append((b, e, (r.get("earner_state") or "").strip().lower()))
    iv.sort()
    starts = [x[0] for x in iv]
    last_end = max((x[1] for x in iv), default=None)

    def state(t):
        i = _bisect.bisect_right(starts, t) - 1
        if i >= 0 and iv[i][0] <= t <= iv[i][1]:
            return iv[i][2] or "unknown"
        return "no_state" if last_end is None or t > last_end else "gap"

    online_h = collections.Counter()
    for b, e, s in iv:
        if s in _ONLINE:
            online_h[b.astimezone(zone).date().isoformat()] += (e - b).total_seconds() / 3600
    ev = []
    with open(analytics_csv, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        tcol = next((c for c in (rd.fieldnames or []) if c.lower() in ("time", "event_time_utc")), None)
        for r in rd:
            name, t = r.get("event_name") or "", _ts(r.get(tcol) if tcol else None)
            if t:
                ev.append((name, t))
    offers = [t for n, t in ev if n in _OFFER_EVENTS["received"]]

    def inside(ts, as_utc):
        n = 0
        for t in ts:
            u = t.replace(tzinfo=datetime.timezone.utc) if as_utc else t.replace(tzinfo=zone).astimezone(datetime.timezone.utc)
            if last_end and u <= last_end and state(u) in _ONLINE:
                n += 1
        return n
    within = [t for t in offers if last_end and t.replace(tzinfo=datetime.timezone.utc) <= last_end]
    share_utc = round(inside(within, True) / len(within), 3) if within else None
    share_local = round(inside(within, False) / len(within), 3) if within else None
    as_utc = share_local is None or (share_utc or 0) >= share_local
    fam_days = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    fam_tot = collections.defaultdict(collections.Counter)
    fam_names = collections.defaultdict(collections.Counter)
    for name, t in ev:
        fam = next((k for k, rx in _EVENT_FAMILIES.items() if rx.search(name)), None)
        if not fam:
            continue
        u = t.replace(tzinfo=datetime.timezone.utc) if as_utc else t.replace(tzinfo=zone).astimezone(datetime.timezone.utc)
        s = state(u)
        d = u.astimezone(zone).date().isoformat()
        fam_days[fam][d][s] += 1
        fam_tot[fam][s] += 1
        fam_names[fam][name] += 1
    out = {}
    for fam, days in fam_days.items():
        rows = []
        for d in sorted(days):
            c = days[d]
            n = sum(c.values())
            h = online_h.get(d, 0.0)
            rows.append({"day": d, "events": n, "by_state": dict(c), "online_h": round(h, 2),
                         "per_online_h": round(n / h, 1) if h else None, "offline": c.get("offline", 0)})
        tot = fam_tot[fam]
        out[fam] = {"total": sum(tot.values()), "by_state": dict(tot), "days": rows,
                    "event_names": dict(fam_names[fam].most_common())}
    return {"time_basis": "utc" if as_utc else "local", "offer_events_inside_online": {"as_utc": share_utc, "as_local": share_local},
            "state_data_ends": last_end.isoformat() if last_end else None, "families": out,
            "note": "event names and times only; 'gap' = between recorded intervals, 'no_state' = after the state data ends"}


def uber_flagged_new_names(previous: dict | None, current: dict) -> dict:
    """Event names in each flagged family that the previous export's uber_event_states did not have (operator
    2026-12-12: the flagged event stream). A family missing from the previous result counts every name as new."""
    out = {}
    for fam, v in (current.get("families") or {}).items():
        before = set(((previous or {}).get("families") or {}).get(fam, {}).get("event_names", {}))
        new = sorted(n for n in v.get("event_names", {}) if n not in before)
        if new:
            out[fam] = new
    return out


def uber_lookup_states(online_csv: str | Path, events: list, phases: dict | None = None,
                       tz: str = "America/New_York") -> dict:
    """Resolver lookups of the platform's names against the driver's state (operator 2026-12-12: the DNS audit).
    `events`: [utc_epoch, name, type, result, device_ordinal] rows (the box's Pi-hole export; no addresses or device
    names). Per name: lookups by driver state (driver_online_offline UTC intervals; 'gap' between intervals,
    'no_state' after the data ends), lookups per online hour, the share while offline, the median gap between
    lookups and its spread (a low coefficient of variation = a timer-like beacon), per device ordinal, and per phase
    (PHASES: label -> [start_epoch, end_epoch)). Names and counts only."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(tz)
    iv = []
    for r in _rows(online_csv):
        b, e = _utc(r.get("begin_timestamp_utc", "")), _utc(r.get("end_timestamp_utc", ""))
        if b and e and e >= b:
            iv.append((b.timestamp(), e.timestamp(), (r.get("earner_state") or "").strip().lower()))
    iv.sort()
    starts = [x[0] for x in iv]
    last_end = max((x[1] for x in iv), default=None)
    ets = [e[0] for e in events]
    w0, w1 = (min(ets), max(ets)) if ets else (0, 0)
    # online hours INSIDE the lookup window only (the state file spans the whole account history)
    online_h = sum(max(0.0, min(e, w1) - max(b, w0)) for b, e, s in iv if s in _ONLINE) / 3600

    def state(t):
        i = _bisect.bisect_right(starts, t) - 1
        if i >= 0 and iv[i][0] <= t <= iv[i][1]:
            return iv[i][2] or "unknown"
        return "no_state" if last_end is None or t > last_end else "gap"
    first_iv = iv[0][0] if iv else None
    per = collections.defaultdict(lambda: {"by_state": collections.Counter(), "by_device": collections.Counter(),
                                           "by_phase": collections.Counter(), "by_type": collections.Counter(),
                                           "answered": 0, "times": []})
    for t, name, typ, result, dev in events:
        p = per[name]
        s = state(t) if first_iv is not None and t >= first_iv else "before_state_data"
        p["by_state"][s] += 1
        p["by_device"][str(dev)] += 1
        p["by_type"][typ] += 1
        p["answered"] += result == "answered"
        p["times"].append(t)
        for lab, (a, b) in (phases or {}).items():
            if a <= t < b:
                p["by_phase"][lab] += 1
    out = {}
    for name, p in per.items():
        ts = sorted(p["times"])
        gaps = [b - a for a, b in zip(ts, ts[1:]) if b - a > 1]
        med = statistics.median(gaps) if gaps else None
        cv = round(statistics.pstdev(gaps) / statistics.mean(gaps), 2) if len(gaps) >= 5 and statistics.mean(gaps) else None
        st = p["by_state"]
        online = sum(st[k] for k in _ONLINE)
        within = online + st["offline"]
        out[name] = {"lookups": len(ts), "answered": p["answered"], "by_state": dict(st),
                     "per_online_h": round(online / online_h, 2) if online_h else None,
                     "offline_share": round(st["offline"] / within, 3) if within else None,
                     "median_gap_s": round(med, 1) if med else None, "gap_cv": cv,
                     "by_device": dict(p["by_device"]), "by_phase": dict(p["by_phase"]), "by_type": dict(p["by_type"]),
                     "first": datetime.datetime.fromtimestamp(ts[0], zone).isoformat() if ts else None,
                     "last": datetime.datetime.fromtimestamp(ts[-1], zone).isoformat() if ts else None}
    return {"online_hours_in_window": round(online_h, 2), "state_data_ends": datetime.datetime.fromtimestamp(last_end, datetime.timezone.utc).isoformat() if last_end else None,
            "names": dict(sorted(out.items(), key=lambda kv: -kv[1]["lookups"])),
            "note": "gap_cv: spread of the time between lookups / its mean; below ~0.5 reads as a timer, above ~1 as bursty"}


def uber_ad_id_check(analytics_csv: str | Path, pins: dict | None = None) -> dict:
    """The advertising-ID field across an export (operator 2026-12-12: "pin that current record for a check next
    time"). Classifies every event's value as blank, the all-zeros placeholder (ad ID deleted), or a real-format ID,
    identified only by a fingerprint (first 8 hex of sha256). With PINS (uber-pins.json "ad_id": old_fingerprints,
    cleared_by_utc), every real-format ID AFTER the clear is flagged: a pinned fingerprint = a stored copy still sent,
    a new one = a fresh ID issued. No value is ever returned."""
    import hashlib as _h
    zero = _re.compile(r"^0{8}-0{4}-0{4}-0{4}-0{12}$")
    real = _re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
    pin = (pins or {}).get("ad_id") or {}
    old = set(pin.get("old_fingerprints") or [])
    cleared = (pin.get("cleared_by_utc") or "").replace("T", " ").rstrip("Z")
    kinds = collections.Counter()
    fps = collections.defaultdict(lambda: {"events": 0, "first": None, "last": None})
    after = collections.Counter()
    col = None
    for r in _rows(analytics_csv):
        if col is None:
            col = next((c for c in r if c.lower().endswith("google_advertising_id")), "")
        v = (r.get(col) or "").strip() if col else ""
        t = (r.get("time") or r.get("Event_Time_UTC") or "")[:19]
        k = "blank" if not v else "zeros" if zero.match(v) else "real" if real.match(v) else "other"
        kinds[k] += 1
        if k == "real":
            fp = _h.sha256(v.encode()).hexdigest()[:8]
            e = fps[fp]
            e["events"] += 1
            e["first"] = t if e["first"] is None or t < e["first"] else e["first"]
            e["last"] = t if e["last"] is None or t > e["last"] else e["last"]
            if cleared and t > cleared:
                after["stored_copy" if fp in old else "new_id"] += 1
        elif cleared and t > cleared:
            after[k] += 1
    verdict = None
    if cleared:
        if not sum(after.values()):
            verdict = "no events after the clear in this export"
        elif after["stored_copy"]:
            verdict = "FLAG: the old (pinned) ad ID was still sent after it was cleared"
        elif after["new_id"]:
            verdict = "FLAG: a new real ad ID appears after the clear"
        else:
            verdict = "ok: only zeros/blank after the clear"
    return {"column": col or None, "kinds": dict(kinds),
            "fingerprints": {fp: dict(v, pinned=fp in old) for fp, v in fps.items()},
            "after_clear": dict(after), "cleared_by_utc": pin.get("cleared_by_utc"), "verdict": verdict}


def uber_call_channel_check(zip_path: str | Path, window_s: int = 600) -> dict:
    """Each transcribed call (call_transcripts start_time, read as UTC: on 2026-11-25 it matched the app's Help
    'Call us' tap to the minute) set against the driver app's events in +-WINDOW_S: Help phone-call events
    (co_help_phone_call*) and the in-app VoIP stack (voip_library_twilio_*). Operator 2026-12-12: a cellular call
    needs no microphone permission in the app, an in-app (data) call does. Twilio VoIP active around the call ->
    'in-app (data) call likely'; a Help phone-call action without VoIP -> 'phone network (cellular) likely; the
    platform transcribed it on its side'. Neither -> 'unknown'. Event names and times only."""
    calls, events = [], []
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            low = name.lower()
            if _CALLS_FILE in low and low.endswith(".csv"):
                with z.open(name) as f:
                    for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline="")):
                        calls.append(((r.get("conversation_id") or ""), (r.get("start_time") or "")[:19]))
            elif "driver_app_analytics" in low and low.endswith(".csv"):
                with z.open(name) as f:
                    for r in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline="")):
                        e = r.get("event_name") or ""
                        if e.startswith(("co_help_phone_call", "voip_library_twilio")):
                            events.append(((r.get("time") or "")[:19], e))
    first = {}
    for cid, t in calls:
        if t and (cid not in first or t < first[cid]):
            first[cid] = t
    out = []
    for n, (cid, t) in enumerate(sorted(first.items(), key=lambda kv: kv[1]), 1):
        try:
            c = datetime.datetime.fromisoformat(t)
        except ValueError:
            out.append({"call": n, "start": t, "verdict": "unknown (no usable start time)"})
            continue
        near = [(tt, e) for tt, e in events
                if tt and abs((datetime.datetime.fromisoformat(tt) - c).total_seconds()) <= window_s]
        voip = [e for _, e in near if e.startswith("voip_library_twilio")]
        helpc = [e for _, e in near if e.startswith("co_help_phone_call")]
        verdict = ("in-app (data) call likely" if voip else
                   "phone network (cellular) likely; the platform transcribed it on its side" if helpc else "unknown")
        out.append({"call": n, "start_utc": t, "help_call_events": len(helpc), "voip_events": len(voip),
                    "verdict": verdict})
    return {"calls": out, "voip_days": sorted({t[:10] for t, e in events if e.startswith("voip_library_twilio")}),
            "note": "the export does not log which call option was chosen; this is an inference from surrounding events"}


# ---------------------------------------------------------------------------
# Ratings between two exports (operator 2026-12-12)
# ---------------------------------------------------------------------------
# The ratings files are one undated star value per row, with no trip. Operator: use two exports to tell WHEN your
# own rating was affected, as a driver or as a rider -- explicitly not to identify or retaliate against anyone; the
# platforms do not tell you this. Ratings that appear between two exports came from trips in that window; if the
# newer file keeps the older one's rows in order and appends the new ones, the new ratings are in trip order, and
# when their number equals the number of completed trips in the window they can be read one to one.

_RATING_SIDES = {"driver": ("driver_lifetime_ratings_received", "driver_lifetime_trips", "request_timestamp_local"),
                 "rider": ("rider_lifetime_ratings_received", "rider_lifetime_trips", "request_timestamp_local")}


def _zip_csv(zip_path, part):
    with zipfile.ZipFile(zip_path) as z:
        name = next((n for n in z.namelist() if part in n and n.endswith(".csv")), None)
        if not name:
            return None
        with z.open(name) as f:
            return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline="")))


def uber_ratings_delta(prev_zip: str | Path, cur_zip: str | Path, prev_date: str, cur_date: str) -> dict:
    """Per side (driver, rider): ratings in each export, whether the newer file is the older one plus appended rows,
    the new ratings' stars, the completed trips requested in [prev_date, cur_date), and -- only when the counts are
    equal and the rows were appended -- a one-to-one reading of new rating -> trip (by request time, in order).
    Star values and trip times only; no rider, driver or trip identifiers are returned."""
    out = {}
    for side, (rpart, tpart, tcol) in _RATING_SIDES.items():
        pr, cr = _zip_csv(prev_zip, rpart), _zip_csv(cur_zip, rpart)
        if pr is None or cr is None:
            out[side] = {"present": False}
            continue
        col = next((c for c in (cr[0].keys() if cr else []) if "rating" in c.lower()), "five_star_rating")
        pv = [r.get(col, "") for r in pr]
        cv = [r.get(col, "") for r in cr]
        appended = cv[:len(pv)] == pv
        prepended = cv[len(cv) - len(pv):] == pv if pv else True
        new = cv[len(pv):] if appended else cv[:len(cv) - len(pv)] if prepended else None
        trips = []
        for r in (_zip_csv(cur_zip, tpart) or []):
            t = str(r.get(tcol) or r.get("request_timestamp_local") or r.get("begin_trip_time") or "")[:19]
            done = str(r.get("status") or r.get("trip_status") or "").lower() in ("completed", "true") or \
                str(r.get("is_completed", "")).lower() == "true"
            if t and prev_date <= t[:10] < cur_date and done:
                trips.append(t)
        trips.sort()
        e = {"present": True, "previous": len(pv), "current": len(cv), "new": len(cv) - len(pv),
             "order": "appended" if appended else "prepended" if prepended else "reordered (no window reading)",
             "new_stars": collections.Counter(new) if new is not None else None,
             "window": [prev_date, cur_date], "completed_trips_in_window": len(trips)}
        if new is not None and new and len(new) == len(trips):
            seq = new if appended else list(reversed(new))
            e["one_to_one"] = [{"trip_requested": t, "stars": s} for t, s in zip(trips, seq)]
            e["one_to_one_note"] = "counts match and rows were added in order: an inference, not a platform record"
        elif new:
            e["one_to_one_note"] = (f"{len(new)} new ratings vs {len(trips)} completed trips: not every trip was "
                                    "rated (or ratings lag), so they cannot be paired one to one")
        if e["new_stars"] is not None:
            e["new_stars"] = dict(e["new_stars"])
        out[side] = e
    out["use"] = ("to see when your own rating was affected; not to identify or retaliate against a rider or driver")
    return out
