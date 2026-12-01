"""Direct question generation: raw resume + JD -> plan and questions -> review pass.

Replaces the dossier -> per-type prompts path for core mode. The writer sees the candidate's
full resume text and the JD, plans coverage first, then a second call reviews and fixes the set.
"""
from __future__ import annotations

import json

from INTERVIEW import question_dedup as qd
from INTERVIEW.generation_utils import (
    _parse_llm_json_object,
    extract_json_array,
    try_ollama_chat,
)

DIRECT_QUESTION_MAX_TOKENS = 4096
DIRECT_QUESTION_TEMPERATURE = 0.4
DIRECT_REGEN_TEMPERATURE = 0.8
DIRECT_REVIEW_TEMPERATURE = 0.2
DIRECT_MAX_ATTEMPTS = 3
# Optional speed knobs (env). With nothing set, behavior is unchanged from before.
# QUESTION_REVIEW_PASS=off skips the second call entirely.


def _env(name, default=""):
    from common.runtime_config import optional_env

    return (optional_env(name, default) or default).strip().lower()


def write_effort():
    """None = use the provider default (same as before); set QUESTION_WRITE_REASONING to override."""
    return _env("QUESTION_WRITE_REASONING") or None


def review_effort():
    return _env("QUESTION_REVIEW_REASONING") or None


def review_enabled() -> bool:
    return _env("QUESTION_REVIEW_PASS", "on") not in ("off", "false", "0", "no")
RESUME_CHARS_MAX = 14000
JD_CHARS_MAX = 7000

_WEIGHTS = {"beginner": 1, "medium": 3, "hard": 5}
_LEVELS = ("beginner", "medium", "hard")


def _clip(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit]


def _style_rules() -> str:
    return """QUESTION RULES
- Write the way a good interviewer speaks: natural, grammatical English a person could read aloud.
- Fit the role's field. Ask what a hiring manager for THIS job title would ask, using the vocabulary of that
  field (engineering, analytics, sales, marketing, finance, operations, design, ...). Do not bring in
  tools, methods or examples from another field.
- One subject per question: its parts must all concern the same topic, never two unrelated tools or methods.
- Every question has a checkable answer: a named feature, setting, method, framework, metric, formula,
  technique, trade-off or diagnostic step that a strong candidate in this field would state.
  Never ask only "what drove your decision".
- Shape by difficulty:
  beginner: a DIRECT question on a skill, tool or method named in the resume or JD, the way an interviewer
    checks fundamentals when they see it listed. Examples of the shape (other fields differ):
    engineering "Explain REST and the difference between PUT and PATCH"; analytics "What is the difference
    between an inner and a left join, and when does each change a total?"; sales "How do you qualify a lead
    with BANT, and what does each letter tell you?". 15-40 words, no invented scenario, and it must ask for
    understanding (how it works, the difference, when to use which), not a one-keyword lookup. A question
    about the candidate's own project is never beginner; label it medium or hard.
  medium: mix direct "explain how X works / how would you structure X" questions with short scenarios or
    "walk me through how you would..." questions, 30-60 words, with at most one connected follow-up part
    and no checklist of five dimensions.
  hard: starts from a concrete situation with real constraints (scale, failure, budget, deadline, conflicting
    requirements) and asks for a design, diagnosis, plan or trade-off, at most 60 words and 2-3 linked parts,
    whose answer needs several linked decisions. Not a single-fact answer, not a "how do A, B and C support
    D" knowledge question, and not a list of four or five deliverables.
- Wording: each sentence needs a sensible subject and verb. Do not write "let/allow <someone's question or
  thing> retrieve/do ..." (write "help retrieve ... for <someone's question>"). Keep modifiers next to what they
  modify, say "a query that contains both X and Y" rather than "a query containing X plus Y", and split a
  long setup into two short sentences instead of one run-on.
- Anchor at least a third of all questions in the candidate's own work: name their real project or employer in a
  short clause ("In your work at <employer>, ..." or "On the <project>, ...") and ask a substantive question
  about it. Mention the project at most once per question, never as a possessive or modifier. Never invent
  incidents, failures, numbers or outcomes in their past work: use only facts stated in the resume; invented
  numbers are fine only in hypothetical scenarios. Never ask the candidate to choose, pick or name a project
  or past work ("Choose a project you worked on and name it"): either name it yourself from the resume, or,
  if the resume names no project for that topic, ask the question about the topic directly.
- Stay inside the job title's own discipline. A skill the candidate lacks may appear in at most one
  hard question, phrased as "how would you approach", never as something they already did.
- If the JD asks for practice-level skills (for example process design, quality standards, stakeholder
  management, leading a team), one or two questions may cover them; otherwise stay on the role's core skills.
- Vary the shape across the set: at most half the questions may be scenarios; at least a third should be
  direct questions about a named skill, tool or method. If a core skill of this role appears in the resume or
  JD, ask about it directly at least once instead of only through scenarios.
- No one-word definitions, no repeated openers, no two questions on the same concept.
  At most one in three questions may start with "Which ... would you ..., and why?"."""


