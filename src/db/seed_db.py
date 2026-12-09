"""Deterministic SQLite seeder for APAC Healthcare & Medical Device Operations (MedOps).

Creates 5 realistic operational tables:
1. clinics                 — Multi-site APAC clinic & diagnostic centers
2. medical_devices         — Imaging, IVD analyzers, monitors, infusion pumps
3. device_maintenance_logs — Preventive/corrective maintenance, downtime, cost, root causes
4. medical_consumables     — Reagents, sterile supplies, medications, expiry & reorder levels
5. clinic_appointments     — Clinic scheduling, wait times, revenue, and synthetic PII fields
                             (used to demonstrate HIPAA/PDPA-style PII redaction guardrails)
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS clinics (
    clinic_id   INTEGER PRIMARY KEY,
    clinic_name TEXT NOT NULL,
    city        TEXT NOT NULL,
    country     TEXT NOT NULL,
    tier        TEXT NOT NULL CHECK (tier IN ('Flagship', 'Regional', 'Satellite')),
    opened_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS medical_devices (
    device_id     INTEGER PRIMARY KEY,
    clinic_id     INTEGER NOT NULL REFERENCES clinics(clinic_id),
    device_name   TEXT NOT NULL,
    category      TEXT NOT NULL CHECK (category IN ('Imaging', 'IVD Analyzer', 'Patient Monitor', 'Infusion Pump')),
    manufacturer  TEXT NOT NULL,
    serial_number TEXT NOT NULL UNIQUE,
    install_date  TEXT NOT NULL,
    warranty_end  TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('active', 'maintenance', 'retired'))
);

CREATE TABLE IF NOT EXISTS device_maintenance_logs (
    log_id           INTEGER PRIMARY KEY,
    device_id        INTEGER NOT NULL REFERENCES medical_devices(device_id),
    clinic_id        INTEGER NOT NULL REFERENCES clinics(clinic_id),
    reported_date    TEXT NOT NULL,
    resolved_date    TEXT,
    maintenance_type TEXT NOT NULL CHECK (maintenance_type IN ('preventive', 'corrective', 'calibration')),
    downtime_hours   REAL NOT NULL,
    cost_usd         REAL NOT NULL,
    severity         TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    root_cause       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS medical_consumables (
    item_id       INTEGER PRIMARY KEY,
    clinic_id     INTEGER NOT NULL REFERENCES clinics(clinic_id),
    sku           TEXT NOT NULL,
    item_name     TEXT NOT NULL,
    category      TEXT NOT NULL CHECK (category IN ('Reagent', 'Sterile Supply', 'Medication', 'Disposables')),
    stock_qty     INTEGER NOT NULL,
    reorder_level INTEGER NOT NULL,
    unit_cost_usd REAL NOT NULL,
    expiry_date   TEXT NOT NULL,
    supplier_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clinic_appointments (
    appointment_id   INTEGER PRIMARY KEY,
    clinic_id        INTEGER NOT NULL REFERENCES clinics(clinic_id),
    department       TEXT NOT NULL,
    doctor_name      TEXT NOT NULL,
    appointment_date TEXT NOT NULL,
    shift            TEXT NOT NULL CHECK (shift IN ('morning', 'afternoon', 'evening')),
    status           TEXT NOT NULL CHECK (status IN ('completed', 'cancelled', 'no_show', 'scheduled')),
    wait_time_min    INTEGER NOT NULL,
    revenue_usd      REAL NOT NULL,
    patient_name     TEXT NOT NULL,
    patient_phone    TEXT NOT NULL
);
"""

CLINICS = [
    (1, "Novena Medical Hub", "Singapore", "Singapore", "Flagship", "2021-03-15"),
    (2, "District 1 Care Center", "Ho Chi Minh City", "Vietnam", "Flagship", "2022-06-01"),
    (3, "Bukit Bintang Clinic", "Kuala Lumpur", "Malaysia", "Regional", "2022-11-10"),
    (4, "Nanshan Smart Diagnostics", "Shenzhen", "China", "Flagship", "2021-09-20"),
    (5, "Xinyi Outpatient Center", "Taipei", "Taiwan", "Regional", "2023-02-01"),
]

