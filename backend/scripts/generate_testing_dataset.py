"""Generate a 20-user / 2000-transaction synthetic dataset for manual and exploratory
testing of the Bank Statement Analyzer. This is separate from sample_data's original
10-user fixture (which backend/tests/test_sample_dataset.py pins exactly) and from
generate_synthetic_dataset.py, which produced it. Nothing here is real financial data.
"""
import csv
import random
from calendar import monthrange
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "sample_data" / "testing_dataset"
MONTHS = [(2025, month) for month in range(1, 6)]
HEADERS = ["User ID", "Date", "Value Date", "Narration", "Debit", "Credit", "Balance", "Reference"]

EXPENSES = [
    ("UPI FOOD CAFE", 250, 1400),
    ("UPI GROCERY STORE", 700, 4200),
    ("METRO TRANSIT", 80, 450),
    ("ELECTRICITY BILL", 900, 3200),
    ("PHARMACY PURCHASE", 150, 2100),
    ("ONLINE SHOPPING", 300, 5200),
    ("FUEL STATION", 700, 3600),
    ("MOBILE BILL PAYMENT", 300, 1300),
    ("RESTAURANT PAYMENT", 400, 2400),
    ("ATM CASH WITHDRAWAL", 500, 3000),
    ("UPI HOUSEHOLD PAYMENT", 250, 1800),
]


