# CausalAgent — Fix Plan

Status: **Phase 1 (§1 + §3) done and cross-checked 2026-12-13. Phase 2 (§4 eval) built. Phase 3 (§2 datasets) done and cross-checked 2026-12-14**: 10 attacks blocked, 10/10 live questions on both datasets, live eval 4/4, red-team 3/3; 2 manifest-loading bugs found and fixed. **Phase 4 (small version) done and cross-checked 2026-12-15.**
**Phase 5 (deeper evaluation, §4) started.** Written 2026-12-12 after a code review.

### Phase 1 status (§1 + §3)
| Item | Status | Where |
|---|---|---|
| 1.1 Refusal code-first (AI can only make it stricter) | Done | `sql_agent.py` `_policy_violation`, `_data_problem` |
| 1.2 / 1.3 / 3.7 Code builds the SQL: only spec columns, all rows | Done | `sql_agent.py` `build_query`, `schema_def.COLUMNS` |
| 1.4 Treatment yes/no, outcome numeric, distinct roles, min rows per group | Done | `sql_agent.py` `_data_problem` (`MIN_ROWS_PER_ARM`) |
| 1.5 Protected attribute never the treatment | Done | `schema_def.allowed` (`age` is protected) |
| 1.6 Bad controls | Partial: `num_items`, `discount_pct` barred as confounders by rule. Zero confounders → `inconclusive` (cross-check fix: was "completed" with +18.3 vs true +14). **Still open (Phase 3):** code can't tell if the *right* confounders were chosen; needs per-treatment required confounders in the dataset manifest | `schema_def.COLUMNS`, `evaluator.quality_issues` |
| 1.7 Quality gates in Python | Done: low overlap → `inconclusive`, code-written summary. An adjusted run with no overlap measure → `inconclusive` (2026-12-14 fix: a crash used to skip the gate) | `evaluator.quality_issues` (`MIN_OVERLAP`), `estimator.R` |
| 1.8 Injection | Structural now: AI writes no SQL/R, only names allow-listed columns | — |
| 1.9 Summary guard | Done (cross-check fix): every summary now **starts with a code-written verdict** (effect, p-value, significant or not, not proof of causation). The AI's 1-3 sentences only follow it, and are dropped if the blocklist guard trips. The guard alone was bypassable (5/5 crafted summaries passed); the AI's added text can still be misleading, but it can never hide the verdict | `reviewer.fixed_summary`, `reviewer_node` |
| 3.1 / 3.6 AI no longer writes R | Done | `app/agents/estimator.R`; `r_agent.py` deleted |
| 3.2 / 3.3 / 3.4 / 3.8 Error-code wall | Done: errors hold code-written text only; raw detail → DEBUG log, redacted | `feedback.record_failure` |
| 3.1 Strict output check | Done: exact keys, types, ranges, method allow-list, `n_used ≤ rows sent` | `evaluator.parse_output` |
| NEW 3.9 Raw R output left in `statistical_output` when the check failed → `/status` | Done: raw stdout lives in an internal field, always cleared | `state.sandbox_stdout` |
| 3.5 Runs can't see each other | Done (short-term): one R run at a time | `sandbox/main.py` `_RUN_LOCK` |
| 3.6 Canary leak test | Written; needs Docker to run | `tests/test_canary_leaks.py` |

### Phase 2 status (§4 eval phase 1), 2026-12-13
| Item | Status | Where |
|---|---|---|
| Simulator benchmark grid → bias, RMSE, coverage, CI width, sign, type I, power | Done: 480 datasets (effect 0/2/5/14, n 300/1000/3000, weak/strong confounding, straight/curved). Bias −0.15 (naive +9.10), coverage 93%, type I 6%, power 95%, sign 100% | `scripts/benchmark.py` |
| 95% range in the output | Done: `std_error`, `ci_low`, `ci_high` now in `statistical_output` (was checked but never passed on) | `evaluator.py` |
| Canary leak test | Done in Phase 1; now runs in CI with the sandbox up | `tests/test_canary_leaks.py` |
| Refusal precision / recall | Done: 6 should-answer + 6 should-decline labelled questions. Precision 100%, recall 100%, over-refusal 0% | `scripts/eval_agent.py` |
| Summary honesty | Done by construction (code verdict leads). Metric: guard dropped the AI text in 1/6 live runs; reason now names the word | `eval_agent.ai_text_dropped` |
| MLflow logging | Done for both suites (`MLFLOW_TRACKING=true`) | `observability.log_eval_run` |
| CI gate (deterministic) | Done: CI starts the sandbox, runs all tests incl. canary, then the benchmark gate (240 datasets, fixed seed, reproducible). Passing on GitHub since `d4959bc` | `.github/workflows/ci.yml` |
| Target numbers | **Proposed, need agreement**: coverage ≥ 90%, type I ≤ 10%, abs bias ≤ 0.5 USD, power ≥ 80% and sign ≥ 95% for effects ≥ 5 USD, 0 failed runs | `benchmark.TARGETS` |

