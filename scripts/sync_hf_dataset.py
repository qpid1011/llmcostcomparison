#!/usr/bin/env python3
"""Export & Auto-Sync Open Benchmark Datasets to Hugging Face Hub (DR 91 Backlink & Longitudinal Archive).

100% Python 3.11 standard library (zero pip dependencies for GitHub Actions).
Auto-detects site (`gpurentalrates.com`, `llmcostcomparison.com`, or `cloudegressfees.com`),
generates Hugging Face Dataset Viewer-ready `data/latest.csv`, `data/latest.jsonl`,
`data/daily_history.csv`, and `README.md` (with contextual links to all live sitemap URLs),
and optionally pushes to `https://huggingface.co/datasets/<HF_USERNAME>/<dataset_slug>`
when `HF_TOKEN` is configured.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

SITE_CONFIGS: dict[str, dict[str, object]] = {
    "gpu_rates.json": {
        "site_key": "gpu",
        "domain": "gpurentalrates.com",
        "base_url": "https://gpurentalrates.com",
        "hf_repo_slug": "cloud-gpu-rental-rates",
        "pretty_name": "Live Multi-Cloud GPU Rental Rates & Daily Stock Availability Index",
        "tags": ["gpu", "cloud-pricing", "h100", "h200", "b200", "finops", "ai-infrastructure", "benchmark"],
        "summary_desc": (
            "Normalized hourly on-demand GPU cloud rental pricing ($/GPU-hr), VRAM, interconnect "
            "(SXM5/NVLink vs PCIe), and live regional stock availability updated every 6 hours."
        ),
    },
    "llm_costs.json": {
        "site_key": "llm",
        "domain": "llmcostcomparison.com",
        "base_url": "https://llmcostcomparison.com",
        "hf_repo_slug": "llm-api-cost-comparison",
        "pretty_name": "Live LLM API Token Pricing & 3:1 Blended Inference Benchmark",
        "tags": ["llm", "llm-pricing", "inference", "token-cost", "openrouter", "finops", "benchmark"],
        "summary_desc": (
            "Normalized $/1M input, $/1M output, and 3:1 RAG/agent blended token pricing across "
            "frontier model labs and specialized open-weight inference clouds, updated every 6 hours."
        ),
    },
    "egress_fees.json": {
        "site_key": "egress",
        "domain": "cloudegressfees.com",
        "base_url": "https://cloudegressfees.com",
        "hf_repo_slug": "cloud-storage-egress-fees",
        "pretty_name": "Cloud Object Storage & Outbound Bandwidth Egress Pricing Index",
        "tags": ["cloud-storage", "egress-fees", "s3", "cloudflare-r2", "cdn", "finops", "aws", "benchmark"],
        "summary_desc": (
            "Side-by-side S3 object storage ($/GB-mo), outbound internet bandwidth egress ($/GB), "
            "free-egress multipliers, and 20TB/50TB monthly TCO benchmarks across 18 cloud/CDN providers."
        ),
    },
}


def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    return ctx


def _detect_site(public_dir: Path) -> tuple[dict[str, object], dict[str, object]]:
    for fname, cfg in SITE_CONFIGS.items():
        fpath = public_dir / fname
        if fpath.exists():
            return cfg, json.loads(fpath.read_text(encoding="utf-8"))
    raise FileNotFoundError(f"No recognized live JSON dataset found inside {public_dir}")


def _read_sitemap_urls(public_dir: Path, base_url: str) -> list[str]:
    sm_path = public_dir / "sitemap.xml"
    if not sm_path.exists():
        return [f"{base_url}/"]
    root = ET.fromstring(sm_path.read_text(encoding="utf-8"))
    urls = [el.text.strip() for el in root.iter() if el.tag.endswith("loc") and el.text]
    return urls or [f"{base_url}/"]


def _extract_rows_and_history(
    site_key: str,
    live_data: dict[str, object],
    history_dir: Path,
    base_url: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]], str]:
    updated_utc = str(live_data.get("updated_at_utc") or "")
    latest_rows: list[dict[str, object]] = []
    hist_rows: list[dict[str, object]] = []
    md_highlights: list[str] = []

    if site_key == "gpu":
        for row in list(live_data.get("offers") or []):  # type: ignore[arg-type]
            latest_rows.append(
                {
                    "updated_at_utc": updated_utc,
                    "gpu_key": row.get("gpu_key"),
                    "gpu_label": row.get("gpu_label"),
                    "vram_gb": row.get("vram_gb"),
                    "num_gpus": row.get("num_gpus"),
                    "interconnect": row.get("interconnect"),
                    "provider_name": row.get("provider_name"),
                    "tier": row.get("tier"),
                    "price_per_gpu_hr_usd": row.get("price_per_gpu_hr_usd"),
                    "node_price_hr_usd": row.get("node_price_hr_usd"),
                    "in_stock": bool(row.get("in_stock")),
                    "live_regions": ",".join(row.get("live_regions") or []),
                    "provider_url": row.get("provider_url"),
                    "benchmark_url": f"{base_url}/",
                }
            )
        for gs in list(live_data.get("gpu_summaries") or [])[:8]:  # type: ignore[arg-type]
            md_highlights.append(
                f"| `{gs.get('gpu_key')}` ({gs.get('vram_gb')}GB) | **${gs.get('lowest_per_gpu_usd'):.2f}/hr** "
                f"| ${gs.get('median_per_gpu_usd'):.2f}/hr | {gs.get('offers_count')} ({gs.get('in_stock_count')} in stock) |"
            )
        table_md = (
            "| GPU Architecture | Lowest $/GPU-hr | Median $/GPU-hr | Tracked Offers (In Stock) |\n"
            "| :--- | :---: | :---: | :---: |\n" + "\n".join(md_highlights)
        )
        if history_dir.exists():
            for hp in sorted(history_dir.glob("*.json")):
                hd = json.loads(hp.read_text(encoding="utf-8"))
                dt = str(hd.get("date_utc") or hp.stem)
                for gs in list(hd.get("gpu_summaries") or []):
                    hist_rows.append(
                        {
                            "date_utc": dt,
                            "gpu_key": gs.get("gpu_key"),
                            "vram_gb": gs.get("vram_gb"),
                            "lowest_per_gpu_usd": gs.get("lowest_per_gpu_usd"),
                            "median_per_gpu_usd": gs.get("median_per_gpu_usd"),
                            "offers_count": gs.get("offers_count"),
                            "in_stock_count": gs.get("in_stock_count"),
                        }
                    )
        return latest_rows, hist_rows, table_md

    if site_key == "llm":
        for row in list(live_data.get("models") or []):  # type: ignore[arg-type]
            latest_rows.append(
                {
                    "updated_at_utc": updated_utc,
                    "provider_name": row.get("provider_name"),
                    "provider_category": row.get("provider_category"),
                    "model_id": row.get("model_id"),
                    "model_name": row.get("model_name"),
                    "family": row.get("family"),
                    "tier": row.get("tier"),
                    "license_type": row.get("license_type"),
                    "context_tokens": row.get("context_tokens"),
                    "input_per_1m_usd": row.get("input_per_1m_usd"),
                    "output_per_1m_usd": row.get("output_per_1m_usd"),
                    "blended_3to1_per_1m_usd": row.get("blended_per_1m_usd"),
                    "provider_url": row.get("provider_url"),
                    "benchmark_url": f"{base_url}/",
                }
            )
        sorted_m = sorted(
            latest_rows,
            key=lambda x: float(x.get("blended_3to1_per_1m_usd") or 9999.0),
        )[:8]
        for m in sorted_m:
            md_highlights.append(
                f"| {m['provider_name']} | `{m['model_name']}` | ${float(m['input_per_1m_usd'] or 0):.3f} "
                f"| ${float(m['output_per_1m_usd'] or 0):.3f} | **${float(m['blended_3to1_per_1m_usd'] or 0):.3f}** |"
            )
        table_md = (
            "| Provider | Model | Input ($/1M) | Output ($/1M) | 3:1 Blended ($/1M) |\n"
            "| :--- | :--- | :---: | :---: | :---: |\n" + "\n".join(md_highlights)
        )
        if history_dir.exists():
            for hp in sorted(history_dir.glob("*.json")):
                hd = json.loads(hp.read_text(encoding="utf-8"))
                dt = str(hd.get("date_utc") or hp.stem)
                sm = hd.get("summary") or {}
                hist_rows.append(
                    {
                        "date_utc": dt,
                        "curated_offers": sm.get("curated_offers"),
                        "total_models_scanned": sm.get("total_models_scanned"),
                        "providers_tracked": sm.get("providers_tracked"),
                        "lowest_blended_per_1m_usd": sm.get("lowest_blended_per_1m_usd"),
                    }
                )
        return latest_rows, hist_rows, table_md

    for row in list(live_data.get("providers") or []):  # type: ignore[arg-type]
        w20 = row.get("workload_20tb_50tb") or {}
        m_cost = w20.get("monthly_total_usd") if isinstance(w20, dict) else None
        latest_rows.append(
            {
                "updated_at_utc": updated_utc,
                "provider_id": row.get("id"),
                "provider_name": row.get("name"),
                "category": row.get("category"),
                "zero_egress": bool(row.get("zero_egress")),
                "s3_compatible": bool(row.get("s3_compatible")),
                "storage_per_gb_usd": row.get("storage_per_gb"),
                "egress_per_gb_usd": row.get("egress_per_gb"),
                "free_egress_multiplier": row.get("free_egress_mult"),
                "monthly_20tb_stored_50tb_egress_usd": m_cost,
                "egress_policy_note": row.get("policy_note"),
                "provider_url": row.get("url"),
                "benchmark_url": f"{base_url}/",
            }
        )
    sorted_p = sorted(
        latest_rows,
        key=lambda x: float(x.get("monthly_20tb_stored_50tb_egress_usd") or 999999.0),
    )[:8]
    for p in sorted_p:
        mc = p.get("monthly_20tb_stored_50tb_egress_usd")
        mc_str = f"${float(mc):,.2f}/mo" if mc is not None else "N/A"
        md_highlights.append(
            f"| {p['provider_name']} | ${float(p['storage_per_gb_usd'] or 0):.4f}/GB "
            f"| ${float(p['egress_per_gb_usd'] or 0):.4f}/GB | **{mc_str}** |"
        )
    table_md = (
        "| Storage / CDN Provider | Storage ($/GB-mo) | Egress ($/GB) | 20TB Stored + 50TB/mo Egress |\n"
        "| :--- | :---: | :---: | :---: |\n" + "\n".join(md_highlights)
    )
    if history_dir.exists():
        for hp in sorted(history_dir.glob("*.json")):
            hd = json.loads(hp.read_text(encoding="utf-8"))
            dt = str(hd.get("date_utc") or hp.stem)
            for rs in list(hd.get("rates_snapshot") or []):
                hist_rows.append(
                    {
                        "date_utc": dt,
                        "provider_id": rs.get("id"),
                        "storage_per_gb_usd": rs.get("storage_per_gb"),
                        "egress_per_gb_usd": rs.get("egress_per_gb"),
                        "monthly_20tb_50tb_usd": rs.get("monthly_20tb_50tb_usd"),
                    }
                )
    return latest_rows, hist_rows, table_md


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _slug_to_label(url: str, base_url: str) -> str:
    rel = url.replace(base_url, "").strip("/")
    if not rel:
        return f"{base_url.replace('https://', '')} — Main Live Interactive Calculator"
    return rel.replace("-", " ").title()


def build_hf_bundle(public_dir: Path, out_dir: Path, hf_username: str = "open-cloud-index") -> dict[str, object]:
    cfg, live_data = _detect_site(public_dir)
    site_key = str(cfg["site_key"])
    base_url = str(cfg["base_url"])
    domain = str(cfg["domain"])
    repo_slug = str(cfg["hf_repo_slug"])
    updated_utc = str(live_data.get("updated_at_utc") or "Live")
    sitemap_urls = _read_sitemap_urls(public_dir, base_url)
    latest_rows, hist_rows, table_md = _extract_rows_and_history(
        site_key, live_data, public_dir / "history", base_url
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(data_dir / "latest.csv", latest_rows)
    if hist_rows:
        _write_csv(data_dir / "daily_history.csv", hist_rows)
    with (data_dir / "latest.jsonl").open("w", encoding="utf-8") as jf:
        for r in latest_rows:
            jf.write(json.dumps(r, ensure_ascii=False) + "\n")

    subpage_bullets = "\n".join(f"- [{_slug_to_label(u, base_url)}]({u})" for u in sitemap_urls)
    tags_yaml = "\n".join(f"  - {t}" for t in cfg["tags"])  # type: ignore[union-attr]
    configs_yaml = (
        "configs:\n"
        "  - config_name: default\n"
        "    data_files:\n"
        "      - split: train\n"
        "        path: data/latest.csv\n"
    )
    if hist_rows:
        configs_yaml += (
            "  - config_name: daily_history\n"
            "    data_files:\n"
            "      - split: train\n"
            "        path: data/daily_history.csv\n"
        )

    readme_md = f"""---
