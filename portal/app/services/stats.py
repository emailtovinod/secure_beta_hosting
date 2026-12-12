"""Usage statistics: event ingestion, daily roll-up, dashboard series, CSV export, weekly digest.

Charts are rendered server-side as inline SVG (no JavaScript libraries). Single-hue bars, thin marks,
recessive axes, text in text colours (dataviz method); series colour via CSS classes in style.css.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta, timezone
from html import escape

from ..db import Database, utcnow

STATIC_EXT = re.compile(r"\.(css|js|map|png|jpg|jpeg|gif|svg|ico|woff2?|ttf|webp|json)$", re.I)


def ua_class(ua: str) -> str:
    u = (ua or "").lower()
    if not u:
        return "unknown"
    if "mobile" in u or "android" in u or "iphone" in u:
        return "mobile"
    if "ipad" in u or "tablet" in u:
        return "tablet"
    if "bot" in u or "curl" in u or "python" in u:
        return "script"
    return "desktop"


def record_event(db: Database, *, user_id: int, app_slug: str, path: str, method: str, ua: str) -> None:
    if STATIC_EXT.search(path.split("?")[0]):
        return  # don't count assets as activity
    db.exec(
        "INSERT INTO usage_events(ts, user_id, app_slug, path, method, ua_class) VALUES(?,?,?,?,?,?)",
        (utcnow(), user_id, app_slug, path[:300], method[:10], ua_class(ua)),
    )


def rollup(db: Database, *, retention_days: int) -> None:
    """Aggregate events into usage_daily (idempotent), then drop raw events past retention."""
    with db.tx() as c:
        c.execute(
            """INSERT INTO usage_daily(day, app_slug, user_id, requests)
               SELECT substr(ts,1,10), app_slug, user_id, COUNT(*) FROM usage_events
               GROUP BY 1,2,3
               ON CONFLICT(day, app_slug, user_id) DO UPDATE SET requests=excluded.requests"""
        )
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
        c.execute("DELETE FROM usage_events WHERE ts < ?", (cutoff,))


def _days(n: int) -> list[str]:
    today = datetime.now(timezone.utc).date()
    return [(today - timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]


def _daily_union(db: Database, app: str | None, since: str):
    """Rows (day, app_slug, user_id, requests) merging rolled-up days with today's live events."""
    params: list = [since]
    app_sql = ""
    if app:
        app_sql = " AND app_slug=?"
        params.append(app)
    sql = f"""
        SELECT day, app_slug, user_id, SUM(requests) AS requests FROM (
            SELECT day, app_slug, user_id, requests FROM usage_daily WHERE day >= ?{app_sql}
            UNION ALL
            SELECT substr(ts,1,10) AS day, app_slug, user_id, COUNT(*) AS requests FROM usage_events
            WHERE substr(ts,1,10) >= ?{app_sql} GROUP BY 1,2,3
        ) GROUP BY day, app_slug, user_id
    """
    return db.q(sql, tuple(params + params))


