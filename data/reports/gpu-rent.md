## Cloud GPU Rental Pricing Briefing — 2026-12-30 19:12 HKT

> **Collateral Regime: `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`** — Apply 0.75× `ai_neocloud` sub-cap haircut (worst ~30D drift -19.5% [Ornn OCPI 30D] · worst List→Settle -24.6%; triggers at drift ≤ -8% or List→Settle ≤ -30%).

### Public Market Trend & Nebius Benchmark (27 pts · 5d provider log)
![Cloud GPU Rental Price Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/gpu-rent-trend.svg?v=2026-12-30)

### Ornn Compute Price Index (OCPI — Settled Transacted Trades, 2026-12-29)
| GPU | OCPI Settle | DoD (1D) | WoW (1W) | MoM (1M) | 3M (90D) | vs. Gloom Settle | Nebius vs. OCPI | Bloomberg |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **B300** | **$9.67/hr** | -0.8% | -8.5% | **-9.8%** | -22.3% | +19.7% | **-1.8%** | — |
| **B200** | **$7.84/hr** | +1.4% | -0.3% | **-17.4%** | -0.9% | +20.1% | **+8.4%** | `ORNNB200` |
| **H200 SXM** | **$4.75/hr** | +6.5% | -5.2% | **-33.6%** | -21.4% | +12.0% | **+13.7%** | — |
| **H100 SXM** | **$2.68/hr** | +2.3% | -3.9% | **-16.2%** | -10.4% | -16.5% | **+67.9%** | `ORNNH100` |
| **A100 SXM4** | **$0.92/hr** | +1.1% | -2.1% | **-13.2%** | +0.0% | — | — | — |
| **RTX PRO 6000 WS** | **$1.49/hr** | +0.7% | +0.0% | **-2.0%** | +0.7% | — | — | — |

