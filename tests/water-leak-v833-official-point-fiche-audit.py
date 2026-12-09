#!/usr/bin/env python3
"""V8.33 read-only audit for official RGCI point fiches and survey evidence."""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

UA = "ADI-Water-Leak-Finder-V8.33-official-point-fiche-audit/1.0"
ITEM_ID = "3c9985b3d6ae45b0aff6f818109d89ba"
ITEM = f"https://www.arcgis.com/sharing/rest/content/items/{ITEM_ID}"
LAYERS = {
    "NRGAE_mod": "https://services8.arcgis.com/oTalEaSXAuyNT7xf/arcgis/rest/services/NRGAE_mod/FeatureServer/0",
    "RGIO_jointure": "https://services8.arcgis.com/oTalEaSXAuyNT7xf/arcgis/rest/services/RGIO_jointure/FeatureServer/0",
    "RGIR": "https://services8.arcgis.com/oTalEaSXAuyNT7xf/arcgis/rest/services/RGIR/FeatureServer/0",
}
TARGETS = {"AB-0703", "RGIO19", "RGIR1"}
OUT = Path("v833-official-point-fiche-audit.json")

def get_json(url, params=None):
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    req = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(req, timeout=40) as response:
        body = response.read(12_000_000)
        final_url, status = response.geturl(), response.status
    data = json.loads(body.decode("utf-8"))
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(str(data["error"])[:350])
    return data, status, final_url

