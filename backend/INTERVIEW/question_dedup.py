"""Duplicate-question filter for generated question sets.

The writer is only *asked* not to repeat earlier questions. This module checks the result: it scores
each new question against every earlier question for the same resume + JD (and against the other new
questions) and keeps the ones that are genuinely different.

Similarity = max(embedding cosine, word-overlap Jaccard). Embeddings catch rewordings; word overlap
catches near-copies that share rare terms. Thresholds were tuned on real stored questions: at 0.80 and
above pairs were the same concept or project, 0.72-0.80 were usually the same project with another
angle, and below 0.72 they were different questions.

If the embedding model cannot load, the filter falls back to word overlap alone and never raises.

Settings (environment, all optional):
  QUESTION_DEDUP=off                 turn the filter off
  QUESTION_DEDUP_THRESHOLD=0.80      core questions at or above this are rejected
  QUESTION_DEDUP_BORDERLINE=0.72     core questions in [borderline, threshold) are used only to fill gaps
  QUESTION_DEDUP_CODING_THRESHOLD=0.85 / QUESTION_DEDUP_CODING_BORDERLINE=0.75   same, for coding tasks
"""
from __future__ import annotations

import re
import threading
import time

MODEL_NAME = "all-MiniLM-L6-v2"
# Two new questions with topics this close are on the same concept even if the wording differs.
TOPIC_REJECT = 0.85
MAX_PRIOR = 200

_model = None
_model_failed = False
_model_lock = threading.Lock()

_STOPWORDS = frozenset(
    """a an and are as at be by can could do does did for from has have how i if in into is it its of on or
    our so than that the their them then there these this to us was we were what when where which who why will
    with would you your about describe explain walk through role work worked using use used""".split()
)


def _env(name: str, default: str = "") -> str:
    from common.runtime_config import optional_env

    return (optional_env(name, default) or default).strip()


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except (TypeError, ValueError):
        return default


def dedup_enabled() -> bool:
    return _env("QUESTION_DEDUP", "on").lower() not in ("off", "false", "0", "no")


def core_thresholds() -> tuple[float, float]:
    reject = _env_float("QUESTION_DEDUP_THRESHOLD", 0.80)
    return reject, min(_env_float("QUESTION_DEDUP_BORDERLINE", 0.72), reject)


def coding_thresholds() -> tuple[float, float]:
    reject = _env_float("QUESTION_DEDUP_CODING_THRESHOLD", 0.85)
    return reject, min(_env_float("QUESTION_DEDUP_CODING_BORDERLINE", 0.75), reject)


def _get_model():
    global _model, _model_failed
    if _model is not None or _model_failed:
        return _model
    with _model_lock:
        if _model is None and not _model_failed:
            try:
                from sentence_transformers import SentenceTransformer

                _model = SentenceTransformer(MODEL_NAME)
            except Exception as exc:  # missing package, offline with no cache, ...
                _model_failed = True
                print(f"[WARN] Question dedup: embedding model unavailable, using word overlap only: {exc}")
    return _model


def warm_up_async() -> None:
    """Load the embedding model in the background while the LLM is writing, so the check adds no wait."""
    if _model is None and not _model_failed:
        threading.Thread(target=_get_model, name="dedup-warmup", daemon=True).start()


def _embed(texts):
    model = _get_model()
    if model is None:
        return None
    try:
        return model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
    except Exception as exc:
        print(f"[WARN] Question dedup: embedding failed, using word overlap only: {exc}")
        return None


def _tokens(text: str) -> frozenset:
    return frozenset(t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2 and t not in _STOPWORDS)


