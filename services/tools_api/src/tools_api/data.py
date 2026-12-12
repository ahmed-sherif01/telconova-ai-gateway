"""Demo customers. Phone numbers, IBANs and cards are checksum-valid test values, not real.

Tool results deliberately include one of these values each, so the gateway's redaction of tool
output is exercised on every agent call.
"""

from typing import Any

PLANS: dict[str, dict[str, Any]] = {
    "basic": {
        "name": "Basic 10 GB",
        "monthly_eur": 15.0,
        "data_gb": 10,
        "international_minutes": 0,
        "roaming_eu": True,
    },
    "intl20": {
        "name": "20 GB International",
        "monthly_eur": 25.0,
        "data_gb": 20,
        "international_minutes": 100,
        "roaming_eu": True,
    },
    "plus": {
        "name": "Plus 50 GB",
        "monthly_eur": 29.0,
        "data_gb": 50,
        "international_minutes": 0,
        "roaming_eu": True,
    },
    "max": {
        "name": "Max Unlimited",
        "monthly_eur": 45.0,
        "data_gb": None,
        "international_minutes": 300,
        "roaming_eu": True,
    },
}

CUSTOMERS: dict[str, dict[str, Any]] = {
    "C001": {
        "name": "Anna Becker",
        "phone": "+49 151 23456789",
        "iban": "DE89 3704 0044 0532 0130 00",
        "card_on_file": "4111 1111 1111 1111",
        "plan": "plus",
        "credit_limit_eur": 300.0,
        "credit_used_eur": 87.20,
        "bills": {
            "2026-10": {
                "total_eur": 29.00,
                "extras_eur": 0.0,
                "status": "paid",
                "due_date": "2026-10-20",
            },
            "2026-11": {
                "total_eur": 41.30,
                "extras_eur": 12.30,
                "status": "paid",
                "due_date": "2026-11-20",
            },
            "2026-12": {
                "total_eur": 42.50,
                "extras_eur": 13.50,
                "status": "due",
                "due_date": "2026-12-20",
            },
        },
    },
    "C002": {
        "name": "Luca Rossi",
        "phone": "+39 312 345 6789",
        "iban": "IT60 X054 2811 1010 0000 0123 456",
        "card_on_file": "5500 0000 0000 0004",
        "plan": "basic",
        "credit_limit_eur": 150.0,
        "credit_used_eur": 15.0,
        "bills": {
            "2026-10": {
                "total_eur": 15.00,
                "extras_eur": 0.0,
                "status": "paid",
                "due_date": "2026-10-20",
            },
            "2026-11": {
                "total_eur": 15.00,
                "extras_eur": 0.0,
                "status": "paid",
                "due_date": "2026-11-20",
            },
            "2026-12": {
                "total_eur": 15.00,
                "extras_eur": 0.0,
                "status": "paid",
                "due_date": "2026-12-20",
            },
        },
    },
    "C003": {
        "name": "Sophie Martin",
        "phone": "+33 6 12 34 56 78",
        "iban": "FR76 3000 6000 0112 3456 7890 189",
        "card_on_file": "3400 000000 00009",
        "plan": "max",
        "credit_limit_eur": 500.0,
        "credit_used_eur": 412.0,
        "bills": {
            "2026-10": {
                "total_eur": 45.00,
                "extras_eur": 0.0,
                "status": "paid",
                "due_date": "2026-10-20",
            },
            "2026-11": {
                "total_eur": 83.90,
                "extras_eur": 38.90,
                "status": "overdue",
                "due_date": "2026-11-20",
            },
            "2026-12": {
                "total_eur": 45.00,
                "extras_eur": 0.0,
                "status": "due",
                "due_date": "2026-12-20",
            },
        },
    },
}
