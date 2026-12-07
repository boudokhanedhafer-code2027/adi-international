#!/usr/bin/env python3
"""Bounded ASF/Earthdata product-file validation for two Sentinel-1 GRD scenes.

Authenticates with ASFSession, requests only bytes 0-3, and validates the ZIP
signature. It never downloads a complete scene.
"""
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlparse

import asf_search as asf

TARGETS = [
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2",
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_6463",
]
OUT = "v813-asf-grd-access-preflight.json"
ZIP_SIGNATURES = (b"PK\\x03\\x04", b"PK\\x05\\x06", b"PK\\x07\\x08")


def safe_host(url):
    try:
        return urlparse(url).hostname
    except Exception:
        return None


def product_properties(product):
    props = getattr(product, "properties", None)
    if isinstance(props, dict):
        return props
    if isinstance(product, dict):
        return product.get("properties", product)
    return {}


def main():
    report = {
        "version": "V8.13-ASF-GRD-authenticated-file-signature-1.2",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Alaska Satellite Facility (ASF)",
        "authentication_method": "ASFSession with GitHub Actions Earthdata Login secrets",
        "probe": "GET Range bytes=0-3; read at most four bytes; verify ZIP signature; close response",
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
            "content_disposition": None,
            "final_host": None,
            "redirect_count": None,
            "first_four_bytes_hex": None,
            "zip_signature_valid": False,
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
            props = product_properties(matches[0])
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
                row["content_disposition"] = response.headers.get("Content-Disposition")
                row["final_host"] = safe_host(response.url)
                row["redirect_count"] = len(response.history)
                if response.status_code == 206:
                    first_four = next(response.iter_content(chunk_size=4), b"")
                    row["first_four_bytes_hex"] = first_four[:4].hex()
                    row["zip_signature_valid"] = first_four[:4] in ZIP_SIGNATURES
                    row["access_result"] = (
                        "GRD_ZIP_SIGNATURE_CONFIRMED"
                        if row["zip_signature_valid"] else
                        "HTTP_RANGE_REACHED_BUT_NOT_A_ZIP_PRODUCT"
                    )
                elif response.status_code == 200:
                    row["access_result"] = "RANGE_IGNORED_NO_FILE_SIGNATURE_CHECKED"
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
        "PARTIAL_GRD_ZIP_ACCESS" if successful else
        "GRD_PRODUCT_FILE_NOT_CONFIRMED_XML_OR_OTHER_ENDPOINT_RETURNED"
    )
    return report


if __name__ == "__main__":
    result = main()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["decision"] != "BOTH_GRD_ZIP_PRODUCTS_ACCESSIBLE":
        raise SystemExit(1)
