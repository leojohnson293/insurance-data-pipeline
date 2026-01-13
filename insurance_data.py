import os
import csv
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Dict, List, Tuple, Optional

# Optional but recommended: pip install faker
try:
    from faker import Faker
    faker = Faker("en_GB")
except Exception:
    faker = None

# -----------------------
# Config
# -----------------------
@dataclass
class Config:
    out_dir: str = "out"
    seed: int = 42

    n_customers: int = 5000
    n_policies: int = 7000

    # Generate multiple "ingest days" to simulate daily loads (and late arrivals)
    start_ingest_date: date = date(2026, 1, 1)
    n_ingest_days: int = 14

    # Claims settings
    claim_rate_per_policy_per_year: float = 0.10  # 10% of policies have a claim in a year
    max_claims_per_policy: int = 3

    # Messiness knobs
    pct_duplicate_claim_rows: float = 0.008   # 0.8%
    pct_invalid_fk_claim_rows: float = 0.004  # 0.4%
    pct_missing_fields_claim_rows: float = 0.015  # 1.5%

    # Policy/customer SCD changes across ingest days
    daily_policy_change_rate: float = 0.006   # 0.6% of policies mutate per day
    daily_customer_change_rate: float = 0.004 # 0.4% of customers mutate per day


cfg = Config()

random.seed(cfg.seed)

# -----------------------
# Helpers
# -----------------------
def ensure_dir(p: str) -> None:
    os.makedirs(p, exist_ok=True)

def iso(d: date) -> str:
    return d.isoformat()

def iso_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")

def rand_date(start: date, end: date) -> date:
    # inclusive bounds
    delta = (end - start).days
    return start + timedelta(days=random.randint(0, max(delta, 0)))

def choice_weighted(items: List[Tuple[str, float]]) -> str:
    r = random.random() * sum(w for _, w in items)
    upto = 0.0
    for item, w in items:
        upto += w
        if upto >= r:
            return item
    return items[-1][0]

def lognormal_amount(mu: float, sigma: float, min_val: float = 50.0, max_val: float = 50000.0) -> float:
    # lognormal in £
    val = random.lognormvariate(mu, sigma)
    return float(max(min(val, max_val), min_val))

def maybe_null(val, p: float):
    return "" if random.random() < p else val

def make_id(prefix: str, n: int) -> str:
    return f"{prefix}{n:08d}"

# -----------------------
# Reference data
# -----------------------
PRODUCTS = [
    ("MOTOR_STD", "Motor Standard", "Motor", 420.0),
    ("MOTOR_PREM", "Motor Premium", "Motor", 620.0),
    ("HOME_STD", "Home Standard", "Home", 260.0),
    ("HOME_PREM", "Home Premium", "Home", 380.0),
    ("TRAVEL", "Travel", "Travel", 95.0),
    ("PET", "Pet", "Pet", 180.0),
]

CLAIM_TYPES = [
    ("MOTOR_COLL", "Motor Collision", "Med"),
    ("MOTOR_THEFT", "Motor Theft", "Med"),
    ("HOME_WATER", "Home Water Damage", "Med"),
    ("HOME_FIRE", "Home Fire", "High"),
    ("TRAVEL_MED", "Travel Medical", "Med"),
    ("PET_VET", "Pet Vet", "Low"),
]

REGIONS = [
    ("AB", "Scotland", 1.05),
    ("BS", "South West", 1.00),
    ("B", "West Midlands", 1.10),
    ("E", "East of England", 1.02),
    ("G", "Scotland", 1.08),
    ("L", "North West", 1.12),
    ("M", "North West", 1.10),
    ("N", "London", 1.18),
    ("SW", "London", 1.22),
    ("SE", "South East", 1.06),
    ("S", "Yorkshire", 1.08),
]

LOSS_CAUSES = ["Weather", "Accident", "Theft", "WaterLeak", "Fire", "Medical", "Other"]

def random_postcode() -> str:
    # simple UK-ish postcode generator
    prefix, region, _ = random.choice(REGIONS)
    if faker:
        # faker has postcodes; but keep a predictable prefix for geo ref
        pc = faker.postcode()
        return prefix + pc[2:]
    # fallback
    return f"{prefix}{random.randint(1,9)} {random.randint(0,9)}{random.choice('ABCDEFGH')}{random.choice('ABCDEFGH')}"

