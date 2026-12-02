#!/usr/bin/env python3
"""Adaptive GSC-Driven Closed-Loop SEO Sensor & Digestion-Gated Subpage Expander (v5.5)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from gsc_autopilot import evaluate_indexation_gate, fetch_dual_autocomplete, fetch_gsc_search_signals

ROOT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT_DIR / "public"
COSTS_PATH = PUBLIC_DIR / "llm_costs.json"
TARGETS_PATH = PUBLIC_DIR / "seo_targets.json"
SIGNALS_PATH = PUBLIC_DIR / "live_search_signals.json"
SITEMAP_PATH = PUBLIC_DIR / "sitemap.xml"
SITE_URL = "https://llmcostcomparison.com/"
SITE_PROP = "sc-domain:llmcostcomparison.com"

CORE_SEEDS: tuple[str, ...] = (
    "llm cost ", "llm api pricing", "cheapest llm api", "token cost ", "inference cloud pricing",
    "embedding api pricing", "coding llm api pricing", "deepseek vs openai pricing",
    "claude vs gemini pricing", "llama vs qwen pricing", "together vs fireworks pricing", "groq vs cerebras pricing",
)
COMMERCIAL_TOKENS: tuple[str, ...] = (
    "price", "pricing", "cost", "costs", "token", "tokens", "api", "vs", "compare",
    "comparison", "cheap", "cheapest", "rate", "rates", "inference", "per million", "calculator", "billing", "benchmark",
)
NOISE_TOKENS: tuple[str, ...] = (
    "release date", "stock price", "share price", "login", "sign in", "sign up",
    "down", "outage", "api key", "status page", "careers", "net worth", "ipo", "founder",
)


def _bp(slug: str, nav: str, query: str, title: str, h1: str, lead: str, mode: str,
        note: str, triggers: list[str], min_models: int = 5, arm_pair: tuple[str, str] | None = None, **extra: object) -> dict[str, object]:
    page: dict[str, object] = {"slug": slug, "nav_label": nav, "target_query": query, "title": title,
                               "h1": h1, "lead": lead, "match_mode": mode, "quantization_note": note, **extra}
    out: dict[str, object] = {"trigger_tokens": triggers, "min_models": min_models, "page": page}
    if arm_pair:
        out["arm_pair"] = arm_pair
    return out


BLUEPRINT_POOL: tuple[dict[str, object], ...] = (
    _bp("openai-api-pricing", "OpenAI API Pricing", "OpenAI GPT & Codex API Token Pricing",
        "OpenAI API Pricing & Token Cost Calculator (2026 Live $/1M)", "OpenAI GPT & Codex API Token Pricing",
        "Compare live $/1M input, output, and 3:1 blended token prices across OpenAI GPT Frontier, Mini, Nano, and Codex API endpoints.",
        "providers", "OpenAI API pricing includes prompt-caching read discounts (up to 50–75% off cached input tokens) and Batch API 50% async discounts. Verify long-context billing rules and enterprise Zero-Data-Retention (ZDR) eligibility.",
        ["openai api", "openai pricing", "openai token", "gpt api pricing"], 5, provider_ids=["openai"]),
    _bp("gemini-api-pricing", "Gemini API Pricing", "Google Gemini API Pricing & Token Cost Index",
        "Google Gemini API Pricing & Token Cost Index (2026 Live $/1M)", "Google Gemini API Pricing & Token Cost Index",
        "Live $/1M input, output, and 3:1 blended token pricing across Google Gemini Pro, Gemini Flash, and Gemini Flash-Lite API tiers.",
        "keyword", "Google AI Studio and Vertex AI Gemini endpoints apply context-caching storage rates, >128K/>200K long-context tier surcharges, and distinct paid vs free-tier Zero-Data-Retention (ZDR) data-logging policies.",
        ["gemini api", "gemini pricing", "gemini token", "google gemini pricing"], 4, keywords=["gemini"]),
    _bp("groq-api-pricing", "Groq API Pricing", "Groq LPU API Token Pricing & Speed-Cost Benchmark",
        "Groq API Pricing — LPU Inference $/1M Token Cost Index (2026 Live)", "Groq LPU API Token Pricing Benchmark",
        "Compare live pay-as-you-go $/1M input, output, and 3:1 blended token rates for Llama and open-weight endpoints hosted on Groq LPU ASICs.",
        "providers", "Groq LPU inference hardware delivers ultra-high tokens/sec and low time-to-first-token. Verify rate limits (TPM/RPM), context window ceilings, batch discounts, and Zero-Data-Retention (ZDR) settings.",
        ["groq"], 3, provider_ids=["groq"]),
    _bp("together-ai-pricing", "Together AI Pricing", "Together AI Serverless LLM API Pricing",
        "Together AI API Pricing — Open-Weight $/1M Token Cost Index (2026)", "Together AI Serverless LLM API Pricing",
        "Live $/1M input, output, and 3:1 blended token pricing across Together AI serverless Llama, DeepSeek, Qwen, Mistral, and Gemma endpoints.",
        "providers", "Together AI offers Turbo (FP8) and Reference (BF16/FP16) serverless tiers plus dedicated GPU endpoints. Compare numerical precision, throughput SLAs, LoRA support, and Zero-Data-Retention (ZDR) compliance.",
        ["together ai", "together api"], 5, provider_ids=["together_ai"]),
    _bp("fireworks-ai-pricing", "Fireworks AI Pricing", "Fireworks AI Serverless Token Pricing Index",
        "Fireworks AI Pricing — Serverless LLM $/1M Token Rates (2026 Live)", "Fireworks AI Serverless LLM API Pricing",
        "Side-by-side $/1M input, output, and 3:1 blended token pricing across Fireworks AI serverless DeepSeek, Llama, Qwen, Mixtral, and embedding models.",
        "providers", "Fireworks AI serves FireAttention FP8 and BF16 open-weight models with fast cold-starts, multi-LoRA serving, prompt caching, and SOC2/HIPAA Zero-Data-Retention (ZDR) enterprise controls.",
        ["fireworks ai", "fireworks api"], 5, provider_ids=["fireworks_ai"]),
    _bp("deepinfra-pricing", "DeepInfra Pricing", "DeepInfra Serverless LLM API Cost Comparison",
        "DeepInfra Pricing — Low-Cost Open-Weight $/1M Token Index (2026)", "DeepInfra Serverless LLM API Pricing",
        "Compare live $/1M input, output, and 3:1 blended token rates across DeepInfra serverless Llama, DeepSeek, Qwen, Nemotron, and Gemma models.",
        "providers", "DeepInfra prices open-weight GPU endpoints aggressively per 1M tokens with autoscaling concurrency. Check quantization format (FP8 vs BF16), tail latency under load, and Zero-Data-Retention (ZDR) guarantees.",
        ["deepinfra", "deep infra"], 5, provider_ids=["deepinfra"]),
    _bp("cerebras-api-pricing", "Cerebras API Pricing", "Cerebras Wafer-Scale LLM API Token Pricing",
        "Cerebras API Pricing — Wafer-Scale $/1M Token Cost Index (2026)", "Cerebras Wafer-Scale Inference API Pricing",
        "Live $/1M input, output, and 3:1 blended token rates for Llama, Qwen, and DeepSeek models running on Cerebras Wafer-Scale Engine (WSE) cloud.",
        "providers", "Cerebras WSE inference achieves 1,000+ tokens/sec output speeds for agentic coding loops. Verify precision mode (FP8/FP16), context window limits, daily token quotas, and Zero-Data-Retention (ZDR) terms.",
        ["cerebras"], 5, provider_ids=["cerebras"]),
    _bp("sambanova-api-pricing", "SambaNova Pricing", "SambaNova Cloud RDU API Token Pricing",
        "SambaNova Cloud API Pricing — RDU $/1M Token Cost Index (2026)", "SambaNova Cloud RDU API Pricing",
        "Compare live $/1M input, output, and 3:1 blended token rates across SambaNova Cloud RDU endpoints for DeepSeek R1/V3, Llama, and Qwen.",
        "providers", "SambaNova RDU dataflow accelerators serve high-speed BF16/FP16 and mixed-precision open-weight checkpoints. Confirm context length caps, enterprise tier SLAs, and Zero-Data-Retention (ZDR) policies.",
        ["sambanova", "samba nova"], 5, provider_ids=["sambanova"]),
    _bp("novita-ai-pricing", "Novita AI Pricing", "Novita AI Serverless LLM API Token Pricing",
        "Novita AI LLM API Pricing — $/1M Token Cost Benchmark (2026 Live)", "Novita AI Serverless LLM API Pricing",
        "Live $/1M input, output, and 3:1 blended token pricing across Novita AI serverless Qwen, DeepSeek, Llama, and coding LLM endpoints.",
        "providers", "Novita AI provides low-cost open-weight endpoints across global GPU clusters. Audit quantization levels, regional data routing, uptime guarantees, and Zero-Data-Retention (ZDR) privacy commitments.",
        ["novita"], 5, provider_ids=["novita"]),
    _bp("baseten-api-pricing", "Baseten Pricing", "Baseten Model APIs $/1M Token Cost Index",
        "Baseten API Pricing — Serverless & Dedicated LLM Token Costs (2026)", "Baseten LLM Model APIs Token Pricing",
        "Side-by-side $/1M input, output, and 3:1 blended token rates across Baseten TensorRT-LLM optimized DeepSeek, Llama, Qwen, and Kimi APIs.",
        "providers", "Baseten combines pay-per-token Model APIs with dedicated autoscaling GPU deployments, HIPAA/SOC2 compliance, FP8 TensorRT-LLM engines, and strict Zero-Data-Retention (ZDR) defaults.",
        ["baseten"], 5, provider_ids=["baseten"]),
    _bp("nebius-llm-pricing", "Nebius AI Pricing", "Nebius AI Studio $/1M Token Pricing Index",
        "Nebius AI Studio LLM API Pricing — $/1M Token Cost Index (2026)", "Nebius AI Studio LLM API Pricing",
        "Compare live $/1M input, output, and 3:1 blended token pricing across Nebius AI Studio EU/US GPU endpoints for Qwen, DeepSeek, Llama, and Nemotron.",
        "providers", "Nebius AI Studio operates EU-headquartered H100/H200 clusters with GDPR-aligned data handling, fast/base serverless tiers, LoRA adapters, and Zero-Data-Retention (ZDR) enterprise options.",
        ["nebius"], 5, provider_ids=["nebius"]),
    _bp("gemma-api-pricing", "Gemma API Pricing", "Google Gemma Open-Weight API Pricing Comparison",
        "Gemma API Pricing Across Inference Clouds (2026 Live $/1M)", "Google Gemma API Token Pricing Comparison",
        "Compare live $/1M input, output, and 3:1 blended token pricing for Gemma 3 and Gemma 2 open-weight models across Google AI, DeepInfra, Together AI, Fireworks, and Nebius.",
        "keyword", "Gemma open-weight models (4B to 27B) deliver compact multimodal and multilingual efficiency. Verify BF16 vs FP8 precision, vision token billing, context caps, and provider Zero-Data-Retention (ZDR) policies.",
        ["gemma"], 5, keywords=["gemma"]),
    _bp("grok-api-pricing", "Grok API Pricing", "xAI Grok API Token Pricing & Cost Calculator",
        "xAI Grok API Pricing & Token Cost Calculator (2026 Live $/1M)", "xAI Grok API Token Pricing & Cost Benchmark",
        "Live $/1M input, reasoning/completion output, and 3:1 blended token pricing across xAI Grok frontier, reasoning, and fast mini API endpoints.",
        "keyword", "xAI Grok endpoints differentiate standard chat, reasoning token output, cached prompt reads, and live search tool surcharges. Check context window tiers and enterprise Zero-Data-Retention (ZDR) controls.",
        ["grok", "xai api", "x.ai"], 4, keywords=["grok"]),
    _bp("embedding-api-pricing", "Embedding API Pricing", "Text Embedding API Pricing ($/1M Tokens Ranked)",
        "Text Embedding API Pricing Ranked by $/1M Tokens (2026 Live)", "LLM & Vector Embedding API Pricing Comparison",
        "Compare live $/1M token vector embedding rates across OpenAI text-embedding-3, Cohere, Fireworks AI, Together AI, Nebius, and Novita BGE/Nomic/GTE endpoints.",
        "tier", "Embedding APIs bill purely on input tokens (0 output tokens). Evaluate vector dimensions (256–3072d), Matryoshka truncation, MTEB retrieval recall, batch indexing throughput, and Zero-Data-Retention (ZDR) terms.",
        ["embedding", "embeddings"], 5, tier_name="Embedding"),
    _bp("coding-llm-api-pricing", "Coding LLM Pricing", "Coding LLM API Pricing (Codestral, Qwen-Coder, Codex)",
        "Coding LLM API Pricing — Qwen-Coder, Codestral & Codex $/1M Index", "Coding LLM API Token Pricing Comparison",
        "Live $/1M input, output, and 3:1 blended token pricing across specialized code generation & SWE agent endpoints including Qwen3-Coder, Qwen2.5-Coder, and Mistral Codestral.",
        "tier", "Agentic IDE and repository-scale coding loops consume heavy input context (5:1 to 10:1 input:output). Prioritize prompt caching, FIM latency, tool-call reliability, and Zero-Data-Retention (ZDR) IP protection.",
        ["coding llm", "coding api", "code llm", "codestral", "qwen coder", "coder api"], 5, arm_pair=("coding", "codestral"), tier_name="Coding"),
    _bp("deepseek-vs-openai-pricing", "DeepSeek vs OpenAI", "DeepSeek R1/V3 vs OpenAI GPT API Pricing Comparison",
        "DeepSeek vs OpenAI API Pricing Comparison (2026 Live $/1M)", "DeepSeek vs OpenAI GPT API Token Cost Comparison",
        "Head-to-head $/1M input, reasoning output, and 3:1 blended token pricing benchmark comparing DeepSeek R1 & V3 against OpenAI GPT Frontier, Mini, and Nano tiers.",
        "providers", "Compare direct DeepSeek API off-peak/cache rates and hidden chain-of-thought token volume against OpenAI prompt-caching, Batch API 50% discounts, and US enterprise Zero-Data-Retention (ZDR) compliance.",
        ["deepseek vs openai", "deepseek vs gpt", "deepseek vs chatgpt", "openai vs deepseek"], 8, arm_pair=("deepseek", "openai"), provider_ids=["deepseek", "openai"]),
    _bp("claude-vs-gemini-pricing", "Claude vs Gemini", "Anthropic Claude vs Google Gemini API Pricing",
        "Anthropic Claude vs Google Gemini API Pricing (2026 Live $/1M)", "Anthropic Claude vs Google Gemini API Cost Comparison",
        "Direct $/1M input, output, and 3:1 blended token pricing comparison between Anthropic Claude Opus/Sonnet/Haiku and Google Gemini Pro/Flash/Lite.",
        "providers_families", "Both Claude and Gemini support 200K–1M+ long context windows with tiered surcharges and context caching. Compare cache TTL storage fees, coding eval performance, and Zero-Data-Retention (ZDR) terms.",
        ["claude vs gemini", "gemini vs claude", "anthropic vs google"], 8, arm_pair=("claude", "gemini"), provider_ids=["anthropic", "google"], families=["Claude", "Gemini"]),
    _bp("llama-vs-qwen-pricing", "Llama vs Qwen Pricing", "Meta Llama vs Alibaba Qwen API Cost Comparison",
        "Meta Llama vs Qwen API Pricing Across Inference Clouds (2026)", "Meta Llama vs Qwen Open-Weight API Pricing Comparison",
        "Side-by-side $/1M input, output, and 3:1 blended token cost benchmark across 60+ Meta Llama and Qwen open-weight endpoints on global inference clouds.",
        "keyword", "Compare Apache-2.0 Qwen MoE/Dense checkpoints against Meta Llama community-licensed weights across Groq, Cerebras, Together AI, Fireworks, and DeepInfra for precision (FP8/BF16) and ZDR.",
        ["llama vs qwen", "qwen vs llama"], 10, arm_pair=("llama", "qwen"), keywords=["llama", "qwen"]),
    _bp("together-vs-fireworks-pricing", "Together vs Fireworks", "Together AI vs Fireworks AI Token Pricing Benchmark",
        "Together AI vs Fireworks AI Pricing Comparison (2026 Live $/1M)", "Together AI vs Fireworks AI Serverless Pricing Comparison",
        "Direct $/1M input, output, and 3:1 blended token cost comparison between Together AI and Fireworks AI across Llama, DeepSeek, Qwen, and Mistral.",
        "providers", "Together AI and Fireworks AI compete head-to-head on FP8/BF16 open-weight hosting, multi-LoRA serving, custom dedicated GPUs, SOC2/HIPAA attestations, and Zero-Data-Retention (ZDR) policies.",
        ["together vs fireworks", "fireworks vs together", "together ai vs fireworks"], 10, arm_pair=("together", "fireworks"), provider_ids=["together_ai", "fireworks_ai"]),
    _bp("groq-vs-cerebras-pricing", "Groq vs Cerebras", "Groq LPU vs Cerebras Wafer-Scale API Pricing",
        "Groq vs Cerebras API Pricing & Ultra-Fast Inference Cost (2026)", "Groq LPU vs Cerebras Wafer-Scale API Pricing Comparison",
        "Head-to-head $/1M input, output, and 3:1 blended token cost benchmark comparing ultra-low-latency ASIC providers Groq and Cerebras.",
        "providers", "Groq LPU and Cerebras WSE both deliver sub-second agentic responses at 500–2,000+ tokens/sec. Compare $/1M token cost, context window ceilings, quantization precision, and Zero-Data-Retention (ZDR).",
        ["groq vs cerebras", "cerebras vs groq"], 5, arm_pair=("groq", "cerebras"), provider_ids=["groq", "cerebras"]),
)


def _has_commercial_intent(query: str) -> bool:
    q = query.strip().lower()
    if not q or any(bad in q for bad in NOISE_TOKENS):
        return False
    return any(tok in q for tok in COMMERCIAL_TOKENS)


def _build_dynamic_seeds(models: list[dict[str, object]]) -> list[str]:
    seeds: list[str] = list(CORE_SEEDS)
    seen = {s.strip().lower() for s in seeds}
    prov_counts = Counter(str(m.get("provider_name") or "") for m in models if m.get("provider_name"))
    for pname, _ in prov_counts.most_common(14):
        clean = re.sub(r"\s*\(.*?\)", "", pname).strip().lower()
        cand = f"{clean} pricing" if clean.endswith(" ai") else f"{clean} api pricing"
        if clean and cand not in seen:
            seeds.append(cand)
            seen.add(cand)
    fam_counts = Counter(str(m.get("family") or "") for m in models if m.get("tier") != "Embedding" and m.get("family"))
    for fam, cnt in fam_counts.most_common(12):
        if cnt < 4 or fam.lower() in {"other llm", "gpt-oss"}:
            continue
        cand = f"{fam.lower()} api pricing"
        if cand not in seen:
            seeds.append(cand)
            seen.add(cand)
    return seeds[:32]


def _count_matching_models(models: list[dict[str, object]], page_def: dict[str, object]) -> int:
    mode = str(page_def.get("match_mode") or "keyword")
    if mode == "tier":
        tname = str(page_def.get("tier_name") or "")
        return sum(
            1 for m in models
            if str(m.get("tier")) == tname
            and (float(m.get("blended_per_1m_usd") or 0) > 0 or float(m.get("input_per_1m_usd") or 0) > 0)
        )
    chat = [m for m in models if str(m.get("tier")) != "Embedding" and float(m.get("blended_per_1m_usd") or 0) > 0]
    if mode == "keyword":
        kws = [str(k).lower() for k in (page_def.get("keywords") or [])]
        return sum(1 for m in chat if any(k in f"{m.get('family','')} {m.get('model_name','')} {m.get('model_id','')}".lower() for k in kws))
    if mode == "providers":
        pids = {str(p) for p in (page_def.get("provider_ids") or [])}
        return sum(1 for m in chat if str(m.get("provider_id")) in pids)
    if mode == "providers_families":
        pids = {str(p) for p in (page_def.get("provider_ids") or [])}
        fams = {str(f) for f in (page_def.get("families") or [])}
        return sum(1 for m in chat if str(m.get("provider_id")) in pids and str(m.get("family")) in fams)
    if mode == "top_cheapest":
        return min(len(chat), int(page_def.get("limit") or 40))
    return 0


def _build_queries_by_slug(
    pages: list[dict[str, object]],
    ranked_signals: list[dict[str, object]],
    gsc_by_slug: dict[str, list[str]],
) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    stop = {"api", "pricing", "price", "vs", "llm", "ai", "cost", "comparison"}
    home_qs = [q for q in (gsc_by_slug.get("__home__") or []) if _has_commercial_intent(q)]
    for s in ranked_signals:
        q = str(s["query"])
        if ("llm " in q or "token cost" in q) and q not in home_qs and len(home_qs) < 6:
            home_qs.append(q)
    if home_qs:
        out["__home__"] = home_qs[:6]

    for p in pages:
        slug = str(p.get("slug") or "")
        if not slug:
            continue
        cur = [q for q in (gsc_by_slug.get(slug) or []) if _has_commercial_intent(q)]
        tokens = {t for t in slug.split("-") if t and t not in stop}
        for k in (p.get("keywords") or []):
            tokens.add(str(k).lower())
        for pid in (p.get("provider_ids") or []):
            tokens.add(str(pid).replace("_", " ").replace("-ai", "").lower().strip())
        for fam in (p.get("families") or []):
            tokens.add(str(fam).lower())
        if p.get("tier_name"):
            tokens.add(str(p.get("tier_name")).lower())
        if slug == "cheapest-llm-api":
            tokens.update({"cheap", "cheapest", "llm cost", "llm api pricing", "token cost"})
        for s in ranked_signals:
            q = str(s["query"])
            if q not in cur and any(tok and tok in q for tok in tokens):
                cur.append(q)
                if len(cur) >= 5:
                    break
        if cur:
            out[slug] = cur[:5]
    return out


def run_discovery() -> dict[str, object]:
    now_dt = datetime.now(timezone.utc)
    iso_week = f"{now_dt.isocalendar()[0]}-W{now_dt.isocalendar()[1]:02d}"
    now_utc = now_dt.strftime("%Y-%m-%d %H:%M UTC")

    models = list(json.loads(COSTS_PATH.read_text(encoding="utf-8")).get("models") or [])
    targets_cfg = json.loads(TARGETS_PATH.read_text(encoding="utf-8"))
    seeds = _build_dynamic_seeds(models)

    gsc_res = fetch_gsc_search_signals(SITE_PROP, SITE_URL, days=28)
    auto_signals = fetch_dual_autocomplete(seeds)

    merged: dict[str, dict[str, object]] = {}
    for item in list(gsc_res.get("queries") or []) + auto_signals:
        q = str(item.get("query") or "").strip().lower()
        if not _has_commercial_intent(q):
            continue
        sc = int(item.get("score") or 0)
        if q not in merged or sc > int(merged[q].get("score") or 0):
            merged[q] = dict(item)
            merged[q]["query"] = q

    ranked_signals = sorted(merged.values(), key=lambda x: int(x.get("score") or 0), reverse=True)
    pages = list(targets_cfg.get("pages") or [])
    existing_slugs = {str(p.get("slug")) for p in pages}
    promotions = list(targets_cfg.get("auto_promotions") or [])
    max_weekly = int(targets_cfg.get("max_new_pages_per_week") or 2)
    max_total = int(targets_cfg.get("max_total_pages") or 30)

    if SITEMAP_PATH.exists():
        current_sitemap_urls = re.findall(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", SITEMAP_PATH.read_text(encoding="utf-8"))
    else:
        current_sitemap_urls = [SITE_URL] + [f"{SITE_URL}{p['slug']}/" for p in pages if p.get("slug")]

    baseline_audit = dict(targets_cfg.get("baseline_gsc_audit") or {"verified_date": "2026-12-01", "indexed_count": 4, "sitemap_urls": 10})
    gate = evaluate_indexation_gate(SITE_PROP, current_sitemap_urls, baseline_audit, promotions, iso_week, max_weekly)
    allowed_now = int(gate.get("allowed_this_run") or 0)

    scored_candidates: list[dict[str, object]] = []
    for bp in BLUEPRINT_POOL:
        page_def = dict(bp["page"])  # type: ignore[arg-type]
        slug = str(page_def["slug"])
        if slug in existing_slugs:
            continue
        live_cnt = _count_matching_models(models, page_def)
        if live_cnt < int(bp.get("min_models") or 5):
            continue
        tokens = [str(t).lower() for t in (bp.get("trigger_tokens") or [])]
        matched = [s for s in ranked_signals if any(tok in str(s["query"]) for tok in tokens)]
        best: dict[str, object] | None = matched[0] if matched else None
        if best is None and bp.get("arm_pair"):
            a1, a2 = bp["arm_pair"]  # type: ignore[misc]
            m1 = [s for s in ranked_signals if str(a1) in str(s["query"])]
            m2 = [s for s in ranked_signals if str(a2) in str(s["query"])]
            if m1 and m2:
                best = {
                    "query": f"{a1} vs {a2} api pricing",
                    "score": max(530, min(int(m1[0]["score"]), int(m2[0]["score"])) - 60),
                    "source": "dual_arm_commercial_consensus",
                }
        scored_candidates.append({
            "slug": slug,
            "live_models": live_cnt,
            "top_query": str(best["query"]) if best else str(page_def["target_query"]).lower(),
            "top_score": int(best["score"]) if best else 500,
            "source": str(best["source"]) if best else "catalog_verified_standby",
            "_page": page_def,
        })

    scored_candidates.sort(key=lambda x: (int(x["top_score"]), int(x["live_models"])), reverse=True)
    newly_promoted: list[dict[str, object]] = []
    for cand in scored_candidates:
        if len(newly_promoted) >= allowed_now or len(pages) >= max_total:
            break
        if int(cand["top_score"]) < 520:
            continue
        slug = str(cand["slug"])
        pages.append(cand["_page"])  # type: ignore[arg-type]
        existing_slugs.add(slug)
        rec = {
            "slug": slug,
            "iso_week": iso_week,
            "promoted_at_utc": now_utc,
            "trigger_query": cand["top_query"],
            "trigger_score": cand["top_score"],
            "trigger_source": cand["source"],
            "live_models_verified": cand["live_models"],
        }
        promotions.append(rec)
        newly_promoted.append(rec)

    ready_pool = [
        {k: v for k, v in c.items() if k != "_page" and str(c["slug"]) not in existing_slugs}
        for c in scored_candidates
        if str(c["slug"]) not in existing_slugs
    ]
    gsc_by_slug = dict(gsc_res.get("queries_by_slug") or {})  # type: ignore[arg-type]
    targets_cfg["version"] = "5.5"
    targets_cfg["pages"] = pages
    targets_cfg["auto_promotions"] = promotions
    targets_cfg["queries_by_slug"] = _build_queries_by_slug(pages, ranked_signals, gsc_by_slug)
    targets_cfg["observed_gsc_queries"] = ranked_signals[:30]
    TARGETS_PATH.write_text(json.dumps(targets_cfg, indent=2) + "\n", encoding="utf-8")

    SIGNALS_PATH.write_text(
        json.dumps(
            {
                "site": "LLMCostComparison.com",
                "version": "5.5",
                "updated_at_utc": now_utc,
                "iso_week": iso_week,
                "gsc_auth_mode": gsc_res.get("auth_mode", "unconfigured"),
                "seeds_polled": len(seeds),
                "total_signals_collected": len(ranked_signals),
                "active_subpages_count": len(pages),
                "adaptive_gate": gate,
                "newly_promoted_this_run": newly_promoted,
                "candidate_pool_ready_count": len(ready_pool),
                "candidate_pool_ready": ready_pool,
                "top_live_queries": ranked_signals[:35],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        "signals": len(ranked_signals),
        "seeds_polled": len(seeds),
        "active_pages": len(pages),
        "candidate_pool_ready": len(ready_pool),
        "gate_state": gate.get("gate_state"),
        "allowed_this_run": allowed_now,
        "newly_promoted": newly_promoted,
    }


if __name__ == "__main__":
    print(json.dumps(run_discovery()))