_DEFAULT_MIX = """Spread them roughly in thirds across (a) the candidate's own work, naming the project and asking a
   substantive question about it, (b) a core topic from their work, asked about the topic itself, and
   (c) JD requirements or tools not covered by (a) or (b)."""


def mix_instruction(mode, total, resume_pct=50, jd_pct=50, blend_pct_resume=50, blend_pct_jd=50):
    """Source-mix guidance for the writer. core keeps the default thirds."""
    total = max(0, int(total or 0))
    if mode == "blend":
        rn = round(total * (blend_pct_resume or 0) / 100)
        return (
            f"Blend the resume and the JD inside each question wherever possible. Of the {total} questions, "
            f"about {rn} should lean on the candidate's own work or topics while tying to a JD requirement, and "
            f"about {total - rn} should lead with a JD requirement while connecting it to something in their "
            f"background (a {blend_pct_resume}% resume / {blend_pct_jd}% JD weighting)."
        )
    if mode == "split":
        rn = round(total * (resume_pct or 0) / 100)
        return (
            f"Split by source. Exactly {rn} questions come ONLY from the candidate's resume (their own work or a "
            f"core topic in it; source work or topic) and exactly {total - rn} come ONLY from JD requirements "
            f"(source jd). JD-only questions must not mention the candidate's projects or employers."
        )
    if mode == "hybrid":
        blend_n = round(total * 0.4)
        rest = total - blend_n
        rn = round(rest * (resume_pct or 0) / 100)
        return (
            f"Use three buckets. {rn} questions come ONLY from the candidate's resume (source work or topic), "
            f"{rest - rn} come ONLY from JD requirements (source jd, no mention of their projects), and "
            f"{blend_n} blend both: they lean on the candidate's work and tie it to a JD requirement."
        )
    return _DEFAULT_MIX


_REGEN_ANGLES = (
    "debugging and troubleshooting",
    "measurement, metrics and validation",
    "design trade-offs and alternatives",
    "performance and scale",
    "testing and quality",
    "data handling and edge cases",
    "collaboration, ownership and stakeholders",
    "rollout, operations and maintenance",
    "security, risk and compliance",
    "less prominent resume projects, employers or skills",
)


def _regen_angles(exclude, k=3):
    """Pick a few fresh angles; random so repeated regenerations do not converge."""
    import random

    return random.sample(_REGEN_ANGLES, k=min(k, len(_REGEN_ANGLES)))


