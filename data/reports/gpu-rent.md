## Cloud GPU Rental Pricing Briefing — 2027-01-01 15:38 HKT

> **Collateral Regime: `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`** — Apply 0.75× `ai_neocloud` sub-cap haircut (worst ~30D drift -18.4% [Ornn OCPI 30D] · worst List→Settle -24.8%; triggers at drift ≤ -8% or List→Settle ≤ -30%).

### Public Market Trend & Nebius Benchmark (30 pts · 7d provider log)
![Cloud GPU Rental Price Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/gpu-rent-trend.svg?v=2027-01-01)

### Ornn Compute Price Index (OCPI — Settled Transacted Trades, 2026-12-31)
| GPU | OCPI Settle | DoD (1D) | WoW (1W) | MoM (1M) | 3M (90D) | vs. Gloom Settle | Nebius vs. OCPI | Bloomberg |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **B300** | **$9.34/hr** | -1.7% | -6.5% | **-12.8%** | -25.8% | +15.9% | **+1.7%** | — |
| **B200** | **$7.63/hr** | -1.8% | -2.3% | **-14.7%** | -3.2% | +20.0% | **+11.4%** | `ORNNB200` |
| **H200 SXM** | **$4.92/hr** | +2.3% | +6.3% | **-27.2%** | -22.0% | +16.6% | **+9.8%** | — |
| **H100 SXM** | **$2.59/hr** | -6.5% | -2.3% | **-9.8%** | -4.8% | -19.3% | **+73.7%** | `ORNNH100` |
| **A100 SXM4** | **$0.91/hr** | -1.1% | -4.2% | **-9.9%** | +2.2% | — | — | — |
| **RTX PRO 6000 WS** | **$1.49/hr** | -1.3% | -1.3% | **-2.0%** | +1.4% | — | — | — |

### Public GPU Market Index & Daily Clearing Settle (Gloom 13–20+ Clouds)
| GPU | Base (Dec '25 / Launch) | List Index | YoY / Launch | Daily Settle (1D) | List→Settle | Nebius vs. Index |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **B300** | $7.95 (May '26) | **$10.58** | **+33.1%** | **$8.06** (0.0%) | -23.8% | **-10.2%** |
| **B200** | $5.81 (Dec '25) | **$8.24** | **+41.8%** | **$6.36** (-2.6%) | -22.8% | **+3.2%** |
| **H200 SXM** | $4.11 (Dec '25) | **$5.54** | **+34.8%** | **$4.22** (-0.2%) | -23.8% | **-2.5%** |
| **H100 SXM** | $3.28 (Dec '25) | **$4.27** | **+30.2%** | **$3.21** (+0.2%) | -24.8% | **+5.4%** |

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

### Ornn Token Price Index (OTPI — Inference Output Pricing, 2026-12-30)
![Ornn Token Price Index (OTPI) Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/gpu-rent-otpi-trend.svg?v=2027-01-01)

| Segment / Lab | Latest ($/Mtok) | 5D Med | 1W (5D Med) | 1M (5D Med) | 3M (5D Med) | Coverage |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Closed Composite** | **$0.6124/Mtok** | $0.6169 | +8.5% | **+3.7%** | -8.5% | 3 closed labs |
| **Open Composite** | **$0.0400/Mtok** | $0.0400 | -13.6% | **-16.5%** | -57.1% | 8 open-weight labs |
| **Anthropic** | **$0.7131/Mtok** | $0.7869 | +7.3% | **+5.1%** | -35.4% | Closed frontier |
| **Google** | **$0.6604/Mtok** | $0.6648 | +1.5% | **-9.3%** | +12.7% | Closed frontier |
| **OpenAI** | **$0.4812/Mtok** | $0.4308 | +8.6% | **+23.0%** | -3.5% | Closed frontier |
| **DeepSeek** | **$0.0175/Mtok** | $0.0175 | -16.7% | **-23.5%** | -65.9% | Open-weight |

> **Closed / Open Frontier Premium:** **15.4×** (5D med; spot 15.3×, vs. **7.2×** 3M ago) — *Bifurcated — closed-lab frontier pricing resilient while open-weight inference deflates (supports Blackwell moat over legacy spot).*

### Pricing Power & Collateral Spread Signals
- **B300:** Nebius vs CoreWeave: **-49.5%** · vs Ornn OCPI: **+1.7%** · vs Gloom Index: **-10.2%** · Gloom List→Settle: **-23.8%** · Ornn Δ: 1D -1.7% / 1W -6.5% / 1M **-12.8%**
- **B200:** Nebius vs CoreWeave: **-40.9%** · vs Ornn OCPI: **+11.4%** · vs Gloom Index: **+3.2%** · Gloom List→Settle: **-22.8%** · Ornn Δ: 1D -1.8% / 1W -2.3% / 1M **-14.7%**
- **H200 SXM:** Nebius vs CoreWeave: **-33.7%** · vs Ornn OCPI: **+9.8%** · vs Gloom Index: **-2.5%** · Gloom List→Settle: **-23.8%** · Ornn Δ: 1D +2.3% / 1W +6.3% / 1M **-27.2%**
- **H100 SXM:** Nebius vs CoreWeave: **-44.2%** · vs Ornn OCPI: **+73.7%** · vs Gloom Index: **+5.4%** · Gloom List→Settle: **-24.8%** · Ornn Δ: 1D -6.5% / 1W -2.3% / 1M **-9.8%**
- **Inference Output (Ornn OTPI 5D Med):** Closed **$0.6169/Mtok** (1M +3.7% / 3M -8.5%) vs Open **$0.0400/Mtok** (1M -16.5% / 3M -57.1%) · Closed/Open moat **15.4×**

### Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Ornn OCPI (`api.ornnai.com`) | `OK` | 2026-12-31 | 6 GPUs settled | — |
| Ornn OTPI (`api.ornnai.com`) | `OK` | 2026-12-30 | 2/2 classes · 4/4 labs | — |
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
