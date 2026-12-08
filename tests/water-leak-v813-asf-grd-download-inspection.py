#!/usr/bin/env python3
"""Download and inspect the two authorized ASF Sentinel-1 GRD_HD products.

Downloads are confined to the ephemeral GitHub Actions runner. The workflow
does not publish the scene archives as artifacts. It verifies ZIP CRCs,
inventories SAFE metadata, and samples measurement TIFF metadata/DN values.
Raw GRD digital numbers are not calibrated sigma0/gamma0 backscatter.
"""
import hashlib
import json
import os
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import asf_search as asf
import rasterio

TARGETS = [
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2",
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_6463",
]
OUT = "v813-asf-grd-download-inspection.json"
CHUNK_SIZE = 8 * 1024 * 1024
SAMPLE_SHAPE = (1024, 1024)


def safe_url_parts(url):
    parsed = urlparse(url)
    return {"host": parsed.hostname, "path": parsed.path}


def product_properties(product):
    props = getattr(product, "properties", None)
    if isinstance(props, dict):
        return props
    if isinstance(product, dict):
        return product.get("properties", product)
    return {}


def build_product_url(metadata_url):
    parsed = urlparse(metadata_url)
    marker = "/METADATA_GRD_HD/"
    if marker not in parsed.path or not parsed.path.endswith(".iso.xml"):
        raise ValueError("Unexpected ASF GRD_HD metadata URL")
    path = parsed.path.replace(marker, "/GRD_HD/", 1)
    path = path[:-len(".iso.xml")] + ".zip"
    return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


def download_archive(session, url, destination):
    digest = hashlib.sha256()
    total = 0
    start = time.monotonic()
    with session.get(url, stream=True, allow_redirects=True, timeout=(30, 180)) as response:
        response.raise_for_status()
        expected = response.headers.get("Content-Length")
        with open(destination, "wb") as output:
            for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                output.write(chunk)
                digest.update(chunk)
                total += len(chunk)
                if total and total % (256 * 1024 * 1024) < CHUNK_SIZE:
                    print(f"Downloaded {total / (1024**2):.0f} MiB", flush=True)
    if expected and total != int(expected):
        raise IOError(f"Downloaded byte count {total} differs from Content-Length {expected}")
    return {
        "bytes_downloaded": total,
        "sha256": digest.hexdigest(),
        "download_seconds": round(time.monotonic() - start, 2),
        "content_length_header": expected,
    }


def inspect_archive(zip_path):
    result = {
        "zip_integrity": "NOT_CHECKED",
        "zip_member_count": 0,
        "measurement_files": [],
        "annotation_files": [],
        "calibration_files": [],
        "noise_files": [],
        "manifest_files": [],
        "raster_inspection": [],
    }
    with zipfile.ZipFile(zip_path, "r") as archive:
        members = archive.infolist()
        result["zip_member_count"] = len(members)
        bad = archive.testzip()
        if bad:
            raise IOError(f"ZIP CRC failure in member: {Path(bad).name}")
        result["zip_integrity"] = "ALL_MEMBER_CRC_CHECKS_PASSED"
        names = [m.filename for m in members if not m.is_dir()]
        result["measurement_files"] = [n for n in names if "/measurement/" in n.lower() and n.lower().endswith((".tif", ".tiff"))]
        result["annotation_files"] = [n for n in names if "/annotation/" in n.lower() and n.lower().endswith(".xml")]
        result["calibration_files"] = [n for n in names if "/calibration/" in n.lower() and n.lower().endswith(".xml")]
        result["noise_files"] = [n for n in names if "/noise/" in n.lower() and n.lower().endswith(".xml")]
        result["manifest_files"] = [n for n in names if n.lower().endswith("manifest.safe")]

    for member in result["measurement_files"]:
        vsi_path = f"/vsizip/{Path(zip_path).resolve()}/{member}"
        item = {"member": Path(member).name, "open_status": "NOT_OPENED"}
        try:
            with rasterio.open(vsi_path) as ds:
                item.update({
                    "open_status": "OPENED",
                    "driver": ds.driver,
                    "width": ds.width,
                    "height": ds.height,
                    "count": ds.count,
                    "dtypes": list(ds.dtypes),
                    "crs": str(ds.crs) if ds.crs else None,
                    "bounds": [float(v) for v in ds.bounds],
                    "transform": [float(v) for v in ds.transform[:6]],
                    "nodata": ds.nodata,
                    "block_shapes": [list(x) for x in ds.block_shapes],
                })
                out_h = min(SAMPLE_SHAPE[0], ds.height)
                out_w = min(SAMPLE_SHAPE[1], ds.width)
                sample = ds.read(
                    1, out_shape=(out_h, out_w), masked=True,
                    resampling=rasterio.enums.Resampling.nearest,
                )
                compressed = sample.compressed()
                if compressed.size:
                    item["sample_shape"] = [int(out_h), int(out_w)]
                    item["sample_valid_count"] = int(compressed.size)
                    item["sample_min_dn"] = float(compressed.min())
                    item["sample_max_dn"] = float(compressed.max())
                    item["sample_mean_dn"] = float(compressed.mean())
                item["interpretation"] = "sampled raw GRD digital numbers; not calibrated sigma0/gamma0"
        except Exception as exc:
            item["open_status"] = "FAILED"
            item["error_type"] = type(exc).__name__
            item["error_message"] = str(exc)[:400]
        result["raster_inspection"].append(item)

    result["all_measurement_rasters_opened"] = (
        bool(result["measurement_files"])
        and len(result["raster_inspection"]) == len(result["measurement_files"])
        and all(x["open_status"] == "OPENED" for x in result["raster_inspection"])
    )
    result["required_metadata_present"] = all((
        bool(result["manifest_files"]),
        bool(result["annotation_files"]),
        bool(result["calibration_files"]),
        bool(result["noise_files"]),
    ))
    return result


