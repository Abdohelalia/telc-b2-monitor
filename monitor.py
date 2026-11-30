import json
import os
import re
import smtplib
import time
import urllib.request
from datetime import datetime, timezone
from email.header import Header
from email.mime.text import MIMEText

API_URL = (
    "https://telc-sis-akademie.com/wp-admin/admin-ajax.php"
    "?action=wpamelia_api&call=/events&bookings=false"
    "&dates={today}&tag%5B%5D=telc&page={page}"
)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": "https://telc-sis-akademie.com/telc-pruefungen/",
}

ARABIC_MONTHS = {
    "01": "يناير",
    "02": "فبراير",
    "03": "مارس",
    "04": "أبريل",
    "05": "مايو",
    "06": "يونيو",
    "07": "يوليو",
    "08": "أغسطس",
    "09": "سبتمبر",
    "10": "أكتوبر",
    "11": "نوفمبر",
    "12": "ديسمبر",
}

BASELINE_COUNT = 26
STATE_FILE = "state.json"


def parse_date_info(start_raw: str) -> dict:
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}:\d{2}))?", start_raw or "")
    if not match:
        return {
            "date_only": "",
            "month_name": "غير محدد",
            "formatted": start_raw or "غير محدد",
        }
    year, month, day, clock = match.groups()
    month_name = ARABIC_MONTHS.get(month, month)
    time_part = f" (الساعة {clock})" if clock else ""
    return {
        "date_only": f"{year}-{month}-{day}",
        "month_name": month_name,
        "formatted": f"يوم {int(day)} {month_name} {year}{time_part}",
    }


def send_email(subject: str, body: str) -> None:
    user = os.environ["GMAIL_USER"]
    password = os.environ["GMAIL_APP_PASSWORD"]

    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = user
    msg["To"] = user
    msg["Subject"] = Header(subject, "utf-8")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
        server.login(user, password)
        server.sendmail(user, [user], msg.as_string())


