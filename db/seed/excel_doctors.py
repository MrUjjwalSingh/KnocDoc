"""
Real-world multi-city doctors & fees seed script from Excel for TravelDoc / KnocDoc.

Reads `llm_test/Doctors_All_with_Fees-6cd0b9d1.xlsx` (`All_Doctors` sheet):
  - Imports all 60 real doctors across Delhi, Mumbai, Bangalore, and Chennai
    (`Set == "Our sheet (public directory)"`), creating their Provider, Doctor,
    DoctorLanguage, and confirmed-fee Service records (`is_dummy=False`).
  - Optionally updates/adds confirmed consultation fees for Lucknow doctors
    (`Set == "Repo: Lucknow seed (is_dummy=false)"`) that have confirmed fees.

Usage:
    python -m db.seed.excel_doctors            # Add/update Excel doctors (idempotent)
    python -m db.seed.excel_doctors --reset    # Wipe DB, seed Lucknow + Excel doctors

Run inside the API container:
    docker compose exec api python -m db.seed.excel_doctors
"""
from __future__ import annotations

import argparse
import re
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Allow running from repo root
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "services" / "api"))

import openpyxl
from sqlalchemy.orm import Session

from app.models import (  # noqa: F401
    Doctor,
    DoctorLanguage,
    Provider,
    Service,
)
from db.seed.__main__ import (
    build_opening_hours,
    get_sync_engine,
    reset_data,
    seed_languages,
    seed_specialties,
)

DEFAULT_XLSX_PATH = (
    Path(__file__).parent.parent.parent
    / "llm_test"
    / "Doctors_All_with_Fees-6cd0b9d1.xlsx"
)

# Map original specialty text from the Excel sheet to canonical DB specialty slugs
ORIGINAL_SPECIALTY_TO_SLUG: dict[str, str] = {
    "cardiologist": "cardiology",
    "obstetrician and gynaecologist": "gynecology",
    "ophthalmologist": "ophthalmology",
    "internal medicine physicians": "general_physician",
    "diabetologist": "endocrinology",
    "endocrinologist": "endocrinology",
    "urologist": "urology",
    "kidney stone removal doctors": "urology",
    "neurologist": "neurology",
    "general surgeons": "general_surgery",
    "trichologist doctors": "dermatology",
    "oncologist- medical": "oncology",
    "oncologist": "oncology",
    "homeopathic doctors": "homeopathy",
    "dermatologist": "dermatology",
    "paediatrician": "pediatrics",
    "paediatrics": "pediatrics",
    "orthopaedic surgeon": "orthopedic",
    "ent specialist": "ent",
    "ent surgeon doctors": "ent",
    "emergency physician": "emergency_care",
    "gastro physician": "gastroenterology",
    "dental surgeon": "dental",
}

# Accurate locality/facility coordinates (lat, lng) for P01..P60
REF_COORDINATES: dict[str, tuple[float, float]] = {
    # Delhi (P01-P15)
    "P01": (28.7097, 77.1695),
    "P02": (28.5724, 77.2588),
    "P03": (28.5403, 77.1855),
    "P04": (28.5378, 77.2069),
    "P05": (28.5375, 77.2062),
    "P06": (28.6697, 77.1016),
    "P07": (28.7115, 77.1190),
    "P08": (28.6524, 77.1318),
    "P09": (28.5276, 77.2121),
    "P10": (28.5902, 77.0642),
    "P11": (28.5562, 77.0531),
    "P12": (28.6219, 77.0878),
    "P13": (28.5947, 77.1869),
    "P14": (28.5681, 77.2215),
    "P15": (28.5585, 77.2066),
    # Mumbai (P16-P30)
    "P16": (18.9438, 72.8277),
    "P17": (19.1157, 72.9045),
    "P18": (19.0390, 72.8619),
    "P19": (19.0728, 72.8794),
    "P20": (19.1032, 72.8878),
    "P21": (18.9598, 72.8112),
    "P22": (19.1411, 72.8256),
    "P23": (19.2089, 72.8396),
    "P24": (18.9535, 72.8185),
    "P25": (19.0775, 72.8825),
    "P26": (19.0195, 72.8398),
    "P27": (18.9953, 72.8295),
    "P28": (19.1265, 72.8245),
    "P29": (19.0998, 72.8515),
    "P30": (19.1292, 72.8268),
    # Bangalore (P31-P45)
    "P31": (12.8452, 77.6602),
    "P32": (12.9352, 77.6197),
    "P33": (12.8452, 77.6602),
    "P34": (13.0035, 77.5712),
    "P35": (12.9885, 77.5378),
    "P36": (12.8838, 77.5670),
    "P37": (12.9562, 77.7012),
    "P38": (13.0285, 77.5708),
    "P39": (12.9141, 77.6389),
    "P40": (12.9885, 77.5378),
    "P41": (12.8452, 77.6602),
    "P42": (12.9141, 77.6389),
    "P43": (12.9255, 77.5938),
    "P44": (12.9062, 77.5635),
    "P45": (12.9850, 77.7366),
    # Chennai (P46-P60)
    "P46": (13.0797, 80.2422),
    "P47": (12.8665, 80.2268),
    "P48": (12.9378, 80.1285),
    "P49": (13.0285, 80.2335),
    "P50": (13.0615, 80.2625),
    "P51": (13.0382, 80.1565),
    "P52": (13.0604, 80.2518),
    "P53": (13.0968, 80.1842),
    "P54": (13.0850, 80.2101),
    "P55": (13.1145, 80.2872),
    "P56": (12.9885, 80.2045),
    "P57": (13.0585, 80.2435),
    "P58": (12.9052, 80.2015),
    "P59": (13.0067, 80.2545),
    "P60": (13.0588, 80.2756),
}

