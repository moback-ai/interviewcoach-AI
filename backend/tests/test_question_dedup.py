import json
from unittest.mock import patch

import pytest

from INTERVIEW import direct_question_generation as dqg
from INTERVIEW import question_dedup as qd

REJECT, BORDER = 0.80, 0.72


def _q(level, text, topic="t"):
    return {"question": text, "difficulty": level, "source": "work", "topic": topic}


def _reply(questions):
    return {"message": {"content": json.dumps({"plan": {}, "questions": questions})}}


@pytest.fixture
def lexical_only():
    """Deterministic and fast: skip the embedding model, use word overlap only."""
    with patch.object(qd, "_embed", return_value=None):
        yield


needs_model = pytest.mark.skipif(qd._get_model() is None, reason="embedding model unavailable")


# ---- similarity ----------------------------------------------------------------------------

@needs_model
def test_reworded_same_question_is_rejected_but_new_angle_is_not():
    prior = ["Can you explain how you improved the performance of APIs you developed at TechNova through query optimization?"]
    reworded = _q("medium", "Can you describe how you optimized the performance of the APIs you built at TechNova using query optimization?")
    other = _q("medium", "How would you design an idempotent retry policy for a payment webhook consumer?")
    kept, rejected = qd.select_non_duplicates(
        [reworded, other], {"medium": 1}, prior, reject=REJECT, borderline=BORDER, levels=("medium",)
    )
    assert kept == [other]
    assert rejected[0]["candidate"] is reworded and rejected[0]["score"] >= REJECT


@needs_model
def test_same_topic_different_concept_is_kept():
    prior = ["What is the purpose of VACUUM and AUTOVACUUM in PostgreSQL?"]
    cand = _q("beginner", "How do you choose between a B-tree and a GIN index in PostgreSQL?")
    kept, _ = qd.select_non_duplicates(
        [cand], {"beginner": 1}, prior, reject=REJECT, borderline=BORDER, levels=("beginner",)
    )
    assert kept == [cand]


# ---- selection rules -----------------------------------------------------------------------

def test_clean_candidates_win_and_exact_repeats_are_dropped(lexical_only):
    prior = ["Explain how hybrid retrieval combines BM25 with dense embeddings"]
    repeat = _q("beginner", "Explain how hybrid retrieval combines BM25 with dense embeddings")
    fresh = _q("beginner", "What does a cross encoder re-ranker add after first stage retrieval?")
    kept, rejected = qd.select_non_duplicates(
        [repeat, fresh], {"beginner": 1}, prior, reject=REJECT, borderline=BORDER, levels=("beginner",)
    )
    assert kept == [fresh]
    assert [r["candidate"] for r in rejected] == [repeat]


def test_new_questions_are_also_checked_against_each_other_across_levels(lexical_only):
    a = _q("beginner", "Explain how connection pooling reduces database latency under load")
    b = _q("hard", "Explain how connection pooling reduces database latency under load")
    c = _q("hard", "Plan a zero downtime migration of a sharded orders table")
    kept, _ = qd.select_non_duplicates(
        [a, b, c], {"beginner": 1, "hard": 1}, [], reject=REJECT, borderline=BORDER
    )
    assert a in kept and c in kept and b not in kept


def test_same_topic_label_counts_as_same_concept(lexical_only):
    a = _q("beginner", "How do database indexes speed up reads?", topic="indexing")
    b = _q("medium", "Why can too many secondary structures slow writes down?", topic="indexing")
    with patch.object(qd, "_similarity_matrix", wraps=qd._similarity_matrix) as sim:
        # Topic strings are identical, so their similarity is 1.0 whatever the question wording is.
        kept, rejected = qd.select_non_duplicates(
            [a, b], {"beginner": 1, "medium": 1}, [], reject=REJECT, borderline=BORDER
        )
    assert sim.called and kept == [a] and rejected[0]["candidate"] is b