### Public GPU Market Index & Daily Clearing Settle (Gloom 13–20+ Clouds)
| GPU | Base (Dec '25 / Launch) | List Index | YoY / Launch | Daily Settle (1D) | List→Settle | Nebius vs. Index |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **B300** | $7.95 (May '26) | **$10.69** | **+34.5%** | **$8.08** (+0.3%) | -24.4% | **-11.1%** |
| **B200** | $5.81 (Dec '25) | **$8.42** | **+44.9%** | **$6.53** (-0.1%) | -22.4% | **+1.0%** |
| **H200 SXM** | $4.10 (Dec '25) | **$5.60** | **+36.6%** | **$4.24** (+0.2%) | -24.3% | **-3.6%** |
| **H100 SXM** | $3.28 (Dec '25) | **$4.26** | **+29.9%** | **$3.21** (+0.1%) | -24.6% | **+5.6%** |

### Direct Neocloud Rates ($/GPU-hr)
| GPU | Nebius On-Demand | CoreWeave OD (Spot) | Nebius vs. CoreWeave |
| :--- | ---: | ---: | ---: |
| **B300** | **$9.50** | $18.80 ($5.40) | **-49.5%** |
| **B200** | **$8.50** | $14.38 ($5.01) | **-40.9%** |
| **H200 SXM** | **$5.40** | $8.14 ($2.96) | **-33.7%** |
| **H100 SXM** | **$4.50** | $8.07 ($2.78) | **-44.2%** |
| **A100 SXM** | — | $4.24 ($1.38) | — |
| **L40S** | **$1.55** | $3.30 ($1.13) | **-53.0%** |

### CoreWeave NVL72 Rack Pricing
- **CoreWeave `GB200 NVL72` (per GPU):** **$13.77/GPU-hr** OD · **$5.85/GPU-hr** Spot
- **CoreWeave `GB300 NVL72` (per GPU):** Contact sales OD · **$7.69/GPU-hr** Spot

### Ornn Token Price Index (OTPI — Inference Output Pricing, 2026-12-28)
![Ornn Token Price Index (OTPI) Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/gpu-rent-otpi-trend.svg?v=2026-12-30)

| Segment / Lab | Latest ($/Mtok) | 5D Med | 1W (5D Med) | 1M (5D Med) | 3M (5D Med) | Coverage |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Closed Composite** | **$0.6169/Mtok** | $0.6434 | +13.6% | **+9.1%** | -4.6% | 3 closed labs |
| **Open Composite** | **$0.0429/Mtok** | $0.0383 | -17.3% | **-38.6%** | -60.5% | 8 open-weight labs |
| **Anthropic** | **$0.7869/Mtok** | $0.7869 | +11.1% | **+4.3%** | -43.2% | Closed frontier |
| **Google** | **$0.6464/Mtok** | $0.6551 | -2.7% | **-10.6%** | +7.3% | Closed frontier |
| **OpenAI** | **$0.4308/Mtok** | $0.4262 | +10.0% | **+29.3%** | +2.9% | Closed frontier |
| **DeepSeek** | **$0.0178/Mtok** | $0.0178 | -15.6% | **-39.0%** | -68.2% | Open-weight |

> **Closed / Open Frontier Premium:** **16.8×** (5D med; spot 14.4×, vs. **7.0×** 3M ago) — *Bifurcated — closed-lab frontier pricing resilient while open-weight inference deflates (supports Blackwell moat over legacy spot).*

### Pricing Power & Collateral Spread Signals
- **B300:** Nebius vs CoreWeave: **-49.5%** · vs Ornn OCPI: **-1.8%** · vs Gloom Index: **-11.1%** · Gloom List→Settle: **-24.4%** · Ornn Δ: 1D -0.8% / 1W -8.5% / 1M **-9.8%**
- **B200:** Nebius vs CoreWeave: **-40.9%** · vs Ornn OCPI: **+8.4%** · vs Gloom Index: **+1.0%** · Gloom List→Settle: **-22.4%** · Ornn Δ: 1D +1.4% / 1W -0.3% / 1M **-17.4%**
- **H200 SXM:** Nebius vs CoreWeave: **-33.7%** · vs Ornn OCPI: **+13.7%** · vs Gloom Index: **-3.6%** · Gloom List→Settle: **-24.3%** · Ornn Δ: 1D +6.5% / 1W -5.2% / 1M **-33.6%**
- **H100 SXM:** Nebius vs CoreWeave: **-44.2%** · vs Ornn OCPI: **+67.9%** · vs Gloom Index: **+5.6%** · Gloom List→Settle: **-24.6%** · Ornn Δ: 1D +2.3% / 1W -3.9% / 1M **-16.2%**
- **Inference Output (Ornn OTPI 5D Med):** Closed **$0.6434/Mtok** (1M +9.1% / 3M -4.6%) vs Open **$0.0383/Mtok** (1M -38.6% / 3M -60.5%) · Closed/Open moat **16.8×**

### Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Ornn OCPI (`api.ornnai.com`) | `OK` | 2026-12-29 | 6 GPUs settled | — |
| Ornn OTPI (`api.ornnai.com`) | `OK` | 2026-12-28 | 2/2 classes · 4/4 labs | — |
| Gloom Data (`GPU Index & Settle`) | `OK` | — | 4/4 tiers loaded | — |
| Nebius (`nebius.com/prices`) | `OK` | — | 5 GPU tiers parsed | — |
| CoreWeave (`coreweave.com/pricing`) | `OK` | — | 8 GPU tiers parsed | — |

### Coverage Boundary — What Free Public Data Cannot Observe
- **Multi-Year Reserved / Take-or-Pay Cluster Pricing (Invisible):** Ornn OCPI transacted neocloud settles (daily settle; free tier capped at 90D history), Gloom multi-cloud list/settle proxies, and Nebius/CoreWeave public rate cards do not observe hyperscaler or frontier-lab 3–5 year bare-metal cluster deals (10k+ GPUs) traded at negotiated discounts.
- **Real Fleet Utilization, Queue Depth & Sell-Through (Invisible):** List prices can stay sticky even while actual cluster utilization softens (or firm only on thin spot inventory); true utilization, idle GPU hours, and GPU-hour gross margins only surface quarterly in earnings or channel checks.
- **All-In Networking, Storage & Egress Bundling (Excluded):** Per-GPU-hour headline rates exclude InfiniBand/RoCE fabric, NVMe storage, egress fees, and managed Slurm/Kubernetes attach that drive realized neocloud ARPU.
- **Financing Cost & Depreciation Spreads (Not Modeled):** Spot and transacted rental rates alone do not show neocloud ROIC without pairing against GPU-backed SPV debt coupons, power/PUE costs, and depreciation schedules (cross-check `ai-credit` for funding stress).
- **Inference Token Mix, Volume & Direct Enterprise Spend (Ornn OTPI Blind Spots):** Ornn OTPI reflects OpenRouter paid API router activity (free tier: trailing 90D window, 4 frontier labs + 11-lab Closed/Open composites); it is **not mix-purged** (single-day swings reflect flagship vs. mini/flash routing or output/input share shifts rather than list-price cuts — monitor 5D-median trends), omits token volume and request intensity (paid `OTVI`/`WCI`), and does not observe direct enterprise AWS Bedrock / Azure / Vertex committed contracts or consumer subscriptions.

---
_Automated daily monitor via GitHub Actions (`scripts/monitors/monitor_gpu_rent.py`). Sources: Ornn OCPI & OTPI (`api.ornnai.com`), Gloom Data GPU Index & Daily Settle, Nebius AI Cloud, CoreWeave._
