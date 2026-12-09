#!/usr/bin/env python3
"""V8.30.1 read-only audit of YKRO00CIV IGS site log and official SINEX solutions."""
import datetime as dt, gzip, json, math, re, sys
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

STATION="YKRO00CIV"
SITE="https://network.igs.org/YKRO00CIV"
LOG="https://network.igs.org/api/public/download/YKRO00CIV.log?lower_case=1"
PILOT=(5.416,-4.020)
TIMEOUT=60

def get(url, limit=25_000_000):
    req=Request(url,headers={"User-Agent":"ADI-Water-Leak-Finder-V8.30-read-only/1.0"})
    with urlopen(req,timeout=TIMEOUT) as r:
        data=r.read(limit+1)
        if len(data)>limit: raise ValueError("response exceeds safety size limit")
        return r.status,r.geturl(),data

def field(text,label):
    m=re.search(r"^\s*"+re.escape(label)+r"\s*:\s*(.*?)\s*$",text,re.M)
    return m.group(1) if m else None

def dms_to_decimal(s, sign):
    # IGS site-log format: ddmmss.ss or dddmmss.ss
    v=float(s); deg=int(v//10000); rem=v-deg*10000
    minute=int(rem//100); sec=rem-minute*100
    out=deg+minute/60+sec/3600
    return -out if sign=="-" else out

def block(text, start_marker, end_marker):
    a=text.find(start_marker)
    if a<0: return ""
    b=text.find(end_marker,a+len(start_marker))
    return text[a:] if b<0 else text[a:b]

def local_field(text,label):
    m=re.search(r"(?m)^\s*"+re.escape(label)+r"\s*:\s*(.*?)\s*$",text)
    return m.group(1) if m else None

def parse_site_log(text):
    latraw=field(text,"Latitude (N is +)")
    lonraw=field(text,"Longitude (E is +)")
    lat=dms_to_decimal(latraw[1:],latraw[0]) if latraw else None
    lon=dms_to_decimal(lonraw[1:],lonraw[0]) if lonraw else None
    receiver=block(text,"3.11 Receiver Type","3.x  Receiver Type")
    antenna=block(text,"4.2  Antenna Type","4.x  Antenna Type")
    ties=block(text,"5.   Surveyed Local Ties","6.   Frequency Standard")
    return {
      "prepared_date":field(text,"Date Prepared"),
      "station_name":field(text,"Site Name"),
      "station_id":field(text,"Nine Character ID"),
      "domes":field(text,"IERS DOMES Number"),
      "monument_description":field(text,"Monument Description"),
      "monument_height_m":field(text,"Height of the Monument"),
      "foundation":field(text,"Monument Foundation"),
      "installation_date":field(text,"Date Installed"),
      "approximate_itrf_xyz_m":[field(text,"X coordinate (m)"),field(text,"Y coordinate (m)"),field(text,"Z coordinate (m)")],
      "approximate_itrf_latitude_deg":lat,"approximate_itrf_longitude_deg":lon,
      "receiver_current":local_field(receiver,"3.11 Receiver Type"),
      "receiver_firmware_current":local_field(receiver,"Firmware Version"),
      "receiver_installation_date":local_field(receiver,"Date Installed"),
      "receiver_removal_date":local_field(receiver,"Date Removed"),
      "antenna_current":local_field(antenna,"4.2  Antenna Type"),
      "antenna_marker_to_arp_up_m":local_field(antenna,"Marker->ARP Up Ecc. (m)"),
      "antenna_marker_to_arp_north_m":local_field(antenna,"Marker->ARP North Ecc(m)"),
      "antenna_marker_to_arp_east_m":local_field(antenna,"Marker->ARP East Ecc(m)"),
      "antenna_installation_date":local_field(antenna,"Date Installed"),
      "antenna_removal_date":local_field(antenna,"Date Removed"),
      "populated_local_tie_records":len(re.findall(r"(?m)^\s*5\.[0-9]+\s+Tied Marker Name\s*:\s*\S",ties)),
      "local_ties_section_present":bool(ties)
    }

def parse_sinex(raw, url):
    data=gzip.decompress(raw) if raw[:2]==b"\x1f\x8b" else raw
    text=data.decode("ascii","replace")
    header=text.splitlines()[0] if text.splitlines() else ""
    frame=header.split()[2] if len(header.split())>2 else None
    in_est=False; values={}
    for line in text.splitlines():
        if line.startswith("+SOLUTION/ESTIMATE"): in_est=True; continue
        if line.startswith("-SOLUTION/ESTIMATE"): in_est=False
        if not in_est: continue
        p=line.split()
        if len(p)<10 or p[0] not in ("STAX","STAY","STAZ","VELX","VELY","VELZ"): continue
        if p[2].upper() not in ("YKRO","YKRO00CIV"): continue
        # SINEX columns: type, index, site, point, solution, ref_epoch, unit, constraint, estimate, stddev
        try:
            values.setdefault(p[0],[]).append({
              "site":p[2],"point":p[3],"solution":p[4],"reference_epoch":p[5],
              "unit":p[6],"estimate":float(p[8]),"formal_stddev":float(p[9])})
        except (ValueError,IndexError): pass
    xyz={}
    for typ,key in (("STAX","X"),("STAY","Y"),("STAZ","Z")):
        if values.get(typ): xyz[key]=values[typ][-1]
    complete=all(k in xyz for k in "XYZ")
    return {"url":url,"file_bytes_uncompressed":len(data),"sinex_header":header,
      "reference_frame_header_token":frame,"station_estimates":values,
      "complete_xyz_solution_present":complete,"xyz_m":{k:v["estimate"] for k,v in xyz.items()} if complete else None,
      "coordinate_formal_stddev_m":{k:v["formal_stddev"] for k,v in xyz.items()} if complete else None}

def ecef_to_geodetic(x,y,z):
    a=6378137.0; f=1/298.257223563; e2=f*(2-f)
    lon=math.atan2(y,x); p=math.hypot(x,y); lat=math.atan2(z,p*(1-e2))
    for _ in range(12):
        n=a/math.sqrt(1-e2*math.sin(lat)**2)
        h=p/math.cos(lat)-n
        lat=math.atan2(z,p*(1-e2*n/(n+h)))
    n=a/math.sqrt(1-e2*math.sin(lat)**2); h=p/math.cos(lat)-n
    return math.degrees(lat),math.degrees(lon),h

def main():
    report={"version":"V8.30","mode":"READ_ONLY_SITE_LOG_AND_SINEX_AUDIT","station":STATION,"pilot_reference":{"latitude":PILOT[0],"longitude":PILOT[1]},"sources":[]}
    try:
        status,url,raw=get(LOG,2_000_000)
        log=raw.decode("utf-8","replace")
        report["site_log"]={"http_status":status,"url":url,"parsed":parse_site_log(log),"raw_bytes":len(raw)}
        p=report["site_log"]["parsed"]
        if p["approximate_itrf_latitude_deg"] is not None:
            report["site_log"]["distance_from_abobo_km"]=round(6371.0088*2*math.asin(math.sqrt(
              math.sin(math.radians((p["approximate_itrf_latitude_deg"]-PILOT[0])/2)**2)+
              math.cos(math.radians(PILOT[0]))*math.cos(math.radians(p["approximate_itrf_latitude_deg"]))*math.sin(math.radians((p["approximate_itrf_longitude_deg"]-PILOT[1])/2)**2))),3)
    except Exception as e:
        report["site_log"]={"error":type(e).__name__+": "+str(e)[:300]}
    # Latest fully delayed weekly solution candidate: GPS week 2446 began 2026-11-22 (day 326).
    weekly_name="IGS0OPSSNX_20263260000_07D_07D_SOL.SNX.gz"
    urls=[
      "https://igs.gnsswhu.cn/pub/gps/products/2446/"+weekly_name,
      "https://igs.ign.fr/pub/igs/products/2446/"+weekly_name,
      "https://igs-rf.ign.fr/pub/igs/products/2446/"+weekly_name,
      "https://gssc.esa.int/cddis/gnss/products/2446/"+weekly_name,
      "https://cddis.nasa.gov/archive/gnss/products/2446/"+weekly_name,
      "https://igs.gnsswhu.cn/pub/gps/products/2433/IGS0OPSSNX_1994002_2026241_00U_SOL.SNX.gz"
    ]
    sinex=[]
    for url in urls:
        try:
            status,final,data=get(url,30_000_000)
            if data.lstrip().startswith(b"<!DOCTYPE html") or data.lstrip().startswith(b"<html"):
                raise ValueError("HTTP response was an HTML/login page, not a SINEX product")
            item=parse_sinex(data,final); item["http_status"]=status
            item["compressed_bytes"]=len(data)
            sinex.append(item)
            if item["complete_xyz_solution_present"]: break
        except Exception as e:
            sinex.append({"url":url,"error":type(e).__name__+": "+str(e)[:250]})
    report["sinex_attempts"]=sinex
    usable=next((x for x in sinex if x.get("complete_xyz_solution_present")),None)
    if usable:
        xyz=usable["xyz_m"]
        report["sinex_geodetic_position_wgs84_derived"]=ecef_to_geodetic(xyz["X"],xyz["Y"],xyz["Z"])
        report["decision"]="SITE_LOG_AND_SINEX_COORDINATE_SOLUTION_RETRIEVED_REQUIRES_EPOCH_COVARIANCE_AND_LOCAL_TIE_REVIEW"
    else:
        report["decision"]="SITE_LOG_RETRIEVED_SINEX_COORDINATE_SOLUTION_NOT_RETRIEVED"
    report["interpretation"]=[
      "The IGS site log describes a GNSS monument in Yamoussoukro, not in the Abobo pilot AOI.",
      "Site-log approximate ITRF coordinates are metadata, not a current independently surveyed local control point for Abobo.",
      "SINEX formal standard deviations are solution-internal formal uncertainties; they are not independent absolute accuracy validation.",
      "A valid SINEX position requires checking solution epoch, reference frame realization, discontinuity/solution number, velocity propagation, covariance and antenna reference-point offsets.",
      "No station coordinate is used as a water-leak point, pipe/valve location, or Abobo ground control."
    ]
    report["safety_invariants"]={"gps_candidates_created":False,"leak_diagnosis":False,"source_rasters_modified":False,
      "reprojection":False,"resampling":False,"main_branch_modified":False,"adi_commerce_modified":False,"production_deployment":False}
    Path("v830-ykro-sinex-metadata-audit.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0 if report["site_log"].get("parsed") else 2

if __name__=="__main__": raise SystemExit(main())
