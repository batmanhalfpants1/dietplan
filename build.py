#!/usr/bin/env python3
"""Build a subscribable iCalendar feed (+ one-tap landing page) from plan.json.

Usage:  python3 build.py [plan.json] [outdir]
Output: <outdir>/<slug>/meals.ics, <outdir>/<slug>/index.html, <outdir>/index.html
"""
import json, sys, html, pathlib, re, datetime as dt
from zoneinfo import ZoneInfo

PLAN = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "plan.json")
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "_site")
plan = json.loads(PLAN.read_text(encoding="utf-8"))

TZ = plan.get("timezone", "Asia/Kolkata")
ZI = ZoneInfo(TZ)
DOMAIN = plan.get("uid_domain", "meal-sync")
WD = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
ALL_DAYS = ",".join(WD)
NOW = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ---------- iCalendar helpers ----------
def esc(s: str) -> str:
    return (s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
             .replace("\r\n", "\n").replace("\n", "\\n"))


def fold(line: str) -> str:
    """Fold at 75 octets without splitting a UTF-8 character."""
    out, cur, size = [], "", 0
    for ch in line:
        b = len(ch.encode("utf-8"))
        if size + b > 75:
            out.append(cur)
            cur, size = " " + ch, 1 + b
        else:
            cur += ch
            size += b
    out.append(cur)
    return "\r\n".join(out)


def local(d: dt.date, hhmm: str) -> dt.datetime:
    h, m = map(int, hhmm.split(":"))
    return dt.datetime(d.year, d.month, d.day, h, m, tzinfo=ZI)


def stamp(d: dt.datetime) -> str:
    return d.strftime("%Y%m%dT%H%M%S")


def first_on_or_after(d: dt.date, days: list[str]) -> dt.date:
    for i in range(7):
        c = d + dt.timedelta(days=i)
        if WD[c.weekday()] in days:
            return c
    return d


def until_utc(end: str | None) -> str:
    if not end:
        return ""
    y, mo, da = map(int, end.split("-"))
    e = dt.datetime(y, mo, da, 23, 59, 59, tzinfo=ZI).astimezone(dt.timezone.utc)
    return ";UNTIL=" + e.strftime("%Y%m%dT%H%M%SZ")


def vevent(uid, start: dt.datetime, minutes, summary, desc, rrule=None, alerts=(0,),
           alarm_text=None):
    end = start + dt.timedelta(minutes=minutes)
    L = ["BEGIN:VEVENT",
         f"UID:{uid}@{DOMAIN}",
         f"DTSTAMP:{NOW}",
         f"LAST-MODIFIED:{NOW}",
         f"DTSTART;TZID={TZ}:{stamp(start)}",
         f"DTEND;TZID={TZ}:{stamp(end)}"]
    if rrule:
        L.append(f"RRULE:{rrule}")
    L += [f"SUMMARY:{esc(summary)}", f"DESCRIPTION:{esc(desc)}", "TRANSP:TRANSPARENT"]
    for a in alerts:  # minutes before start
        trig = "PT0S" if a == 0 else f"-PT{a}M"
        L += ["BEGIN:VALARM", "ACTION:DISPLAY",
              f"DESCRIPTION:{esc(alarm_text or summary)}",
              f"TRIGGER:{trig}", "END:VALARM"]
    L.append("END:VEVENT")
    return L


# ---------- build events ----------
start = dt.date.fromisoformat(plan["start_date"])
UNTIL = until_utc(plan.get("end_date"))
ev: list[str] = []      # meals + drink course  -> meals.ics
evw: list[str] = []     # water + walk + wind-down -> wellness.ics
slots = {s["id"]: s for s in plan["slots"]}

for i, m in enumerate(plan["meals"]):
    s = slots[m["slot"]]
    days = [d.strip() for d in m.get("days", ALL_DAYS).split(",")]
    first = first_on_or_after(start, days)
    p = f"~{m['protein_g']} g protein" if m.get("protein_g") else ""
    detail = m["details"] + (f"\n\n{p}" if p else "")
    if s.get("note"):
        detail += f"\n\n{s['note']}"
    ev += vevent(
        f"{m['slot']}-{i}", local(first, s["time"]), s.get("minutes", 30),
        f"{s['emoji']} {s['label']}: {m['title']}", detail,
        rrule=f"FREQ=WEEKLY;BYDAY={','.join(days)}{UNTIL}",
        alerts=s.get("alerts_min_before", [0]),
        alarm_text=f"{s['label']} time: {m['title']}")

