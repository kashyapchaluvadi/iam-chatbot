"""send_report.py - emails the administrator a report of the last 24 hours."""
import csv
import io
import time
from collections import Counter
from datetime import datetime

import auth


def fmt(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def safe(value):
    """Stop spreadsheet programs from treating text as a formula."""
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def main():
    if not auth.ADMIN_EMAIL:
        print("ADMIN_EMAIL is not set in .env - nothing sent.")
        return

    auth.init_db()
    since = time.time() - 24 * 3600
    with auth.db() as c:
        events = c.execute(
            "SELECT * FROM events WHERE ts >= ? ORDER BY ts", (since,)
        ).fetchall()
        all_users = c.execute(
            "SELECT email, MIN(ts) AS first_seen, MAX(ts) AS last_seen, COUNT(*) AS logins "
            "FROM events WHERE kind='login' GROUP BY email ORDER BY last_seen DESC"
        ).fetchall()

    counts = Counter(e["kind"] for e in events)
    questions_per_user = Counter(e["email"] for e in events if e["kind"] == "question")
    active_today = {e["email"] for e in events if e["kind"] == "login"}

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["time", "email", "event", "details"])
    for e in events:
        writer.writerow([fmt(e["ts"]), safe(e["email"]), e["kind"], safe(e["detail"])])
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")

    today = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"IAM Assistant - daily report ({today})",
        "Period: last 24 hours",
        "",
        f"Users who logged in today: {len(active_today)}",
        f"Users seen (all time):     {len(all_users)}",
        f"Login codes sent:          {counts.get('otp_sent', 0)}",
        f"Successful logins:         {counts.get('login', 0)}",
        f"Failed code attempts:      {counts.get('login_failed', 0)}",
        f"Blocked (too many tries):  {counts.get('login_blocked', 0)}",
        f"Questions asked:           {counts.get('question', 0)}",
        "",
        "Questions per user:",
    ]
    if questions_per_user:
        lines += [f"  {name}: {n}" for name, n in questions_per_user.most_common()]
    else:
        lines.append("  (none)")
    lines += ["", "All users seen (email, logins, first seen, last seen):"]
    lines += [
        f"  {u['email']}  logins={u['logins']}  first={fmt(u['first_seen'])}  last={fmt(u['last_seen'])}"
        for u in all_users
    ]
    lines += ["", "Full details are in the attached CSV file."]

    auth.send_email(
        auth.ADMIN_EMAIL,
        f"IAM Assistant daily report - {today}",
        "\n".join(lines),
        attachment=(f"iam-report-{today}.csv", csv_bytes),
    )
    print(f"Report sent to {auth.ADMIN_EMAIL} ({len(events)} events).")


if __name__ == "__main__":
    main()