def test_borderline_is_used_only_to_fill_a_gap(lexical_only):
    words = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa".split()
    prior = [" ".join(words[:14])]
    # 12 shared words of 16 distinct -> Jaccard 0.75: borderline (>= 0.72) but not rejected (< 0.80).
    borderline = _q("beginner", " ".join(words[:12] + ["quebec", "romeo"]))
    clean = _q("beginner", "sierra tango uniform victor whiskey xray yankee zulu")
    kept, _ = qd.select_non_duplicates(
        [borderline, clean], {"beginner": 1}, prior, reject=REJECT, borderline=BORDER, levels=("beginner",)
    )
    assert kept == [clean]
    kept, _ = qd.select_non_duplicates(
        [borderline], {"beginner": 1}, prior, reject=REJECT, borderline=BORDER, levels=("beginner",)
    )
    assert kept == [borderline]


def test_works_without_the_embedding_model():
    with patch.object(qd, "_embed", return_value=None):
        kept, rejected = qd.select_non_duplicates(
            [_q("beginner", "same words here for the check")],
            {"beginner": 1},
            ["same words here for the check"],
            reject=REJECT,
            borderline=BORDER,
            levels=("beginner",),
        )
    assert kept == [] and len(rejected) == 1


def test_fill_from_rejected_uses_least_similar_first():
    rej = [
        {"candidate": "close", "question": "close", "matched": "x", "score": 0.95},
        {"candidate": "closer-to-ok", "question": "c2", "matched": "x", "score": 0.81},
    ]
    assert qd.fill_from_rejected([], rej, 1) == ["closer-to-ok"]
    assert qd.fill_from_rejected(["k"], rej, 0) == ["k"]


# ---- generate_direct_questions integration ---------------------------------------------------

COUNTS = dict(beginner_count=1, medium_count=1, hard_count=1)
OVERGEN = [
    _q("beginner", "Explain how connection pooling reduces database latency under load"),  # repeat of prior
    _q("beginner", "What does a cross encoder re-ranker add after first stage retrieval?"),
    _q("medium", "Walk through how a bloom filter avoids needless disk reads in an LSM tree"),
    _q("medium", "Describe how consumer lag is monitored for a streaming ingestion job"),
    _q("hard", "Plan a zero downtime migration of a sharded orders table with live traffic"),
    _q("hard", "Design rate limiting for a multi tenant API where one tenant bursts hard"),
]
PRIOR = ["Explain how connection pooling reduces database latency under load"]


def _run(replies, **kw):
    with patch.object(dqg, "try_ollama_chat", side_effect=replies) as chat:
        out = dqg.generate_direct_questions("resume", "Backend Dev", "jd", model="m", **COUNTS, **kw)
    return out, chat


def test_overgenerates_filters_repeats_and_needs_no_extra_call(lexical_only):
    out, chat = _run(
        [_reply(OVERGEN), _reply([OVERGEN[1], OVERGEN[2], OVERGEN[4]])], prior_questions=PRIOR
    )
    assert chat.call_count == 2  # writer + review only: no regeneration, no top-up
    first_prompt = chat.call_args_list[0].args[0]
    assert "Write exactly 6 questions: 2 beginner, 2 medium, 2 hard" in first_prompt
    assert [len(out[k]) for k in ("beginner", "medium", "hard")] == [1, 1, 1]
    assert PRIOR[0] not in [q["question"] for q in out["beginner"]]


def test_prior_questions_reach_the_prompt_when_client_sent_no_exclude_list(lexical_only):
    _, chat = _run([_reply(OVERGEN), _reply(OVERGEN[1:])], prior_questions=PRIOR)
    assert PRIOR[0] in chat.call_args_list[0].args[0]


def test_one_short_top_up_when_filtering_leaves_a_gap(lexical_only):
    only_repeats = [OVERGEN[0], dict(OVERGEN[0], question=PRIOR[0]), OVERGEN[2], OVERGEN[3], OVERGEN[4], OVERGEN[5]]
    replacement = [_q("beginner", "How does TLS session resumption cut handshake cost for repeat clients?")]
    out, chat = _run([_reply(only_repeats), _reply(replacement), _reply([])], prior_questions=PRIOR, review=False)
    assert chat.call_count == 2  # writer + one top-up
    top_up_prompt = chat.call_args_list[1].args[0]
    assert PRIOR[0] in top_up_prompt  # the top-up is told what to avoid
    assert [len(out[k]) for k in ("beginner", "medium", "hard")] == [1, 1, 1]
    assert out["beginner"][0]["question"] == replacement[0]["question"]


