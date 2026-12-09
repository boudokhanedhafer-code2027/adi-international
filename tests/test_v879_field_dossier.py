import json
from pathlib import Path

p = Path("field-verification/v879-field-dossier.json")
d = json.loads(p.read_text(encoding="utf-8"))
assert d["version"] == "V8.79"
assert d["status"] == "FIELD_VERIFICATION_PREPARATION_ONLY"
cs = d["candidates"]
assert len(cs) == 11
assert len({c["id"] for c in cs}) == 11
for c in cs:
    assert c["id"].startswith("ADI-SUS-")
    assert c["coordinate"]["status"] == "PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED"
    assert c["coordinate"]["gps_accuracy_m"] is None
    assert c["coordinate"]["surveyed"] is False
    assert c["gps_certified"] is False
    assert c["leak_confirmed"] is False
    assert c["numeric_confidence_percent"] is None
    assert c["field_record"]["status"] == "PENDING_FIELD_TEAM"
    assert all(v == "NOT_ASSESSED" for k, v in c["cause_hypotheses"].items() if k != "water_leak")
    assert c["cause_hypotheses"]["water_leak"] == "NOT_CONFIRMED"
    assert c["radar"]["scene_a_datetime"] == "2026-12-05T06:02:35.024920Z"
    assert c["radar"]["scene_b_datetime"] == "2026-11-23T06:02:35.693472Z"
assert len(d["required_field_evidence"]) == 5
print("V8.79 PASS: 11 fiches; coordonnées préservées; GPS non certifié; fuite non confirmée; champs terrain en attente.")
