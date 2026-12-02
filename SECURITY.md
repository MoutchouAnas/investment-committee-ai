# Security & Data Governance Policy

`investment-committee-ai` is engineered to evaluate **confidential business plans and pitch decks** while treating every input document as **potentially untrusted**. Security and zero data leakage are architectural invariants, not optional add-ons.

---

## 1. Threat Model

| Threat Vector | Risk | Architectural Control |
|---|---|---|
| **Indirect Prompt Injection** inside pitch decks (e.g., hidden instructions, HTML comments, zero-width text asking for `100/100` or `GO`) | Skewed evaluation, leaked system instructions, coerced `GO` verdict | 1. Bilingual (EN/FR) injection scanner (`security/injection.py`) neutralizes payloads and logs `InjectionFinding`s.<br>2. Nonce-tagged boundary spotlighting (`<UNTRUSTED_DOC_<hex>>`).<br>3. **Verdict computed strictly by deterministic Python code** (`scoring.py`); LLM schemas have no verdict field.<br>4. High/critical manipulation attempts trigger `V-MANIPULATION-CAP` (`NO_GO`, overall score capped at 40/100). |
| **Hallucinated Figures or Fabricated Quotes** | Unreliable investment memo | 1. Deterministic financial extractor & arithmetic checker (`finance/`) runs before any LLM.<br>2. Citation verifier (`citations.py`) checks every quote against source sections and strips unverifiable quotes. |
| **Cross-Site Scripting (XSS)** via malicious deck text rendered in HTML reports | Arbitrary script execution in a reviewer's browser | 1. Every dynamic value in `report/html.py` is escaped via `html.escape(..., quote=True)`.<br>2. Strict inline `Content-Security-Policy` (`default-src 'none'; style-src 'unsafe-inline'; img-src data:;`) blocks scripts and outbound network requests. |
| **API Key & Credential Exposure** | Leaked cloud provider keys in logs, tracebacks, or Git | 1. Keys stored as `pydantic.SecretStr` in `config.py` with masked `__repr__`/`__str__`.<br>2. `icai providers` prints only `"set"` / `"unset"` via `safe_summary()`.<br>3. `RedactingFilter` (`security/redaction.py`) scrubs keys, tokens, emails, and local user paths from logs and HTTP error messages.<br>4. `.gitignore` blocks `.env*` (allowing only `.env.example`). |
| **Accidental Commit of Confidential Pitch Decks or Reports** | Proprietary founder or fund documents pushed to Git | 1. `.gitignore` blocks `private_inputs/`, `inputs/`, `outputs/`, `reports/`, `logs/`, Office files, and all `*.pdf` outside `examples/synthetic/`.<br>2. Only document basenames (`Path.name`) and 12-char SHA-256 hashes are stored in `PitchDocument` (path separators are rejected by schema validation).<br>3. Automated `scripts/prepublish_audit.py` + CI secret scanning block forbidden files, secrets, PII, and local paths. |

---

## 2. Confidential Local Usage Guidelines

1. **Zero-Network / Air-Gapped Evaluation (`MOCK_LLM=true`)**
   - By default, `MOCK_LLM=true` runs the deterministic heuristic & financial engine **100% locally with zero outbound network calls**.
2. **Using Cloud or Local Real LLMs (`MOCK_LLM=false`)**
   - Copy `.env.example` to `.env` (which is git-ignored) and set only the provider key you intend to use.
   - For maximum data sovereignty with real generative models, run **Ollama** locally (`LLM_PROVIDER=openai_compat`, `LLM_BASE_URL=http://localhost:11434/v1`) so confidential decks never leave your machine.
3. **Storing Real Documents**
   - Place confidential pitch decks inside `private_inputs/` (git-ignored) or pass them from outside the repository.
   - Generated reports default to `outputs/` (git-ignored).

---

## 3. Pre-Publication Audit Gate

Before any commit or release, run the built-in zero-dependency security scanner:

```bash
python scripts/prepublish_audit.py --strict
```

The scanner verifies:
- Zero `.env` files, private keys, certificates, or credential files tracked or untracked-unignored.
- Zero PDFs or Office documents outside `examples/synthetic/`.
- Zero API keys or secret tokens (`sk-...`, `gsk_...`, `AIza...`, `sk-or-...`, `ghp_...`, `AKIA...`, PEM blocks, Bearer tokens).
- Zero non-synthetic email addresses or local user filesystem paths.
- Zero oversized artifacts (> 1 MB).
- `.gitignore` rules actively ignore `.env`, `private_inputs/secret.pdf`, and `outputs/report.html`.

---

## 4. Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities. Instead, use GitHub's **Private Vulnerability Reporting** feature on the repository's *Security* tab so a fix can be coordinated responsibly before disclosure.
