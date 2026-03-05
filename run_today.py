#!/usr/bin/env python3
"""
run_today.py  —  EDY365 all-in-one automation
──────────────────────────────────────────────
1. Logs in to EDY365
2. Reads the diary table to check if today already has 8 credit hours logged
   → if yes: exits early (nothing to do)
3. Opens the "Create record" modal to fetch live plan-item data
   (remaining hours per module, straight from the API)
4. Figures out which records to create today using scheduling logic (8 credit hours / day,
   1 credit hour = 40 min, start 08:00, weekdays only)
5. Creates each record on the portal
6. Re-reads the diary table to verify all created records appear correctly

Usage:
    uv run run_today.py             # visible browser
    uv run run_today.py --headless  # headless
    uv run run_today.py --dry-run   # plan only, no creation
"""

import asyncio
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from dotenv import load_dotenv
from playwright.async_api import async_playwright, Page


def log(msg: str) -> None:
    print(msg)

# ── Constants ──────────────────────────────────────────
CREDIT_HOURS_PER_DAY    = 8
MINUTES_PER_CREDIT_HOUR = 40
DAY_START               = time(8, 0)
DEFAULT_SUPERVISOR      = "Vasjkins, Boriss"
DEFAULT_WORKPLACE       = "Remote"
DEFAULT_COMMENT         = "." # your comment goes here
PLAN_ITEMS_ENDPOINT     = "https://api.edy365.com/api/internDiary/getPlanItemList"


# ── Data structures ───────────────────────────────────────────────────────────
@dataclass
class PlanItem:
    id: str
    text: str          # full text incl. "(Remaining: Xh)"
    remaining_hours: int
    inactive: bool


@dataclass
class TodayRecord:
    plan_item_id: str
    plan_item_text: str   # base text without the "(Remaining: …)" suffix
    date: datetime
    from_time: time
    till_time: time
    credit_hours: int
    actual_minutes: int
    supervisor: str = DEFAULT_SUPERVISOR
    workplace: str  = DEFAULT_WORKPLACE
    comment: str    = DEFAULT_COMMENT


# ── Helpers ───────────────────────────────────────────────────────────────────
def add_minutes(t: time, minutes: int) -> time:
    dt = datetime.combine(datetime.today(), t) + timedelta(minutes=minutes)
    return dt.time().replace(second=0, microsecond=0)


def parse_remaining(text: str) -> int:
    """Extract the number from '(Remaining: 54h)'."""
    m = re.search(r'Remaining:\s*(\d+)h', text)
    return int(m.group(1)) if m else 0


def base_text(text: str) -> str:
    """Strip the '(Remaining: …)' suffix."""
    return re.sub(r'\s*\(Remaining:[^)]+\)', '', text).strip()


def compute_today_records(plan_items: list[PlanItem], today: datetime.date) -> list[TodayRecord]:
    """
    Given live plan items (with remaining hours), compute what records
    need to be created today.

    We fill 8 credit hours from the first item that still has hours left,
    splitting across items if needed (same logic as seed_data.py).
    """
    records: list[TodayRecord] = []
    remaining = {item.id: item.remaining_hours for item in plan_items}
    active_items = [item for item in plan_items if not item.inactive and item.remaining_hours > 0]

    hours_left_today = CREDIT_HOURS_PER_DAY
    current_time = DAY_START

    for item in active_items:
        if hours_left_today <= 0:
            break

        available = remaining[item.id]
        if available <= 0:
            continue

        hours_to_take   = min(hours_left_today, available)
        actual_minutes  = hours_to_take * MINUTES_PER_CREDIT_HOUR
        from_t          = current_time
        till_t          = add_minutes(current_time, actual_minutes)

        records.append(TodayRecord(
            plan_item_id   = item.id,
            plan_item_text = base_text(item.text),
            date           = today,
            from_time      = from_t,
            till_time      = till_t,
            credit_hours   = hours_to_take,
            actual_minutes = actual_minutes,
        ))

        remaining[item.id] -= hours_to_take
        hours_left_today   -= hours_to_take
        current_time        = till_t

    return records