def _build_plan_prompt(job_title, resume_text, job_description, counts, exclude, mix=None):
    total = sum(counts.values())
    mix = mix or _DEFAULT_MIX
    exclude_block = ""
    if exclude:
        listed = "\n".join(f"- {q}" for q in exclude[:40])
        angles = "; ".join(_regen_angles(exclude))
        exclude_block = (
            "\nREGENERATION: the candidate rejected the questions below and wants a clearly different set.\n"
            "ALREADY ASKED (hard ban: no repeats, no rewording, and no question that tests the same concept,\n"
            "feature or failure mode as any item):\n"
            f"{listed}\n"
            "How to make the new set different:\n"
            "- Keep the baseline skills, but ask about a DIFFERENT aspect of each than the items above did\n"
            "  (a different feature, method, edge case or trade-off), not the same fundamentals again.\n"
            "- Cover other projects, employers and JD requirements than the ones the items above dwell on;\n"
            "  use at most one question on a project that already appears above, with a different probe.\n"
            "- Do not reuse the openers or question shapes of the items above.\n"
            f"- Lean on these fresh angles where they fit the role: {angles}.\n"
        )
    return f"""You are a senior interviewer preparing a live interview for the role: {job_title}.

CANDIDATE RESUME
{_clip(resume_text, RESUME_CHARS_MAX)}

JOB DESCRIPTION
{_clip(job_description, JD_CHARS_MAX)}
{exclude_block}
TASK
1. In "plan", first name the 3-4 BASELINE skills most prominent across the resume and JD: the core skills,
   tools or methods of this role that any interviewer in this field would check first (for an engineer
   that may be the main language and framework; for an analyst the main BI tool and SQL; for a salesperson the
   sales method and CRM; use whatever fits this role). Then list the candidate's main topics (concepts,
   features, methods or techniques their work involves, named as topics, not as projects) and the JD's
   requirements, mandatory ones first.
   Make sure each mandatory JD skill gets at least one question where the count allows; with a long JD,
   cover the mandatory skills before nice-to-haves and never spend two questions on one minor tool.
2. Write exactly {total} questions: {counts['beginner']} beginner, {counts['medium']} medium, {counts['hard']} hard.
   {mix} Give every question a distinct "topic"; never repeat one.
   Difficulty is depth: beginner is a direct fundamentals question on a named skill, medium is a direct
   how-it-works question or a scenario or walkthrough, hard is a multi-constraint design, diagnosis or
   trade-off. At least half of the beginner questions must be fundamentals on the BASELINE skills of this
   role, before spending questions on advanced or niche topics.

{_style_rules()}

Return ONLY JSON:
{{"plan": {{"baseline_skills": ["..."], "candidate_topics": ["..."], "jd_requirements": ["..."]}},
  "questions": [{{"question": "...", "difficulty": "beginner|medium|hard", "source": "work|topic|jd", "topic": "..."}}]}}"""


def _build_review_prompt(job_title, resume_text, job_description, questions, counts, mix=None, exclude=None):
    listed = json.dumps(questions, indent=1)
    exclude_rule = ""
    if exclude:
        banned = "\n".join(f"- {q}" for q in exclude[:40])
        exclude_rule = (
            "\nPREVIOUSLY REJECTED QUESTIONS (the new set must not repeat or reword them, or test the same\n"
            "concept). When you rewrite a question for baseline coverage, shape or JD coverage, choose a\n"
            "different aspect than these:\n"
            f"{banned}\n"
        )
    if mix:
        anchoring = f"Keep this source mix intact: {mix}"
    else:
        anchoring = (
            "Also make sure about a third of the questions name the candidate's own project or employer; if "
            "fewer do, rewrite some questions to anchor in their real work from the resume."
        )
    return f"""You are reviewing interview questions for the role: {job_title}.

CANDIDATE RESUME
{_clip(resume_text, RESUME_CHARS_MAX)}

JOB DESCRIPTION
{_clip(job_description, JD_CHARS_MAX)}

DRAFT QUESTIONS
{listed}
{exclude_rule}
Check each question and rewrite only the ones that fail. A question fails if it:
- is technically wrong or has a false premise,
- invents a past incident, number or outcome in the candidate's work, or claims they used a skill their resume lacks,
- has awkward or ungrammatical wording, a repeated word or opener, or a fragment,
- joins two unrelated topics in one question; split it so each question tests one subject,
- brings in a tool, method or example from a different field than this role's,
- is a one-keyword lookup at beginner level, or an invented scenario where a direct fundamentals question
  on the named skill was wanted, or a single-fact answer at hard level,
- is a checklist of many dimensions, or is padded without concrete detail,
- has a difficulty label that does not match its depth (rewrite it to fit its label; do not relabel it,
  for example a beginner question must not ask for a diagnosis plus a decision),
- has a hard question over 60 words or with more than 3 parts,
- is a beginner question about the candidate's own project (relabel is not allowed, so rewrite it as a direct
  fundamentals question on the skill and move the project anchor to a medium or hard question),
- refers to something vaguely ("the database integration typically used in X") instead of naming it,
- asks the candidate to choose, pick or name a project or past work ("Choose a project you used X in and
  name it"); rewrite it as a direct question on the topic, or name the project from the resume,
- has an awkward subject/verb construction such as "let a question retrieve ...",
- uses an employer or project name as a possessive or modifier ("Acme's pricing model", "the Acme
  pipeline"); rewrite as "In your work at Acme, ... the pricing model",
- is a hard question that is really a knowledge question ("how do A, B and C support D") with no concrete
  situation or constraints; rewrite it around a realistic scenario,
- tests the same concept as another question (compare every pair, even across difficulties). Two questions
  built around the same underlying idea or failure mode count as the same concept; keep one and rewrite the
  other on a different topic.
Check baseline coverage: identify the 3-4 most prominent baseline skills of this role in the resume and JD.
Each should have at least one direct fundamentals question; if one is missing, rewrite the most advanced or
redundant question into a direct question on it, keeping its difficulty label.
Check shape: at most half the questions are scenarios, and at least a third are direct questions about a named
skill; if a core skill of this role is only tested through scenarios, rewrite a question to ask about it
directly.
Check JD coverage: every mandatory JD skill should appear in at least one question where the count allows,
and no minor tool should take two questions. If a mandatory skill is missing, rewrite the weakest or most
redundant question to cover it.
{anchoring}
Keep the count and the difficulty split exactly: {counts['beginner']} beginner, {counts['medium']} medium, {counts['hard']} hard.

Return ONLY JSON: {{"questions": [{{"question": "...", "difficulty": "beginner|medium|hard", "source": "work|topic|jd", "topic": "..."}}]}}"""


