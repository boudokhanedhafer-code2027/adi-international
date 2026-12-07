#!/usr/bin/env python3
"""Diagnose ASF product URL responses without downloading Sentinel-1 scenes.

For a genuine ZIP response, reads only four signature bytes. If ASF returns a
small XML error document instead, captures at most 64 KiB to classify the
server response. No complete GRD product is downloaded.
"""
import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlparse

import asf_search as asf

TARGETS = [
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2",
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_6463",
]
OUT = "v813-asf-grd-access-preflight.json"
MAX_ERROR_BODY = 65536
ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def safe_url_parts(url):
    try:
        parsed = urlparse(url)
        return {"host": parsed.hostname, "path": parsed.path}
    except Exception:
        return {"host": None, "path": None}


def product_properties(product):
    props = getattr(product, "properties", None)
    if isinstance(props, dict):
        return props
    if isinstance(product, dict):
        return product.get("properties", product)
    return {}


def parse_error_xml(body):
    """Return non-sensitive XML error fields; never return the raw document."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return {"xml_parseable": False}
    fields = {}
    for element in root.iter():
        name = element.tag.rsplit("}", 1)[-1]
        if name in {"Code", "Message", "RequestId", "HostId", "Resource"}:
            value = (element.text or "").strip()
            if name == "Resource":
                value = safe_url_parts(value).get("path") or ""
            fields[name.lower()] = value[:1000]
    fields["xml_parseable"] = True
    fields["xml_root"] = root.tag.rsplit("}", 1)[-1]
    return fields


def is_zip_signature(data):
    return data[:4] in ZIP_SIGNATURES


def main():
    report = {
        "version": "V8.13-ASF-GRD-XML-response-diagnostic-1.3",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Alaska Satellite Facility (ASF)",
        "authentication_method": "ASFSession with GitHub Actions Earthdata Login secrets",
        "probe": "Range GET; four bytes for ZIP signature; up to 64 KiB only if XML response",
        "targets": [],
        "credentials_configured": bool(os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")),
        "full_product_downloaded": False,
        "raster_opened": False,
        "radiometric_calibration_validated": False,
        "coregistration_performed": False,
        "gps_candidates_enabled": False,
    }
    username = os.getenv("EARTHDATA_USERNAME")
    password = os.getenv("EARTHDATA_PASSWORD")
    if not username or not password:
        report["decision"] = "BLOCKED_EARTHDATA_GITHUB_SECRETS_MISSING"
        return report

    session = asf.ASFSession().auth_with_creds(username, password)
    for granule in TARGETS:
        row = {
            "granule": granule,
            "catalogue_match": False,
            "download_url_present": False,
            "request_attempted": False,
            "http_status": None,
            "content_type": None,
            "content_length": None,
            "content_range": None,
            "final_host": None,
            "final_path": None,
            "redirect_count": None,
            "first_four_bytes_hex": None,
            "zip_signature_valid": False,
            "xml_error": None,
            "product_url_fields": {},
            "access_result": "NOT_TESTED",
            "error_type": None,
            "error_message": None,
        }
        try:
            matches = list(asf.granule_search([granule]))
            row["catalogue_match"] = bool(matches)
            if not matches:
                row["access_result"] = "GRANULE_NOT_FOUND_IN_AUTHENTICATED_LOOKUP"
                report["targets"].append(row)
                continue

            product = matches[0]
            props = product_properties(product)
            for key in ("url", "additionalUrls", "s3Urls"):
                value = props.get(key)
                urls = value if isinstance(value, list) else ([value] if value else [])
                row["product_url_fields"][key] = [
                    safe_url_parts(item) for item in urls if isinstance(item, str)
                ]

            url = props.get("url") or props.get("downloadUrl") or props.get("download_url")
            row["download_url_present"] = bool(url)
            if not url:
                row["access_result"] = "DOWNLOAD_URL_MISSING_FROM_CATALOGUE_RESULT"
                report["targets"].append(row)
                continue

            row["request_attempted"] = True
            response = session.get(
                url,
                headers={"Range": "bytes=0-3", "Accept-Encoding": "identity"},
                stream=True,
                allow_redirects=True,
                timeout=(30, 90),
            )
            try:
                row["http_status"] = response.status_code
                row["content_type"] = response.headers.get("Content-Type")
                row["content_length"] = response.headers.get("Content-Length")
                row["content_range"] = response.headers.get("Content-Range")
                final = safe_url_parts(response.url)
                row["final_host"] = final["host"]
                row["final_path"] = final["path"]
                row["redirect_count"] = len(response.history)

                if response.status_code == 206:
                    first_four = next(response.iter_content(chunk_size=4), b"")
                    row["first_four_bytes_hex"] = first_four[:4].hex()
                    row["zip_signature_valid"] = is_zip_signature(first_four)
                    if row["zip_signature_valid"]:
                        row["access_result"] = "GRD_ZIP_SIGNATURE_CONFIRMED"
                    elif "xml" in (row["content_type"] or "").lower():
                        body = bytearray(first_four)
                        for chunk in response.iter_content(chunk_size=8192):
                            remaining = MAX_ERROR_BODY - len(body)
                            if remaining <= 0:
                                break
                            body.extend(chunk[:remaining])
                        row["xml_error"] = parse_error_xml(bytes(body))
                        row["xml_error"]["body_bytes_captured"] = len(body)
                        row["access_result"] = "ASF_XML_ERROR_RESPONSE_CLASSIFIED"
                    else:
                        row["access_result"] = "HTTP_RANGE_REACHED_BUT_NOT_A_ZIP_PRODUCT"
                elif response.status_code in (401, 403):
                    row["access_result"] = "AUTHORIZATION_DENIED"
                else:
                    row["access_result"] = "HTTP_RESPONSE_NOT_CONFIRMED"
            finally:
                response.close()
        except Exception as exc:
            row["access_result"] = "REQUEST_FAILED"
            row["error_type"] = type(exc).__name__
            row["error_message"] = str(exc)[:500]
        report["targets"].append(row)

    successful = sum(t["zip_signature_valid"] for t in report["targets"])
    report["successful_zip_signature_checks"] = successful
    report["decision"] = (
        "BOTH_GRD_ZIP_PRODUCTS_ACCESSIBLE"
        if successful == len(TARGETS) else
        "ASF_XML_ERROR_DETAILS_CAPTURED" if any(t["xml_error"] for t in report["targets"]) else
        "GRD_PRODUCT_FILE_NOT_CONFIRMED"
    )
    return report


if __name__ == "__main__":
    result = main()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["decision"] != "BOTH_GRD_ZIP_PRODUCTS_ACCESSIBLE":
        raise SystemExit(1)
