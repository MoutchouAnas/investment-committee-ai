# Investment Committee Report — `saas_b2b_solid.md`

- **Computed Verdict**: **GO** (`GO`)
- **Overall Readiness Score**: **82.7 / 100**
- **Critical Issues**: `0`
- **Document Fingerprint**: `sha256:73a528d5bdf1` | `EN` | `mock/mock-deterministic-v1` | `2026-12-02T00:57:53Z`

## Pillar Scorecard Breakdown

| Pillar | Weight | VC Partner | CFO | Target Customer | Raw | Penalty | Final Score |
|---|---:|---:|---:|---:|---:|---:|---:|
| Market | 20% | 84 | 80 | 82 | 82.5 | -0 | **82.5** |
| Moat & GTM | 15% | 81 | 77 | 79 | 79.5 | -0 | **79.5** |
| Unit Economics | 20% | 84 | 84 | 82 | 83.5 | -0 | **83.5** |
| Financial Consistency | 20% | 85 | 85 | 83 | 84.5 | -0 | **84.5** |
| Value Proposition | 15% | 83 | 80 | 86 | 83.8 | -0 | **83.8** |
| Execution & Team | 10% | 82 | 80 | 80 | 81.0 | -0 | **81.0** |

## Deterministic Financial Fact-Checks

| Check | Pillar | Status | Severity | Detail |
|---|---|---|---|---|
| `ltv_cac_ratio` | Unit Economics | **PASS** | `low` | Reported LTV/CAC of 4.50x meets the >= 3.0x benchmark. |
| `ltv_cac_consistency` | Unit Economics | **PASS** | `low` | LTV math reconciles within tolerance (Claimed LTV=$20,000 vs formula ARPU_mo*GM/churn=$20,000 (0% gap); Claimed LTV/CAC=4.50x vs recomputed 4.55x (1% gap)). |
| `payback_consistency` | Unit Economics | **PASS** | `low` | Claimed payback (11.0 mo) aligns with recomputed 11.0 mo. |
| `payback_level` | Unit Economics | **PASS** | `low` | Effective CAC payback is 11.0 months (<= 18 months). |
| `runway_consistency` | Financial Consistency | **PASS** | `low` | Claimed runway (20.0 mo) matches Cash/Burn (20.0 mo). |
| `runway_level` | Financial Consistency | **PASS** | `low` | Effective cash runway of 20.0 months provides >= 12 mo buffer. |
| `gross_margin_consistency` | Financial Consistency | **PASS** | `low` | Claimed gross margin (80.0%) reconciles with P&L table (80.0% in FY2025A (Base)). |
| `growth_sanity` | Financial Consistency | **PASS** | `low` | YoY growth of 110% (FY2025A (Base) -> FY2026E (Y1): 2.1x) is within credible range. |
| `valuation_multiple` | Financial Consistency | **PASS** | `low` | Implied valuation multiple of 10.0x ARR/Revenue is disciplined (< 20x). |
| `market_sizing_credibility` | Market | **PASS** | `low` | Market sizing hierarchy is coherent and backed by bottom-up math. |
| `missing_core_metrics` | Financial Consistency | **PASS** | `low` | All 7 core metrics disclosed. |

## Independent Reviewer Assessments

### VC Partner (`BULLISH`, confidence `0.86`)

VC Partner assessment (bullish, avg 83.2/100): disciplined capital efficiency, reconciled cohort unit economics, clear mid-market buyer ROI, and credible operator pedigree.

- **[LOW] Coherent unit economics, bottom-up sizing, and workflow lock-in** *(Market)*: Audited cohort metrics reconcile cleanly across ARPU, gross margin, churn, LTV/CAC, and 20-month cash runway with multi-ERP switching costs.
  > `[S5]` "1. **System-of-record workflow lock-in**: Once external auditors, controllers, and CFOs store historical reconciliation schedules, SOX-lite sign-off trails, and intercompany rules inside LedgerLoop, switching away mid-fiscal-year reintroduc"
  > `[S3]` "Customers compress their monthly close cycle from 12.4 business days down to 3.8 business days within 60 days of deployment, reclaiming over 110 controller hours per month."

### CFO (`BULLISH`, confidence `0.86`)

CFO assessment (bullish, avg 81.0/100): disciplined capital efficiency, reconciled cohort unit economics, clear mid-market buyer ROI, and credible operator pedigree.