def _jaccard(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _similarity_matrix(a_texts: list[str], b_texts: list[str]):
    """Matrix [len(a), len(b)] of max(cosine, Jaccard)."""
    import numpy as np

    n, m = len(a_texts), len(b_texts)
    if not n or not m:
        return np.zeros((n, m))
    lex = np.array([[_jaccard(x, y) for y in b_texts] for x in a_texts])
    emb = _embed(list(a_texts) + list(b_texts))
    if emb is None:
        return lex
    return np.maximum(emb[:n] @ emb[n:].T, lex)


def _clean_list(texts) -> list[str]:
    out, seen = [], set()
    for item in texts or []:
        text = (item if isinstance(item, str) else (item.get("question") or item.get("question_text") or "")).strip()
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out


def load_prior_question_texts(resume_id, jd_id, user_id) -> dict:
    """Every earlier question saved for this resume + JD, newest first: {"core": [...], "coding": [...]}.

    Covers all earlier sets, not only the ones the client chose to send, so "generate another set"
    cannot repeat a question from any set. Returns empty lists if the lookup fails.
    """
    empty = {"core": [], "coding": []}
    if not (resume_id and jd_id and user_id):
        return empty
    try:
        from common.db import query_all

        rows = query_all(
            """
            SELECT q.question_text, q.requires_code
            FROM questions q
            JOIN resumes r ON r.id = q.resume_id AND r.user_id = %s
            JOIN job_descriptions jd ON jd.id = q.jd_id AND jd.user_id = %s
            WHERE q.resume_id = %s AND q.jd_id = %s
            ORDER BY q.created_at DESC
            LIMIT 600
            """,
            (user_id, user_id, resume_id, jd_id),
        )
    except Exception as exc:
        print(f"[WARN] Question dedup: could not load earlier questions: {exc}")
        return empty
    core = _clean_list(r["question_text"] for r in rows if not r.get("requires_code"))
    coding = _clean_list(r["question_text"] for r in rows if r.get("requires_code"))
    return {"core": core[:MAX_PRIOR], "coding": coding[:MAX_PRIOR]}


def select_non_duplicates(
    candidates: list[dict],
    counts: dict,
    prior_texts,
    *,
    reject: float,
    borderline: float,
    levels=("beginner", "medium", "hard"),
    text_key: str = "question",
    level_key: str = "difficulty",
    topic_key: str = "topic",
):
    """Pick up to counts[level] candidates per level that repeat neither prior_texts nor each other.

    Candidates are taken in the writer's order. Clean ones (below `borderline`) go first; ones in
    [borderline, reject) only fill gaps left over; anything at or above `reject` is dropped.
    Returns (selected, rejected); rejected items are {"candidate", "question", "matched", "score"}.
    """
    started = time.time()
    prior = _clean_list(prior_texts)[:MAX_PRIOR]
    texts = [str(c.get(text_key) or "") for c in candidates]
    topics = [str(c.get(topic_key) or "").strip() for c in candidates]

    prior_sim = _similarity_matrix(texts, prior)
    cand_sim = _similarity_matrix(texts, texts)
    with_topic = [i for i, t in enumerate(topics) if t]
    topic_sim = {}
    if len(with_topic) > 1:
        sub = _similarity_matrix([topics[i] for i in with_topic], [topics[i] for i in with_topic])
        topic_sim = {(a, b): float(sub[x, y]) for x, a in enumerate(with_topic) for y, b in enumerate(with_topic)}

    chosen: list[int] = []
    worst: dict[int, tuple[float, str]] = {}

    def assess(i: int):
        """(score, matched text) of the closest earlier question or already-chosen candidate."""
        score, matched = 0.0, ""
        if prior:
            j = int(prior_sim[i].argmax())
            score, matched = float(prior_sim[i][j]), prior[j]
        for k in chosen:
            s = float(cand_sim[i][k])
            if topic_sim.get((i, k), 0.0) >= TOPIC_REJECT:
                s = max(s, reject)  # same concept by topic, whatever the wording
            if s > score:
                score, matched = s, texts[k]
        return score, matched

    selected_idx: list[int] = []
    for level in levels:
        need = int(counts.get(level, 0) or 0)
        pool = [i for i, c in enumerate(candidates) if c.get(level_key) == level]
        picked: list[int] = []
        for allow_borderline in (False, True):
            for i in pool:
                if len(picked) >= need:
                    break
                if i in picked:
                    continue
                score, matched = assess(i)
                worst[i] = (score, matched)
                if score >= reject:
                    continue
                if score >= borderline and not allow_borderline:
                    continue
                picked.append(i)
                chosen.append(i)
        selected_idx.extend(picked)

    picked_set = set(selected_idx)
    selected = [candidates[i] for i in sorted(selected_idx, key=lambda i: (levels.index(candidates[i].get(level_key)) if candidates[i].get(level_key) in levels else 99, i))]
    rejected = []
    for i, c in enumerate(candidates):
        if i in picked_set:
            continue
        score, matched = worst.get(i) or assess(i)
        rejected.append({"candidate": c, "question": texts[i], "matched": matched, "score": round(score, 2)})
    print(
        f"[INFO] Question dedup: kept {len(selected)} of {len(candidates)} candidate(s) vs {len(prior)} earlier "
        f"question(s) in {time.time() - started:.2f}s; rejected {len(rejected)}"
    )
    return selected, rejected


def fill_from_rejected(selected: list[dict], rejected: list[dict], need: int) -> list[dict]:
    """Last resort when no extra call is wanted: top up with the least-similar rejected candidates."""
    if need <= 0:
        return selected
    extra = sorted(rejected, key=lambda r: r["score"])[:need]
    if extra:
        print(f"[WARN] Question dedup: using {len(extra)} close match(es) because no other candidates remain")
    return selected + [r["candidate"] for r in extra]