def amount(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def credit_event(events, day, narration, value):
    events.append((day, narration, Decimal(0), amount(value)))


def debit_event(events, day, narration, value):
    events.append((day, narration, amount(value), Decimal(0)))


def marker_event(events, day, narration):
    events.append((day, narration, Decimal(0), Decimal(0)))


# Each profile returns (category, opening_balance, monthly_spend_range, scheduled_events_fn)
# scheduled_events_fn(month_number, rng) -> list[(day, narration, debit, credit)]

def profile_01(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY NORTHSTAR SERVICES", 70000)
    debit_event(events, 5, "NACH HOME LOAN LENDER ONE", 20000)
    debit_event(events, 3, "RENT PAYMENT LANDLORD ONE", 15000)
    return events


def profile_02(month_number, rng):
    events = []
    credit_event(events, 2, "INVOICE PAYMENT CLIENT STUDIO", 54000)
    debit_event(events, 6, "RENT PAYMENT", 13000)
    return events


def profile_03(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY GOVT TREASURY", 61000)
    debit_event(events, 5, "NACH CAR LOAN LENDER THREE", 9800)
    return events


def profile_04(month_number, rng):
    events = []
    credit_event(events, 3, "UPI CREDIT CLIENT PAYMENT SHOP FOUR", 48000)
    debit_event(events, 7, "RENT PAYMENT", 12500)
    return events


def profile_05(month_number, rng):
    events = []
    credit_event(events, 1, "PENSION CREDIT TREASURY", 32000)
    debit_event(events, 4, "ELECTRICITY BILL", 1800)
    debit_event(events, 10, "MOBILE BILL PAYMENT", 600)
    return events


def profile_06(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY CEDARWOOD RETAIL", 56000)
    debit_event(events, 5, "NACH PERSONAL LOAN LENDER SIX", 13500)
    if month_number == 2:
        marker_event(events, 6, "NACH RETURN PERSONAL LOAN INSUFFICIENT BALANCE")
    return events


def profile_07(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY HARBOR LOGISTICS", 58000)
    debit_event(events, 5, "NACH PERSONAL LOAN LENDER SEVEN", 15200)
    if month_number == 3:
        credit_event(events, 14, "CASH DEPOSIT FAMILY GIFT", 42000)
    return events


def profile_08(month_number, rng):
    events = []
    if month_number in (1, 3, 5):
        credit_event(events, 2, f"UPI CREDIT PROJECT {month_number}", [38000, 61000, 44000][(month_number - 1) // 2])
    debit_event(events, 8, "RENT PAYMENT", 11000)
    return events


def profile_09(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY BRIGHTPATH MEDIA", 49000)
    debit_event(events, 5, "NACH CONSUMER LOAN LENDER NINE", 10200)
    for day in (26, 27, 28):
        marker_event(events, day, "LOW BUFFER PERIOD END")
    return events


def profile_10(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY FIELDSTONE CORP", 51000)
    credit_event(events, 15, "OWN ACCOUNT TRANSFER SAVINGS", 10000)
    debit_event(events, 16, "OWN ACCOUNT TRANSFER SAVINGS", 10000)
    debit_event(events, 5, "NACH HOME LOAN LENDER TEN", 14000)
    return events


def profile_11(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY QUARTZ ENGINEERING", 64000)
    debit_event(events, 5, "NACH HOME LOAN LENDER ELEVEN", 17500)
    if month_number == 4:
        credit_event(events, 11, "SALE PROCEEDS USED VEHICLE", 55000)
        debit_event(events, 12, "UPI TRANSFER OUTGOING", 46000)
    return events


def profile_12(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY GRANITE HOLDINGS", 60000)
    debit_event(events, 5, "NACH HOME LOAN LENDER TWELVE A", 22000)
    debit_event(events, 7, "ECS PERSONAL LOAN LENDER TWELVE B", 18500)
    debit_event(events, 9, "NACH VEHICLE LOAN LENDER TWELVE C", 9800)
    return events


def profile_13(month_number, rng):
    events = []
    for day in (3, 9, 16, 23):
        credit_event(events, day, "CASH DEPOSIT BRANCH COUNTER", rng.randint(9200, 9800))
    return events


def profile_14(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY REDLINE MOTORS", 53000)
    debit_event(events, 5, "NACH HOME LOAN LENDER FOURTEEN", 16500)
    marker_event(events, 6, "NACH RETURN HOME LOAN INSUFFICIENT BALANCE")
    if month_number in (2, 4):
        marker_event(events, 7, "ECS RETURN HOME LOAN INSUFFICIENT BALANCE")
    return events


def profile_15(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY SILVERPINE TRADING", 45000)
    for day, cday in ((8, 9), (17, 18), (24, 25)):
        amt = rng.randint(28000, 46000)
        credit_event(events, day, "CASH DEPOSIT UNUSUAL", amt)
        debit_event(events, cday, "UPI TRANSFER OUTGOING", int(amt * 0.9))
    return events


def profile_16(month_number, rng):
    events = []
    credit_event(events, 1, "IRREGULAR GIG CREDIT", 9000)
    debit_event(events, 3, "RENT PAYMENT", 12000)
    debit_event(events, 5, "NACH CONSUMER LOAN LENDER SIXTEEN", 6500)
    marker_event(events, 6, "NACH RETURN CONSUMER LOAN INSUFFICIENT BALANCE")
    return events


def profile_17(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY OAKFIELD MANUFACTURING", 47000)
    debit_event(events, 5, "NACH HOME LOAN LENDER SEVENTEEN", 19500)
    marker_event(events, 10, "CHQ RTN CTS RETURN INSUFFICIENT FUNDS")
    if month_number in (2, 3, 4):
        marker_event(events, 11, "CHQ RTN CTS RETURN INSUFFICIENT FUNDS")
    return events


def profile_18(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY COPPERLINE RETAIL", 50000)
    debit_event(events, 5, "NACH HOME LOAN LENDER EIGHTEEN A", 13500)
    debit_event(events, 9, "ECS PERSONAL LOAN LENDER EIGHTEEN B", 9800)
    for day in (14, 21):
        credit_event(events, day, "CASH DEPOSIT BRANCH COUNTER", rng.randint(9000, 9900))
    if month_number == 3:
        marker_event(events, 6, "NACH RETURN HOME LOAN INSUFFICIENT BALANCE")
    if month_number == 5:
        credit_event(events, 17, "CASH DEPOSIT UNUSUAL", 48000)
        debit_event(events, 18, "UPI TRANSFER OUTGOING", 43000)
    return events


def profile_19(month_number, rng):
    events = []
    credit_event(events, 1, "SALARY LOW MARGIN WORKS", 42000)
    debit_event(events, 5, "NACH HOME LOAN LENDER NINETEEN A", 16000)
    debit_event(events, 7, "ECS PERSONAL LOAN LENDER NINETEEN B", 12500)
    debit_event(events, 9, "NACH CONSUMER LOAN LENDER NINETEEN C", 8200)
    if month_number == 4:
        marker_event(events, 10, "NACH RETURN CONSUMER LOAN INSUFFICIENT BALANCE")
    return events


def profile_20(month_number, rng):
    events = []
    credit_event(events, 1, "IRREGULAR CASH BUSINESS CREDIT", 8000)
    debit_event(events, 3, "RENT PAYMENT", 11000)
    debit_event(events, 5, "NACH HOME LOAN LENDER TWENTY", 15500)
    marker_event(events, 6, "NACH RETURN HOME LOAN INSUFFICIENT BALANCE")
    marker_event(events, 12, "CHQ RTN CTS RETURN INSUFFICIENT FUNDS")
    for day, cday in ((16, 17),):
        amt = rng.randint(30000, 40000)
        credit_event(events, day, "CASH DEPOSIT UNUSUAL", amt)
        debit_event(events, cday, "UPI TRANSFER OUTGOING", int(amt * 0.85))
    return events


PROFILES = {
    1: ("CLEAN", 55000, profile_01),
    2: ("CLEAN", 40000, profile_02),
    3: ("CLEAN", 65000, profile_03),
    4: ("CLEAN", 30000, profile_04),
    5: ("CLEAN", 50000, profile_05),
    6: ("MIXED", 42000, profile_06),
    7: ("MIXED", 46000, profile_07),
    8: ("MIXED", 38000, profile_08),
    9: ("MIXED", 15000, profile_09),
    10: ("MIXED", 44000, profile_10),
    11: ("MIXED", 52000, profile_11),
    12: ("MIXED", 58000, profile_12),
    13: ("MALICIOUS", 12000, profile_13),
    14: ("MALICIOUS", 36000, profile_14),
    15: ("MALICIOUS", 30000, profile_15),
    16: ("MALICIOUS", 4000, profile_16),
    17: ("MALICIOUS", 32000, profile_17),
    18: ("MALICIOUS", 34000, profile_18),
    19: ("MALICIOUS", 28000, profile_19),
    20: ("MALICIOUS", 3500, profile_20),
}


def generate_user(user_number: int, rng: random.Random) -> list[dict]:
    category, opening, events_fn = PROFILES[user_number]
    user_id = f"test_user_{user_number:02d}"
    balance = amount(opening)
    rows = []
    sequence = 0

    for year, month in MONTHS:
        events = events_fn(month, rng)
        used_days = {event[0] for event in events}
        max_day = min(28, monthrange(year, month)[1])
        candidates = [day for day in range(1, max_day + 1) if day not in used_days]
        fill_count = max(0, 20 - len(events))
        extra_days = rng.sample(candidates, min(fill_count, len(candidates)))
        for day in extra_days:
            narration, minimum, maximum = rng.choice(EXPENSES)
            events.append((day, narration, amount(rng.randint(minimum, maximum)), Decimal(0)))

        for day, narration, debit, credit in sorted(events, key=lambda item: item[0]):
            transaction_date = date(year, month, day)
            balance += credit - debit
            sequence += 1
            rows.append(
                {
                    "User ID": user_id,
                    "Date": transaction_date.isoformat(),
                    "Value Date": transaction_date.isoformat(),
                    "Narration": narration,
                    "Debit": f"{debit:.2f}",
                    "Credit": f"{credit:.2f}",
                    "Balance": f"{balance:.2f}",
                    "Reference": f"TST-{user_number:02d}-{sequence:04d}",
                }
            )
    return rows[:100]


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261209)
    all_rows = []
    for user_number in range(1, 21):
        rows = generate_user(user_number, rng)
        assert len(rows) == 100, f"user {user_number} produced {len(rows)} rows"
        path = OUTPUT / f"test_user_{user_number:02d}.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, fieldnames=HEADERS)
            writer.writeheader()
            writer.writerows(rows)
        all_rows.extend(rows)
        print(f"{path.relative_to(ROOT)}: {len(rows)} rows ({PROFILES[user_number][0]})")

    combined_path = OUTPUT / "combined_2000_transactions.csv"
    with combined_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(all_rows)
    print(f"{combined_path.relative_to(ROOT)}: {len(all_rows)} rows total")


if __name__ == "__main__":
    main()