def postcode_prefix(pc: str) -> str:
    # take first 1-2 letters as prefix (rough)
    letters = "".join([c for c in pc if c.isalpha()])
    return letters[:2] if len(letters) >= 2 else letters[:1]

# -----------------------
# Base entities
# -----------------------
def gen_customers(n: int, created_start: date, created_end: date) -> List[Dict]:
    customers = []
    for i in range(1, n + 1):
        cid = make_id("C", i)
        if faker:
            fn = faker.first_name()
            ln = faker.last_name()
            dob = faker.date_of_birth(minimum_age=18, maximum_age=85)
            email = f"{fn.lower()}.{ln.lower()}{random.randint(1,999)}@example.com"
            phone = faker.phone_number()
            city = faker.city()
        else:
            fn = random.choice(["John","Sarah","Amir","Elena","Priya","Tom","Mia","Alex"])
            ln = random.choice(["Smith","Brown","Wilson","Taylor","Khan","Singh","Jones","Miller"])
            dob = date(1980, 1, 1) + timedelta(days=random.randint(18*365, 85*365))
            email = f"{fn.lower()}.{ln.lower()}{random.randint(1,999)}@example.com"
            phone = f"07{random.randint(100000000,999999999)}"
            city = random.choice(["London","Bristol","Manchester","Leeds","Edinburgh","Birmingham"])
        pc = random_postcode()
        created = rand_date(created_start, created_end)
        updated = created
        customers.append({
            "customer_id": cid,
            "first_name": fn,
            "last_name": ln,
            "date_of_birth": dob.isoformat(),
            "email": email,
            "phone": phone,
            "postcode": pc,
            "city": city,
            "region": next((r for p,r,_ in REGIONS if pc.startswith(p)), "Unknown"),
            "created_date": created.isoformat(),
            "updated_at": iso_dt(datetime.combine(updated, datetime.min.time())),
            "is_active": "true"
        })
    return customers

def gen_policies(n: int, customers: List[Dict], policy_start_min: date, policy_start_max: date) -> List[Dict]:
    policies = []
    for i in range(1, n + 1):
        pid = make_id("P", i)
        cust = random.choice(customers)
        prod_code, _, lob, base = random.choice(PRODUCTS)
        start = rand_date(policy_start_min, policy_start_max)
        # 1-year policies mostly
        end = start + timedelta(days=365)
        status = "Active"
        coverage_limit = random.choice([5000, 10000, 25000, 50000, 100000])
        deductible = random.choice([100, 250, 500, 1000])
        # premium influenced by region risk and product base
        pc = cust["postcode"]
        geo_mult = next((m for p,_,m in REGIONS if pc.startswith(p)), 1.0)
        risk_tier = choice_weighted([("Low", 0.55), ("Med", 0.35), ("High", 0.10)])
        tier_mult = {"Low": 0.9, "Med": 1.0, "High": 1.25}[risk_tier]
        premium = round(base * geo_mult * tier_mult * random.uniform(0.85, 1.20), 2)
        created = start - timedelta(days=random.randint(1,30))
        updated = created
        policies.append({
            "policy_id": pid,
            "customer_id": cust["customer_id"],
            "product_code": prod_code,
            "policy_start_date": iso(start),
            "policy_end_date": iso(end),
            "policy_status": status,
            "coverage_limit": f"{coverage_limit}",
            "deductible": f"{deductible}",
            "premium_annual": f"{premium}",
            "risk_tier": risk_tier,
            "created_date": iso(created),
            "updated_at": iso_dt(datetime.combine(updated, datetime.min.time()))
        })
    return policies