MEDICAL_DEVICES = [
    (101, 1, "Philips Ingenia 3.0T MRI", "Imaging", "Philips", "PH-MRI-1001", "2021-04-01", "2026-04-01", "active"),
    (102, 1, "Sysmex XN-1000 Hematology", "IVD Analyzer", "Sysmex", "SY-IVD-1002", "2021-05-12", "2027-05-12", "active"),
    (103, 1, "Mindray BeneVision N17", "Patient Monitor", "Mindray", "MR-MON-1003", "2023-01-18", "2028-01-18", "active"),
    (104, 2, "Philips EPIQ Elite Ultrasound", "Imaging", "Philips", "PH-ULT-2001", "2022-07-01", "2027-07-01", "maintenance"),
    (105, 2, "Sysmex CA-660 Coagulation", "IVD Analyzer", "Sysmex", "SY-IVD-2002", "2022-08-15", "2026-08-15", "active"),
    (106, 2, "B. Braun Infusomat Space", "Infusion Pump", "B. Braun", "BB-INF-2003", "2023-03-10", "2026-12-31", "active"),
    (107, 3, "Siemens SOMATOM go.Up CT", "Imaging", "Siemens", "SI-CT-3001", "2022-12-01", "2027-12-01", "active"),
    (108, 3, "Sysmex XN-550 Analyzer", "IVD Analyzer", "Sysmex", "SY-IVD-3002", "2023-04-05", "2028-04-05", "maintenance"),
    (109, 4, "GE Revolution EVO CT", "Imaging", "GE HealthCare", "GE-CT-4001", "2021-10-01", "2026-10-01", "active"),
    (110, 4, "Mindray BC-6800Plus IVD", "IVD Analyzer", "Mindray", "MR-IVD-4002", "2022-02-14", "2027-02-14", "active"),
    (111, 5, "Philips IntelliVue MX800", "Patient Monitor", "Philips", "PH-MON-5001", "2023-03-01", "2028-03-01", "active"),
    (112, 5, "Sysmex UF-5000 Urinalysis", "IVD Analyzer", "Sysmex", "SY-IVD-5002", "2023-06-20", "2028-06-20", "retired"),
]

MAINTENANCE_LOGS = [
    (1, 101, 1, "2026-10-05", "2026-10-06", "preventive", 4.0, 1200.0, "low", "Scheduled helium level and coil check"),
    (2, 104, 2, "2026-11-02", "2026-11-04", "corrective", 28.5, 4850.0, "critical", "Transducer array overheating failure"),
    (3, 104, 2, "2026-12-01", None, "corrective", 36.0, 5200.0, "critical", "Power supply board fault awaiting replacement"),
    (4, 105, 2, "2026-11-15", "2026-11-15", "calibration", 2.5, 420.0, "low", "Quarterly optical sensor calibration"),
    (5, 107, 3, "2026-10-18", "2026-10-19", "corrective", 14.0, 3100.0, "high", "X-ray tube cooling fan degradation"),
    (6, 108, 3, "2026-11-28", None, "corrective", 22.0, 2650.0, "high", "Sample aspiration valve blockage"),
    (7, 109, 4, "2026-10-22", "2026-10-23", "corrective", 18.0, 6400.0, "critical", "Gantry slip-ring noise spike"),
    (8, 102, 1, "2026-11-10", "2026-11-10", "calibration", 1.5, 350.0, "low", "Routine reagent pump calibration"),
    (9, 110, 4, "2026-11-20", "2026-11-21", "preventive", 3.0, 780.0, "medium", "Laser optics cleaning and filter swap"),
    (10, 111, 5, "2026-11-25", "2026-11-25", "corrective", 5.5, 890.0, "medium", "SpO2 module connector loose contact"),
    (11, 106, 2, "2026-12-03", "2026-12-03", "calibration", 2.0, 260.0, "low", "Flow rate accuracy verification"),
    (12, 101, 1, "2026-12-04", "2026-12-05", "corrective", 12.0, 3900.0, "high", "Cryocooler compressor pressure drop"),
]

CONSUMABLES = [
    (1, 1, "SY-CL-01", "Cellpack DCL Reagent 20L", "Reagent", 42, 20, 68.0, "2027-03-15", "Sysmex APAC"),
    (2, 1, "ST-GL-02", "Nitrile Sterile Gloves (Box/100)", "Sterile Supply", 180, 100, 14.5, "2027-08-01", "MedLine SG"),
    (3, 1, "MD-CT-03", "Iohexol Contrast 350mg/mL", "Medication", 14, 25, 45.0, "2026-12-28", "GE Pharma"),
    (4, 2, "SY-CL-01", "Cellpack DCL Reagent 20L", "Reagent", 8, 20, 68.0, "2026-12-22", "Buymed VN"),
    (5, 2, "DS-SY-04", "Sterile 5mL Syringe (Pack/100)", "Disposables", 35, 60, 11.0, "2027-06-30", "Buymed VN"),
    (6, 2, "MD-AN-05", "Lidocaine 2% Injectable Vial", "Medication", 19, 30, 9.5, "2027-01-10", "Buymed VN"),
    (7, 3, "SY-LY-06", "Sulfolyser HGB Reagent 5L", "Reagent", 12, 15, 92.0, "2027-01-05", "Sysmex MY"),
    (8, 3, "ST-DR-07", "Surgical Drape Sterile Kit", "Sterile Supply", 95, 50, 22.0, "2027-09-15", "ApexMed MY"),
    (9, 4, "MR-DL-08", "Mindray M-68D Diluent 20L", "Reagent", 55, 25, 54.0, "2027-05-20", "Mindray Direct"),
    (10, 4, "MD-CT-03", "Iohexol Contrast 350mg/mL", "Medication", 9, 20, 45.0, "2026-12-19", "Sinopharm"),
    (11, 5, "ST-IV-09", "IV Catheter 22G (Box/50)", "Sterile Supply", 18, 40, 28.0, "2027-04-30", "TaiMed Supply"),
    (12, 5, "DS-SW-10", "Alcohol Prep Pads (Box/200)", "Disposables", 210, 80, 6.0, "2028-01-01", "TaiMed Supply"),
]