def summary(db: Database, *, days: int = 30, app: str | None = None) -> dict:
    day_list = _days(days)
    since = day_list[0]
    rows = _daily_union(db, app, since)
    req_by_day = {d: 0 for d in day_list}
    users_by_day: dict[str, set] = {d: set() for d in day_list}
    per_app: dict[str, dict] = {}
    per_user: dict[int, dict] = {}
    for r in rows:
        d = r["day"]
        if d not in req_by_day:
            continue
        req_by_day[d] += r["requests"]
        users_by_day[d].add(r["user_id"])
        a = per_app.setdefault(r["app_slug"], {"requests": 0, "users": set()})
        a["requests"] += r["requests"]
        a["users"].add(r["user_id"])
        u = per_user.setdefault(r["user_id"], {"requests": 0, "days": set(), "last_day": d})
        u["requests"] += r["requests"]
        u["days"].add(d)
        u["last_day"] = max(u["last_day"], d)

    logins = db.q(
        "SELECT substr(ts,1,10) AS day, COUNT(*) AS n FROM audit_log WHERE action='login' AND ts >= ? GROUP BY 1",
        (since,),
    )
    logins_by_day = {d: 0 for d in day_list}
    for r in logins:
        if r["day"] in logins_by_day:
            logins_by_day[r["day"]] = r["n"]

    last7 = set(day_list[-7:])
    wau = {uid for d in last7 for uid in users_by_day[d]}
    today = day_list[-1]
    counts = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) AS n FROM users GROUP BY status")}
    pending_requests = db.one("SELECT COUNT(*) AS n FROM access_requests WHERE status='pending'")["n"]

    top_users = sorted(per_user.items(), key=lambda kv: kv[1]["requests"], reverse=True)[:15]
    names = {}
    if top_users:
        ids = [uid for uid, _ in top_users]
        for r in db.q(f"SELECT id, name, email, phone FROM users WHERE id IN ({','.join('?'*len(ids))})", tuple(ids)):
            names[r["id"]] = r["name"] or r["email"] or r["phone"] or f"user {r['id']}"

    return {
        "days": day_list,
        "requests_by_day": [req_by_day[d] for d in day_list],
        "active_by_day": [len(users_by_day[d]) for d in day_list],
        "logins_by_day": [logins_by_day[d] for d in day_list],
        "dau": len(users_by_day[today]),
        "wau": len(wau),
        "total_requests": sum(req_by_day.values()),
        "per_app": sorted(
            [{"slug": k, "requests": v["requests"], "users": len(v["users"])} for k, v in per_app.items()],
            key=lambda x: x["requests"], reverse=True),
        "top_users": [
            {"user_id": uid, "label": names.get(uid, f"user {uid}"), "requests": v["requests"],
             "active_days": len(v["days"]), "last_day": v["last_day"]}
            for uid, v in top_users
        ],
        "user_counts": {k: counts.get(k, 0) for k in ("pending", "approved", "denied", "revoked")},
        "pending_requests": pending_requests,
    }


# ----------------------------------------------------------------------------- SVG charts