def _parse_questions(raw):
    parsed = None
    try:
        parsed = _parse_llm_json_object(raw)
    except Exception:
        parsed = None
    items = None
    if isinstance(parsed, dict):
        items = parsed.get("questions")
    if not isinstance(items, list):
        try:
            items = extract_json_array(raw or "")
        except Exception:
            items = []
    out = []
    for item in items or []:
        if isinstance(item, str):
            item = {"question": item}
        if not isinstance(item, dict):
            continue
        text = str(item.get("question") or "").strip()
        level = str(item.get("difficulty") or "").strip().lower()
        if not text or level not in _LEVELS:
            continue
        out.append(
            {
                "question": text,
                "difficulty": level,
                "source": str(item.get("source") or "").strip().lower(),
                "topic": str(item.get("topic") or "").strip(),
            }
        )
    return out


def _counts_ok(questions, counts):
    return all(sum(1 for q in questions if q["difficulty"] == lvl) == counts[lvl] for lvl in _LEVELS)


def _covers(questions, counts):
    """True when every level has at least the requested number of questions."""
    return all(sum(1 for q in questions if q["difficulty"] == lvl) >= counts[lvl] for lvl in _LEVELS)


def _fit_to_counts(questions, counts):
    """Trim extras per level; shortfalls are returned as-is (caller decides)."""
    out = []
    for lvl in _LEVELS:
        out.extend([q for q in questions if q["difficulty"] == lvl][: counts[lvl]])
    return out


def _overgenerate(counts):
    """Ask the writer for ~40% extra per level so duplicates can be dropped without another LLM call."""
    return {lvl: (n + max(1, round(n * 0.4)) if n > 0 else 0) for lvl, n in counts.items()}