CITY_CENTER_FALLBACK: dict[str, tuple[float, float]] = {
    "Delhi": (28.6139, 77.2090),
    "Mumbai": (19.0760, 72.8777),
    "Bangalore": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Lucknow": (26.8467, 80.9462),
}

CITY_LANGUAGES: dict[str, list[tuple[str, str]]] = {
    "Delhi": [("en", "fluent"), ("hi", "native")],
    "Mumbai": [("en", "fluent"), ("hi", "fluent"), ("mr", "native")],
    "Bangalore": [("en", "fluent"), ("kn", "native"), ("hi", "basic")],
    "Chennai": [("en", "fluent"), ("ta", "native")],
    "Lucknow": [("hi", "native"), ("en", "fluent")],
}

KNOWN_FACILITIES: list[tuple[str, str, str]] = [
    ("fortis hospital", "Fortis Hospital, Shalimar Bagh", "hospital"),
    ("max super speciality hospital", "Max Super Speciality Hospital, Saket", "hospital"),
    ("max medcentre", "Max Medcentre, Green Park", "clinic"),
    ("healing hands the family clinic", "Healing Hands The Family Clinic", "clinic"),
    ("dr athavale clinic", "Dr Athavale Clinic", "clinic"),
    ("shushrusha hospital", "Shushrusha Hospital, Dadar West", "hospital"),
    ("navkar clinic", "Navkar Clinic", "clinic"),
    ("aayush dental & polyclinic", "Aayush Dental & Polyclinic", "clinic"),
    ("the children's clinic", "The Children's Clinic", "clinic"),
    ("sagar hospitals", "Sagar Hospitals, Kumaraswamy Layout", "hospital"),
    ("manipal hospital whitefield", "Manipal Hospital, Whitefield", "hospital"),
    ("apollo children hospital", "Apollo Children Hospital, Thousand Lights", "hospital"),
    ("ss multispeciality clinic", "SS Multispeciality Clinic", "clinic"),
    ("shree clinic", "Shree Clinic", "clinic"),
    ("gleneagles global hospitals", "Gleneagles Global Hospitals, Perumbakkam", "hospital"),
]


def _clean_doctor_name(raw_name: str) -> str:
    """Strip SEO pipe suffixes like ' | Laparoscopic & General Surgeon in Bangalore'."""
    name = raw_name.split("|")[0].strip()
    return name[:200]


def _clean_phone(raw_phone: Any) -> str | None:
    if raw_phone is None:
        return None
    text = str(raw_phone).strip()
    if not text:
        return None
    first = text.split(",")[0].strip()
    return first[:30]


def _resolve_specialty_slug(
    specialty_slug: str | None,
    original_text: str | None,
    valid_slugs: set[str],
) -> str:
    if specialty_slug and specialty_slug.strip() in valid_slugs:
        return specialty_slug.strip()
    if original_text:
        mapped = ORIGINAL_SPECIALTY_TO_SLUG.get(original_text.strip().lower())
        if mapped and mapped in valid_slugs:
            return mapped
    return "general_physician"


