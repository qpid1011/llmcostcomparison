#!/usr/bin/env python3
"""Shared Adaptive SEO Sensor, GSC REST API Client & Digestion Gate (v5.5).

Pure Python 3.11 stdlib (zero pip dependencies). Supports:
1. Permanent Google Cloud Service Account JSON (`GSC_SERVICE_ACCOUNT_JSON`) via `openssl` RS256 JWT,
   plus OAuth2 Refresh Token (`GSC_CLIENT_ID` / `GSC_CLIENT_SECRET` / `GSC_REFRESH_TOKEN`) fallback.
2. Live GSC Search Analytics (`query` + `page`), URL Inspection indexation ratio, and Sitemaps PUT sync.
3. Dual-engine US Autocomplete sensor (Google Chrome US + Bing OpenSearch US) with consensus scoring.
4. Traffic-light indexation throttle (`GREEN_EXPAND` / `CAUTIOUS_1_PER_WEEK` / `HOLD_CONSOLIDATE`).
"""
from __future__ import annotations

import argparse
import base64
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

GSC_SCOPE = "https://www.googleapis.com/auth/webmasters"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _token_from_service_account(raw_json: str) -> str | None:
    info = json.loads(raw_json)
    email = str(info.get("client_email") or "").strip()
    priv_pem = str(info.get("private_key") or "").strip()
    token_uri = str(info.get("token_uri") or "https://oauth2.googleapis.com/token").strip()
    if not (email and priv_pem):
        return None
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    claims = _b64url(
        json.dumps(
            {"iss": email, "scope": GSC_SCOPE, "aud": token_uri, "iat": now, "exp": now + 3600},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False, encoding="utf-8") as kf:
        kf.write(priv_pem)
        key_path = kf.name
    try:
        os.chmod(key_path, 0o600)
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=signing_input,
            capture_output=True,
            check=True,
            timeout=10,
        )
    finally:
        try:
            os.unlink(key_path)
        except OSError:
            pass
    jwt_assertion = f"{header}.{claims}.{_b64url(proc.stdout)}"
    body = urllib.parse.urlencode(
        {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": jwt_assertion}
    ).encode("utf-8")
    req = urllib.request.Request(token_uri, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=12) as resp:
        return str(json.loads(resp.read().decode("utf-8"))["access_token"])


def get_gsc_access_token() -> tuple[str | None, str]:
    sa_raw = os.environ.get("GSC_SERVICE_ACCOUNT_JSON", "").strip()
    if sa_raw:
        try:
            tok = _token_from_service_account(sa_raw)
            if tok:
                return tok, "service_account"
        except Exception:
            pass
    cid = os.environ.get("GSC_CLIENT_ID", "").strip()
    csec = os.environ.get("GSC_CLIENT_SECRET", "").strip()
    rtok = os.environ.get("GSC_REFRESH_TOKEN", "").strip()
    if cid and csec and rtok:
        try:
            tbody = urllib.parse.urlencode(
                {"client_id": cid, "client_secret": csec, "refresh_token": rtok, "grant_type": "refresh_token"}
            ).encode("utf-8")
            treq = urllib.request.Request("https://oauth2.googleapis.com/token", data=tbody, method="POST")
            with urllib.request.urlopen(treq, timeout=10) as tresp:
                return str(json.loads(tresp.read().decode("utf-8"))["access_token"]), "oauth_refresh_token"
        except Exception:
            pass
    return None, "unconfigured"


def fetch_gsc_search_signals(site_prop: str, site_url: str, days: int = 28) -> dict[str, object]:
    tok, auth_mode = get_gsc_access_token()
    if not tok:
        return {"auth_mode": auth_mode, "queries": [], "queries_by_slug": {}}
    end_d = datetime.now(timezone.utc).date()
    start_d = end_d - timedelta(days=days)
    api_url = f"https://www.googleapis.com/webmasters/v3/sites/{urllib.parse.quote(site_prop, safe='')}/searchAnalytics/query"
    qbody = json.dumps(
        {"startDate": str(start_d), "endDate": str(end_d), "dimensions": ["query", "page"], "rowLimit": 250}
    ).encode("utf-8")
    req = urllib.request.Request(
        api_url, data=qbody, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        rows = json.loads(resp.read().decode("utf-8")).get("rows") or []

    agg: dict[str, dict[str, object]] = {}
    by_slug: dict[str, list[str]] = {}
    base = site_url.rstrip("/")
    for r in rows:
        keys = list(r.get("keys") or ["", ""])
        q = str(keys[0] if keys else "").strip().lower()
        pg = str(keys[1] if len(keys) > 1 else "").strip()
        if not q:
            continue
        imp = int(r.get("impressions") or 0)
        clk = int(r.get("clicks") or 0)
        pos = float(r.get("position") or 99.0)
        if q not in agg:
            agg[q] = {"query": q, "impressions": imp, "clicks": clk, "position": round(pos, 1)}
        else:
            prev_imp = int(agg[q]["impressions"])
            tot_imp = prev_imp + imp
            agg[q]["position"] = round(
                ((float(agg[q]["position"]) * prev_imp) + (pos * imp)) / max(1, tot_imp), 1
            )
            agg[q]["impressions"] = tot_imp
            agg[q]["clicks"] = int(agg[q]["clicks"]) + clk
        slug = pg.replace(base, "").strip("/") if pg.startswith(base) else ""
        key_slug = slug or "__home__"
        by_slug.setdefault(key_slug, [])
        if q not in by_slug[key_slug] and len(by_slug[key_slug]) < 8:
            by_slug[key_slug].append(q)

    queries: list[dict[str, object]] = []
    for item in agg.values():
        imp_v = int(item["impressions"])
        pos_v = float(item["position"])
        strike_bonus = 250 if 8.0 <= pos_v <= 65.0 else 0
        item["score"] = 1200 + imp_v * 25 + int(item["clicks"]) * 80 + strike_bonus
        item["source"] = "google_search_console_api"
        queries.append(item)
    queries.sort(key=lambda x: int(x["score"]), reverse=True)
    return {"auth_mode": auth_mode, "queries": queries, "queries_by_slug": by_slug}


def fetch_dual_autocomplete(seeds: list[str]) -> list[dict[str, object]]:
    seen: dict[str, dict[str, object]] = {}
    for pref in seeds:
        try:
            g_url = "https://suggestqueries.google.com/complete/search?client=chrome&hl=en&gl=us&q=" + urllib.parse.quote(pref)
            g_req = urllib.request.Request(g_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(g_req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            qs = list(data[1] or [])[:8]
            rels = list(((data[4] if len(data) > 4 and isinstance(data[4], dict) else {}).get("google:suggestrelevance")) or [])
            for idx, raw_q in enumerate(qs):
                q = str(raw_q).strip().lower()
                sc = int(rels[idx]) if idx < len(rels) else max(520, 900 - idx * 50)
                if q and (q not in seen or sc > int(seen[q]["score"])):
                    seen[q] = {"query": q, "score": sc, "source": "google_us_autocomplete", "seed": pref.strip()}
        except Exception:
            pass
        try:
            b_url = "https://api.bing.com/osjson.aspx?market=en-US&query=" + urllib.parse.quote(pref)
            b_req = urllib.request.Request(b_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(b_req, timeout=6) as resp:
                b_data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for idx, raw_q in enumerate(list(b_data[1] if len(b_data) > 1 else [])[:6]):
                q = str(raw_q).strip().lower()
                if not q:
                    continue
                if q in seen:
                    seen[q]["score"] = int(seen[q]["score"]) + 120
                    seen[q]["source"] = "google_bing_us_consensus"
                else:
                    seen[q] = {"query": q, "score": max(540, 780 - idx * 40), "source": "bing_us_autocomplete", "seed": pref.strip()}
        except Exception:
            pass
    return sorted(seen.values(), key=lambda x: int(x.get("score") or 0), reverse=True)


def evaluate_indexation_gate(
    site_prop: str,
    sitemap_urls: list[str],
    baseline_audit: dict[str, object],
    promotions: list[dict[str, object]],
    iso_week: str,
    default_weekly_max: int = 2,
) -> dict[str, object]:
    tok, auth_mode = get_gsc_access_token()
    total_urls = max(1, len(sitemap_urls))
    indexed_cnt = 0
    mode_used = "baseline_pacer"

    if tok and sitemap_urls:
        inspected_ok = 0
        live_pass = 0
        for u in sitemap_urls[:35]:
            try:
                body = json.dumps({"inspectionUrl": u, "siteUrl": site_prop}).encode("utf-8")
                req = urllib.request.Request(
                    "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
                    data=body,
                    headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    verdict = (
                        ((json.loads(resp.read().decode("utf-8")).get("inspectionResult") or {}).get("indexStatusResult") or {}).get("verdict")
                    )
                inspected_ok += 1
                if verdict == "PASS":
                    live_pass += 1
            except Exception:
                break
        if inspected_ok >= max(1, min(len(sitemap_urls), 5)):
            indexed_cnt = live_pass
            total_urls = inspected_ok
            mode_used = f"gsc_live_inspection ({auth_mode})"

    if mode_used == "baseline_pacer":
        base_idx = int(baseline_audit.get("indexed_count") or 1)
        v_date_str = str(baseline_audit.get("verified_date") or "2026-12-01")
        try:
            days_elapsed = max(0, (datetime.now(timezone.utc).date() - date.fromisoformat(v_date_str)).days)
        except ValueError:
            days_elapsed = 0
        indexed_cnt = min(total_urls, base_idx + (days_elapsed // 5))

    ratio = round(indexed_cnt / max(1, total_urls), 3)
    added_this_week = sum(1 for x in promotions if str(x.get("iso_week")) == iso_week)
    days_since_last = 999
    if promotions:
        last_ts = str(promotions[-1].get("promoted_at_utc") or "")[:10]
        try:
            days_since_last = max(0, (datetime.now(timezone.utc).date() - date.fromisoformat(last_ts)).days)
        except ValueError:
            days_since_last = 999

    if ratio >= 0.55:
        state, weekly_cap = "GREEN_EXPAND", default_weekly_max
    elif ratio >= 0.35:
        state, weekly_cap = "CAUTIOUS_1_PER_WEEK", 1
    elif days_since_last >= 10:
        state, weekly_cap = "SLOW_DRIP_RECOVERY", 1
    else:
        state, weekly_cap = "HOLD_CONSOLIDATE", 0

    allowed_now = max(0, weekly_cap - added_this_week)
    return {
        "gate_state": state,
        "sensor_mode": mode_used,
        "indexed_count": indexed_cnt,
        "sitemap_urls_checked": total_urls,
        "indexed_ratio": ratio,
        "weekly_cap": weekly_cap,
        "added_this_week": added_this_week,
        "allowed_this_run": allowed_now,
        "days_since_last_promotion": days_since_last,
    }


def submit_sitemap_if_configured(site_prop: str, sitemap_url: str) -> dict[str, object]:
    tok, auth_mode = get_gsc_access_token()
    if not tok:
        return {"submitted": False, "auth_mode": auth_mode, "reason": "No GSC API credentials configured in env"}
    api_url = (
        f"https://www.googleapis.com/webmasters/v3/sites/{urllib.parse.quote(site_prop, safe='')}"
        f"/sitemaps/{urllib.parse.quote(sitemap_url, safe='')}"
    )
    req = urllib.request.Request(api_url, data=b"", headers={"Authorization": f"Bearer {tok}"}, method="PUT")
    with urllib.request.urlopen(req, timeout=12) as resp:
        return {"submitted": True, "auth_mode": auth_mode, "http_status": resp.status, "sitemap_url": sitemap_url}


def ensure_root_favicon(public_dir: Path, rgb: tuple[int, int, int] = (3, 105, 161)) -> None:
    ico_path = public_dir / "favicon.ico"
    if ico_path.exists() and ico_path.stat().st_size > 100:
        return
    w, h = 16, 16
    r_c, g_c, b_c = rgb
    px = bytearray()
    for y in range(h):
        for x in range(w):
            border = x in (0, w - 1) or y in (0, h - 1)
            accent = (4 <= x <= 11 and 4 <= y <= 11) and ((x + y) % 3 == 0)
            if accent:
                px.extend((255, 255, 255, 255))
            elif border:
                px.extend((max(0, b_c - 40), max(0, g_c - 40), max(0, r_c - 40), 255))
            else:
                px.extend((b_c, g_c, r_c, 255))
    mask = b"\x00\x00\x00\x00" * h
    bih = struct.pack("<IIIHHIIIIII", 40, w, h * 2, 1, 32, 0, len(px) + len(mask), 0, 0, 0, 0)
    img = bih + bytes(px) + mask
    ico = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(img), 22) + img
    ico_path.write_bytes(ico)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--submit-sitemap", action="store_true")
    ap.add_argument("--site-prop", required=True)
    ap.add_argument("--sitemap-url", required=True)
    ns = ap.parse_args()
    if ns.submit_sitemap:
        print(json.dumps(submit_sitemap_if_configured(ns.site_prop, ns.sitemap_url)))