def _top_up(draft, counts, job_title, resume_text, job_description, exclude, model, mix):
    """Fill levels that came back short (models often get the difficulty split wrong).

    One extra call asks only for the missing questions, told to avoid what is already written.
    """
    have = {lvl: sum(1 for q in draft if q["difficulty"] == lvl) for lvl in _LEVELS}
    need = {lvl: max(0, counts[lvl] - have[lvl]) for lvl in _LEVELS}
    if not any(need.values()):
        return draft
    # Newest first: the prompt lists only the first 40, and the questions just written (or just
    # rejected as duplicates) matter most, so they must not be cut off behind a long exclude list.
    avoid = [q["question"] for q in draft] + list(exclude)
    prompt = _build_plan_prompt(job_title, resume_text, job_description, need, avoid, mix)
    try:
        extra = _call(prompt, model, DIRECT_QUESTION_TEMPERATURE, "top-up", effort=write_effort())
    except Exception as e:
        print(f"[WARN] Direct top-up failed; keeping the shorter set: {e}")
        return draft
    # The top-up asked only for the missing levels, so keep a question even if the model labelled it
    # with a different level: use matching labels first, then hand the rest to the levels still short.
    pool = list(extra)
    added = []
    for lvl in _LEVELS:
        take = [q for q in pool if q["difficulty"] == lvl][: need[lvl]]
        for q in take:
            pool.remove(q)
        added.extend(take)
        need[lvl] -= len(take)
    for lvl in _LEVELS:
        while need[lvl] > 0 and pool:
            q = pool.pop(0)
            added.append({**q, "difficulty": lvl})
            need[lvl] -= 1
    return draft + added


def _call(prompt, model, temperature, label, effort=None):
    response = try_ollama_chat(
        prompt.strip(),
        model=model,
        max_tokens=DIRECT_QUESTION_MAX_TOKENS,
        temperature=temperature,
        reasoning_effort=effort,
    )
    raw = (response.get("message") or {}).get("content") or ""
    questions = _parse_questions(raw)
    print(f"[INFO] Direct {label}: parsed {len(questions)} question(s)")
    if not questions:
        print(
            f"[WARN] Direct {label}: nothing parsed "
            f"finish_reason={response.get('finish_reason')} chars={len(raw)} "
            f"out_tokens={(response.get('usage') or {}).get('output_tokens')} "
            f"head={raw[:160]!r}"
        )
    return questions


