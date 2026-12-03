"""Tests for the Excel real-doctors seed script and expanded specialty/language mappings."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow importing db.seed.excel_doctors both on host and inside /app container
REPO_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "db").is_dir()
)
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.models.specialty import SPECIALTY_SLUGS
from app.search.normalizer import normalize_language_code, normalize_specialty
from db.seed.excel_doctors import (
    DEFAULT_XLSX_PATH,
    REF_COORDINATES,
    _clean_doctor_name,
    _clean_phone,
    _infer_provider_name_and_type,
    _resolve_specialty_slug,
    load_excel_rows,
)


def test_excel_file_loads_expected_row_counts():
    our_rows, lucknow_rows = load_excel_rows(DEFAULT_XLSX_PATH)
    assert len(our_rows) == 60
    assert len(lucknow_rows) == 139

    cities = {row["City"] for row in our_rows}
    assert cities == {"Delhi", "Mumbai", "Bangalore", "Chennai"}


def test_all_60_excel_rows_map_cleanly_to_schema_constraints():
    our_rows, _ = load_excel_rows(DEFAULT_XLSX_PATH)
    valid_slugs = set(SPECIALTY_SLUGS)

    for row in our_rows:
        ref = (row.get("Ref") or "").strip()
        assert ref in REF_COORDINATES, f"Missing coordinates for {ref}"
        lat, lng = REF_COORDINATES[ref]
        assert 8.0 <= lat <= 35.0
        assert 68.0 <= lng <= 97.0

        slug = _resolve_specialty_slug(
            row.get("specialty_slug"),
            row.get("Speciality (original text)"),
            valid_slugs,
        )
        assert slug in valid_slugs

        name = _clean_doctor_name(row["full_name"])
        assert 1 <= len(name) <= 200

        phone = _clean_phone(row.get("Phone"))
        if phone is not None:
            assert len(phone) <= 30

        prov_name, prov_type = _infer_provider_name_and_type([row])
        assert 1 <= len(prov_name) <= 255
        assert prov_type in {"clinic", "hospital", "independent_doctor"}


def test_lucknow_confirmed_fees_present_in_excel():
    _, lucknow_rows = load_excel_rows(DEFAULT_XLSX_PATH)
    confirmed = [
        r for r in lucknow_rows if isinstance(r.get("Fees (INR, confirmed)"), (int, float))
    ]
    assert len(confirmed) == 44


def test_new_specialty_and_language_normalizations():
    assert normalize_specialty("Obstetrician and Gynaecologist") == "gynecology"
    assert normalize_specialty("Ophthalmologist") == "ophthalmology"
    assert normalize_specialty("Urologist") == "urology"
    assert normalize_specialty("Neurologist") == "neurology"
    assert normalize_specialty("Diabetologist") == "endocrinology"
    assert normalize_specialty("General Surgeons") == "general_surgery"
    assert normalize_specialty("Oncologist") == "oncology"
    assert normalize_specialty("Homeopathic Doctors") == "homeopathy"
    assert normalize_language_code("Kannada") == "kn"
