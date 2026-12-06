#!/usr/bin/env python3
"""V8.13 CDSE authentication + OData product metadata preflight.
Never downloads imagery, prints credentials/tokens, or enables GPS candidates.
"""
import json, os, sys
from datetime import datetime, timezone
import requests

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
ODATA_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
SCENES = [
    ("A", "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_DF4E"),
    ("B", "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_1050"),
]
OUT = "v813-cdse-auth-preflight.json"
report = {
    "version": "V8.13-CDSE-auth-odata-preflight",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "execution_status": "INCOMPLETE",
    "stage": "initialization",
    "credentials_configured": False,
    "token_obtained": False,
    "odata_query_authorized": False,
    "products_matched": False,
    "products": [],
    "imagery_downloaded": False,
    "raster_opened": False,
    "rtc_generated": False,
    "radiometric_calibration_validated": False,
    "coregistration_performed": False,
    "gps_candidates_enabled": False,
    "decision": "AUTH_PREFLIGHT_INCOMPLETE",
}

def main():
    username = os.environ.get("CDSE_USERNAME", "").strip()
    password = os.environ.get("CDSE_PASSWORD", "")
    if not username or not password:
        report["execution_status"] = "BLOCKED_CONFIGURATION"
        report["stage"] = "secrets_check"
        report["decision"] = "CDSE_GITHUB_SECRETS_MISSING"
        report["message"] = "Configure CDSE_USERNAME and CDSE_PASSWORD in GitHub Actions secrets, then rerun this workflow. No credential values were read from logs or printed."
        return 0

    report["credentials_configured"] = True
    report["stage"] = "OAuth2 token request"
    session = requests.Session()
    session.headers.update({"User-Agent": "ADI-Water-Leak-Finder-V8.13-auth-preflight/1.0"})
    response = session.post(
        TOKEN_URL,
        data={
            "client_id": "cdse-public",
            "grant_type": "password",
            "username": username,
            "password": password,
        },
        timeout=45,
    )
    if response.status_code != 200:
        report["execution_status"] = "AUTHENTICATION_FAILED"
        report["decision"] = "CDSE_OAUTH_TOKEN_FAILED"
        report["http_status"] = response.status_code
        # Do not include response body: it may contain account or authentication details.
        return 1
    token_data = response.json()
    token = token_data.get("access_token")
    if not token:
        report["execution_status"] = "AUTHENTICATION_FAILED"
        report["decision"] = "CDSE_OAUTH_TOKEN_MISSING"
        return 1
    report["token_obtained"] = True

    session.headers.update({"Authorization": "Bearer " + token})
    report["stage"] = "authorized OData product metadata query"
    for label, prefix in SCENES:
        params = {
            "$filter": "startswith(Name,'" + prefix + "')",
            "$select": "Id,Name,ContentLength,ContentDate",
            "$top": "10",
        }
        r = session.get(ODATA_URL, params=params, timeout=60)
        if r.status_code != 200:
            report["execution_status"] = "ODATA_QUERY_FAILED"
            report["decision"] = "CDSE_ODATA_AUTHORIZED_QUERY_FAILED"
            report["http_status"] = r.status_code
            return 1
        values = r.json().get("value", [])
        report["products"].append({
            "scene": label,
            "search_prefix": prefix,
            "matches": [
                {
                    "id": p.get("Id"),
                    "name": p.get("Name"),
                    "content_length": p.get("ContentLength"),
                    "content_date": p.get("ContentDate"),
                } for p in values
            ],
            "match_count": len(values),
        })
    report["odata_query_authorized"] = True
    report["products_matched"] = all(p["match_count"] > 0 for p in report["products"])
    report["execution_status"] = "COMPLETED"
    report["stage"] = "completed"
    report["decision"] = (
        "CDSE_AUTH_AND_ODATA_METADATA_OK_NEXT_TEST_PRODUCT_ACCESS"
        if report["products_matched"]
        else "CDSE_AUTH_OK_ODOATA_PRODUCT_NAME_MATCH_NOT_FOUND"
    )
    return 0

if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except requests.RequestException as exc:
        report["execution_status"] = "NETWORK_ERROR"
        report["decision"] = "CDSE_PROVIDER_OR_NETWORK_ERROR"
        report["error_type"] = type(exc).__name__
        code = 1
    except Exception as exc:
        report["execution_status"] = "PREFLIGHT_ERROR"
        report["decision"] = "CDSE_PREFLIGHT_ERROR"
        report["error_type"] = type(exc).__name__
        code = 1
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(code)