def main():
    report = {
        "version": "V8.33",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Locate exact official point-level fiche, attachments, related survey records, datum/epoch and accuracy evidence.",
        "targets": sorted(TARGETS),
        "sources": [], "layers": [], "exact_point_matches": [],
        "interpretation": [
            "A generic geodetic point fiche is not evidence for AB-0703 or another target point.",
            "A public map geometry or coordinate attribute is not a survey certificate.",
            "Attachment availability and metadata flags are discovery evidence only; inaccessible or absent records are not assumed to exist.",
            "No coordinates are used as independent ground control and no leak candidates are generated."
        ]
    }
    try:
        item, status, final = get_json(ITEM, {"f": "pjson"})
        report["sources"].append({
            "id": "RGCI_ARCGIS_ITEM", "url": final, "http_status": status,
            "title": item.get("title"), "owner": item.get("owner"),
            "modified": item.get("modified"), "access": item.get("access"),
            "type": item.get("type"), "url_field": item.get("url"),
        })
    except Exception as exc:
        item = {}
        report["sources"].append({"id": "RGCI_ARCGIS_ITEM", "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
    try:
        data, status, final = get_json(ITEM + "/data", {"f": "pjson"})
        ops = data.get("operationalLayers", []) if isinstance(data, dict) else []
        report["sources"].append({
            "id": "RGCI_WEBMAP_DATA", "url": final, "http_status": status,
            "operational_layers": [{"title": x.get("title"), "url": x.get("url"), "itemId": x.get("itemId")} for x in ops]
        })
    except Exception as exc:
        report["sources"].append({"id": "RGCI_WEBMAP_DATA", "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
    try:
        resources, status, final = get_json(ITEM + "/resources", {"f": "json"})
        report["sources"].append({
            "id": "RGCI_ITEM_RESOURCES", "url": final, "http_status": status,
            "resource_count": len(resources.get("resources", [])),
            "resources": [{"resource": x.get("resource"), "size": x.get("size"), "created": x.get("created")} for x in resources.get("resources", [])[:100]]
        })
    except Exception as exc:
        report["sources"].append({"id": "RGCI_ITEM_RESOURCES", "error": f"{type(exc).__name__}: {str(exc)[:300]}"})

    for name, base in LAYERS.items():
        layer = {"name": name, "service_url": base}
        try:
            meta, status, final = get_json(base, {"f": "pjson"})
            fields = [x.get("name") for x in meta.get("fields", [])]
            layer["metadata"] = {
                "http_status": status, "name": meta.get("name"),
                "description": meta.get("description"),
                "has_attachments": meta.get("hasAttachments"),
                "supports_attachments_by_upload_id": meta.get("supportsAttachmentsByUploadId"),
                "relationships": meta.get("relationships", []),
                "global_id_field": meta.get("globalIdField"),
                "object_id_field": meta.get("objectIdField"),
                "fields": meta.get("fields", []),
                "capabilities": meta.get("capabilities"),
                "advanced_query_capabilities": meta.get("advancedQueryCapabilities"),
            }
            if "Matricule" not in fields:
                layer["query_note"] = "No Matricule field advertised; exact matricule query skipped."
                report["layers"].append(layer)
                continue
            q, qstatus, qurl = get_json(base + "/query", {
                "where": "UPPER(Matricule) IN ('AB-0703','RGIO19','RGIR1')",
                "outFields": "*", "returnGeometry": "true", "outSR": "4326",
                "returnIdsOnly": "false", "f": "json"
            })
            feats = q.get("features", [])
            layer["exact_query"] = {"url": qurl, "http_status": qstatus, "count": len(feats)}
            for feat in feats:
                attrs = feat.get("attributes", {})
                oid_field = meta.get("objectIdField") or "OBJECTID"
                oid = attrs.get(oid_field)
                matricule = str(attrs.get("Matricule", "")).upper()
                entry = {"layer": name, "matricule": matricule, "object_id": oid,
                         "attributes": attrs, "geometry": feat.get("geometry"),
                         "attachments": None, "related_records": []}
                if meta.get("hasAttachments") and oid is not None:
                    try:
                        att, ast, aurl = get_json(base + "/queryAttachments", {
                            "objectIds": str(oid), "returnUrl": "false", "f": "json"
                        })
                        groups = att.get("attachmentGroups", [])
                        entry["attachments"] = {
                            "url": aurl, "http_status": ast,
                            "groups": [{"parent_object_id": g.get("parentObjectId"),
                                        "attachment_count": len(g.get("attachmentInfos", [])),
                                        "items": [{"id": a.get("id"), "name": a.get("name"),
                                                   "content_type": a.get("contentType"),
                                                   "size": a.get("size"), "keywords": a.get("keywords")}
                                                  for a in g.get("attachmentInfos", [])]}
                                       for g in groups]
                        }
                    except Exception as exc:
                        entry["attachments"] = {"error": f"{type(exc).__name__}: {str(exc)[:250]}"}
                for rel in meta.get("relationships", []):
                    rid = rel.get("id")
                    if rid is None or oid is None:
                        continue
                    try:
                        related, rst, rurl = get_json(base + f"/{oid}/relatedRecords", {
                            "relationshipId": rid, "outFields": "*", "returnGeometry": "false", "f": "json"
                        })
                        entry["related_records"].append({
                            "relationship_id": rid, "relationship_name": rel.get("name"),
                            "url": rurl, "http_status": rst,
                            "records": related.get("relatedRecordGroups", [])
                        })
                    except Exception as exc:
                        entry["related_records"].append({
                            "relationship_id": rid, "relationship_name": rel.get("name"),
                            "error": f"{type(exc).__name__}: {str(exc)[:250]}"
                        })
                report["exact_point_matches"].append(entry)
            layer["exact_match_ids"] = [str((f.get("attributes") or {}).get("Matricule")) for f in feats]
        except Exception as exc:
            layer["error"] = f"{type(exc).__name__}: {str(exc)[:350]}"
        report["layers"].append(layer)

    exact = report["exact_point_matches"]
    def has_evidence(e):
        attrs = e.get("attributes", {})
        keys = " ".join(str(k).lower() for k in attrs)
        return any(t in keys for t in ("survey_date", "date_lev", "datum", "epoch", "uncert", "precision", "accuracy", "sigma"))
    fiche_items = sum(
        len(g.get("items", []))
        for e in exact for g in ((e.get("attachments") or {}).get("groups", []))
    )
    report["summary"] = {
        "exact_target_point_records_found": len(exact),
        "exact_target_matricules_found": sorted({e["matricule"] for e in exact}),
        "target_point_records_with_survey_or_accuracy_fields": sum(has_evidence(e) for e in exact),
        "attachment_files_listed_for_exact_target_points": fiche_items,
        "related_record_groups_returned": sum(len(e.get("related_records", [])) for e in exact),
        "exact_official_point_fiche_verified": False,
        "independently_validated_ground_controls": 0,
        "gps_leak_candidates_created": False,
        "decision": "EXACT_POINT_RECORDS_CHECKED_OFFICIAL_POINT_FICHE_AND_SURVEY_ACCURACY_NOT_YET_VERIFIED"
    }
    report["safety_invariants"] = {
        "gps_leak_candidates_created": False, "leak_diagnosis": False,
        "source_rasters_modified": False, "reprojection": False, "resampling": False,
        "main_branch_modified": False, "adi_commerce_modified": False,
        "production_deployment": False
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"version": "V8.33", "summary": report["summary"],
                      "layers": [{"name": x["name"], "metadata": x.get("metadata"),
                                  "exact_query": x.get("exact_query"), "error": x.get("error")}
                                 for x in report["layers"]],
                      "exact_point_matches": report["exact_point_matches"],
                      "sources": report["sources"],
                      "safety_invariants": report["safety_invariants"]},
                     indent=2, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
