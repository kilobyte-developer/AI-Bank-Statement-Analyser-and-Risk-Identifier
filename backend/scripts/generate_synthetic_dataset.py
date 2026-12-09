import csv
import random
from calendar import monthrange
from datetime import date
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "sample_data"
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


def amount(value: int | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def scheduled_events(user_number: int, month_number: int, rng: random.Random) -> list[tuple[int, str, Decimal, Decimal]]:
    events = []
    def credit(day: int, narration: str, value: int | float):
        events.append((day, narration, Decimal(0), amount(value)))

    def debit(day: int, narration: str, value: int | float):
        events.append((day, narration, amount(value), Decimal(0)))

    if user_number == 1:
        credit(1, "SALARY NORTHSTAR SERVICES", 68000)
        debit(5, "NACH HOME LOAN LENDER ONE", 18500)
    elif user_number == 2:
        credit(1, "INVOICE PAYMENT ACME STUDIO", 52000 + month_number * 1200)
        debit(5, "NACH BUSINESS LOAN LENDER TWO", 12500)
    elif user_number == 3:
        if month_number in (1, 3, 5):
            credit(2, f"UPI CREDIT PROJECT {month_number}", [40000, 62000, 45000][(month_number - 1) // 2])
    elif user_number == 4:
        credit(1, "SALARY MAPLE SYSTEMS", 59000)
        debit(5, "NACH PERSONAL LOAN LENDER FOUR", 14500)
        if month_number == 2:
            events.append((15, "NACH RETURN PERSONAL LOAN INSUFFICIENT BALANCE", Decimal(0), Decimal(0)))
            events.append((20, "CHQ RTN CTS RETURN", Decimal(0), Decimal(0)))
    elif user_number == 5:
        credit(1, "SALARY RIVERBANK DESIGN", 56000)
        debit(5, "NACH CAR LOAN LENDER FIVE", 11200)
        for day in (8, 9, 10):
            credit(day, "SHOP REFUND CARD REVERSAL", 500)
        if month_number == 3:
            credit(13, "CASH DEPOSIT UNUSUAL", 60000)
            debit(14, "UPI TRANSFER OUTGOING", 52000)
    elif user_number == 6:
        credit(1, "IRREGULAR TEMP WORK CREDIT", 16000)
        debit(5, "RENT PAYMENT", 12000)
        events.append((28, "STATEMENT PERIOD END", Decimal(0), Decimal(0)))
    elif user_number == 7:
        credit(1, "SALARY CEDAR LOGISTICS", 82000)
        debit(5, "NACH HOME LOAN LENDER SEVEN", 22000)
        debit(10, "ECS VEHICLE LOAN LENDER SEVEN", 9800)
    elif user_number == 8:
        credit(1, "OWN ACCOUNT TRANSFER SAVINGS", 35000)
        debit(5, "RENT PAYMENT", 14500)
    elif user_number == 9:
        credit(1, "CASH DEPOSIT LOCAL BUSINESS", 40000 + month_number * 500)
        debit(5, "NACH EQUIPMENT LOAN LENDER NINE", 8500)
    elif user_number == 10:
        debit(5, "RENT PAYMENT", 17000)
        debit(10, "CREDIT CARD PAYMENT", 9500)

    return events


def opening_balance(user_number: int) -> Decimal:
    return amount({1: 42000, 2: 35000, 3: 60000, 4: 26000, 5: 48000, 6: 25500, 7: 60000, 8: 60000, 9: 24000, 10: 3200}[user_number])


def monthly_spend_range(user_number: int) -> tuple[int, int]:
    if user_number == 6:
        return (529, 530)
    if user_number == 10:
        return (1700, 4200)
    return (280, 2600)


def generate_user(user_number: int, rng: random.Random) -> list[dict]:
    user_id = f"synthetic_user_{user_number:02d}"
    balance = opening_balance(user_number)
    rows = []
    sequence = 0

    for year, month in MONTHS:
        events = scheduled_events(user_number, month, rng)
        used_days = {event[0] for event in events}
        candidates = [day for day in range(1, min(29, monthrange(year, month)[1] + 1)) if day not in used_days]
        if user_number == 6:
            extra_days = [day for day in range(2, 20) if day not in used_days]
        else:
            extra_days = rng.sample(candidates, 20 - len(events))
        low, high = monthly_spend_range(user_number)
        for day in extra_days:
            narration, minimum, maximum = rng.choice(EXPENSES)
            events.append((day, narration, amount(rng.randint(low, high) if user_number in (6, 10) else rng.randint(minimum, maximum)), Decimal(0)))

        for day, narration, debit, credit in sorted(events):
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
                    "Reference": f"SYN-{user_number:02d}-{sequence:04d}",
                }
            )
    return rows


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261208)
    total = 0
    for user_number in range(1, 11):
        rows = generate_user(user_number, rng)
        path = OUTPUT / f"synthetic_user_{user_number:02d}.csv"
        with path.open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, fieldnames=HEADERS)
            writer.writeheader()
            writer.writerows(rows)
        total += len(rows)
        print(f"{path.relative_to(ROOT)}: {len(rows)} transactions")
    print(f"Generated {total} synthetic transactions for 10 users.")


if __name__ == "__main__":
    main()