def main():
    report = {
        "version": "V8.13-ASF-GRD-full-download-integrity-and-raster-inspection-1.0",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Alaska Satellite Facility (ASF)",
        "branch_scope": "water-leak-v8.13-sar-tiepoint-calibration-qa",
        "download_authorized": True,
        "download_destination": "ephemeral GitHub Actions runner temporary storage",
        "archives_published_as_artifacts": False,
        "targets": [],
        "earthdata_auth_status": "NOT_ATTEMPTED",
        "full_product_downloaded": False,
        "zip_integrity_validated": False,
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

    session = asf.ASFSession()
    try:
        session.auth_with_creds(username, password)
        report["earthdata_auth_status"] = "AUTHENTICATED"
    except Exception as exc:
        # Continue with an anonymous ASF session: some archive URLs may be public.
        report["earthdata_auth_status"] = "AUTH_FAILED_ANONYMOUS_FALLBACK"
        report["earthdata_auth_error_type"] = type(exc).__name__
        session = asf.ASFSession()

    all_downloaded = True
    all_zip_valid = True
    all_rasters_opened = True
    with tempfile.TemporaryDirectory(prefix="adi-v813-asf-") as temp_dir:
        for granule in TARGETS:
            row = {
                "granule": granule,
                "catalogue_match": False,
                "product_url": None,
                "download": None,
                "archive_inspection": None,
                "error_type": None,
                "error_message": None,
            }
            try:
                matches = list(asf.granule_search([granule]))
                row["catalogue_match"] = bool(matches)
                if not matches:
                    raise RuntimeError("Granule not found in ASF catalogue")
                props = product_properties(matches[0])
                metadata_url = props.get("url") or props.get("downloadUrl") or props.get("download_url")
                if not metadata_url:
                    raise RuntimeError("ASF catalogue metadata URL missing")
                product_url = build_product_url(metadata_url)
                row["product_url"] = safe_url_parts(product_url)
                # Confirm anonymous/authenticated access to actual ZIP bytes before
                # committing to a multi-hundred-megabyte download.
                with session.get(
                    product_url,
                    headers={"Range": "bytes=0-3", "Accept-Encoding": "identity"},
                    stream=True,
                    allow_redirects=True,
                    timeout=(30, 90),
                ) as probe:
                    probe_status = probe.status_code
                    first_four = next(probe.iter_content(chunk_size=4), b"")
                    row["range_probe"] = {
                        "http_status": probe_status,
                        "content_type": probe.headers.get("Content-Type"),
                        "content_range": probe.headers.get("Content-Range"),
                        "zip_signature_valid": first_four[:4] in (b"PK\\x03\\x04", b"PK\\x05\\x06", b"PK\\x07\\x08"),
                    }
                if not row["range_probe"]["zip_signature_valid"]:
                    raise RuntimeError(
                        "ASF ZIP access probe failed; HTTP "
                        + str(row["range_probe"]["http_status"])
                        + "; full download was not attempted"
                    )
                zip_path = os.path.join(temp_dir, granule + ".zip")
                row["download"] = download_archive(session, product_url, zip_path)
                inspection = inspect_archive(zip_path)
                row["archive_inspection"] = inspection
                all_zip_valid = all_zip_valid and inspection["zip_integrity"] == "ALL_MEMBER_CRC_CHECKS_PASSED"
                all_rasters_opened = all_rasters_opened and inspection["all_measurement_rasters_opened"]
                report["targets"].append(row)
            except Exception as exc:
                all_downloaded = False
                all_zip_valid = False
                all_rasters_opened = False
                row["error_type"] = type(exc).__name__
                row["error_message"] = str(exc)[:500]
                report["targets"].append(row)
        report["full_product_downloaded"] = all_downloaded and len(report["targets"]) == len(TARGETS)
        report["zip_integrity_validated"] = all_zip_valid and report["full_product_downloaded"]
        report["raster_opened"] = all_rasters_opened and report["full_product_downloaded"]
    report["radiometric_calibration_validated"] = False
    report["coregistration_performed"] = False
    report["gps_candidates_enabled"] = False
    if report["full_product_downloaded"] and report["zip_integrity_validated"] and report["raster_opened"]:
        report["decision"] = "BOTH_GRD_DOWNLOADED_CRC_VALID_RASTERS_OPENED_RAW_DN_ONLY"
    elif report["full_product_downloaded"] and report["zip_integrity_validated"]:
        report["decision"] = "GRD_DOWNLOADED_CRC_VALID_RASTER_INSPECTION_INCOMPLETE"
    else:
        report["decision"] = "GRD_DOWNLOAD_OR_INTEGRITY_CHECK_FAILED"
    return report


if __name__ == "__main__":
    result = main()
    with open(OUT, "w", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["decision"] != "BOTH_GRD_DOWNLOADED_CRC_VALID_RASTERS_OPENED_RAW_DN_ONLY":
        raise SystemExit(1)