# -----------------------
# Mutations over ingest days (simulate SCD2-worthy changes)
# -----------------------
def mutate_customers(customers: List[Dict], ingest_day: date, change_rate: float) -> None:
    n_changes = max(1, int(len(customers) * change_rate))
    for _ in range(n_changes):
        c = random.choice(customers)
        # change postcode / contact details
        if random.random() < 0.6:
            c["postcode"] = random_postcode()
            c["region"] = next((r for p,r,_ in REGIONS if c["postcode"].startswith(p)), "Unknown")
        if random.random() < 0.5:
            c["phone"] = c["phone"][:-2] + str(random.randint(10,99))
        if random.random() < 0.35:
            c["email"] = c["email"].replace("@", f"{random.randint(1,9)}@")
        c["updated_at"] = iso_dt(datetime.combine(ingest_day, datetime.min.time()) + timedelta(hours=random.randint(0,23)))

def mutate_policies(policies: List[Dict], ingest_day: date, change_rate: float) -> None:
    n_changes = max(1, int(len(policies) * change_rate))
    for _ in range(n_changes):
        p = random.choice(policies)
        # status/premium adjustments
        roll = random.random()
        if roll < 0.10:
            p["policy_status"] = "Cancelled"
            # end early
            start = date.fromisoformat(p["policy_start_date"])
            p["policy_end_date"] = iso(start + timedelta(days=random.randint(30, 300)))
        elif roll < 0.20:
            p["policy_status"] = "Lapsed"
        else:
            # premium change / risk tier movement
            tier = p["risk_tier"]
            if random.random() < 0.2:
                p["risk_tier"] = "High" if tier != "High" else "Med"
            prem = float(p["premium_annual"])
            p["premium_annual"] = f"{round(prem * random.uniform(0.95, 1.08), 2)}"
        p["updated_at"] = iso_dt(datetime.combine(ingest_day, datetime.min.time()) + timedelta(hours=random.randint(0,23)))

# -----------------------
# Claims + payments generation
# -----------------------
def gen_claims_for_period(policies: List[Dict], period_start: date, period_end: date) -> List[Dict]:
    claims = []
    claim_seq = 1
    for pol in policies:
        # expected claims ~ rate * policy duration (approx, assume 1yr)
        if random.random() < cfg.claim_rate_per_policy_per_year:
            n_claims = random.randint(1, cfg.max_claims_per_policy)
            for _ in range(n_claims):
                cid = make_id("CL", claim_seq); claim_seq += 1
                pol_start = date.fromisoformat(pol["policy_start_date"])
                pol_end = date.fromisoformat(pol["policy_end_date"])
                inc_start = max(period_start, pol_start)
                inc_end = min(period_end, pol_end)
                if inc_start >= inc_end:
                    continue
                incident = rand_date(inc_start, inc_end)
                # reporting lag: mostly short, some long tail
                lag_days = int(min(abs(random.gauss(3, 4)), 60))
                if random.random() < 0.08:
                    lag_days = random.randint(15, 120)  # late reporting tail
                reported = incident + timedelta(days=lag_days)
                ctype, _, severity = random.choice(CLAIM_TYPES)
                # amounts
                base_mu = 7.2 if severity == "Low" else 7.8 if severity == "Med" else 8.3
                amount = round(lognormal_amount(base_mu, 0.55), 2)
                reserve = round(amount * random.uniform(0.4, 0.9), 2)

                status = choice_weighted([("Open", 0.35), ("Closed", 0.60), ("Denied", 0.05)])
                payout = 0.0
                if status == "Closed":
                    payout = round(amount * random.uniform(0.6, 1.0), 2)
                elif status == "Denied":
                    payout = 0.0
                    reserve = 0.0

                fraud_hint = random.randint(0, 100)
                # Inject some fraud-ish patterns: high amount + short lag + repeated claims/cust
                if amount > 20000 and lag_days <= 1:
                    fraud_hint = random.randint(70, 100)

                now = datetime.combine(reported, datetime.min.time()) + timedelta(hours=random.randint(0, 23))
                claims.append({
                    "claim_id": cid,
                    "policy_id": pol["policy_id"],
                    "customer_id": pol["customer_id"],
                    "claim_type_code": ctype,
                    "incident_date": iso(incident),
                    "reported_date": iso(reported),
                    "claim_status": status,
                    "reserve_amount": f"{reserve}",
                    "payout_amount": f"{payout}",
                    "claim_amount": f"{amount}",
                    "fraud_hint_score": f"{fraud_hint}",
                    "loss_cause": random.choice(LOSS_CAUSES),
                    "created_at": iso_dt(now - timedelta(days=random.randint(0, 5))),
                    "updated_at": iso_dt(now),
                })
    return claims

