#!/usr/bin/env python3
"""Non-invasive ASF/Earthdata authentication diagnostic. No archive download."""
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlparse

import asf_search as asf

TARGETS = [
    ("S1C_20261111", "https://datapool.asf.alaska.edu/GRD_HD/SC/S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2.zip"),
    ("S1C_20261123", "https://datapool.asf.alaska.edu/GRD_HD/SC/S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_6463.zip"),
]

def probe(session, url):
    row = {"host": urlparse(url).hostname, "http_status": None,
           "content_type": None, "content_range": None,
           "zip_signature_valid": False, "redirect_chain": []}
    try:
        with session.get(url, headers={"Range": "bytes=0-3", "Accept-Encoding": "identity"},
                         stream=True, allow_redirects=True, timeout=(25, 60)) as response:
            row["http_status"] = response.status_code
            row["content_type"] = response.headers.get("Content-Type")
            row["content_range"] = response.headers.get("Content-Range")
            row["redirect_chain"] = [
                {"status": item.status_code, "host": urlparse(item.url).hostname}
                for item in response.history
            ]
            row["final_host"] = urlparse(response.url).hostname
            first_four = next(response.iter_content(chunk_size=4), b"")
            row["zip_signature_valid"] = first_four[:4] in (
                b"PK\\x03\\x04", b"PK\\x05\\x06", b"PK\\x07\\x08"
            )
    except Exception as exc:
        row["request_error_type"] = type(exc).__name__
    return row

def main():
    report = {
        "version": "V8.13-ASF-Earthdata-auth-diagnostic-1.0",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "branch_scope": "water-leak-v8.13-sar-tiepoint-calibration-qa",
        "credentials_present": bool(os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")),
        "credentials_printed": False,
        "archive_download_attempted": False,
        "targets": [],
        "gps_candidates_enabled": False,
        "radiometric_calibration_validated": False,
    }
    username = os.getenv("EARTHDATA_USERNAME")
    password = os.getenv("EARTHDATA_PASSWORD")
    if not username or not password:
        report["authentication"] = {"status": "SECRETS_MISSING"}
        report["decision"] = "DIAGNOSTIC_COMPLETE_SECRETS_MISSING"
        return report

    auth_session = asf.ASFSession()
    try:
        auth_session.auth_with_creds(username, password)
        report["authentication"] = {"status": "AUTHENTICATED"}
    except Exception as exc:
        report["authentication"] = {
            "status": "AUTH_FAILED",
            "error_type": type(exc).__name__,
        }

    anonymous_session = asf.ASFSession()
    for label, url in TARGETS:
        row = {"target": label}
        row["authenticated_session_probe"] = probe(auth_session, url)
        if report["authentication"]["status"] != "AUTHENTICATED":
            row["anonymous_session_probe"] = probe(anonymous_session, url)
        report["targets"].append(row)

    statuses = [
        item.get("authenticated_session_probe", {}).get("http_status")
        for item in report["targets"]
    ]
    if report["authentication"]["status"] == "AUTHENTICATED" and all(s in (200, 206) for s in statuses):
        report["decision"] = "AUTHENTICATION_AND_ARCHIVE_ACCESS_CONFIRMED"
    elif report["authentication"]["status"] == "AUTHENTICATED":
        report["decision"] = "EARTHDATA_AUTH_OK_BUT_ARCHIVE_ACCESS_BLOCKED"
    else:
        report["decision"] = "EARTHDATA_AUTHENTICATION_FAILED"
    return report

if __name__ == "__main__":
    result = main()
    with open("v813-asf-auth-diagnostic.json", "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # Diagnostic job intentionally exits successfully even when authentication fails:
    # the purpose is to collect safe, non-secret evidence for troubleshooting.