- **[LOW] Coherent unit economics, bottom-up sizing, and workflow lock-in** *(Unit Economics)*: Audited cohort metrics reconcile cleanly across ARPU, gross margin, churn, LTV/CAC, and 20-month cash runway with multi-ERP switching costs.
  > `[S5]` "1. **System-of-record workflow lock-in**: Once external auditors, controllers, and CFOs store historical reconciliation schedules, SOX-lite sign-off trails, and intercompany rules inside LedgerLoop, switching away mid-fiscal-year reintroduc"
  > `[S3]` "Customers compress their monthly close cycle from 12.4 business days down to 3.8 business days within 60 days of deployment, reclaiming over 110 controller hours per month."

### Target Customer (`BULLISH`, confidence `0.86`)

Target Customer assessment (bullish, avg 82.0/100): disciplined capital efficiency, reconciled cohort unit economics, clear mid-market buyer ROI, and credible operator pedigree.

- **[LOW] Coherent unit economics, bottom-up sizing, and workflow lock-in** *(Value Proposition)*: Audited cohort metrics reconcile cleanly across ARPU, gross margin, churn, LTV/CAC, and 20-month cash runway with multi-ERP switching costs.
  > `[S5]` "1. **System-of-record workflow lock-in**: Once external auditors, controllers, and CFOs store historical reconciliation schedules, SOX-lite sign-off trails, and intercompany rules inside LedgerLoop, switching away mid-fiscal-year reintroduc"
  > `[S3]` "Customers compress their monthly close cycle from 12.4 business days down to 3.8 business days within 60 days of deployment, reclaiming over 110 controller hours per month."

## Consolidated 5×5 Risk Matrix

| ID | Pillar | Severity | Probability | Exposure | Risk | Mitigation |
|---|---|---:|---:|---:|---|---|
| `CUS-R1` | Moat & GTM | 3 | 3 | **9** (medium) | ERP API rate-limit changes or partner channel activation lag | Maintain certified multi-ERP partner agreements and 20-month buffer. |
| `VC-R1` | Moat & GTM | 3 | 3 | **9** (medium) | ERP API rate-limit changes or partner channel activation lag | Maintain certified multi-ERP partner agreements and 20-month buffer. |
| `CFO-R1` | Moat & GTM | 3 | 2 | **6** (medium) | ERP API rate-limit changes or partner channel activation lag | Maintain certified multi-ERP partner agreements and 20-month buffer. |
| `CFO-R2` | Unit Economics | 3 | 2 | **6** (medium) | Sales-cycle elongation during mid-market IT budget scrutiny | Leverage <6-week buyer ROI payback and upfront annual billing. |
| `CUS-R2` | Unit Economics | 3 | 2 | **6** (medium) | Sales-cycle elongation during mid-market IT budget scrutiny | Leverage <6-week buyer ROI payback and upfront annual billing. |
| `VC-R2` | Unit Economics | 3 | 2 | **6** (medium) | Sales-cycle elongation during mid-market IT budget scrutiny | Leverage <6-week buyer ROI payback and upfront annual billing. |

## Investment Committee Memorandum

Investment Committee Memorandum (saas_b2b_solid.md) — Deterministic Readiness Score: 82.7/100.

The company presents an institutional-grade investment case combining bottom-up market discipline, reconciled SaaS unit economics, strong net dollar retention, and clear founder-market fit, with manageable go-to-market scaling risks.

### Key Strengths
- Rigorous bottom-up market sizing anchored in verifiable ICP counts and ACV.
- Defensible system-of-record workflow lock-in and deep multi-ERP integration moat.
- Quantified customer ROI backed by active paid logos and strong net retention.
- Experienced second-time leadership team with direct financial-systems pedigree.

### Key Concerns
- Standard scale-up execution risks: maintaining partner CAC efficiency and API resilience while tripling AE headcount.

### Conditions Precedent
- Confirmatory diligence: audited trailing 12-month billing cohorts & SOC 2.
- Reference calls with 5+ multi-entity customers and 3 audit-firm partners.
- Quarterly board reporting covenants on partner CAC and ERP connector uptime.

### What Would Flip the Verdict?
- Current buffer above GO threshold (75): +7.7 pts with 0 critical issues.