APPOINTMENTS = [
    (1, 1, "Radiology", "Dr. Tan Wei Ming", "2026-12-01", "morning", "completed", 14, 420.0, "Lim Mei Ling", "+65-9123-4567"),
    (2, 1, "Cardiology", "Dr. Priya Nair", "2026-12-01", "afternoon", "completed", 22, 260.0, "Chong Kah Wai", "+65-9234-5678"),
    (3, 1, "Laboratory", "Dr. Tan Wei Ming", "2026-12-02", "morning", "no_show", 0, 0.0, "Goh Siew Hoon", "+65-9345-6789"),
    (4, 2, "Radiology", "Dr. Nguyen Minh Duc", "2026-12-01", "morning", "completed", 38, 190.0, "Tran Thi Lan", "+84-901-234-567"),
    (5, 2, "Internal Medicine", "Dr. Le Hoang Anh", "2026-12-02", "afternoon", "completed", 45, 95.0, "Pham Van Hung", "+84-902-345-678"),
    (6, 2, "Radiology", "Dr. Nguyen Minh Duc", "2026-12-03", "morning", "cancelled", 0, 0.0, "Vo Minh Tuan", "+84-903-456-789"),
    (7, 2, "Internal Medicine", "Dr. Le Hoang Anh", "2026-12-04", "evening", "no_show", 0, 0.0, "Do Thi Mai", "+84-904-567-890"),
    (8, 3, "Radiology", "Dr. Ahmad Faizal", "2026-12-02", "morning", "completed", 26, 280.0, "Nurul Huda", "+60-12-345-6789"),
    (9, 3, "Laboratory", "Dr. Wong Mei Yen", "2026-12-03", "afternoon", "completed", 19, 130.0, "Rajesh Kumar", "+60-13-456-7890"),
    (10, 3, "Cardiology", "Dr. Ahmad Faizal", "2026-12-05", "morning", "scheduled", 0, 240.0, "Lee Jia Jun", "+60-14-567-8901"),
    (11, 4, "Radiology", "Dr. Chen Xiaowei", "2026-12-01", "morning", "completed", 18, 350.0, "Zhang Wei", "+86-138-0013-8000"),
    (12, 4, "Laboratory", "Dr. Lin Jiaqi", "2026-12-02", "afternoon", "completed", 12, 160.0, "Wang Fang", "+86-139-0013-9000"),
    (13, 4, "Cardiology", "Dr. Chen Xiaowei", "2026-12-04", "morning", "completed", 25, 310.0, "Liu Yang", "+86-137-0013-7000"),
    (14, 5, "Cardiology", "Dr. Hsu Chia-Hao", "2026-12-02", "morning", "completed", 16, 290.0, "Chen Yu-Ting", "+886-912-345-678"),
    (15, 5, "Internal Medicine", "Dr. Wu Pei-Shan", "2026-12-03", "evening", "completed", 29, 145.0, "Lin Bo-Han", "+886-923-456-789"),
    (16, 5, "Internal Medicine", "Dr. Wu Pei-Shan", "2026-12-05", "afternoon", "no_show", 0, 0.0, "Huang Yi-Chun", "+886-934-567-890"),
]


def seed_database(db_path: str | Path, force_reset: bool = False) -> Path:
    """Create and populate the MedOps SQLite database idempotently."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    if force_reset and target.exists():
        target.unlink()

    conn = sqlite3.connect(str(target))
    try:
        conn.executescript(SCHEMA_SQL)
        cur = conn.cursor()

        # Idempotent insert: only seed if clinics table is empty
        cur.execute("SELECT COUNT(*) FROM clinics")
        if cur.fetchone()[0] == 0:
            cur.executemany("INSERT INTO clinics VALUES (?, ?, ?, ?, ?, ?)", CLINICS)
            cur.executemany("INSERT INTO medical_devices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", MEDICAL_DEVICES)
            cur.executemany(
                "INSERT INTO device_maintenance_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                MAINTENANCE_LOGS,
            )
            cur.executemany(
                "INSERT INTO medical_consumables VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                CONSUMABLES,
            )
            cur.executemany(
                "INSERT INTO clinic_appointments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                APPOINTMENTS,
            )
            conn.commit()
    finally:
        conn.close()

    return target


if __name__ == "__main__":
    default_db = os.getenv("MEDOPS_DB_PATH", "data/medops.db")
    path = seed_database(default_db, force_reset=True)
    print(f"Seeded MedOps SQLite database at: {path.resolve()}")
