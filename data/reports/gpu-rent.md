## Cloud GPU Rental Pricing Briefing — 2026-12-28 06:54 HKT

### Public Market Trend & Nebius Benchmark (25 pts · 3d provider log)
![Cloud GPU Rental Price Trend](https://raw.githubusercontent.com/NELP00/daily-market-monitors/main/data/gpu-rent-trend.svg?v=2026-12-28)

### Public GPU Market Index & Daily Clearing Settle (Gloom 13–20+ Clouds)
| GPU | Base (Dec '25 / Launch) | List Index | YoY / Launch | Daily Settle (1D) | List→Settle | Nebius vs. Index |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **B300** | $7.95 (May '26) | **$10.72** | **+34.8%** | **$8.08** (-0.1%) | -24.6% | **-11.4%** |
| **B200** | $5.81 (Dec '25) | **$8.41** | **+44.8%** | **$6.57** (-0.2%) | -21.9% | **+1.1%** |
| **H200 SXM** | $4.10 (Dec '25) | **$5.62** | **+37.1%** | **$4.22** (-0.2%) | -24.9% | **-3.9%** |
| **H100 SXM** | $3.28 (Dec '25) | **$4.25** | **+29.6%** | **$3.21** (+0.1%) | -24.5% | **+5.9%** |

### Live Provider Rates ($/GPU-hr)
| GPU | Nebius On-Demand | CoreWeave OD (Spot) | Lambda OD | RunPod Secure | Vast.ai Spot Median (Min) | Vast.ai Avail |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **B300** | **$9.50** | $18.80 ($5.40) | $9.50 | $9.29 | **$9.32** ($5.99) | 35 (10) |
| **B200** | **$8.50** | $14.38 ($5.01) | $7.69 | $8.99 | **$7.50** ($6.24) | 47 (14) |
| **H200 SXM** | **$5.40** | $8.14 ($2.96) | — | $5.29 | **$4.05** ($3.86) | 24 (6) |
| **H100 SXM** | **$4.50** | $8.07 ($2.78) | $4.59 | $4.39 | **$3.19** ($2.31) | 8 (4) |
| **H100 PCIe** | — | — | $3.79 | $2.89 | **$2.71** ($2.54) | 4 (3) |
| **A100 SXM** | — | $4.24 ($1.38) | $3.19 | $2.19 | **$0.99** ($0.53) | 57 (19) |
| **L40S** | **$1.55** | $3.30 ($1.13) | — | $1.09 | **$0.73** ($0.73) | 18 (6) |

### Reserved Clusters & NVL72 Rack Pricing
- **CoreWeave `GB200 NVL72` (per GPU):** **$13.77/GPU-hr** OD · **$5.85/GPU-hr** Spot
- **CoreWeave `GB300 NVL72` (per GPU):** Contact sales OD · **$7.69/GPU-hr** Spot
- **Lambda Reserved `B200` (2w–1yr):** 16 GPUs: **$9.86** · 64 GPUs: **$9.36** · 256+ GPUs: **$8.87**
- **Lambda Reserved `H100 SXM` (2w–1yr):** 16 GPUs: **$6.16** · 64 GPUs: **$5.85** · 256 GPUs: **$5.54**

### Broader GPU Market (AMD & Inference Tiers — Gloom Index)
| GPU | Segment | Dec 2025 | Current Index | YoY Change |
| :--- | :--- | ---: | ---: | ---: |
| **A100 (80GB SXM)** | NVIDIA Ampere | $2.02 | **$2.39** | **+18.3%** |
| **MI300X (192GB OAM)** | AMD Instinct | $3.32 | **$3.86** | **+16.3%** |
| **L40S (48GB PCIe)** | NVIDIA Inference | $1.33 | **$1.47** | **+10.5%** |
| **RTX PRO 6000 (96GB)** | NVIDIA Workstation/Inf | $1.80 | **$2.43** | **+35.0%** |

### Pricing Power & Utilization Spread Signals
- **B300:** Nebius vs CoreWeave: **-49.5%** · vs Market Index: **-11.4%** · List→Settle: **-24.6%** · Vast spot vs Nebius: **-1.9%**
- **B200:** Nebius vs CoreWeave: **-40.9%** · vs Market Index: **+1.1%** · List→Settle: **-21.9%** · Vast spot vs Nebius: **-11.7%**
- **H200 SXM:** Nebius vs CoreWeave: **-33.7%** · vs Market Index: **-3.9%** · List→Settle: **-24.9%** · Vast spot vs Nebius: **-25.1%**
- **H100 SXM:** Nebius vs CoreWeave: **-44.2%** · vs Market Index: **+5.9%** · List→Settle: **-24.5%** · Vast spot vs Nebius: **-29.2%**

### Recent GPU Compute & Neocloud News
- ['AI for Everyone' to Receive $188M, as User Acquisition and Service Competition Face a Test Next Year - 뉴스1](https://news.google.com/rss/articles/CBMiVkFVX3lxTE8weFdDUjUxUGlpTTE1eGotZHN5ZUxTelhHRDJZd08wWDJMQkRzdkNvTWJTczk4eVQtT3ZQakNfS1BucElxMjExb0hBNzZ4ZmpkdG1GQ0hn?oc=5) — _뉴스1_ (Dec 28 05:07 HKT)
- [“At Least Four Neocloud Acquisitions” Are Coming in 2027, per SemiAnalysis. So Where Does That Leave Nebius and IREN? - Yahoo Finance](https://news.google.com/rss/articles/CBMipwFBVV95cUxPY0JNSEhOS2lWa0xPeWRwT0xjNTNEaGVzSUZYNWFZbUFMbld6X2F3amE4dVdiWkQ1dmlMbmwweF9NN004VGJXMjdjNkJpbHBQVllQbFZ0bFMySWpvUGRxb2JpOHVnLWRPQnZYQzVDOEZJaFVKNHFtMjF4dlZXQjZOdzlRWmlobG54MlFNM3lpdVBOVTNpRmdKZG9QNG52eVV0V1dSWTVEOA?oc=5) — _Yahoo Finance_ (Dec 28 02:06 HKT)
- [Alphabet, Meta Top Analysts' 2027 AI Stock Picks as Investing Map Widens Beyond Chips - BigGo Finance](https://news.google.com/rss/articles/CBMidkFVX3lxTE9MOWJkd3k1c1JKSWlldEM5YW02Qko3RUVnRVQwejhMNjFaTE9PZDNYc0dOcHQ4eEhOaFJMallQVVU3T3pGbU5VMDlKOVZ3MXgtbUxhLXAwc2dqTEZjVjdwanJJV0s3bFVzQUdKVUdFNWd3T3dBaFE?oc=5) — _BigGo Finance_ (Dec 28 02:05 HKT)
- [Jim Chanos Asks Why Any “AI Business Wholly-Dependent” on Nvidia Should Trade Above It. That’s Bad News for CoreWeave - TIKR.com](https://news.google.com/rss/articles/CBMi1gFBVV95cUxQRldJVjZpNmt2Z0RvNXVWYWZsbTdUeGU2aFFScEZFOUV3R05UckJBRTdaMUlLcURuMXpDcEE3c3VRenFVdmZQNjdva29tOXc3bnJhdmNRd1U4RnBoS1hmSG1EZjRVdEhxUmhmS2Z4dkRkMzlGc3plRGN0WExtdTU5LThaUUFaemlncTJENGVRQzl2aWdKNGZ3bm0zT2trVWFud1lmdFQ0UVdmOERsSXNSRXRYa3hHd2JWTERpdy1uZzZ3YVp5d3I4QlVmQTFCTGV3NFJHS1VB?oc=5) — _TIKR.com_ (Dec 28 01:21 HKT)
- [Jim Chanos Questions Why an AI Business Wholly Dependent on Nvidia Should Trade Above Nvidia - BigGo Finance](https://news.google.com/rss/articles/CBMidkFVX3lxTE1DZzdwMDVmUkdaREdKRXBMYmVabFNjN3Nad29JVnhEVUZQYzBwa19fTmdWb05nTzVoRWVZdmJsaFExTVcxSEVmamVta05ueURlR2N2U3I0WXFVdGV3elRkc3o4eWpkN0hURXhhckU4Xy10SFJ0YXc?oc=5) — _BigGo Finance_ (Dec 28 00:05 HKT)

### Coverage Boundary — What Free Public Data Cannot Observe
- **Multi-Year Reserved / Take-or-Pay Cluster Pricing (Invisible):** Public pages only show on-demand / spot list rates and Gloom clearing proxies; hyperscaler and frontier-lab 3–5 year bare-metal cluster deals (10k+ GPUs) trade at negotiated discounts that do not print publicly.
- **Real Fleet Utilization, Queue Depth & Sell-Through (Invisible):** List prices can stay sticky even while actual cluster utilization softens (or firm only on thin spot inventory); true utilization, idle GPU hours, and GPU-hour gross margins only surface quarterly in earnings or channel checks.
- **All-In Networking, Storage & Egress Bundling (Excluded):** Per-GPU-hour headline rates exclude InfiniBand/RoCE fabric, NVMe storage, egress fees, and managed Slurm/Kubernetes attach that drive realized neocloud ARPU.
- **Financing Cost & Depreciation Spreads (Not Modeled):** Spot rental rates alone do not show neocloud ROIC without pairing against GPU-backed SPV debt coupons, power/PUE costs, and depreciation schedules (cross-check `ai-credit` for funding stress).

---
_Automated daily monitor via GitHub Actions (`scripts/monitor_gpu_rent.py`). Sources: Gloom Data GPU Index & Daily Settle, Nebius AI Cloud, CoreWeave, Lambda, RunPod, Vast.ai._