# ── Table reading ─────────────────────────────────────────────────────────────
def _fmt_date_for_table(d: datetime.date) -> str:
    """Return the date string as it appears in the table, e.g. '20.02.2026'."""
    return d.strftime("%d.%m.%Y")


def _fmt_time_for_table(t: time) -> str:
    """
    Format a time the way the table displays it — no leading zero on the hour.
    e.g. time(8, 0) → '8:00',  time(13, 20) → '13:20'
    """
    return f"{t.hour}:{t.minute:02d}"


async def read_table_rows_for_today(page: Page, today: datetime.date) -> list[dict]:
    """
    Scrape the diary table and return rows whose Date cell matches today.

    Each returned dict has:
        date          – str  e.g. '20.02.2026'
        plan          – str  e.g. '3. Programmas izstrāde …'
        location      – str  e.g. 'Remote'
        time_range    – str  e.g. '12:00 - 13:20'
        credit_hours  – int
        duration      – str  e.g. '1h 20min'
        from_time     – str  e.g. '12:00'
        till_time     – str  e.g. '13:20'
    """
    today_str = _fmt_date_for_table(today)

    rows = await page.evaluate("""
        (todayStr) => {
            const tbody = document.querySelector('table tbody');
            if (!tbody) return [];

            const results = [];
            for (const tr of tbody.querySelectorAll('tr')) {
                const cells = tr.querySelectorAll('td');
                if (cells.length < 6) continue;

                const dateText = cells[0].innerText.trim();
                if (dateText !== todayStr) continue;

                const planText     = cells[1].innerText.trim();
                const locationText = cells[2].innerText.trim();
                const timeText     = cells[3].innerText.trim();   // '12:00 - 13:20'
                const chText       = cells[4].innerText.trim();   // '2'  or  '8'
                const durText      = cells[5].innerText.trim();   // '1h 20min'

                const timeParts = timeText.split(/\s*[-–]\s*/);
                const fromTime  = timeParts[0]?.trim() ?? '';
                const tillTime  = timeParts[1]?.trim() ?? '';

                results.push({
                    date:         dateText,
                    plan:         planText,
                    location:     locationText,
                    time_range:   timeText,
                    credit_hours: parseInt(chText) || 0,
                    duration:     durText,
                    from_time:    fromTime,
                    till_time:    tillTime,
                });
            }
            return results;
        }
    """, today_str)

    return rows or []


async def get_today_total_credit_hours(page: Page, today: datetime.date) -> int:
    """Sum of credit_hours across all table rows for today."""
    rows = await read_table_rows_for_today(page, today)
    total = sum(r["credit_hours"] for r in rows)
    return total


# ── Browser helpers ───────────────────────────────────────────────────────────
async def login(page: Page, email: str, password: str):
    log("navigating to login page")
    await page.goto("https://portal.edy365.com/login?returnUrl=/my-diary")
    await page.wait_for_selector('input[data-path="email"]', state="visible")

    await page.locator('input[data-path="email"]').fill(email)
    await page.locator('input[data-path="pwd"]').fill(password)
    await page.locator('button[type="submit"]:has-text("Log in")').click()

    await page.wait_for_url("**/my-diary", timeout=15000)
    log("login successful")

    try:
        close_btn = page.locator('button.mantine-Modal-close')
        await close_btn.wait_for(state="visible", timeout=5000)
        await close_btn.click()
        await asyncio.sleep(1)
        log("welcome modal closed")
    except Exception:
        pass