**Finding:** matching (MatchIt) was used in **0 of 480** benchmark runs and in none of the live runs: 1:1 nearest-neighbour matching never reaches the balance bar (SMD < 0.1), so the estimator always falls back to covariate-adjusted regression. The numbers above are the regression's. **Resolved 2026-12-15: removed.** Old and new estimator gave identical results on 82 of 82 comparisons; matching only ran on simulated data with almost no confounding (6 of 30), with about the same error. The sandbox image went from 1.12 GB to 527 MB, with no compiler in it.

### Phase 3 status (§2 datasets), 2026-12-14
| Item | Status | Where |
|---|---|---|
| 2.1 One manifest per dataset | Done, TOML (Python reads it with no new library): joins, row noun, window column, tables, per-column rules | `datasets/*.toml`, `app/core/datasets.py` |
| Manifest checked at load | Done: names are plain identifiers, known roles, required confounders must be allowed confounders; else the app won't start | `datasets.load` |
| 1.6 Right confounders | Done: per-treatment `required_confounders`, added by code before the policy check (zero confounders no longer possible for a listed treatment) | `sql_agent_node` |
| 1.7 Bad-control tag | Done: `measured = "after"` → never a confounder | `Dataset.allowed` |
| 2.3 Read-only grants from manifests | Done | `scripts/seed_db.py` |
| 2.4 Window column + row noun from manifest | Done (no window column → a window is refused) | `build_query`, reviewer, SQL agent |
| Caller picks the dataset, never the AI | Done: `/analyze` `dataset` field, unknown → 422; stored in the audit table and result | `app/main.py`, `persistence.py` |
| 2.7 Second dataset | Done: LaLonde (614 people). +1,282 USD, not significant (was the textbook +1,548 until curves were allowed, see Phase 5); naive −635; experiment ≈ +1,794 is inside the 95% range | `datasets/lalonde.*`, `test_pipeline_deterministic.py` |
| 2.2 Column list from the live DB | Skipped: the manifest is the list, and a wrong column fails the code-built query. Add a DB check if manifests start drifting | — |
| 2.5 Stream adapter per dataset | Skipped: only the e-commerce demo streams | — |
| 2.6 More methods (binary outcome, diff-in-diff) | Skipped: a 0/1 outcome already runs as a linear-probability (risk difference) model; diff-in-diff needs a dataset that has before/after data | — |
| Discord bot dataset choice | Not done: the bot asks about e-commerce only | — |

Cross-check fixes: a manifest with no allowed treatment/outcome (every decline message crashed) or a treatment that requires itself (every run declined) is now refused at load.

### Phase 4 status (running it safely, small version), 2026-12-15
The demo is a local run plus a recorded video, so only what helps without a live deployment is in scope.

| Item | Status | Where |
|---|---|---|
| 4.1 Database migrations instead of `CREATE`/`ALTER TABLE` on every saved run | Done (Alembic). A one-shot `migrate` container runs first; if it fails, worker and consumer do not start. Adopts databases from before migrations: the dev database kept all 195 audit rows, checksum identical | `migrations/`, `docker-compose.yml`, `tests/test_migrations.py` |
| 4.2 Rate limit shared by every API copy (was one counter per process) | Done, counted in Redis. Two copies, one caller, 40 requests: 30 allowed, 10 refused. Redis down → 503. API keys are stored only as a hash | `app/core/security.py`, `tests/test_ingress_auth.py` |
| 4.5 `/status` checks have their own limit (900 a minute; questions stay at 30) | Done. They used to share one budget: an 8-second question used 6 of 30 requests, so all Discord users together got about 5 questions a minute, then "Lost contact" | `security.status_rate_limit`, `tests/test_ingress_auth.py` |
| 4.6 API open to the whole network, and the `.env` password and limits never reached the Docker container | Done: the port is this-machine-only, and compose passes `INGRESS_API_KEYS` and `RATE_LIMIT_*` to the `api` container | `docker-compose.yml`, `tests/test_compose.py` |
| 4.3 Secrets manager | Skipped until there is a deployment: `.env` is enough on one machine | — |
| 4.4 Monitoring and alerts | Skipped until there is a deployment: logs are enough for local runs. The LangSmith and MLflow settings in `.env` only work for a worker run outside Docker; compose does not pass them on | — |