def svg_bars(days: list[str], values: list[int], *, title: str, width: int = 640, height: int = 160) -> str:
    """Single-series bar chart. Thin marks, rounded tops, recessive baseline, selective labels
    (max + last), hover title on each bar for the exact value."""
    n = max(1, len(values))
    pad_l, pad_r, pad_t, pad_b = 8, 8, 20, 22
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b
    vmax = max(values) if values and max(values) > 0 else 1
    gap = 2
    bw = max(2, (plot_w - gap * (n - 1)) / n)
    parts = [f'<svg class="viz" role="img" viewBox="0 0 {width} {height}" width="100%" '
             f'aria-label="{escape(title)}">',
             f'<title>{escape(title)}</title>',
             f'<line class="viz-axis" x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}"/>']
    imax = values.index(max(values)) if values else -1
    for i, (d, v) in enumerate(zip(days, values)):
        x = pad_l + i * (bw + gap)
        h = (v / vmax) * plot_h if v else 0
        y = pad_t + plot_h - h
        r = min(4, bw / 2, h / 2) if h else 0
        label = f"{d}: {v}"
        if h:
            # rounded top only: path with arcs at the top corners, flat baseline
            path = (f"M{x:.2f},{pad_t + plot_h} V{y + r:.2f} Q{x:.2f},{y:.2f} {x + r:.2f},{y:.2f} "
                    f"H{x + bw - r:.2f} Q{x + bw:.2f},{y:.2f} {x + bw:.2f},{y + r:.2f} V{pad_t + plot_h} Z")
            parts.append(f'<path class="viz-bar" d="{path}"><title>{escape(label)}</title></path>')
        else:
            parts.append(f'<rect class="viz-bar viz-bar-zero" x="{x:.2f}" y="{pad_t + plot_h - 1}" '
                         f'width="{bw:.2f}" height="1"><title>{escape(label)}</title></rect>')
        if v and (i == imax or i == n - 1):
            anchor = "end" if i == n - 1 and n > 1 else ("middle" if i not in (0,) else "start")
            tx = x + bw if anchor == "end" else (x + bw / 2 if anchor == "middle" else x)
            parts.append(f'<text class="viz-label" x="{tx:.2f}" y="{max(10, y - 5):.2f}" text-anchor="{anchor}">{v}</text>')
    if days:
        parts.append(f'<text class="viz-tick" x="{pad_l}" y="{height - 6}">{escape(days[0][5:])}</text>')
        parts.append(f'<text class="viz-tick" x="{width - pad_r}" y="{height - 6}" text-anchor="end">{escape(days[-1][5:])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def svg_hbars(items: list[dict], *, key: str, label_key: str, title: str, width: int = 640) -> str:
    """Horizontal bar list with direct text labels (identity carried by the label, one hue)."""
    row_h, pad_l, pad_r = 26, 8, 60
    label_w = 170
    height = max(row_h, row_h * len(items)) + 8
    vmax = max((it[key] for it in items), default=0) or 1
    plot_w = width - pad_l - pad_r - label_w
    parts = [f'<svg class="viz viz-h" role="img" viewBox="0 0 {width} {height}" width="100%" aria-label="{escape(title)}">',
             f'<title>{escape(title)}</title>']
    for i, it in enumerate(items):
        y = 4 + i * row_h
        w = (it[key] / vmax) * plot_w
        lbl = escape(str(it[label_key])[:28])
        parts.append(f'<text class="viz-label" x="{pad_l}" y="{y + 17}">{lbl}</text>')
        parts.append(f'<rect class="viz-bar" x="{pad_l + label_w}" y="{y + 5}" width="{max(w, 1):.2f}" height="14" rx="4">'
                     f'<title>{lbl}: {it[key]}</title></rect>')
        parts.append(f'<text class="viz-label" x="{pad_l + label_w + w + 6:.2f}" y="{y + 17}">{it[key]}</text>')
    parts.append("</svg>")
    return "".join(parts)


# ----------------------------------------------------------------------------- export & digest

def _csv_safe(v):
    """Neutralise spreadsheet formula injection (tester-supplied names opened in Excel/Sheets)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def users_csv(db: Database) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "name", "email", "phone", "status", "is_admin", "created_at", "approved_at", "last_login_at", "grants"])
    for u in db.q("SELECT * FROM users ORDER BY id"):
        grants = ",".join(r["app_slug"] for r in db.q("SELECT app_slug FROM app_grants WHERE user_id=?", (u["id"],)))
        w.writerow([u["id"], _csv_safe(u["name"]), _csv_safe(u["email"]), _csv_safe(u["phone"]), u["status"], u["is_admin"],
                    u["created_at"], u["approved_at"] or "", u["last_login_at"] or "", grants])
    return buf.getvalue()


def usage_csv(db: Database, days: int = 90) -> str:
    since = _days(days)[0]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["day", "app", "user_id", "requests"])
    for r in sorted(_daily_union(db, None, since), key=lambda r: (r["day"], r["app_slug"], r["user_id"])):
        w.writerow([r["day"], r["app_slug"], r["user_id"], r["requests"]])
    return buf.getvalue()


def digest_text(db: Database) -> str:
    s = summary(db, days=7)
    lines = [
        "Beta portal — weekly digest",
        "",
        f"Active testers (7d): {s['wau']}   Today: {s['dau']}   Requests (7d): {s['total_requests']}",
        f"Testers: {s['user_counts']['approved']} approved, {s['user_counts']['pending']} pending, "
        f"{s['user_counts']['revoked']} revoked, {s['user_counts']['denied']} denied",
        f"Pending access requests: {s['pending_requests']}",
        "",
        "Per app (7d):",
    ]
    for a in s["per_app"] or []:
        lines.append(f"  - {a['slug']}: {a['requests']} requests, {a['users']} users")
    if not s["per_app"]:
        lines.append("  (no activity)")
    lines += ["", "Most active testers (7d):"]
    for u in s["top_users"][:10]:
        lines.append(f"  - {u['label']}: {u['requests']} requests over {u['active_days']} days (last {u['last_day']})")
    return "\n".join(lines)


def digest_due(db: Database, schedule: str, now_local: datetime) -> bool:
    """schedule = '<isoweekday> <hour>' e.g. '1 08'. Fires once per ISO week."""
    if not schedule.strip():
        return False
    try:
        dow, hour = schedule.split()
        dow, hour = int(dow), int(hour)
    except ValueError:
        return False
    if now_local.isoweekday() != dow or now_local.hour < hour:
        return False
    key = f"digest:{now_local.isocalendar()[0]}-W{now_local.isocalendar()[1]:02d}"
    if db.one("SELECT 1 FROM kv WHERE key=?", (key,)):
        return False
    db.exec("INSERT INTO kv(key, value) VALUES(?,?)", (key, now_local.isoformat()))
    return True