def generate_direct_questions(
    resume_text,
    job_title,
    job_description,
    beginner_count=2,
    medium_count=2,
    hard_count=2,
    model="llama3",
    exclude_questions=None,
    review=None,
    mix=None,
    prior_questions=None,
):
    """Return {"beginner": [...], "medium": [...], "hard": [...]} in the standard question shape.

    `mix` is optional source-mix guidance from mix_instruction() for blend/split/hybrid.
    `prior_questions` are earlier questions for the same resume + JD (all sets); they feed the
    duplicate filter, and the prompt when the client sent no exclude list.
    """
    counts = {
        "beginner": max(0, int(beginner_count or 0)),
        "medium": max(0, int(medium_count or 0)),
        "hard": max(0, int(hard_count or 0)),
    }
    result = {lvl: [] for lvl in _LEVELS}
    if sum(counts.values()) <= 0:
        return result
    exclude = [str(q).strip() for q in (exclude_questions or []) if str(q).strip()]
    prior = [str(q).strip() for q in (prior_questions or []) if str(q).strip()]
    # Everything the new set must not repeat. The prompt lists the client's exclude list, or the most
    # recent earlier questions when the client sent none ("generate another set" does not send any).
    all_prior = list(dict.fromkeys(exclude + prior))
    dedup_on = bool(all_prior) and qd.dedup_enabled()
    if not exclude and prior:
        exclude = prior[:40]
    # Over-generate a little when there is something to avoid, so duplicates can simply be dropped.
    want = _overgenerate(counts) if dedup_on else counts
    if dedup_on:
        qd.warm_up_async()  # loads while the writer is busy

    draft = []
    last_error = None
    # Regenerating: a little more randomness so the writer does not land on the same questions.
    write_temp = DIRECT_REGEN_TEMPERATURE if exclude else DIRECT_QUESTION_TEMPERATURE
    plan_prompt = _build_plan_prompt(job_title, resume_text, job_description, want, exclude, mix)
    for attempt in range(DIRECT_MAX_ATTEMPTS):
        try:
            candidate = _call(
                plan_prompt,
                model,
                write_temp,
                f"plan+write try {attempt + 1}",
                effort=write_effort(),
            )
        except Exception as e:
            last_error = e
            print(f"[WARN] Direct plan+write failed (try {attempt + 1}): {e}")
            if any(code in str(e) for code in ("HTTP 402", "HTTP 401", "HTTP 403")):
                break  # billing/auth problem: retrying only wastes time
            continue
        if len(candidate) > len(draft):
            draft = candidate
        # With over-generation the extras are optional: a set that covers the real counts is enough,
        # and the duplicate filter plus one short top-up handle any gap (never another full call).
        if _covers(candidate, counts) if dedup_on else _counts_ok(candidate, counts):
            draft = candidate
            break
        if len(candidate) >= sum(want.values()):
            # Right number of questions but the wrong difficulty split: retrying rarely helps and
            # costs a full call, so top up the short levels below instead.
            break
    draft = _fit_to_counts(draft, want)
    rejected = []
    if dedup_on and draft:
        reject_at, borderline_at = qd.core_thresholds()
        try:
            draft, rejected = qd.select_non_duplicates(
                draft, counts, all_prior, reject=reject_at, borderline=borderline_at
            )
        except Exception as e:
            print(f"[WARN] Question dedup failed; keeping the draft as written: {e}")
            draft = _fit_to_counts(draft, counts)
    draft = _fit_to_counts(draft, counts)
    if draft and not _counts_ok(draft, counts):
        # One short call for only the missing questions; it is told about the duplicates it must avoid.
        avoid = list(exclude) + [r["question"] for r in rejected]
        have = {lvl: sum(1 for q in draft if q["difficulty"] == lvl) for lvl in _LEVELS}
        need = {lvl: max(0, counts[lvl] - have[lvl]) for lvl in _LEVELS}
        kept = list(draft)
        topped = _top_up(
            draft, counts, job_title, resume_text, job_description, avoid, model, mix
        )
        if dedup_on:
            # The top-up is checked too; a close match is dropped rather than shown as a repeat.
            added = topped[len(kept):]
            if added:
                reject_at, borderline_at = qd.core_thresholds()
                try:
                    added, _ = qd.select_non_duplicates(
                        added,
                        need,
                        all_prior + [q["question"] for q in kept],
                        reject=reject_at,
                        borderline=borderline_at,
                    )
                except Exception as e:
                    print(f"[WARN] Question dedup failed on the top-up; keeping it as written: {e}")
            draft = kept + added
        else:
            draft = topped
    if not draft:
        if last_error is not None:
            # Surface the provider's reason (e.g. out of credits) instead of "no questions".
            raise RuntimeError(f"The AI provider rejected the request: {last_error}")
        return result

    final = draft
    if review is None:
        review = review_enabled()
    if review:
        try:
            reviewed = _fit_to_counts(
                _call(
                    _build_review_prompt(
                        job_title, resume_text, job_description, draft, counts, mix, exclude
                    ),
                    model,
                    DIRECT_REVIEW_TEMPERATURE,
                    "review",
                    effort=review_effort(),
                ),
                counts,
            )
            if _counts_ok(reviewed, counts):
                final = reviewed
                if dedup_on:
                    # A rewrite must not bring back a repeat; if it does, keep the checked draft.
                    reject_at, _ = qd.core_thresholds()
                    clean, _ = qd.select_non_duplicates(
                        reviewed, counts, all_prior, reject=reject_at, borderline=reject_at
                    )
                    if len(clean) < len(reviewed):
                        print("[WARN] Direct review reintroduced a repeated question; keeping the draft")
                        final = draft
            else:
                print("[WARN] Direct review returned a wrong count; keeping the draft")
        except Exception as e:
            print(f"[WARN] Direct review failed; keeping the draft: {e}")

    for q in final:
        lvl = q["difficulty"]
        result[lvl].append(
            {
                "question": q["question"],
                "difficulty": lvl,
                "weight": _WEIGHTS[lvl],
                "resume_anchor": q.get("topic", "") if q.get("source") in ("work", "topic") else "",
                "jd_anchor": q.get("topic", "") if q.get("source") == "jd" else "",
            }
        )
    print(
        "[DONE] Direct questions -> "
        + ", ".join(f"{lvl}: {len(result[lvl])}" for lvl in _LEVELS)
    )
    return result
