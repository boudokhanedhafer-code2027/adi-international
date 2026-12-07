#!/usr/bin/env python3
"""Bounded ASF/Earthdata access check for two known Sentinel-1 GRD products.

Uses ASF's supported ASFSession + Earthdata Login authentication and a
one-byte HTTP Range request. Never downloads a complete scene.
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
        "version": "V8.13-ASF-GRD-authenticated-range-access-1.1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Alaska Satellite Facility (ASF)",
        "authentication_method": "ASFSession with GitHub Actions Earthdata Login secrets",
        "probe": "GET Range bytes=0-0; response stream closed without reading full product",
        "targets": [],
        "credentials_configured": bool(os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")),
        "downloaded_full_products": False,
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
            "redirect_count": None,
            "access_result": "NOT_TESTED",
            "error_type": None,
            "error_message": None,
        }
        try:
            results = asf.granule_search([granule])
            matches = list(results)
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
                headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"},
                stream=True,
                allow_redirects=True,
                timeout=(30, 90),
            )
            try:
                row["http_status"] = response.status_code
                row["content_type"] = response.headers.get("Content-Type")
                row["content_length"] = response.headers.get("Content-Length")
                row["content_range"] = response.headers.get("Content-Range")
                row["final_host"] = safe_host(response.url)
                row["redirect_count"] = len(response.history)
                if response.status_code == 206 and row["content_range"]:
                    row["access_result"] = "ACCESS_CONFIRMED_HTTP_RANGE_206"
                elif response.status_code == 200:
                    row["access_result"] = "ACCESS_CONFIRMED_HTTP_200_RANGE_IGNORED_NO_BODY_READ"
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

    successful = sum(
        t["access_result"] in (
            "ACCESS_CONFIRMED_HTTP_RANGE_206",
            "ACCESS_CONFIRMED_HTTP_200_RANGE_IGNORED_NO_BODY_READ",
        ) for t in report["targets"]
    )
    report["successful_access_checks"] = successful
    report["decision"] = (
        "BOTH_GRD_PRODUCTS_ACCESSIBLE_NO_FULL_DOWNLOAD_PERFORMED"
        if successful == len(TARGETS) else
        "PARTIAL_GRD_ACCESS_CHECK" if successful else
        "GRD_ACCESS_NOT_CONFIRMED"
    )
    return report


if __name__ == "__main__":
    result = main()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["decision"] in ("BLOCKED_EARTHDATA_GITHUB_SECRETS_MISSING", "GRD_ACCESS_NOT_CONFIRMED"):
        raise SystemExit(1)
