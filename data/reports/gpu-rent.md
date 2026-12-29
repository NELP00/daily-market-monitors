## Cloud GPU Rental Pricing Briefing — 2026-12-30 00:47 HKT

> **Collateral Regime: `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`** — Apply 0.75× `ai_neocloud` sub-cap haircut (worst ~30D drift -19.5% [Ornn OCPI 30D] · worst List→Settle -24.7%; triggers at drift ≤ -8% or List→Settle ≤ -30%).

### Public Market Trend & Nebius Benchmark (27 pts · 5d provider log)
![Cloud GPU Rental Price Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/gpu-rent-trend.svg?v=2026-12-30)

### Ornn Compute Price Index (OCPI — Settled Transacted Trades, 2026-12-28)
| GPU | OCPI Settle | DoD (1D) | WoW (1W) | MoM (1M) | 3M (90D) | vs. Gloom Settle | Nebius vs. OCPI | Bloomberg |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **B300** | **$9.75/hr** | +0.5% | -3.4% | **-9.6%** | -20.5% | +21.0% | **-2.6%** | — |
| **B200** | **$7.73/hr** | -0.1% | -1.4% | **-18.9%** | -4.0% | +18.2% | **+10.0%** | `ORNNB200` |
| **H200 SXM** | **$4.46/hr** | -10.4% | -3.7% | **-37.4%** | -22.0% | +5.4% | **+21.1%** | — |
| **H100 SXM** | **$2.62/hr** | -1.5% | -7.1% | **-16.3%** | -2.6% | -18.1% | **+71.8%** | `ORNNH100` |
| **A100 SXM4** | **$0.91/hr** | +0.0% | +0.0% | **-12.5%** | +0.0% | — | — | — |
| **RTX PRO 6000 WS** | **$1.48/hr** | +0.0% | -0.7% | **-3.9%** | +0.0% | — | — | — |

### Public GPU Market Index & Daily Clearing Settle (Gloom 13–20+ Clouds)
| GPU | Base (Dec '25 / Launch) | List Index | YoY / Launch | Daily Settle (1D) | List→Settle | Nebius vs. Index |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **B300** | $7.95 (May '26) | **$10.69** | **+34.5%** | **$8.06** (-0.2%) | -24.6% | **-11.1%** |
| **B200** | $5.81 (Dec '25) | **$8.42** | **+44.9%** | **$6.54** (-0.5%) | -22.3% | **+1.0%** |
| **H200 SXM** | $4.10 (Dec '25) | **$5.59** | **+36.3%** | **$4.23** (+0.2%) | -24.3% | **-3.4%** |
| **H100 SXM** | $3.28 (Dec '25) | **$4.25** | **+29.6%** | **$3.20** (-0.2%) | -24.7% | **+5.9%** |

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
| **Closed Composite** | **$0.6169/Mtok** | $0.6434 | +13.6% | **+9.1%** | -5.1% | 3 closed labs |
| **Open Composite** | **$0.0429/Mtok** | $0.0383 | -17.3% | **-38.6%** | -60.5% | 8 open-weight labs |
| **Anthropic** | **$0.7869/Mtok** | $0.7869 | +11.1% | **+4.3%** | -43.2% | Closed frontier |
| **Google** | **$0.6464/Mtok** | $0.6551 | -2.7% | **-10.6%** | +7.3% | Closed frontier |
| **OpenAI** | **$0.4308/Mtok** | $0.4262 | +10.0% | **+29.3%** | -4.6% | Closed frontier |
| **DeepSeek** | **$0.0178/Mtok** | $0.0178 | -15.6% | **-39.0%** | -68.2% | Open-weight |

> **Closed / Open Frontier Premium:** **16.8×** (5D med; spot 14.4×, vs. **7.0×** 3M ago) — *Bifurcated — closed-lab frontier pricing resilient while open-weight inference deflates (supports Blackwell moat over legacy spot).*

### Pricing Power & Collateral Spread Signals
- **B300:** Nebius vs CoreWeave: **-49.5%** · vs Ornn OCPI: **-2.6%** · vs Gloom Index: **-11.1%** · Gloom List→Settle: **-24.6%** · Ornn Δ: 1D +0.5% / 1W -3.4% / 1M **-9.6%**
- **B200:** Nebius vs CoreWeave: **-40.9%** · vs Ornn OCPI: **+10.0%** · vs Gloom Index: **+1.0%** · Gloom List→Settle: **-22.3%** · Ornn Δ: 1D -0.1% / 1W -1.4% / 1M **-18.9%**
- **H200 SXM:** Nebius vs CoreWeave: **-33.7%** · vs Ornn OCPI: **+21.1%** · vs Gloom Index: **-3.4%** · Gloom List→Settle: **-24.3%** · Ornn Δ: 1D -10.4% / 1W -3.7% / 1M **-37.4%**
- **H100 SXM:** Nebius vs CoreWeave: **-44.2%** · vs Ornn OCPI: **+71.8%** · vs Gloom Index: **+5.9%** · Gloom List→Settle: **-24.7%** · Ornn Δ: 1D -1.5% / 1W -7.1% / 1M **-16.3%**
- **Inference Output (Ornn OTPI 5D Med):** Closed **$0.6434/Mtok** (1M +9.1% / 3M -5.1%) vs Open **$0.0383/Mtok** (1M -38.6% / 3M -60.5%) · Closed/Open moat **16.8×**

### Feed Provenance & Health
| Feed | Status | As Of | Detail / Reason | Retryable |
| :--- | :--- | :--- | :--- | :--- |
| Ornn OCPI (`api.ornnai.com`) | `OK` | 2026-12-28 | 6 GPUs settled | — |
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