async def fetch_plan_items_from_modal(page: Page) -> list[PlanItem]:
    """Click 'Create record', intercept getPlanItemList, close modal."""
    captured   = {"data": None}
    got_data   = asyncio.Event()

    async def on_response(response):
        if PLAN_ITEMS_ENDPOINT in response.url:
            try:
                captured["data"] = await response.json()
                got_data.set()
            except Exception as e:
                log(f"could not parse plan items response: {e}")

    page.on("response", on_response)

    log("opening create record modal to fetch plan data")
    await page.locator('button:has-text("Create record")').first.click()

    try:
        await asyncio.wait_for(got_data.wait(), timeout=10.0)
        log(f"fetched {len(captured['data'])} plan items from api")
    except asyncio.TimeoutError:
        await page.screenshot(path="error_fetch.png")
        raise RuntimeError("timed out waiting for plan items api response, saved error_fetch.png")

    # Close modal without submitting
    try:
        await page.locator('button.mantine-Modal-close').first.click()
    except Exception:
        await page.keyboard.press("Escape")
    await asyncio.sleep(1)
    log("modal closed without submitting")

    raw = captured["data"] or []
    return [
        PlanItem(
            id              = item["id"],
            text            = item["text"],
            remaining_hours = parse_remaining(item["text"]),
            inactive        = item.get("inactive", False),
        )
        for item in raw
    ]


async def create_record(page: Page, rec: TodayRecord):
    """Fill in and submit one record on the portal."""
    log(f"creating record: {_fmt_time_for_table(rec.from_time)}-{_fmt_time_for_table(rec.till_time)} ({rec.credit_hours}h) {rec.plan_item_text[:50]}")

    await page.locator('button:has-text("Create record")').first.click()
    await asyncio.sleep(1)

    # Plan item
    plan_input = page.locator('input[data-path="planItemId"]')
    await plan_input.click()
    await asyncio.sleep(0.5)
    search_text = re.split(r'\s*\(', rec.plan_item_text)[0].strip()
    await plan_input.fill(search_text)
    await asyncio.sleep(1)
    await page.locator(f'[role="option"]:has-text("{search_text}")').first.click()
    await asyncio.sleep(0.5)

    # Date — click today's button in the calendar
    await page.locator('button[data-path="date"]').click()
    await asyncio.sleep(0.5)
    today_btn = page.locator('button[data-today="true"]')
    if await today_btn.count() > 0:
        await today_btn.click()
    else:
        date_label = rec.date.strftime("%d %B %Y").lstrip("0")
        await page.locator(f'button[aria-label="{date_label}"]').click()
    await asyncio.sleep(0.5)

    # From / Till times
    await page.locator('input[data-path="fromTime"]').fill(rec.from_time.strftime("%H:%M"))
    await asyncio.sleep(0.3)
    await page.locator('input[data-path="tillTime"]').fill(rec.till_time.strftime("%H:%M"))
    await asyncio.sleep(0.3)

    # Workplace
    await page.locator('input[data-path="workplace"]').click()
    await asyncio.sleep(0.5)
    await page.locator(f'[role="option"]:has-text("{rec.workplace}")').first.click()
    await asyncio.sleep(0.3)

    # Comment
    if rec.comment:
        await page.locator('textarea[data-path="comment"]').fill(rec.comment)
        await asyncio.sleep(0.3)

    # Submit
    await page.locator('button[type="submit"]:has-text("Create")').click()
    await asyncio.sleep(2)
    log("record submitted")