dc = plan.get("drink_course")
if dc:
    d0 = dt.date.fromisoformat(dc["start"])
    n = dc.get("days", 3)
    for k in range(n):
        last = " — last day, stop after today." if k == n - 1 else ""
        ev += vevent(
            f"drink-{k+1}", local(d0 + dt.timedelta(days=k), dc["time"]), 20,
            f"{dc['emoji']} {dc['label']} (day {k+1} of {n})",
            f"{dc['recipe']}\n\nOne cup only. Same drink all {n} days; don't mix or extend.{last}",
            alerts=dc.get("alerts_min_before", [0]),
            alarm_text=f"{dc['label']} — day {k+1} of {n}")

w = plan.get("water")
if w:
    for j, t in enumerate(w["times"], 1):
        evw += vevent(f"water-{j}", local(start, t), 5,
                     f"💧 Water {j}/{len(w['times'])} · {w['ml']} ml",
                     f"Goal today: {w['goal']}. Sip, don't chug.",
                     rrule=f"FREQ=DAILY{UNTIL}", alerts=[0])

for key, emoji in (("walk", "🚶"), ("winddown", "🌙")):
    x = plan.get(key)
    if x:
        evw += vevent(key, local(start, x["time"]), x.get("minutes", 30),
                     f"{emoji} {x['label']}", x["details"],
                     rrule=f"FREQ=DAILY{UNTIL}", alerts=x.get("alerts_min_before", [0]))

def make_cal(name, desc, events, color):
    cal = ["BEGIN:VCALENDAR", "VERSION:2.0",
           "PRODID:-//meal-sync//plan.json//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
           f"X-WR-CALNAME:{esc(name)}", f"X-WR-CALDESC:{esc(desc)}",
           f"X-WR-TIMEZONE:{TZ}", f"X-APPLE-CALENDAR-COLOR:{color}",
           "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H",
           "BEGIN:VTIMEZONE", f"TZID:{TZ}", "BEGIN:STANDARD",
           "DTSTART:19700101T000000", "TZOFFSETFROM:+0530", "TZOFFSETTO:+0530",
           "TZNAME:IST", "END:STANDARD", "END:VTIMEZONE",
           *events, "END:VCALENDAR"]
    return "\r\n".join(fold(l) for l in cal) + "\r\n"


# ---------- write site ----------
slug = plan["slug"]
d = OUT / slug
d.mkdir(parents=True, exist_ok=True)
(d / "meals.ics").write_text(
    make_cal(plan["calendar_name"], plan.get("calendar_desc", ""), ev, "#34C759"),
    encoding="utf-8", newline="")
if evw:
    (d / "wellness.ics").write_text(
        make_cal(plan.get("wellness_name", "Water & Walk"),
                 plan.get("wellness_desc", "Water, walk and sleep reminders"), evw, "#32ADE6"),
        encoding="utf-8", newline="")

base = plan["base_url"].rstrip("/")           # https://user.github.io/repo
def urls(fn):
    https = f"{base}/{slug}/{fn}"
    return "webcal://" + https.split("://", 1)[1], https
w1, h1 = urls("meals.ics")
w2, h2 = urls("wellness.ics")
page = pathlib.Path(__file__).with_name("landing.html").read_text(encoding="utf-8")
if not evw:
    page = re.sub(r"<!--W-->.*?<!--/W-->", "", page, flags=re.S)
page = (page.replace("{{TITLE}}", html.escape(plan["calendar_name"]))
            .replace("{{WEBCAL}}", w1).replace("{{HTTPS}}", h1)
            .replace("{{WEBCAL2}}", w2).replace("{{HTTPS2}}", h2)
            .replace("{{GREETING}}", html.escape(plan.get("greeting", ""))))
(d / "index.html").write_text(page, encoding="utf-8")
(OUT / "index.html").write_text("<!doctype html><meta name=robots content=noindex><title>.</title>", encoding="utf-8")
print(f"meals.ics: {sum(1 for l in ev if l=='BEGIN:VEVENT')} events | wellness.ics: {sum(1 for l in evw if l=='BEGIN:VEVENT')} events")
print("subscribe 1:", w1)
print("subscribe 2:", w2)
