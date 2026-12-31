# Remaining QA bugs (deferred work)

Master QA sheet: `Interview coach bug sheet.xlsx` (14 bugs).  
This note tracks what is still open and the deferred plan for Bug 9.

Last updated: 2026-12-16

---

## Status overview

| # | Area | Issue | Status |
|---|------|--------|--------|
| 1 | Profile | Future DOB accepted | **Fixed** |
| 2 | Upload | Corrupted PDF → raw EOF message | **Fixed** |
| 3 | Upload / Skills | Symbol-only skills accepted | **Fixed** |
| 4 | Analytics | Invalid Date + broken layout | **Fixed** |
| 5 | Profile | Success banner never dismisses | **Fixed** |
| 6 | Profile | Avatar blank after upload / replace / remove | **Fixed** |
| 7 | Interview / Evaluation | Empty interview still ~5/10 | **Fixed** (eval retries) |
| 8 | Upload / JD | Resume accepted as JD; coding slider on non-coding roles | **Fixed** (type-check + classifier harden) |
| 9 | Question generation | Intermittent 504 on new set (esp. 3rd) | **Open — deferred** (see below) |
| 10 | Payments / UPI | QR popup cannot be closed | **External (Dodo)** |
| 11 | Payments / UPI | Stuck In Progress; cannot switch method | **External (Dodo)** |
| 12 | Interview / Head tracking | Errors keep popping after disable | **Fixed** (2026-12-16) |
| 13 | Upload | Vague “Upload the file” error | **Confirm with QA** (may be covered by new reject copy) |
| 14 | Login | Resend verification sends no mail | **Open** |

**In-app remaining:** 9 (deferred), 14, and confirm 13.  
**Out of app:** 10, 11 (Dodo-hosted checkout).

---

## Bug 9 — Intermittent 504 on generate (esp. 3rd set)

### Symptom
Generating a new question set sometimes returns HTTP **504**, more often on the **3rd** regenerate for the same resume + JD.

### Likely cause
1. Our API maps pipeline `TimeoutError` → **504** (`_question_generation_error_status` in `backend/app.py`).
2. Timeout budget: `QUESTION_GEN_TIMEOUT_SECONDS` (local `.env` = 300). Frontend abort is also ~300s. Prod ALB may cut earlier (~60s) unless raised.
3. Regenerate sends up to **40** prior question texts as `exclude_question_texts` (`QuestionPage.jsx` / `UploadPage` flow).
4. Backend embeds that ban-list in the LLM prompt and may run **many refill rounds** (`QUESTION_BATCH_MAX_REFILL_ROUNDS`) to hit exact counts while avoiding repeats.
5. By set 3: larger prompts + harder uniqueness + more LLM calls → more wall-clock → timeout → 504.

Uniqueness and speed currently fight inside the **same** LLM call.

### Goal
Keep **different questions per set**, without stuffing a huge ban-list into every generation call.

### Suggested fix (do later)

**Preferred: generate light → check hard → refill small**

| Step | Action |
|------|--------|
| 1 | Generate with a **short** diversity hint (e.g. set number / different angles). Do **not** put 40 full prior questions in the main prompt. |
| 2 | After generation, compare against **prior sets in DB** for that `resume_id` + `jd_id` (exact + similarity; MiniLM/Jaccard already used elsewhere). |
| 3 | Drop only the **few** questions that collide (1–2 small LLM calls). |
| 4 | Optional soft guidance: include only the **last set** (~6–12 texts) in the prompt, not full history. |

**Quick win (smaller change):** Cap prompt exclude to the **last set only**; keep full history for post-filter only.

**Safety net (UX only):** Align proxy/ALB timeouts with 300s; return a clearer “timed out — retry” message instead of a raw gateway 504. Does not fix uniqueness by itself.

### Code touchpoints
- `frontend/src/pages/QuestionPage.jsx` — `exclude_question_texts` / `seenQuestionsRef`
- `backend/app.py` — `generate_questions`, `QUESTION_GEN_TIMEOUT_SECONDS`, `_question_generation_error_status`
- `backend/INTERVIEW/question_generation.py` — `_exclude_questions_block`, refill loops, `exclude_questions`

### How to confirm when it reproduces
Look for logs like:
- `Question generation pipeline timed out after …s`
- `… batch refill round …` shortly before failure
- `generate-questions excluding N prior question(s)` with large N

---

## Other open bugs (short notes)

### Bug 12 — Head tracking errors after disable
**Fixed:** `useHeadTracking` always clears error/socket on disable; alert gated on toggle; InterviewPage resets popups/warnings; no reconnect spam; dismissible error banner.

### Bug 13 — Vague upload error
Sheet was unclear. New inline reject copy (“doesn’t look like a resume/JD…”) may already cover it. Re-check with QA steps/screenshot before coding.

### Bug 14 — Resend verification sends no mail
Login/resend path and email delivery (provider, templates, env). Confirm Expected = “verification email arrives.”

### Bugs 10–11 — Dodo
UPI QR close and stuck “In Progress” live on **Dodo’s hosted checkout**, not our React modals. Mitigations: ask Dodo; optional faster intent expiry / cancel-retry on our payment-status page.