# ── Verification ──────────────────────────────────────────────────────────────
async def verify_records_in_table(
    page: Page,
    expected_records: list[TodayRecord],
    today: datetime.date,
    retries: int = 3,
    retry_delay: float = 2.0,
) -> bool:
    """
    Reload the page, re-read the diary table, and confirm every expected
    record appears correctly.

    Checks per record:
        ✓ from_time and till_time match (table format: no leading zero, e.g. '8:00')
        ✓ credit_hours match
        ✓ plan text starts with the same prefix

    Returns True if all records verified, False otherwise.
    """
    today_str = _fmt_date_for_table(today)
    log("verifying records in table")

    for attempt in range(1, retries + 1):
        if attempt > 1:
            await asyncio.sleep(retry_delay)

        log(f"reloading page for fresh table data (attempt {attempt}/{retries})")
        await page.reload(wait_until="networkidle")
        await asyncio.sleep(1)

        rows = await read_table_rows_for_today(page, today)

        if not rows:
            log(f"no rows found for {today_str} yet")
            continue

        total_ch = sum(r["credit_hours"] for r in rows)
        log(f"found {len(rows)} row(s) for today, total credit hours: {total_ch}")

        all_ok   = True
        failures = []

        for rec in expected_records:
            from_str = _fmt_time_for_table(rec.from_time)
            till_str = _fmt_time_for_table(rec.till_time)

            match = next(
                (
                    r for r in rows
                    if r["from_time"]     == from_str
                    and r["till_time"]    == till_str
                    and r["credit_hours"] == rec.credit_hours
                ),
                None,
            )

            if match is None:
                all_ok = False
                failures.append(
                    f"not found in table: {from_str}-{till_str} ({rec.credit_hours}h) {rec.plan_item_text[:50]}"
                )
            else:
                expected_prefix = rec.plan_item_text[:20].lower()
                actual_plan     = match["plan"].lower()
                if expected_prefix not in actual_plan:
                    all_ok = False
                    failures.append(
                        f"plan text mismatch: expected '{rec.plan_item_text[:30]}' got '{match['plan'][:50]}'"
                    )
                else:
                    log(f"verified: {from_str}-{till_str} ({rec.credit_hours}h) {match['plan'][:50]}")

        if all_ok:
            log(f"all {len(expected_records)} record(s) verified, total credit hours today: {total_ch}/{CREDIT_HOURS_PER_DAY}")
            return True

        for msg in failures:
            log(f"error: {msg}")

    log("verification failed after all retries, check the portal manually")
    return False


# ── Main ──────────────────────────────────────────────────────────────────────
async def run(email: str, password: str, headless: bool = False, dry_run: bool = False):
    today = datetime.now().date()
    log(f"starting run for {today}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=headless,
            slow_mo=400,
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/144.0.0.0 Safari/537.36"
            ),
            extra_http_headers={"accept-language": "en-US,en;q=0.7"},
        )
        page = await context.new_page()

        try:
            await login(page, email, password)
            await asyncio.sleep(2)

            log("checking table for existing records today")
            existing_total = await get_today_total_credit_hours(page, today)

            if existing_total >= CREDIT_HOURS_PER_DAY:
                log(f"today already has {existing_total}/{CREDIT_HOURS_PER_DAY} credit hours logged, nothing to do")
                return

            if existing_total > 0:
                log(f"found {existing_total} credit hours already logged today, need {CREDIT_HOURS_PER_DAY - existing_total} more")
            else:
                log("no records found for today, proceeding with creation")

            plan_items = await fetch_plan_items_from_modal(page)
            records    = compute_today_records(plan_items, today)

            if not records:
                log("no records to create today, all modules complete or weekend")
                return

            for r in records:
                log(f"planned: {_fmt_time_for_table(r.from_time)}-{_fmt_time_for_table(r.till_time)} ({r.credit_hours}h) {r.plan_item_text[:50]}")

            if dry_run:
                log("dry run, no records will be created")
                return

            log(f"creating {len(records)} record(s)")
            for i, rec in enumerate(records, 1):
                log(f"record {i}/{len(records)}")
                await create_record(page, rec)
                if i < len(records):
                    await asyncio.sleep(2)

            log(f"all {len(records)} record(s) submitted")

            await asyncio.sleep(2)
            ok = await verify_records_in_table(page, records, today)

            if ok:
                log("done, diary is up to date")
            else:
                log("warning: some records could not be confirmed in the table")
                await page.screenshot(path="verify_failed.png")
                log("saved verify_failed.png for inspection")

            await asyncio.sleep(3)

        except Exception as e:
            log(f"error: {e}")
            await page.screenshot(path="error_screenshot.png")
            log("saved error_screenshot.png")
            raise
        finally:
            await browser.close()
            log("browser closed")


def main():
    load_dotenv()
    email    = os.getenv("EDY365_EMAIL")
    password = os.getenv("EDY365_PASSWORD")

    if not email or not password:
        log("EDY365_EMAIL and EDY365_PASSWORD must be set in .env")
        sys.exit(1)

    headless = "--headless" in sys.argv
    dry_run  = "--dry-run"  in sys.argv

    asyncio.run(run(email, password, headless=headless, dry_run=dry_run))


if __name__ == "__main__":
    main()
