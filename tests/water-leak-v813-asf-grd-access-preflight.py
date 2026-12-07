#!/usr/bin/env python3
"""Bounded ASF Sentinel-1 GRD archive access check.

ASF catalogue 'url' can identify the ISO XML metadata asset. This check derives
the sibling GRD_HD ZIP URL from that observed metadata path, then requests only
bytes 0-3 and validates the ZIP signature. No scene body is downloaded.
"""
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse

import asf_search as asf

TARGETS = [
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2",
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_6463",
]
OUT = "v813-asf-grd-access-preflight.json"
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


def build_product_url(metadata_url):
    """Map observed ASF METADATA_GRD_HD granule URL to sibling GRD_HD ZIP."""
    parsed = urlparse(metadata_url)
    marker = "/METADATA_GRD_HD/"
    if marker not in parsed.path or not parsed.path.endswith(".iso.xml"):
        raise ValueError("Catalogue URL is not an ASF GRD_HD ISO metadata path")
    path = parsed.path.replace(marker, "/GRD_HD/", 1)
    path = path[:-len(".iso.xml")] + ".zip"
    return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


def is_zip_signature(data):
    return data[:4] in ZIP_SIGNATURES


def main():
    report = {
        "version": "V8.13-ASF-GRD-product-archive-range-check-1.4",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Alaska Satellite Facility (ASF)",
        "authentication_method": "ASFSession with GitHub Actions Earthdata Login secrets",
        "probe": "Authenticated GET Range bytes=0-3 against GRD_HD ZIP URL; read at most four bytes",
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
            "metadata_url": None,
            "candidate_product_url": None,
            "request_attempted": False,
            "http_status": None,
            "content_type": None,
            "content_range": None,
            "content_length": None,
            "final_host": None,
            "final_path": None,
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
                row["access_result"] = "GRANULE_NOT_FOUND_IN_CATALOGUE"
                report["targets"].append(row)
                continue

            props = product_properties(matches[0])
            metadata_url = props.get("url") or props.get("downloadUrl") or props.get("download_url")
            row["metadata_url"] = safe_url_parts(metadata_url) if metadata_url else None
            if not metadata_url:
                row["access_result"] = "CATALOGUE_METADATA_URL_MISSING"
                report["targets"].append(row)
                continue

            product_url = build_product_url(metadata_url)
            row["candidate_product_url"] = safe_url_parts(product_url)
            row["request_attempted"] = True
            response = session.get(
                product_url,
                headers={"Range": "bytes=0-3", "Accept-Encoding": "identity"},
                stream=True,
                allow_redirects=True,
                timeout=(30, 90),
            )
            try:
                row["http_status"] = response.status_code
                row["content_type"] = response.headers.get("Content-Type")
                row["content_range"] = response.headers.get("Content-Range")
                row["content_length"] = response.headers.get("Content-Length")
                final = safe_url_parts(response.url)
                row["final_host"] = final["host"]
                row["final_path"] = final["path"]
                row["redirect_count"] = len(response.history)

                if response.status_code == 206:
                    first_four = next(response.iter_content(chunk_size=4), b"")
                    row["first_four_bytes_hex"] = first_four[:4].hex()
                    row["zip_signature_valid"] = is_zip_signature(first_four)
                    row["access_result"] = (
                        "GRD_ZIP_SIGNATURE_CONFIRMED"
                        if row["zip_signature_valid"] else
                        "RANGE_RESPONSE_NOT_A_ZIP_SIGNATURE"
                    )
                elif response.status_code in (401, 403):
                    row["access_result"] = "AUTHORIZATION_DENIED"
                elif response.status_code == 404:
                    row["access_result"] = "GRD_ARCHIVE_URL_NOT_FOUND"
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
        "BOTH_GRD_ZIP_PRODUCTS_ACCESSIBLE_NO_FULL_DOWNLOAD"
        if successful == len(TARGETS) else
        "PARTIAL_GRD_ARCHIVE_ACCESS" if successful else
        "GRD_ARCHIVE_ACCESS_NOT_CONFIRMED"
    )
    return report


if __name__ == "__main__":
    result = main()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["decision"] != "BOTH_GRD_ZIP_PRODUCTS_ACCESSIBLE_NO_FULL_DOWNLOAD":
        raise SystemExit(1)