def _infer_provider_name_and_type(
    rows_at_addr: list[dict[str, Any]],
) -> tuple[str, str]:
    address = (rows_at_addr[0].get("Address") or "").lower()
    for needle, fac_name, fac_type in KNOWN_FACILITIES:
        if needle in address:
            return fac_name, fac_type

    if len(rows_at_addr) > 1:
        loc = (rows_at_addr[0].get("Location") or "").split(",")[0].strip()
        city = rows_at_addr[0].get("City") or "City"
        label = f"{loc}, {city}" if loc else city
        return f"{label} Medical Centre"[:255], "clinic"

    doc_name = _clean_doctor_name(rows_at_addr[0]["full_name"])
    return f"{doc_name} Clinic"[:255], "independent_doctor"


def _normalize_address_key(city: str, address: str) -> str:
    cleaned = re.sub(r"\s+", " ", address.strip().lower())
    return f"{city.strip().lower()}::{cleaned}"


def load_excel_rows(xlsx_path: Path = DEFAULT_XLSX_PATH) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load 'Our sheet (public directory)' and 'Repo: Lucknow seed' rows from Excel."""
    if not xlsx_path.exists():
        raise FileNotFoundError(f"Excel file not found: {xlsx_path}")

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb["All_Doctors"]
    rows_iter = ws.iter_rows(values_only=True)
    headers = next(rows_iter)

    our_rows: list[dict[str, Any]] = []
    lucknow_rows: list[dict[str, Any]] = []

    for values in rows_iter:
        if not any(values):
            continue
        row = dict(zip(headers, values))
        row_set = row.get("Set")
        if row_set == "Our sheet (public directory)":
            our_rows.append(row)
        elif row_set == "Repo: Lucknow seed (is_dummy=false)":
            lucknow_rows.append(row)

    wb.close()
    return our_rows, lucknow_rows


def seed_excel_doctors(
    session: Session,
    xlsx_path: Path = DEFAULT_XLSX_PATH,
    *,
    reset: bool = False,
    include_lucknow_on_reset: bool = True,
) -> dict[str, int]:
    """
    Seed real doctors from the Excel file into PostgreSQL.

    Returns counts dict: {providers_added, doctors_added, services_added, lucknow_fees_updated}.
    """
    if reset:
        reset_data(session)
        if include_lucknow_on_reset:
            from db.seed.lucknow import seed_lucknow

            seed_lucknow(session, reset=False)

    specialties = seed_specialties(session)
    languages = seed_languages(session)
    valid_slugs = set(specialties.keys())
    verified_at = datetime.now(timezone.utc)

    our_rows, lucknow_rows = load_excel_rows(xlsx_path)

    # Group "Our sheet" doctors by (city, normalized address) so co-located doctors share a Provider
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in our_rows:
        city = (row.get("City") or "").strip()
        address = (row.get("Address") or "").strip()
        grouped[_normalize_address_key(city, address)].append(row)

    existing_doctors_by_name_city = {
        (doc.full_name.strip().lower(), prov.city.strip().lower()): doc
        for doc, prov in session.query(Doctor, Provider).join(Provider).all()
    }
    existing_providers_by_addr_city = {
        _normalize_address_key(prov.city, prov.address): prov
        for prov in session.query(Provider).all()
    }

    providers_added = 0
    doctors_added = 0
    services_added = 0

    for addr_key, rows_at_addr in grouped.items():
        first = rows_at_addr[0]
        city = (first.get("City") or "").strip()
        address = (first.get("Address") or "").strip()
        ref = (first.get("Ref") or "").strip()
        lat, lng = REF_COORDINATES.get(
            ref, CITY_CENTER_FALLBACK.get(city, (28.6139, 77.2090))
        )

        provider = existing_providers_by_addr_city.get(addr_key)
        if provider is None:
            prov_name, prov_type = _infer_provider_name_and_type(rows_at_addr)
            hours_pattern = "24x7" if prov_type == "hospital" else "9-18"
            phone = _clean_phone(first.get("Phone"))
            provider = Provider(
                id=uuid.uuid4(),
                name=prov_name,
                type=prov_type,
                address=address,
                city=city,
                location=f"SRID=4326;POINT({lng} {lat})",
                phone=phone,
                whatsapp=phone,
                opening_hours=build_opening_hours(hours_pattern),
                timezone="Asia/Kolkata",
                registration_number=f"NMC-{city[:3].upper()}-{ref or uuid.uuid4().hex[:4]}",
                verification_status="verified",
                last_verified_at=verified_at,
                walk_in_available=True,
                is_dummy=False,
            )
            session.add(provider)
            session.flush()
            existing_providers_by_addr_city[addr_key] = provider
            providers_added += 1

        confirmed_fees: list[float] = []
        for row in rows_at_addr:
            doc_name = _clean_doctor_name(row["full_name"])
            doc_key = (doc_name.lower(), city.lower())
            fee_val = row.get("Fees (INR, confirmed)")
            if isinstance(fee_val, (int, float)) and fee_val > 0:
                confirmed_fees.append(float(fee_val))

            if doc_key in existing_doctors_by_name_city:
                continue

            slug = _resolve_specialty_slug(
                row.get("specialty_slug"),
                row.get("Speciality (original text)"),
                valid_slugs,
            )
            doctor = Doctor(
                id=uuid.uuid4(),
                provider_id=provider.id,
                full_name=doc_name,
                qualifications=(row.get("qualifications") or None),
                specialty_id=specialties[slug].id,
                is_dummy=False,
            )
            session.add(doctor)
            session.flush()
            existing_doctors_by_name_city[doc_key] = doctor
            doctors_added += 1

            for lang_code, proficiency in CITY_LANGUAGES.get(
                city, [("en", "fluent")]
            ):
                if lang_code in languages:
                    session.add(
                        DoctorLanguage(
                            doctor_id=doctor.id,
                            language_id=languages[lang_code].id,
                            proficiency=proficiency,
                        )
                    )

        # Create/update general_consultation service when confirmed fees exist
        if confirmed_fees:
            existing_gc = (
                session.query(Service)
                .filter(
                    Service.provider_id == provider.id,
                    Service.name == "general_consultation",
                )
                .first()
            )
            fee_min = min(confirmed_fees)
            fee_max = max(confirmed_fees)
            if existing_gc is None:
                session.add(
                    Service(
                        id=uuid.uuid4(),
                        provider_id=provider.id,
                        name="general_consultation",
                        price_min=fee_min,
                        price_max=fee_max,
                        currency="INR",
                        last_verified_at=verified_at,
                    )
                )
                services_added += 1

    # Update confirmed fees for Lucknow doctors when present in the DB
    lucknow_fees_updated = 0
    lucknow_provider_fees: dict[uuid.UUID, list[float]] = defaultdict(list)
    for row in lucknow_rows:
        fee_val = row.get("Fees (INR, confirmed)")
        if not isinstance(fee_val, (int, float)) or fee_val <= 0:
            continue
        doc_name = _clean_doctor_name(row["full_name"])
        doc = existing_doctors_by_name_city.get((doc_name.lower(), "lucknow"))
        if doc is not None:
            lucknow_provider_fees[doc.provider_id].append(float(fee_val))

    for prov_id, fees in lucknow_provider_fees.items():
        svc = (
            session.query(Service)
            .filter(
                Service.provider_id == prov_id,
                Service.name == "general_consultation",
            )
            .first()
        )
        if svc is not None:
            svc.price_min = min(fees)
            svc.price_max = max(fees)
            svc.last_verified_at = verified_at
            lucknow_fees_updated += 1
        else:
            session.add(
                Service(
                    id=uuid.uuid4(),
                    provider_id=prov_id,
                    name="general_consultation",
                    price_min=min(fees),
                    price_max=max(fees),
                    currency="INR",
                    last_verified_at=verified_at,
                )
            )
            lucknow_fees_updated += 1

    session.commit()
    summary = {
        "providers_added": providers_added,
        "doctors_added": doctors_added,
        "services_added": services_added,
        "lucknow_fees_updated": lucknow_fees_updated,
    }
    print(
        f"✅ Excel import complete: {providers_added} providers, "
        f"{doctors_added} doctors, {services_added} services added; "
        f"{lucknow_fees_updated} Lucknow provider fees updated."
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="TravelDoc Excel real-doctors seed script"
    )
    parser.add_argument(
        "--xlsx",
        type=Path,
        default=DEFAULT_XLSX_PATH,
        help="Path to the Doctors_All_with_Fees Excel file",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Wipe existing data and seed Lucknow + Excel doctors",
    )
    args = parser.parse_args()

    engine = get_sync_engine()
    with Session(engine) as session:
        seed_excel_doctors(session, xlsx_path=args.xlsx, reset=args.reset)


if __name__ == "__main__":
    main()