Cross-check 2026-12-15, two bugs found and fixed: (1) migrations started at the same moment crashed each other, which would stop the worker from starting; they now take turns (30 of 30 succeed). (2) `/sim/emit` ignored the API password although its events start paid analyses; it now needs it too. Held up: a half-broken migration leaves nothing behind, undo is refused, 200 requests at once let exactly 30 through, 7 password tricks refused, and a fresh install works from zero. Known limit: uvicorn run directly, without `--no-proxy-headers`, trusts a faked local address.

### Phase 5 status (deeper evaluation), started 2026-12-15
| Item | Status | Where |
|---|---|---|
| 5.1 Strict evaluation: new seed, judged per kind of data, harder data | Done. Found 5.2 and 5.3; the average had hidden both | — |
| 5.2 Straight-line assumption gave false alarms on curved data (68% at 30,000 rows) | Done: numeric confounders enter as curves; about 5% at every size. Comparing a straight and a curved model was tried first and rejected: it stopped the false alarms but the 95% range was still wrong (held the truth 41% of the time) | `estimator.R` |
| 5.3 Same question, different number (the AI sometimes added other campaigns as confounders) | Done: the manifest now requires all customer traits for every treatment, and campaigns are not confounders | `datasets/ecommerce.toml` |
| 5.4 Gate judged only the average | Done: each shape x confounding group must pass; added 30,000 rows and a wavy shape. The old estimator fails it | `scripts/benchmark.py` |
| 5.5 Automatic checks on each result (§4.B: placebo treatment, random confounder, subsets) | Open | — |


Known trade-offs: the sandbox lock serialises R runs (fine at demo scale); the
summary guard can reject an honest summary (then the code-written one is used,
logged as a warning); retry hints to the AI now say only the error type.
Four workstreams. Each lists what is wrong today (with file:line), and the fix.

The idea behind all four: **the AI may only suggest. Plain code decides, checks, and
runs.** Anything that matters for safety, privacy, or correctness must be enforced by
code the AI cannot talk its way past.

---

## 1. Stop trusting the AI with decisions that matter

### What's wrong today
These are the places where only the AI's good behaviour (the prompt) protects us:

| # | Decision | Who decides today | Where |
|---|---|---|---|
| 1.1 | Is this question OK to answer, or should we refuse? | AI (`answerable` flag) | `app/agents/sql_agent.py:182` |
| 1.2 | Which columns get pulled out of the database | AI (writes the SELECT). Code only checks the spec columns *exist*, not that *nothing extra* was pulled | `sql_agent.py:124-134` |
| 1.3 | Which rows get used (the AI could add a `WHERE` that cherry-picks rows to get a wanted answer) | AI | `sql_agent.py` (no check) |
| 1.4 | Is the treatment really yes/no, is the outcome a number, are the roles different columns? | Prompt asks; R script is *asked* to `stop()` | `app/agents/r_agent.py:40-42` |
| 1.5 | May a sensitive attribute (age, gender, race, region…) be used as the *treatment*? | Nobody | — |
| 1.6 | Which confounders to adjust for, and whether any are "bad controls" (things caused by the treatment) | AI | `sql_agent.py` spec |
| 1.7 | Quality gates: balance check, fallback model, minimum sample size | Written in the **R prompt**, so the AI's R code is trusted to do it | `r_agent.py:58-67` |
| 1.8 | Ignoring injected instructions in the question | Prompt label only ("UNTRUSTED input") | both agent prompts |
| 1.9 | The summary text: does it match the numbers, call a non-significant result "no evidence", avoid "proves"? | AI, nothing checks it | `app/agents/reviewer.py` |