def gen_payments_for_claims(claims: List[Dict]) -> List[Dict]:
    payments = []
    pay_seq = 1
    for c in claims:
        payout_raw = c.get("payout_amount", "")
        try:
            payout = float(payout_raw) if payout_raw not in ("", None) else 0.0
        except ValueError:
            payout = 0.0

        # No payout → no payments
        if payout <= 0:
            continue

        reported_raw = c.get("reported_date", "")
        if not reported_raw:
            # If reported_date is missing (messy data), skip payment generation
            # (Alternatively: send to quarantine later in your pipeline)
            continue

        try:
            reported_dt = date.fromisoformat(reported_raw)
        except ValueError:
            continue

        # 1-3 payments
        n = 1 if payout < 1500 else 2 if payout < 8000 else 3
        remaining = payout
        for k in range(n):
            pid = make_id("PM", pay_seq); pay_seq += 1
            if k == n - 1:
                amt = remaining
            else:
                amt = round(remaining * random.uniform(0.25, 0.55), 2)
                remaining = round(remaining - amt, 2)

            rdate = reported_dt + timedelta(days=random.randint(3, 30))
            status = choice_weighted([("Cleared", 0.92), ("Failed", 0.03), ("Sent", 0.05)])
            payments.append({
                "payment_id": pid,
                "claim_id": c["claim_id"],
                "payment_date": iso(rdate),
                "payment_amount": f"{amt}",
                "payment_method": choice_weighted([("BACS", 0.75), ("Card", 0.18), ("Cheque", 0.07)]),
                "payment_status": status,
                "created_at": iso_dt(datetime.combine(rdate, datetime.min.time()) + timedelta(hours=random.randint(0, 23))),
            })
    return payments

# -----------------------
# Messiness injection
# -----------------------
def inject_duplicates(rows: List[Dict], pct: float) -> List[Dict]:
    n_dupes = int(len(rows) * pct)
    for _ in range(n_dupes):
        rows.append(dict(random.choice(rows)))  # shallow copy duplicate
    random.shuffle(rows)
    return rows

def inject_invalid_fk_claims(claims: List[Dict], pct: float) -> None:
    n_bad = int(len(claims) * pct)
    for _ in range(n_bad):
        c = random.choice(claims)
        c["policy_id"] = "P99999999"  # invalid FK
        c["customer_id"] = "C99999999"

def inject_missing_fields(claims: List[Dict], pct: float) -> None:
    n_bad = int(len(claims) * pct)
    for _ in range(n_bad):
        c = random.choice(claims)
        # randomly blank a key field
        field = random.choice(["claim_type_code", "reported_date", "incident_date", "claim_amount"])
        c[field] = ""

# -----------------------
# Writers
# -----------------------
def write_csv(path: str, rows: List[Dict], fieldnames: List[str]) -> None:
    ensure_dir(os.path.dirname(path))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})

def write_reference_tables(base_dir: str) -> None:
    write_csv(os.path.join(base_dir, "products.csv"),
              [{"product_code": a, "product_name": b, "line_of_business": c, "base_premium": d} for a,b,c,d in PRODUCTS],
              ["product_code","product_name","line_of_business","base_premium"])

    write_csv(os.path.join(base_dir, "claim_types.csv"),
              [{"claim_type_code": a, "claim_type_name": b, "severity_band": c} for a,b,c in CLAIM_TYPES],
              ["claim_type_code","claim_type_name","severity_band"])

    write_csv(os.path.join(base_dir, "geography.csv"),
              [{"postcode_prefix": p, "region": r, "risk_multiplier": m} for p,r,m in REGIONS],
              ["postcode_prefix","region","risk_multiplier"])