## Top-10 IC Trap Questions

1. **[VC Partner] Walk us through your bottom-up ICP count and win-rate assumptions: how many net-new logos must each AE close quarterly to hit Year 2 ARR?**
   - *Why it matters*: Tests whether ARR growth scales linearly with sales capacity rather than top-down spreadsheet optimism.
   - *Preparation tip*: Bring historical AE ramp curves, quota attainment by cohort, and pipeline coverage ratios.
   - `[S4]` "- SOM: $48M — 8,000 target finance teams reachable over the next 48 months through our direct mid-market outbound motion and regional accounting-firm partner channel (5.0% of SAM)."
2. **[VC Partner] If an incumbent ERP or well-funded rival ships native automation in your wedge within 12 months, what switching cost prevents churn?**
   - *Why it matters*: Separates durable workflow/data lock-in from temporary UI lead.
   - *Preparation tip*: Quantify multi-system integration depth, historical audit logs stored, and gross churn by tenure.
   - `[S8]` "Our Go-To-Market motion aligns our `$6,000` annual subscription with a capital-efficient, high-velocity inside sales and partner distribution model (average sales cycle: **26 days** from discovery to paid close):"
3. **[VC Partner] Which single executive hire in the next 6 months represents the biggest execution bottleneck if delayed by two quarters?**
   - *Why it matters*: Exposes key-person dependencies and hiring realism against roadmap.
   - *Preparation tip*: Share role scorecards, active candidate pipeline, and contingency plan.
   - `[S10]` "- **CEO (Co-Founder)**: Former VP of Finance & Operations at a B2B SaaS company scaled across six international subsidiaries; licensed CPA with 11 years in corporate accounting and transaction advisory."
4. **[CFO] Reconcile your reported LTV, CAC payback, and monthly churn line-by-line from raw cohort billing exports without pro-forma lifts.**
   - *Why it matters*: Directly tests whether unit economics create or destroy cash on marginal customer acquisition.
   - *Preparation tip*: Provide trailing 12-month retention triangles and fully loaded S&M divided by new paid logos.
   - `[S12]` "- LTV/CAC: 4.5x"
5. **[CFO] Reconcile current cash divided by trailing 3-month net burn against stated runway, including working capital and credit-loss reserves.**
   - *Why it matters*: Exposes hidden burn acceleration, deferred-revenue reliance, or unprovisioned balance-sheet liabilities.
   - *Preparation tip*: Prepare a monthly cash bridge from GAAP EBITDA to net bank cash change over the past 6 months.
   - `[S11]` "| EBITDA ($M) | -$1.80 | -$2.03 | -$1.52 | +$0.50 |"
6. **[CFO] If net new ARR bookings miss plan by 30% over four quarters while CAC rises 25%, what exact month does cash hit your treasury floor?**
   - *Why it matters*: Tests downside survival and management's grasp of fixed vs. variable burn levers.
   - *Preparation tip*: Show a downside burn sensitivity table with explicit hiring-freeze triggers.
   - `[S11]` "| EBITDA ($M) | -$1.80 | -$2.03 | -$1.52 | +$0.50 |"
7. **[Target Customer] How long does real-world onboarding take from signature to daily production value on messy data, and what happens post-promo?**
   - *Why it matters*: Tests time-to-value friction and whether retention holds up without subsidies or heavy services.
   - *Preparation tip*: Show median days-to-go-live across your last 25 customers and month-6 vs month-12 usage retention.
   - `[S7]` "- Net revenue retention: 114% across cohorts older than 12 months, driven by customers adding newly formed subsidiaries and tier upgrades"
8. **[Target Customer] Why would a risk-averse buyer switch away from their current workflow today rather than waiting until next fiscal year?**
   - *Why it matters*: Distinguishes an urgent must-have budget line from a nice-to-have.
   - *Preparation tip*: Quantify hard dollar cost of inaction verified by customer references.
   - `[S8]` "Our Go-To-Market motion aligns our `$6,000` annual subscription with a capital-efficient, high-velocity inside sales and partner distribution model (average sales cycle: **26 days** from discovery to paid close):"

## Triggered Rules Audit Trail

| Rule ID | Impact | Description |
|---|---|---|
| `V-GO-THRESHOLD` | GO | Overall score 82.7/100 >= 75 with 0 critical issues. |