license: cc-by-4.0
language:
  - en
pretty_name: "{cfg['pretty_name']}"
size_categories:
  - n<1K
task_categories:
  - tabular-regression
  - other
tags:
{tags_yaml}
{configs_yaml}---

# {cfg['pretty_name']} (`{domain}`)

> **Live Interactive Calculator & Real-Time Feed**: [**{base_url}**]({base_url}/)
> **Last Automated Snapshot**: `{updated_utc}` (`{len(latest_rows)}` active records · `{len(hist_rows)}` longitudinal daily history records)

{cfg['summary_desc']}

## Live Snapshot Highlights

{table_md}

## Load in Python (`datasets` or `pandas`)

```python
import pandas as pd

df_latest = pd.read_csv("https://huggingface.co/datasets/{hf_username}/{repo_slug}/resolve/main/data/latest.csv")
print(df_latest.head())
```

## Live Benchmark Pages & Methodology (`{domain}`)

All live endpoints, regional stock filters, and interactive TCO calculators are maintained openly at [**{domain}**]({base_url}/):

{subpage_bullets}

## License & Attribution

Released under **CC-BY-4.0**. When citing or redistributing this dataset in dashboards, papers, or FinOps reports, please link back to [**{base_url}**]({base_url}/).
"""
    (out_dir / "README.md").write_text(readme_md, encoding="utf-8")
    return {
        "domain": domain,
        "repo_slug": repo_slug,
        "latest_rows": len(latest_rows),
        "history_rows": len(hist_rows),
        "sitemap_links": len(sitemap_urls),
        "out_dir": str(out_dir),
    }


def resolve_hf_username(token: str) -> str:
    env_user = os.environ.get("HF_USERNAME", "").strip()
    if env_user:
        return env_user
    req = urllib.request.Request(
        "https://huggingface.co/api/whoami-v2",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "OpenCloudIndexSync/1.0"},
    )
    with urllib.request.urlopen(req, timeout=12, context=_ssl_ctx()) as resp:
        info = json.loads(resp.read().decode("utf-8"))
    name = str(info.get("name") or "").strip()
    if not name:
        raise RuntimeError("Could not resolve Hugging Face username from /api/whoami-v2")
    return name


def ensure_hf_dataset_repo(token: str, repo_slug: str) -> None:
    payload = json.dumps({"type": "dataset", "name": repo_slug, "private": False}).encode("utf-8")
    req = urllib.request.Request(
        "https://huggingface.co/api/repos/create",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "OpenCloudIndexSync/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx()):
            return
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            return
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Hugging Face repo creation failed ({exc.code}): {body}") from exc


def push_bundle_to_hf(bundle_dir: Path, username: str, repo_slug: str, token: str) -> str:
    ensure_hf_dataset_repo(token, repo_slug)
    basic_b64 = base64.b64encode(f"{username}:{token}".encode("utf-8")).decode("ascii")
    remote_url = f"https://huggingface.co/datasets/{username}/{repo_slug}"
    work_dir = Path(tempfile.mkdtemp(prefix=f"hf_git_{repo_slug}_"))
    try:
        shutil.copytree(bundle_dir, work_dir / "pkg", dirs_exist_ok=True)
        pkg = work_dir / "pkg"
        subprocess.run(["git", "init", "-b", "main"], cwd=pkg, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["git", "config", "user.name", f"{username}"], cwd=pkg, check=True)
        subprocess.run(
            ["git", "config", "user.email", f"{username}@users.noreply.huggingface.co"],
            cwd=pkg,
            check=True,
        )
        subprocess.run(["git", "add", "."], cwd=pkg, check=True)
        subprocess.run(
            ["git", "commit", "-m", f"chore(data): sync live {repo_slug} snapshot & history"],
            cwd=pkg,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                "git",
                "-c",
                f"http.extraHeader=Authorization: Basic {basic_b64}",
                "push",
                "--force",
                remote_url,
                "HEAD:main",
            ],
            cwd=pkg,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return remote_url


def main() -> None:
    ap = argparse.ArgumentParser(description="Build & sync Hugging Face open dataset bundle.")
    ap.add_argument("--public-dir", type=Path, default=None, help="Path to site public/ directory")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output bundle directory")
    ap.add_argument("--push", action="store_true", help="Push dataset to Hugging Face Hub if HF_TOKEN is set")
    ns = ap.parse_args()

    script_dir = Path(__file__).resolve().parent
    pub_dir = ns.public_dir or (script_dir.parent / "public")
    token = os.environ.get("HF_TOKEN", "").strip()
    hf_user = resolve_hf_username(token) if (ns.push and token) else (os.environ.get("HF_USERNAME") or "open-cloud-index")

    tmp_created = False
    out_dir = ns.out_dir
    if out_dir is None:
        out_dir = Path(tempfile.mkdtemp(prefix="hf_bundle_"))
        tmp_created = True

    try:
        stats = build_hf_bundle(pub_dir, out_dir, hf_username=hf_user)
        print(
            f"[HF Dataset] Built {stats['repo_slug']} ({stats['latest_rows']} rows, "
            f"{stats['history_rows']} history rows, {stats['sitemap_links']} backlinks)"
        )
        if ns.push:
            if not token:
                print("[HF Dataset] HF_TOKEN not set; skipping remote push (graceful no-op).")
                return
            live_url = push_bundle_to_hf(out_dir, hf_user, str(stats["repo_slug"]), token)
            print(f"[HF Dataset] Published live -> {live_url}")
    finally:
        if tmp_created and ns.out_dir is None:
            shutil.rmtree(out_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