def test_a_repeat_from_the_top_up_is_dropped_not_shown(lexical_only):
    only_repeats = [dict(OVERGEN[0], question=PRIOR[0])] * 2 + OVERGEN[2:]
    out, chat = _run(
        [_reply(only_repeats), _reply([_q("beginner", PRIOR[0])])], prior_questions=PRIOR, review=False
    )
    assert out["beginner"] == []  # a shorter set beats a visible repeat


def test_review_that_reintroduces_a_repeat_is_ignored(lexical_only):
    good = [OVERGEN[1], OVERGEN[2], OVERGEN[4]]
    bad_review = [dict(OVERGEN[1], question=PRIOR[0]), OVERGEN[2], OVERGEN[4]]
    out, _ = _run([_reply(OVERGEN), _reply(bad_review)], prior_questions=PRIOR)
    assert out["beginner"][0]["question"] == good[0]["question"]


def test_first_generation_is_unchanged_when_there_is_nothing_to_avoid():
    out, chat = _run([_reply(OVERGEN[1:2] + OVERGEN[2:3] + OVERGEN[4:5]), _reply(OVERGEN[1:2] + OVERGEN[2:3] + OVERGEN[4:5])])
    prompt = chat.call_args_list[0].args[0]
    assert "Write exactly 3 questions: 1 beginner, 1 medium, 1 hard" in prompt
    assert chat.call_count == 2


def test_dedup_can_be_switched_off(lexical_only):
    with patch.object(qd, "dedup_enabled", return_value=False):
        out, chat = _run([_reply(OVERGEN[:1] + OVERGEN[2:3] + OVERGEN[4:5]), _reply(OVERGEN[:1] + OVERGEN[2:3] + OVERGEN[4:5])],
                         exclude_questions=PRIOR)
    assert "Write exactly 3 questions" in chat.call_args_list[0].args[0]
    assert out["beginner"][0]["question"] == PRIOR[0]  # no filtering when switched off


# ---- generate_coding_questions integration ---------------------------------------------------

def _coding_reply(items):
    return {"message": {"content": json.dumps(items)}, "finish_reason": "stop"}


def test_coding_asks_for_one_extra_and_drops_a_repeat(lexical_only):
    from INTERVIEW import question_generation as qg

    repeat = "Write a SQL query that returns the top 5 products by revenue for each tenant in a multi tenant orders table"
    fresh = "Write a Python function that merges overlapping time intervals and returns them sorted by start time"
    items = [{"question": repeat, "weight": 3}, {"question": fresh, "weight": 3}]
    with patch.object(qg, "try_ollama_chat", return_value=_coding_reply(items)) as chat:
        out = qg.generate_coding_questions(
            {}, "Backend Dev", "jd", 1, resume_text="resume text", prior_questions=[repeat]
        )
    assert chat.call_count == 1  # no retry call for the duplicate
    assert "EXACTLY 2 items" in chat.call_args.args[0]  # one extra requested for dropping a repeat
    assert [q["question"] for q in out] == [fresh]
    assert out[0]["weight"] == 3


def test_coding_unchanged_without_earlier_questions():
    from INTERVIEW import question_generation as qg

    items = [{"question": "Write a function that reverses a linked list in place", "weight": 3}]
    with patch.object(qg, "try_ollama_chat", return_value=_coding_reply(items)) as chat:
        out = qg.generate_coding_questions({}, "Backend Dev", "jd", 1, resume_text="resume text")
    assert "EXACTLY 1 items" in chat.call_args.args[0]
    assert len(out) == 1


def test_coding_keeps_the_count_when_every_candidate_is_a_repeat(lexical_only):
    from INTERVIEW import question_generation as qg

    repeat = "Write a SQL query that returns the top 5 products by revenue for each tenant"
    items = [{"question": repeat, "weight": 3}, {"question": repeat + " today", "weight": 3}]
    with patch.object(qg, "try_ollama_chat", return_value=_coding_reply(items)):
        out = qg.generate_coding_questions(
            {}, "Backend Dev", "jd", 1, resume_text="resume text", prior_questions=[repeat]
        )
    assert len(out) == 1  # last resort: the least-similar candidate, never an empty coding round