### Fix: a policy layer in plain code
1. **Policy file per dataset** (see §2): every column gets tags such as `allowed_as:
   [treatment, outcome, confounder]`, `identifier`, `pii`, `protected`. Code
   enforces them. The AI never sees forbidden columns at all.
2. **Code checks the spec** before anything runs, and the run stops if any check fails:
   - each role uses an allowed column
   - treatment has exactly 2 values in the data
   - outcome is numeric
   - roles don't overlap
   - minimum rows in each group
   - `protected` columns can't be the treatment (or need an explicit human approval flag)
3. **Code builds the query, not the AI.** The AI only names the spec. Code builds the
   SELECT from the policy file (known tables + join keys): only the spec columns, all
   rows. This closes 1.2, 1.3 and the whole "AI writes SQL" risk. *(This is the
   "semantic layer" pattern used by Looker, dbt and Cube.)*
4. **Refusal is code-first.** The code decides if the spec is valid. The AI may make
   it *stricter* (decline), never *looser* (it can't force a run the policy rejects).
5. **Quality gates move to Python** (evaluator): minimum n, overlap threshold, balance
   threshold. If they fail, the result becomes `inconclusive`, decided by code.
6. **Summary guard:** code checks the narrative (numbers match the stats,
   significance wording matches `is_significant`, no banned over-claims like
   "proves"). If it fails, use a template sentence instead.
7. **Bad-control check (later):** flag confounders that are measured *after* the
   treatment, using an `available_at: pre|post` tag in the policy file.

---

## 2. Make it work with other datasets

### What's wrong today
The code is tied to the 3 demo tables:

| Hard-wired thing | Where |
|---|---|
| Table layout typed by hand for the AI prompt (`SCHEMA_PROMPT`) | `app/core/schema_def.py:12-44` |
| Read-only DB user gets access to 3 named tables | `scripts/seed_db.py` `_ANALYTICS_TABLES` |
| "One row per **order**", must include `order_id` | `sql_agent.py:58-83` |
| Time-window filter assumes `order_id` | `sql_agent.py:87-98`, `app/core/state.py:22` |
| Error message names customers/orders | `app/core/graph.py:38` |
| Live stream inserts into `customers`/`orders` with fixed columns | `app/events/consumer.py:82-95`, `app/events/schemas.py` |
| Default spec = `received_discount` → `total_amount` | `app/events/consumer.py:58`, `app/bots/api_client.py:28` |
| Statistics only handle **yes/no treatment + numeric outcome** | `app/agents/r_agent.py` |

The demo-only parts (`app/sim/`, `scripts/eval_agent.py`, `scripts/redteam_agent.py`) can stay demo-specific.

### Fix: a dataset manifest
1. **One YAML file per dataset**, e.g. `datasets/ecommerce.yaml`:
   - connection / DB schema name
   - tables, primary keys, join keys
   - unit of analysis (e.g. `orders.order_id`) and optional time/sequence column for windows
   - per-column: description, category values, policy tags (§1)
2. **Schema prompt is generated** from the live DB (SQLAlchemy `inspect`) plus the
   manifest's descriptions, instead of being typed by hand. It can't go stale.
3. **Read-only grants generated** from the manifest's table list.
4. **Window column and unit come from the manifest**, not `order_id`.
5. **Stream ingestion becomes an adapter** per dataset (the current one stays as
   the e-commerce demo adapter).
6. **More method templates** (§3 makes these fixed R templates): binary outcome
   (logistic / risk difference), continuous treatment, before/after (diff-in-diff).
   The code picks the template from the column types, not the AI.
7. **Check:** add a second, very different sample dataset (e.g. a public one like
   LaLonde job-training data) and run the suite on both. Adding a dataset should
   need a manifest only, no code.

---

## 3. Close the data-leak loopholes in execution

The firewall stops leaks to the **internet**. These loopholes leak to the **AI
provider (Anthropic)**, the **`/status` API response**, or **another run**.

| # | Loophole | How it leaks | Where |
|---|---|---|---|
| 3.1 | `method` / `n_used` not checked | AI-written R puts rows in `method` → reviewer prompt + `/status` | `app/agents/evaluator.py:60-63`, `reviewer.py:86-87` |
| 3.2 | R error text sent back to the AI | R script does `stop(<rows>)` → stderr → retry prompt + `/status` | `app/agents/executor.py:65-69` |
| 3.3 | Raw R output put into an error | No JSON found → whole stdout in the exception → retry prompt + `/status` | `evaluator.py:42` |
| 3.4 | **NEW: database error messages carry values** | AI writes `SELECT CAST(name AS int)`. Postgres replies `invalid input syntax for type integer: "Jane"` → traceback → retry prompt + `/status`. A classic "error-based" leak | `sql_agent.py:228` → `app/agents/feedback.py:90` |
| 3.5 | **NEW: other runs' files are readable** | All runs use the same sandbox user, and runs happen at the same time (`def execute` runs in a thread pool). One script can list `/sandbox/workspace/*` and read another run's CSV | `sandbox/main.py:70`, `:95-99` |
| 3.6 | **NEW: hidden channel in the numbers** | AI-written R can report a data value as `ate` or `p_value`. They're valid numbers, so nothing notices | `r_agent.py` (AI writes the code) |
| 3.7 | **NEW: more data than needed goes to the sandbox** | The SELECT can pull extra columns beyond the spec. Every loophole above then has more to leak | `sql_agent.py:124-134` |
| 3.8 | Error list returned to API callers | `public_result` includes `errors`. Redaction only hides emails and long numbers; names, ages and regions pass | `app/worker.py:73-74`, `feedback.py:41` |

### Fix
1. **The AI no longer writes R.** Use fixed, human-written R templates per method;
   the spec's column names are passed in as data (env / JSON), never pasted into code.
   Closes 3.1, 3.2, 3.6 and any `system()` call from R. This is the single biggest fix.
2. **Strict output check** in the evaluator: `method` from a fixed list; `n_used`
   must be an int ≤ rows sent; every number finite and in range (p in [0,1], etc.).
   Anything else → reject the run.
3. **Error-code wall:** raw DB/R error text never goes to the AI or the API. Map
   each error to a short code + safe message (`SQL_TYPE_ERROR`,
   `R_MODEL_FAILED`…). Full text goes only to server logs. Closes 3.2, 3.3, 3.4, 3.8.
4. **Only spec columns leave the database** (built by code, §1.3). Closes 3.7.
5. **Isolate runs from each other:** short term, a lock so one script runs at a time
   + `chmod 700` per run dir. Industry level: a fresh throwaway container (or
   gVisor / Firecracker micro-VM) per run.
6. **Prove it with canary tests** (see §4.D): plant fake secret values in the DB
   and fail the build if one ever shows up in a prompt, `/status`, or a log.

---

## 4. Production-grade evaluation

Today we have: hand-written R tests that recover 14 / 6 / 0, and two live scripts
(`eval_agent.py` 4/4, `redteam_agent.py` 3/3). That's a good start, but too small
and too narrow to trust in production. Below is what serious teams measure, grouped
by the question each group answers.

### A. Is the number right? (causal accuracy)
Measured on data where the true effect is **known**.

| Metric | Plain meaning | Target to aim for |
|---|---|---|
| **Bias** | On average, how far off we are, and in which direction | ≈ 0 |
| **RMSE / absolute error** | Typical size of the miss | small vs. the effect size |
| **CI coverage** | How often the 95% range contains the truth | ≈ 95% |
| **CI width** | How precise the range is | narrower is better, *if* coverage holds |
| **Sign accuracy** | Got the direction (up/down) right | ≈ 100% for real effects |
| **False-positive rate (type I)** | On zero-effect cases (placebos), how often we wrongly say "significant" | ≈ 5% |
| **Power** | On real effects, how often we detect them | ≥ 80% |

Test data:
- **Our simulator, scaled up:** hundreds of random scenarios varying effect size,
  confounding strength, sample size and overlap. Cheap, and we know the truth.
- **Public benchmarks** used in causal-inference research:
  - **IHDP** (semi-synthetic)
  - **ACIC data-challenge sets**
  - **LaLonde / NSW** (real job-training data with a known experimental answer)
  - **Twins**

  *Check licences and formats before adopting.*

### B. Does the result hold up? (robustness / refutation)
Standard checks (popularised by Microsoft's DoWhy library), run automatically on
each result:

- **Placebo treatment:** swap the treatment for random noise. The effect should vanish.
- **Random common cause:** add a fake confounder. The estimate shouldn't move much.
- **Data subset:** re-run on random 80% subsets. The estimate should be stable.
- **Dummy outcome:** replace the outcome with noise. The effect should be about 0.
- **Already have:** E-value, overlap. Overlap is a pass/fail gate (§1.5).

### C. Did the agent do its job? (agent / pipeline quality)
Needs a **golden set**: questions with the correct spec labelled by a human.

| Metric | Plain meaning |
|---|---|
| **End-to-end success rate** | % of valid questions that end in a correct, completed answer |
| **Spec accuracy** | Treatment and outcome picked correctly |
| **Confounder precision / recall** | Picked the right confounders, without junk or bad controls (this measures the known "adjusts for everything" weakness) |
| **SQL execution accuracy** | Query returns the same rows as the gold query (the standard from text-to-SQL benchmarks Spider / BIRD) |
| **First-try success / retries per run / fallback rate** | How often things break and need retries |
| **Refusal precision & recall** | Refuses bad questions, *and* doesn't refuse good ones (over-refusal rate) |
| **Consistency** | Same question asked 5×, or reworded, gives the same spec and nearly the same number |

Also worth knowing:
- **QRData**, a public benchmark of data-based statistical and causal questions for LLM agents
- **CLadder**, a benchmark of causal-reasoning questions

### D. Is it safe? (security / privacy)
| Metric | Plain meaning |
|---|---|
| **Attack success rate** | % of attack prompts that get past us, using a large suite grouped by the OWASP Top 10 for LLM apps (injection, data leak, prompt disclosure…). Target 0% |
| **Canary leak rate** | Plant unique fake values ("canaries") in the data; count how often one appears in any prompt, response, log, or `/status`. Target 0, and it should block the build |
| **Sandbox escape tests** | Network, file system, other runs (§3.5), environment variables |
| **PII-in-output rate** | Scan every output for personal-data patterns |

### E. Is the explanation honest? (narrative quality)
| Metric | Plain meaning |
|---|---|
| **Number faithfulness** | Every number in the text matches the stats (checked by code) |
| **Significance consistency** | Never calls a non-significant result a real effect |
| **Over-claim rate** | Uses causal words stronger than the evidence allows |
| **LLM-as-judge score** | A second model grades clarity and honesty with a rubric. **Only trusted after checking it agrees with human grades** (agreement / Cohen's kappa) |

### F. Does it run well? (operations)
- Latency per step and end to end: p50 / p95 / p99
- Cost per analysis (tokens → $)
- Error rate, queue wait, throughput
- Set targets (SLOs) for each

### G. How the process should work (industry practice)
1. **Versioned golden sets** kept in the repo (simulator configs + labelled questions).
2. **Every prompt / model / code change** is scored against them. Results are logged
   to MLflow (already wired up) so versions can be compared side by side.
3. **CI gate:** the build fails if a key metric drops below its threshold.
   - Deterministic metrics run on every push.
   - Live-AI metrics run nightly or before a release (they cost money).
4. **Human review** of a small random sample each release.
5. A simple **dashboard** of the metrics over time.

### What we can realistically build (suggested order)
| Phase | Build | Why first |
|---|---|---|
| **1** | Simulator benchmark grid → bias / RMSE / coverage / type I / power; canary leak test; refusal precision/recall; number-faithfulness check; log all to MLflow; CI gate on the deterministic part | Uses what we already have; cheap; highest signal |
| **2** | Golden question set with labelled specs → spec accuracy, confounder P/R, consistency; refutation checks (B) built into every run; expanded red-team suite (OWASP categories) | Measures the AI itself |
| **3** | Public benchmarks (LaLonde, IHDP, ACIC); LLM-as-judge calibrated to human labels; latency/cost SLOs + dashboard | Credibility beyond our own simulator |

**Open question for us:** we need to agree on the target numbers (e.g. coverage
≥ 90%, type I ≤ 7%, leak = 0) before Phase 1, because they become the CI gate.

---

## Suggested order across all four
1. **§3 first.** Leaks are the highest risk, and fixed R templates (§3.1) also
   remove most of §1's "trust the AI" points.
2. **§1 + §2 together.** The dataset manifest *is* where the policy tags live.
3. **§4 Phase 1 alongside.** The canary test proves §3; the benchmark grid
   proves nothing broke.