def fetch_events() -> tuple[int | None, list[dict]]:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    events_map: dict = {}
    total_count: int | None = None

    for page in range(1, 6):
        url = API_URL.format(today=today, page=page)
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))

        data = payload.get("data") or {}
        if isinstance(data.get("count"), int):
            total_count = data["count"]

        events = data.get("events") or []
        if not events:
            break

        for ev in events:
            periods = ev.get("periods") or [{}]
            key = ev.get("id") or f"{ev.get('name')}_{periods[0].get('periodStart')}"
            events_map.setdefault(key, ev)

        time.sleep(0.5)

    return total_count, list(events_map.values())


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def main() -> None:
    test_mode = os.environ.get("TEST_EMAIL", "false").lower() == "true"
    total_count, all_events = fetch_events()

    b2_events = []
    open_b2 = []
    april_or_later_b2 = []

    for ev in all_events:
        name = ev.get("name") or ""
        if not re.search(r"\bB2\b", name, re.IGNORECASE):
            continue

        periods = ev.get("periods") or [{}]
        start_raw = periods[0].get("periodStart") or "غير محدد"
        date_info = parse_date_info(start_raw)

        custom_tickets = ev.get("customTickets")
        free_spots = None
        if isinstance(custom_tickets, list) and len(custom_tickets) > 0:
            free_spots = sum(
                max(0, int(t.get("spots") or 0) - int(t.get("sold") or 0))
                for t in custom_tickets
                if t.get("enabled") is not False
            )
        elif isinstance(ev.get("places"), int):
            free_spots = ev["places"]

        is_full = (ev.get("full") is True) or (free_spots == 0)
        is_bookable = (
            ev.get("bookable") is not False
            and ev.get("closed") is not True
            and ev.get("status") != "canceled"
        )
        has_free_spot = (
            free_spots is not None and free_spots > 0 and is_bookable
        ) or ((not is_full) and ev.get("bookable") is True and free_spots != 0)

        summary = {
            "id": ev.get("id"),
            "month_name": date_info["month_name"],
            "formatted_date": date_info["formatted"],
            "free_spots": free_spots if free_spots is not None else ("متاح" if has_free_spot else 0),
        }
        b2_events.append(summary)
        if has_free_spot:
            open_b2.append(summary)
        if date_info["date_only"] >= "2027-04-01":
            april_or_later_b2.append(summary)

    print(
        f"Fetched: {len(all_events)} events | totalCount: {total_count} | "
        f"B2 found: {len(b2_events)} | Open B2: {len(open_b2)} | April+ B2: {len(april_or_later_b2)}"
    )

    if test_mode:
        months_covered = list(dict.fromkeys(e["month_name"] for e in b2_events if e["month_name"] != "غير محدد"))
        send_email(
            "✅ اختبار ناجح — مراقبة مواعيد telc B2 على GitHub Actions",
            (
                "السكريبت شغال 24 ساعة بنجاح.\n"
                f"• إجمالي المواعيد الحالية: {total_count}\n"
                f"• مواعيد B2 المرصودة حالياً: {len(b2_events)} (في شهور: {'، '.join(months_covered)})\n"
                f"• أماكن B2 فاضية دلوقتي: {len(open_b2)}\n\n"
                "أول ما يفضى أي ميعاد هيوصلك إيميل فوري باسم الشهر والتاريخ.\n"
                "🔗 https://telc-sis-akademie.com/telc-pruefungen/"
            ),
        )
        print("Test email sent successfully.")
        return

    count_increased = total_count is not None and total_count > BASELINE_COUNT
    has_alert = bool(open_b2 or april_or_later_b2 or count_increased)

    signature = json.dumps(
        {
            "open": sorted(f"{e['id']}:{e['free_spots']}" for e in open_b2),
            "april": sorted(str(e["id"]) for e in april_or_later_b2),
            "count": total_count if count_increased else BASELINE_COUNT,
        },
        sort_keys=True,
    )

    state = load_state()
    last_signature = state.get("last_signature")

    if has_alert and signature != last_signature:
        if open_b2:
            open_months = list(dict.fromkeys(s["month_name"] for s in open_b2 if s["month_name"] != "غير محدد"))
            if open_months:
                subject = f"🚨 في ميعاد فاضي لامتحان B2 في شهر {' و'.join(open_months)}!"
            else:
                subject = "🚨 في ميعاد فاضي لامتحان B2 دلوقتي!"
        elif april_or_later_b2:
            new_months = list(dict.fromkeys(s["month_name"] for s in april_or_later_b2 if s["month_name"] != "غير محدد"))
            subject = f"📅 مواعيد B2 جديدة نزلت في شهر {' و'.join(new_months)}!"
        else:
            subject = f"🔔 مواعيد جديدة نزلت على موقع SIS Akademie (الإجمالي {total_count})"

        lines = ["🚨 الحق احجز! في ميعاد فاضي دلوقتي لامتحان telc German B2:"] if open_b2 else ["📅 تحديث جديد في مواعيد امتحان telc German B2:"]

        if open_b2:
            lines.append("\n✅ المواعيد الفاضية المتاحة للحجز:")
            for s in open_b2:
                lines.append(f"• شهر {s['month_name']} — {s['formatted_date']} — المتاح: {s['free_spots']} مكان")

        if april_or_later_b2:
            lines.append("\n📅 مواعيد جديدة نزلت (شهر أبريل أو أحدث):")
            for s in april_or_later_b2:
                lines.append(f"• شهر {s['month_name']} — {s['formatted_date']} — المتاح: {s['free_spots']}")

        if count_increased:
            lines.append(f"\n🔔 إجمالي المواعيد على الموقع زاد إلى {total_count} (كان {BASELINE_COUNT}).")

        lines.append("\n🔗 رابط الحجز المباشر:\nhttps://telc-sis-akademie.com/telc-pruefungen/")

        send_email(subject, "\n".join(lines))
        save_state({"last_signature": signature})
        print("Alert email sent and state updated.")
    elif not has_alert and signature != last_signature:
        save_state({"last_signature": signature})
        print("No alert; state reset.")
    else:
        print("No new changes.")


if __name__ == "__main__":
    main()