# -----------------------
# Main
# -----------------------
def main():
    random.seed(cfg.seed)

    ensure_dir(cfg.out_dir)

    # Reference tables (static)
    ref_dir = os.path.join(cfg.out_dir, "reference")
    ensure_dir(ref_dir)
    write_reference_tables(ref_dir)

    # Base entities over an initial "policy year"
    created_start = cfg.start_ingest_date - timedelta(days=365)
    created_end = cfg.start_ingest_date - timedelta(days=30)

    customers = gen_customers(cfg.n_customers, created_start, created_end)
    policies = gen_policies(cfg.n_policies, customers, cfg.start_ingest_date - timedelta(days=330), cfg.start_ingest_date - timedelta(days=30))

    # Claims incident window
    claims_period_start = cfg.start_ingest_date - timedelta(days=180)
    claims_period_end = cfg.start_ingest_date + timedelta(days=30)
    base_claims = gen_claims_for_period(policies, claims_period_start, claims_period_end)

    # Inject messiness into base claims
    base_claims = inject_duplicates(base_claims, cfg.pct_duplicate_claim_rows)
    inject_invalid_fk_claims(base_claims, cfg.pct_invalid_fk_claim_rows)
    inject_missing_fields(base_claims, cfg.pct_missing_fields_claim_rows)

    base_payments = gen_payments_for_claims(base_claims)

    # Now simulate daily ingests: each day contains:
    # - a slice of new/updated customers & policies (for SCD2)
    # - a slice of claims (including late arrivals)
    for day_idx in range(cfg.n_ingest_days):
        ingest_day = cfg.start_ingest_date + timedelta(days=day_idx)
        day_dir = os.path.join(cfg.out_dir, f"ingest_date={iso(ingest_day)}")

        # mutate entities before snapshotting today's delta
        mutate_customers(customers, ingest_day, cfg.daily_customer_change_rate)
        mutate_policies(policies, ingest_day, cfg.daily_policy_change_rate)

        # Choose daily deltas (not full extracts) - more realistic
        cust_delta = random.sample(customers, k=max(200, int(len(customers) * 0.05)))
        pol_delta = random.sample(policies, k=max(250, int(len(policies) * 0.06)))

        # Claims: include both "today reported" and late arrivals
        claims_today = []
        for c in base_claims:
            rep = c.get("reported_date", "")
            if not rep:
                continue
            rep_d = date.fromisoformat(rep)
            # Most claims land near their reported date, some arrive late (up to 10 days)
            arrival_delay = 0 if random.random() < 0.85 else random.randint(1, 10)
            arrival_day = rep_d + timedelta(days=arrival_delay)
            if arrival_day == ingest_day:
                claims_today.append(c)

        # Payments: include those whose payment_date is close to ingest day (simulate downstream feed)
        payments_today = []
        for p in base_payments:
            pay_d = date.fromisoformat(p["payment_date"])
            if cfg.start_ingest_date <= pay_d <= cfg.start_ingest_date + timedelta(days=cfg.n_ingest_days):
                if pay_d == ingest_day:
                    payments_today.append(p)

        # Write Bronze-style folders per entity
        write_csv(os.path.join(day_dir, "customers.csv"), cust_delta,
                  ["customer_id","first_name","last_name","date_of_birth","email","phone","postcode","city","region","created_date","updated_at","is_active"])

        write_csv(os.path.join(day_dir, "policies.csv"), pol_delta,
                  ["policy_id","customer_id","product_code","policy_start_date","policy_end_date","policy_status","coverage_limit","deductible","premium_annual","risk_tier","created_date","updated_at"])

        write_csv(os.path.join(day_dir, "claims.csv"), claims_today,
                  ["claim_id","policy_id","customer_id","claim_type_code","incident_date","reported_date","claim_status","reserve_amount","payout_amount","claim_amount","fraud_hint_score","loss_cause","created_at","updated_at"])

        write_csv(os.path.join(day_dir, "payments.csv"), payments_today,
                  ["payment_id","claim_id","payment_date","payment_amount","payment_method","payment_status","created_at"])

    print(f"Done. Output written to: {cfg.out_dir}")
    print("Reference tables in out/reference; daily ingests in out/ingest_date=YYYY-MM-DD/")

if __name__ == "__main__":
    main()