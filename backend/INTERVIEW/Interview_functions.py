import json
import os
import re

from common.llm.factory import chat as llm_chat, chat_stream as llm_chat_stream
from common.llm.ollama_provider import resolve_ollama_model_name
from common.runtime_config import optional_env as runtime_optional_env


RED = "\033[31m"
BOLD = "\033[1m"
BLUE = "\033[34m"
GREEN = "\033[32m"
CYAN = "\033[36m"
RESET = "\033[0m"


# Per-call temperatures (Bedrock and Ollama). Global LLM_TEMPERATURE remains the
# fallback when callers omit an override. Some Bedrock models (e.g. reasoning
# models) reject non-default temperature; common/llm/bedrock.py drops it for those (see LLM_SEND_TEMPERATURE).
TEMP_EVAL = 0.1       # classifiers / labelers (assess_*, evaluate_*)
TEMP_STRUCTURED = 0.2  # JSON scoring / summaries
TEMP_REPLY = 0.25      # short conversational interviewer replies
TEMP_QUESTION = 0.35   # icebreakers, follow-ups, dynamic questions


def _ollama_chat_options():
    """Cap generation length for faster interview turns (override via OLLAMA_NUM_PREDICT)."""
    raw = runtime_optional_env("OLLAMA_NUM_PREDICT", "384")
    try:
        num_predict = max(64, min(int(raw or 384), 1024))
    except (TypeError, ValueError):
        num_predict = 384
    return {"num_predict": num_predict, "temperature": 0.6}


def _interview_reasoning_effort():
    """Reasoning effort for interview calls (OpenRouter only). Low effort keeps each turn fast."""
    return (runtime_optional_env("INTERVIEW_REASONING_EFFORT", "minimal") or "").strip().lower() or None


def ollama_chat(*, model, messages, temperature=None, max_tokens=None):
    return llm_chat(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        reasoning_effort=_interview_reasoning_effort(),
    )


def sanitize_interviewer_display_text(text: str, *, streaming: bool = False) -> str:
    """
    Clean interviewer text for chat UI and TTS.
    Strips markdown so Piper does not speak 'asterisk' and the UI stays plain.
    """
    content = text or ""
    if not streaming:
        content = content.strip()

    content = content.replace("[[job_explained]]", "")

    # Fenced code blocks → inner text only
    content = re.sub(r"```[\w+-]*\n?([\s\S]*?)```", r"\1", content)

    # Bold / italic (complete pairs). Repeat a few times for nesting edge cases.
    for _ in range(3):
        updated = re.sub(r"\*\*(.+?)\*\*", r"\1", content, flags=re.DOTALL)
        updated = re.sub(r"__(.+?)__", r"\1", updated, flags=re.DOTALL)
        updated = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"\1", updated, flags=re.DOTALL)
        updated = re.sub(r"(?<!_)_(?!_)(.+?)(?<!_)_(?!_)", r"\1", updated, flags=re.DOTALL)
        if updated == content:
            break
        content = updated

    # Inline code
    content = re.sub(r"`([^`]+)`", r"\1", content)

    # Headings / bold markers left as leftovers
    content = re.sub(r"^#{1,6}\s*", "", content, flags=re.MULTILINE)
    content = content.replace("**", "").replace("__", "")

    # While streaming, hold back trailing unclosed markdown openers so "*" does not flash.
    if streaming:
        content = re.sub(r"(\*{1,2}|_{1,2}|`)$", "", content)
    else:
        content = content.strip()

    if len(content) >= 2 and content[0] == content[-1] and content[0] in "\"'":
        content = content[1:-1].strip()
    elif streaming and content and content[0] in "\"'":
        content = content[1:].strip() if not streaming else content[1:]

    # Collapse odd whitespace from stripped markers; keep intentional newlines.
    content = re.sub(r"[ \t]{2,}", " ", content)
    content = re.sub(r" ?\n ?", "\n", content)
    return content.strip() if not streaming else content


def _run_chat(*, model, messages, on_token=None, temperature=None, max_tokens=None):
    if on_token:
        raw_parts = []
        display_emitted = ""
        for chunk in llm_chat_stream(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            if not chunk:
                continue
            raw_parts.append(chunk)
            display = sanitize_interviewer_display_text("".join(raw_parts), streaming=True)
            delta = display[len(display_emitted):]
            if delta:
                on_token(delta)
                display_emitted = display
        raw_full = "".join(raw_parts)
        return {
            "message": {"content": display_emitted},
            "raw_content": raw_full,
        }
    res = ollama_chat(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    raw_text = res["message"]["content"]
    return {
        "message": {"content": sanitize_interviewer_display_text(raw_text)},
        "raw_content": raw_text,
    }


def normalize_assessment_label(raw: str, allowed: set[str], default: str) -> str:
    text = (raw or "").strip().lower().strip("\"'")
    text = text.rstrip(".,!?;:")
    if text in allowed:
        return text
    tokens = re.sub(r"[^a-z0-9_]+", " ", text).split()
    for label in allowed:
        if label in tokens:
            return label
        label_words = label.replace("_", " ").split()
        if len(label_words) > 1 and all(word in tokens for word in label_words):
            return label
    return default


def log(func_name):
    if func_name.startswith("handle_"):
        color_code = (
            BLUE + BOLD if "intro" in func_name else
            GREEN + BOLD if "job" in func_name else
            CYAN + BOLD if "icebreaker" in func_name else
            "\033[35m" + BOLD if "followup" in func_name else
            "\033[33m" + BOLD if "resume" in func_name else
            "\033[96m" + BOLD if "custom" in func_name else
            "\033[91m" + BOLD if "candidate" in func_name else
            RED + BOLD
        )
    else:  # subfunctions like generate_ / assess_
        color_code = (
            BLUE if "intro" in func_name else
            GREEN if "job" in func_name else
            CYAN if "icebreaker" in func_name else
            "\033[35m" if "followup" in func_name else
            "\033[33m" if "resume" in func_name else
            "\033[96m" if "custom" in func_name else
            "\033[91m" if "candidate" in func_name else
            RED
        )

    print(f"{color_code}[Debug] called {func_name}{RESET}")


def _is_non_answer(text):
    normalized = re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()
    if not normalized:
        return True
    if normalized in {
        "idk", "i dont know", "i do not know", "dont know", "not sure",
        "no idea", "nothing", "whatever", "skip", "pass", "na", "n a"
    }:
        return True
    return len(normalized.split()) <= 2 and normalized in {"no", "yes", "ok", "okay"}


def _is_greeting_or_farewell(text: str) -> bool:
    """True for hi/hello/bye-style turns with little else (not a real intro)."""
    normalized = re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()
    if not normalized:
        return True
    words = normalized.split()
    farewell = {
        "bye", "goodbye", "good bye", "bye bye", "see you", "see ya", "later",
        "take care", "have a good day", "have a nice day", "gotta go", "im leaving",
        "i am leaving", "end interview", "stop interview", "quit",
    }
    greeting = {
        "hi", "hello", "hey", "hiya", "yo", "sup", "good morning", "good afternoon",
        "good evening", "howdy",
    }
    # Repeated hi/bye only: "bye bye bye", "hi hi hi"
    if words and all(w in {"hi", "hello", "hey", "bye", "goodbye", "yo", "sup"} for w in words):
        return True
    compact = " ".join(words)
    if compact in farewell or compact in greeting:
        return True
    # Short farewell/greeting with filler only
    if len(words) <= 6:
        if any(phrase in compact for phrase in farewell):
            return True
        if compact in greeting or all(w in greeting or w in {"there", "again"} for w in words):
            return True
    return False


def _looks_like_candidate_question(text: str) -> bool:
    """
    Candidate asking the interviewer something (tech, meta, reverse interview)
    instead of answering / introducing themselves.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    normalized = re.sub(r"[^a-z0-9?]+", " ", raw.lower()).strip()
    words = normalized.replace("?", " ").split()
    if not words:
        return False

    question_starters = (
        "what", "whats", "what s", "why", "how", "when", "where", "who", "whom",
        "which", "can you", "could you", "would you", "do you", "are you",
        "is there", "tell me", "explain", "define",
    )
    compact = " ".join(words)
    starts_like_question = any(compact.startswith(s) for s in question_starters)
    has_qmark = "?" in raw
    tech_ask = any(
        term in compact
        for term in (
            "vector database", "what is a", "what are", "how does", "how do",
            "difference between", "explain", "define", "mean by",
        )
    )
    # "Hi hi hi what is a vector database?" → question even with greeting prefix
    for starter in ("what ", "whats ", "why ", "how ", "explain ", "define ", "tell me "):
        if starter in compact:
            starts_like_question = True
            break

    if has_qmark and (starts_like_question or tech_ask or len(words) >= 4):
        return True
    if starts_like_question and (tech_ask or len(words) >= 5):
        return True
    return False


def _is_intro_off_script(text: str) -> bool:
    """Greeting/farewell or reverse/tech question — not a self-introduction."""
    if _looks_like_self_intro(text):
        return False
    return _is_greeting_or_farewell(text) or _looks_like_candidate_question(text)


def _intro_off_script_redirect(user_input: str) -> str:
    if _looks_like_candidate_question(user_input):
        return (
            "We'll cover that later in the interview. "
            "For now, please introduce yourself — your name, education, and background."
        )
    if _is_greeting_or_farewell(user_input):
        return (
            "We're just getting started. "
            "Please introduce yourself briefly — your name, education, and background."
        )
    return (
        "Please introduce yourself briefly — your name, education, and background."
    )


def _is_substantive_response(text):
    normalized = re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()
    if _is_non_answer(normalized):
        return False
    # Do not treat reverse questions / farewells as "substantive answers".
    if _is_greeting_or_farewell(text) or _looks_like_candidate_question(text):
        return False
    words = normalized.split()
    if len(words) >= 6:
        return True
    return any(
        keyword in normalized
        for keyword in (
            "engineer", "developer", "experience", "project", "worked",
            "built", "managed", "designed", "debug", "deploy", "python",
            "react", "aws", "database", "api", "hobby", "enjoy", "like"
        )
    )


# ===== BEGINING OF - INTRO FUNCTIONS USED =====


def _looks_like_self_intro(text: str) -> bool:
    """Heuristic: name/education/background signals that count as a real intro."""
    normalized = re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()
    if not normalized or _is_non_answer(normalized):
        return False
    if _is_greeting_or_farewell(text) or _looks_like_candidate_question(text):
        return False
    words = normalized.split()
    if len(words) < 5:
        return False

    has_name = any(
        phrase in normalized
        for phrase in ("my name is", "i am ", "i m ", "i'm ", "this is ")
    ) or normalized.startswith("i am") or normalized.startswith("im ")

    education_cues = (
        "btech", "b tech", "b e", "bs", "ms", "mtech", "bachelor", "masters",
        "degree", "graduated", "graduate", "college", "university", "school",
        "major", "minor", "student", "studying", "studied", "ece", "cse", "cs",
        "computer science", "engineering", "mit", "iit", "nit", "batch", "class of",
    )
    # Whole words only: a plain substring test matched "be" inside "before" and "nit" inside "units".
    has_education = any(
        re.search(r"(?<![a-z0-9])" + re.escape(cue) + r"(?![a-z0-9])", normalized) for cue in education_cues
    )

    background_cues = (
        "experience", "worked", "working", "internship", "intern", "years",
        "developer", "engineer", "background", "currently",
    )
    has_background = any(cue in normalized for cue in background_cues)

    # Name + education/background, or a longer intro with education/background alone.
    if has_name and (has_education or has_background):
        return True
    if has_education and len(words) >= 8:
        return True
    if has_background and len(words) >= 10:
        return True
    return False


def _conversation_has_sufficient_intro(conversation_history) -> bool:
    user_messages = [
        (item.get("content") or "")
        for item in conversation_history
        if item.get("role") == "user"
    ]
    return any(_looks_like_self_intro(message) for message in user_messages)


def generate_contextual_intro_reply(job_title, job_description, conversation_history, user_input, on_token=None):
    log("generate_contextual_intro_reply")

    # Hard redirect for bye/hi/tech/reverse questions — do not let the LLM free-chat.
    if _is_intro_off_script(user_input):
        redirect = _intro_off_script_redirect(user_input)
        if on_token:
            on_token(redirect)
        return {"message": redirect}

    prompt = f"""
You are an AI interviewer mid-introduction for the role of: {job_title}.

Your ONLY job in this stage is to collect a short self-introduction from the candidate
(name, education, background). The interview is still running — never end or wrap up.

Hard rules (never break these):
- NEVER say goodbye, thank them for their time, wish them a great day, or end the interview.
- NEVER answer technical questions, definitions, how-to questions, or reverse-interview questions.
- If they say hi/bye/goodbye or go off-topic, briefly redirect them to introduce themselves.
- If they ask about the role or tech topics, say you will cover that later and ask for their intro.
- Do NOT act like a tutor or chatbot that answers their questions.
- Do NOT append any special tags or markers.

What to do when they are on-script:
- If they have not introduced themselves yet, ask briefly for a short intro (name, education, background).
- If they already shared an intro, acknowledge briefly in one short sentence and ask at most one light clarifying question — or simply encourage them to continue if needed.

Style:
- 1–2 well-formed sentences only.
- Plain spoken text only — no markdown, no **bold**, no bullet markers meant for documents.
- No headings, labels, or formatting.
- Do not restart with Welcome / Nice to meet you / Hi there.
- Never invent that they asked about the job when they did not.
    """

    messages = [{"role": "system", "content": prompt}]
    messages.extend(conversation_history)
    # handle_intro_stage already appends user_input to history — avoid a duplicate user turn.
    if not (
        conversation_history
        and conversation_history[-1].get("role") == "user"
        and (conversation_history[-1].get("content") or "").strip() == (user_input or "").strip()
    ):
        messages.append({"role": "user", "content": user_input})

    try:
        response = _run_chat(
            model="llama3",
            messages=messages,
            on_token=on_token,
            temperature=TEMP_REPLY,
        )
        reply = (response["message"]["content"] or "").strip()
        # Safety net if the model still slips into goodbye / tutoring.
        reply_l = reply.lower()
        goodbye_markers = (
            "have a great day",
            "have a nice day",
            "thank you for your time",
            "thanks for your time",
            "goodbye",
            "good bye",
            "interview is over",
            "end of the interview",
            "we've reached the end",
        )
        tutoring_markers = (
            "a vector database is",
            "is a type of",
            "is designed to",
            "in machine learning",
            "let me explain",
        )
        if any(m in reply_l for m in goodbye_markers) or any(m in reply_l for m in tutoring_markers):
            redirect = _intro_off_script_redirect(user_input)
            if on_token and redirect != reply:
                # Stream path already may have emitted bad text; still return the safe reply.
                pass
            return {"message": redirect}
        return {"message": reply}

    except Exception as e:
        print(f"[ERROR] contextual_intro_reply failed: {e}")
        if _is_substantive_response(user_input) or _looks_like_self_intro(user_input):
            return {"message": "Thanks for sharing that."}
        return {"message": "Could you tell me a bit about yourself?"}


def assess_intro_progress(conversation_history):
    log("assess_intro_progress")
    prompt = f"""
You are labeling whether the candidate has finished a basic self-introduction.

Conversation so far:
{json.dumps(conversation_history, indent=2)}

Return exactly one word:
- continue → they already shared a real intro (e.g. name + education, or education/background with enough detail)
- wait → only a greeting / tiny fragment / farewell / off-topic so far, and they still need to introduce themselves
- retry → trolling, gibberish, clearly refusing to introduce themselves, OR asking the interviewer questions instead of introducing themselves

Examples that MUST be continue:
- "My name is Neeraj. I did BTech in ECE at MIT Manipal and graduated in 2024."
- "I'm Priya, CS graduate from NIT, looking for backend roles."
- Name + college/degree even if they later say "no projects" or "no internships"

Examples that are wait:
- "hi"
- "hello"
- "sure"
- "bye"
- "bye bye bye"
- "goodbye"

Examples that are retry:
- "idk"
- "whatever"
- "asdfgh"
- "what is a vector database?"
- "can you explain React hooks?"
- "tell me about yourself" (asking the interviewer)
- any technical / reverse question instead of a self-intro

Important:
- Denying projects/internships after an intro is still continue (intro is done).
- Greetings, goodbyes, and questions to the interviewer are NEVER continue.
- Prefer continue only when a user turn already has name + education/background.
- Only one word. No explanation.
    """

    def _fallback_label() -> str:
        user_messages = [
            (item.get("content") or "")
            for item in conversation_history
            if item.get("role") == "user"
        ]
        if _conversation_has_sufficient_intro(conversation_history):
            return "continue"
        latest = user_messages[-1] if user_messages else ""
        if _looks_like_candidate_question(latest) or _is_non_answer(latest):
            return "retry"
        if _is_greeting_or_farewell(latest):
            return "wait"
        if any(_looks_like_self_intro(message) for message in user_messages):
            return "continue"
        if any(_is_substantive_response(message) for message in user_messages):
            return "continue"
        return "wait"

    try:
        response = ollama_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            temperature=TEMP_EVAL,
        )
        raw = response["message"]["content"].strip()
        allowed = {"continue", "wait", "retry"}
        normalized = normalize_assessment_label(raw, allowed, "")
        # Heuristic override: never keep them stuck if a solid intro already happened.
        if _conversation_has_sufficient_intro(conversation_history):
            return "continue"
        latest_user = ""
        for item in reversed(conversation_history or []):
            if item.get("role") == "user":
                latest_user = item.get("content") or ""
                break
        # Never advance on bye / tech questions even if the LLM says continue.
        if _is_intro_off_script(latest_user):
            if _looks_like_candidate_question(latest_user) or _is_non_answer(latest_user):
                return "retry"
            return "wait"
        if normalized in allowed:
            return normalized
        return _fallback_label()

    except Exception as e:
        print(f"[ERROR] assess_intro_progress failed: {e}")
        return _fallback_label()


# ===== END OF - INTRO FUNCTIONS USED =====

# ===== BEGINING OF - ICE BREAKER FUNCTIONS USED =====

def assess_icebreaker_response(user_response, question, conversation_history=None):
    log("assess_icebreaker_response")

    # Hard reject bye / reverse tech questions — stay on icebreaker.
    if _is_greeting_or_farewell(user_response) or _looks_like_candidate_question(user_response):
        return "retry"

    history = conversation_history or []
    system_prompt = """
You classify whether an icebreaker answer is enough to move on in a job interview.

Reply with exactly one word: valid or retry

Decision rule (keep the bar low):
- valid = the candidate gave any real personal content about themselves in response to the question: a like, dislike, preference, habit, interest, or honest “I don’t do X”. Spelling and grammar do not matter. Length does not matter.
- retry = no personal content: empty, gibberish, pure shutdown (e.g. only “idk” / “whatever”), greetings/goodbyes, OR asking the interviewer a technical/meta question instead of answering.

Important:
- Judge ONLY the latest icebreaker question and latest answer.
- Earlier intro refusals must NOT push you to retry a good icebreaker answer.
- Never mark bye/goodbye/hi or reverse questions as valid.
- If the answer could reasonably count as personal engagement, choose valid.
- When unsure between valid personal content and empty noise, choose valid.
""".strip()

    user_prompt = f"""
Latest icebreaker question: {question}
Latest candidate answer: {user_response}

Recent conversation (context only; do not over-weight older turns):
{json.dumps(history[-8:], indent=2)}

Your one-word label:
""".strip()

    try:
        response = ollama_chat(
            model="llama3",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMP_EVAL,
            max_tokens=16,
        )
        raw = response["message"]["content"]
        print(f"[DEBUG] Icebreaker assess raw → {raw!r}")
        allowed = {"valid", "retry"}
        # Prefer moving on if the model returns an unparseable label.
        return normalize_assessment_label(raw, allowed, "valid")
    except Exception as e:
        print(f"[ERROR] Icebreaker assessment failed: {e}")
        return "retry"


def generate_icebreaker_question(job_title, conversation_history=None, on_token=None, is_retry=False):
    log("generate_icebreaker_question")
    history = conversation_history or []
    retry_guidance = ""
    if is_retry:
        retry_guidance = """
This is a retry: the previous icebreaker answer was not usable
(empty, bye/hi, off-topic, or they asked YOU a question).
Ask either:
- a short follow-up that helps them answer more concretely, OR
- a fresh icebreaker on a different light theme
Use the conversation history so you do not repeat the same question.
Do NOT answer their technical question. Do NOT say goodbye. Do NOT end the interview.
"""
    else:
        retry_guidance = """
This is the first icebreaker after their introduction.
Ask one new light personal question.
"""

    prompt = f"""
You are an AI interviewer mid-interview for the role of {job_title}.
The introduction stage is done. Stay in the icebreaker stage.
The interview is still running — never wrap up or thank them for their time.

Conversation so far:
{json.dumps(history, indent=2)}

{retry_guidance}

Theme ideas (pick one; vary across turns):
- food / cooking
- music / movies / shows
- sports / fitness
- travel / places
- books / games
- pets / outdoors
- a simple preference (morning vs night, etc.)

Rules:
- Return ONLY the question text — one sentence.
- Do NOT greet or reopen the conversation (no Hi, Hello, Hey, Thanks, Welcome).
- Do NOT add transition filler before the question.
- Do NOT answer candidate questions or explain technical topics.
- Do NOT say goodbye or end the interview.
- Keep it simple, human, and non-technical — not studies or job skills.
- Do not repeat a question already asked in the conversation.
            """
    try:
        response = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            on_token=on_token,
            temperature=TEMP_QUESTION,
        )
        return response["message"]["content"]

    except Exception as e:
        print(f"[ERROR] Icebreaker generation failed: {e}")
        return "What's something you enjoy doing in your free time?"
        
# ===== END OF - ICE BREAKER FUNCTIONS USED =====
    

# ===== BEGGINING OF - INTRO FOLLOW-UP FUNCTIONS USED =====

def assess_followup_response(question, user_response, conversation_history=None):
    log("assess_followup_response")

    if _is_greeting_or_farewell(user_response) or _looks_like_candidate_question(user_response):
        return "weak"

    history = conversation_history or []
    system_prompt = """
You classify whether a candidate's answer is good enough to leave the intro follow-up stage.

Reply with exactly one word: strong or weak

How to read the question:
- The interviewer message may include small talk or transitions before the real ask.
- Judge against the main ask only (the actual question being posed).

Decision rule (be fair to informal answers):
- strong = the candidate engages the main topic with some real personal/professional content: a project, role, experience, motivation, or concrete detail. Typos, informal wording, and partial coverage are fine. They do NOT need to hit every keyword in the question.
- weak = almost no usable signal for that ask: blank, "no idea" / "idk", pure refusal, gibberish, greetings/goodbyes, asking the interviewer a question instead, or an answer that is clearly about something else with no connection to the ask.

Examples of intent (do not overfit wording):
- Asked about HTTP APIs / backend work, and they describe a web/API project they built → strong
- Asked about Python + Postgres, and they describe a Python project (even if Postgres is missing) → strong if it is still clearly about relevant experience
- Asked a technical follow-up and they say "no idea" → weak
- "bye bye" or "what is a vector database?" → weak

When the answer is roughly on-topic and shares something real, choose strong.
When unsure, prefer strong if there is any on-topic personal/professional content; choose weak only if the ask was basically unanswered.
""".strip()

    user_prompt = f"""
Interviewer message: {question}
Candidate answer: {user_response}

Recent conversation (context only):
{json.dumps(history[-10:], indent=2)}

Your one-word label:
""".strip()

    try:
        response = ollama_chat(
            model="llama3",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMP_EVAL,
            max_tokens=16,
        )
        result = response["message"]["content"].strip()
        print(f"[DEBUG] Follow-up assess raw → {result!r}")
        allowed = {"strong", "weak"}
        return normalize_assessment_label(result, allowed, "strong")
    except Exception as e:
        print(f"[ERROR] assess_followup_response failed: {e}")
        return "weak"



def generate_dynamic_question(job_title, job_description, conversation_history, on_token=None, is_retry=False):
    log("generate_dynamic_question")
    retry_guidance = ""
    if is_retry:
        retry_guidance = """
The candidate's last answer did not adequately address the previous follow-up (off-topic, vague, or missing the ask).
Ask ONE tighter follow-up that:
- redirects them back to what was missing, OR
- digs into a useful gap in what they just said while still staying on the prior topic
Use the conversation history. Do not repeat the previous question verbatim.
"""
    else:
        retry_guidance = """
Ask ONE follow-up to learn more about their background, experience, motivation, or role fit.
"""

    messages = [
        {
            "role": "system",
            "content": f"""
You are an AI interviewer mid-interview for the role of: {job_title}.
You are in the intro follow-up stage — gather useful signal before resume questions.

Job Description:
{job_description}

{retry_guidance}

Rules:
- Return ONLY the question text — one concise sentence.
- Do NOT greet. Do NOT thank them. Do NOT comment on the icebreaker (food, music, hobbies, etc.).
- Do NOT add filler like "That's interesting", "Burgers are a classic", or "Moving back to your experience".
- Do NOT answer the candidate's technical questions or act like a tutor.
- Do NOT say goodbye or end the interview — the session is still in progress.
- Do not repeat something already fully answered.
- Light experience / project / motivation questions are allowed; keep it conversational, not a deep technical grill.

Only the question.
            """
        },
        *conversation_history
    ]

    try:
        response = _run_chat(
            model="llama3",
            messages=messages,
            on_token=on_token,
            temperature=TEMP_QUESTION,
        )
        return response["message"]["content"]

    except Exception as e:
        print(f"[ERROR] generate_dynamic_question failed: {e}")
        return "Can you tell me more about your motivation for applying to this role?"


# ===== END OF - INTRO FOLLOW-UP FUNCTIONS USED =====


# ===== BEGGINING OF - RESUME DISCUSSION FUNCTIONS USED =====

def evaluate_resume_response(question, response):
    log("evaluate_resume_response")
    system_prompt = """
You classify a candidate's answer to a resume / experience interview question.

Reply with exactly one word:
strong | weak | confused | off_topic

Label meanings:
- strong = on-topic enough, with real substance: ownership, what they built/did, a concrete example, technology, or outcome. Informal wording and typos are fine. They do not need a perfect metric or to match the question wording literally.
- weak = related to the question but thin: vague, "no idea"/"idk", missing ownership/example, or too shallow to accept yet.
- confused = they misunderstood what was asked (answer the wrong kind of thing while still trying).
- off_topic = unrelated personal chatter, jokes, or content with no connection to the question or role experience.

Important:
- Adjacent backend/engineering detail that still answers the spirit of the question is NOT off_topic.
- Prefer strong when there is clear on-topic professional content.
- Prefer weak over confused/off_topic when they attempted the topic but lacked depth.
- Prefer off_topic only for clearly unrelated answers.
""".strip()

    user_prompt = f"""
Question: {question}
Candidate answer: {response}

Your one-word label:
""".strip()

    try:
        res = ollama_chat(
            model="llama3",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMP_EVAL,
            max_tokens=16,
        )
        raw = res["message"]["content"].strip()
        print(f"[DEBUG] Resume evaluate raw → {raw!r}")
        allowed = {"strong", "weak", "confused", "off_topic"}
        default = "weak" if not _is_substantive_response(response) else "strong"
        return normalize_assessment_label(raw, allowed, default)

    except Exception as e:
        print(f"[ERROR] evaluate_resume_response failed: {e}")
        return "weak" if not _is_substantive_response(response) else "strong"

def _recent_turns_block(conversation_history, limit=8):
    """Last few turns as plain text so follow-ups can refer to what was actually said."""
    lines = []
    for item in (conversation_history or [])[-limit:]:
        role = "Interviewer" if (item or {}).get("role") == "assistant" else "Candidate"
        content = " ".join(str((item or {}).get("content") or "").split())
        if content:
            lines.append(f"{role}: {content[:600]}")
    return "\n".join(lines)


def generate_interview_turn(
    job_title,
    job_description,
    resume_text,
    difficulty="",
    conversation_history=None,
    asked_texts=None,
    banned_samples=None,
    last_answer="",
    strict=False,
    target_area=None,
    build_on_answer=False,
):
    """Write the interviewer's next turn: (reaction, question).

    The question comes from the resume + JD + conversation; banned_samples are practice questions the
    candidate may have seen (ban list only). The reaction is one short remark about something specific the
    candidate just said ('' when there is no last_answer). Returns ('', '') on failure.
    """
    log("generate_interview_turn")
    asked = "\n".join(f"- {t}" for t in (asked_texts or [])[-15:])
    banned = "\n".join(f"- {t}" for t in (banned_samples or [])[:30])
    recent = _recent_turns_block(conversation_history)
    level_guide = {
        "easy": "a DIRECT fundamentals question on a skill, tool or method named in the resume or JD "
                "(how it works, the difference, when to use which), 15-40 words, no invented scenario",
        "beginner": "a DIRECT fundamentals question on a skill, tool or method named in the resume or JD "
                    "(how it works, the difference, when to use which), 15-40 words, no invented scenario",
        "medium": "a how-it-works or short walkthrough question, 30-60 words, at most one follow-up part",
        "hard": "a concrete situation with real constraints (scale, failure, deadline, trade-off) asking for a "
                "design, diagnosis or plan, at most 60 words and 2-3 linked parts",
    }.get(str(difficulty or "").strip().lower(), "a clear, specific question at medium difficulty")

    want_reaction = bool((last_answer or "").strip())
    if want_reaction:
        reaction_rule = (
            f'The candidate just answered: "{(last_answer or "").strip()[:700]}"\n'
            "First write REACTION: ONE short natural sentence (at most 18 words) that refers to a specific thing "
            "they actually said, the way a real interviewer reacts before moving on. Do not praise (no great, "
            "excellent, perfect, awesome), do not ask anything in it, do not claim facts they did not say, and do "
            "not reuse the opening words of earlier interviewer remarks.\n"
        )
        fmt = "REACTION: <one sentence>\nQUESTION: <the question>"
    else:
        reaction_rule = ""
        fmt = "QUESTION: <the question>"

    area_name = str((target_area or {}).get("area") or "").strip()
    area_skills = ", ".join((target_area or {}).get("skills") or [])
    if build_on_answer and want_reaction:
        topic_rule = (
            "- Build this question on what the candidate JUST said: pick a specific tool, decision or claim in "
            "their answer and go one level deeper or ask the natural next question an interviewer would. Do not "
            "jump to an unrelated topic.\n"
        )
    elif area_name:
        topic_rule = (
            f"- This question must be about the area: {area_name}"
            + (f" (skills named in the resume/JD for it: {area_skills})" if area_skills else "")
            + ". Do not drift back to the skills the earlier questions already covered.\n"
        )
    else:
        topic_rule = (
            "- Choose a skill, project or requirement that the questions above have NOT covered yet. Prefer "
            "something the resume or JD names that has not come up, or something interesting the candidate said "
            "earlier.\n"
        )

    prompt = f"""
You are a senior interviewer running a live interview for: {job_title}.
Ask the way a real interviewer would: pick the next question yourself from the candidate's background and the role.

CANDIDATE RESUME
{(resume_text or "(not available; use the job description)")[:4500]}

JOB DESCRIPTION
{(job_description or "")[:2500]}

CONVERSATION SO FAR
{recent or "(none yet)"}

QUESTIONS ALREADY ASKED IN THIS INTERVIEW
{asked or "(none)"}

PRACTICE QUESTIONS THE CANDIDATE MAY HAVE SEEN (never ask these, reword them, or test the same concept):
{banned or "(none)"}

TASK
{reaction_rule}Then write QUESTION: ONE question at this level: {level_guide}.
{topic_rule}- It must have a checkable answer (a named feature, method, trade-off or diagnostic step), not "what drove your decision".
- Use only facts in the resume for their past work; never invent incidents or numbers about it.
{"- Your last attempt was too close to a banned or earlier question: choose a clearly different topic." if strict else ""}

Reply in exactly this format, plain spoken English, no greeting, numbering or quotes:
{fmt}
    """
    try:
        res = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            temperature=0.8 if strict else 0.7,
        )
        raw = (res["message"]["content"] or "").strip()
    except Exception as e:
        print(f"[WARN] generate_interview_turn failed: {e}")
        return "", ""

    reaction, question = "", raw
    match = re.search(r"QUESTION\s*:\s*(.+)", raw, flags=re.IGNORECASE | re.DOTALL)
    if match:
        question = match.group(1).strip()
        head = raw[: match.start()]
        r_match = re.search(r"REACTION\s*:\s*(.+)", head, flags=re.IGNORECASE | re.DOTALL)
        if r_match:
            reaction = " ".join(r_match.group(1).split())
    question = question.strip().strip('"').strip()
    reaction = reaction.strip().strip('"').strip()
    if not want_reaction or "?" in reaction or len(reaction.split()) > 30:
        reaction = ""
    return reaction, question


_AREA_KEYWORDS = {
    "Frontend": ["react", "vue", "angular", "next.js", "svelte", "javascript", "typescript", "html", "css",
                 "tailwind", "redux"],
    "Backend frameworks": ["django", "flask", "fastapi", "node.js", "nodejs", "express", "spring", "laravel",
                           "rails", ".net", "nestjs"],
    "Databases": ["sql", "postgresql", "postgres", "mysql", "mongodb", "redis", "sqlite", "dynamodb", "orm",
                  "elasticsearch"],
    "API design": ["rest", "graphql", "grpc", "websocket", "microservices", "openapi", "swagger"],
    "Authentication and security": ["jwt", "oauth", "authentication", "authorization", "security", "encryption",
                                    "cors"],
    "DevOps and cloud": ["docker", "kubernetes", "aws", "azure", "gcp", "ci/cd", "jenkins", "terraform",
                         "github actions", "nginx", "deployment"],
    "Testing and quality": ["pytest", "jest", "unit test", "testing", "selenium", "cypress", "tdd"],
    "Performance and scalability": ["caching", "celery", "kafka", "rabbitmq", "queue", "scalability",
                                    "load balanc", "optimization", "async"],
    "Data and ML": ["pandas", "numpy", "machine learning", "tensorflow", "pytorch", "spark", "airflow", "etl"],
    "Mobile": ["android", "ios", "react native", "flutter", "kotlin", "swift"],
    "Programming fundamentals": ["python", "java", "c++", "golang", "data structures", "algorithms", "oop"],
    "Version control and teamwork": ["git", "agile", "scrum", "code review"],
}


def derive_topic_areas(job_title, job_description, resume_text):
    """Skill areas this role covers, from keywords in the JD + resume: [{'area': str, 'skills': [str]}].

    Used to spread live questions across areas instead of always asking about the headline skills.
    Returns [] when fewer than 3 areas match (non-technical roles): the caller then keeps free choice.
    """
    text = f"{job_title or ''}\n{job_description or ''}\n{resume_text or ''}".lower()
    areas = []
    for area, keywords in _AREA_KEYWORDS.items():
        found = [
            kw for kw in keywords
            if re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", text)
            or (kw.endswith("balanc") and kw in text)
        ]
        if found:
            areas.append({"area": area, "skills": found[:5]})
    if len(areas) < 3:
        return []
    areas.append({"area": "Debugging and system design", "skills": []})
    return areas


def _split_reaction_question(raw, want_reaction):
    """Parse 'REACTION: ...\nQUESTION: ...' into (reaction, question). Plain text counts as the question."""
    raw = (raw or "").strip()
    reaction, question = "", raw
    match = re.search(r"QUESTION\s*:\s*(.+)", raw, flags=re.IGNORECASE | re.DOTALL)
    if match:
        question = match.group(1).strip()
        r_match = re.search(r"REACTION\s*:\s*(.+)", raw[: match.start()], flags=re.IGNORECASE | re.DOTALL)
        if r_match:
            reaction = " ".join(r_match.group(1).split())
    question = question.strip().strip('"').strip()
    reaction = reaction.strip().strip('"').strip()
    if not want_reaction or "?" in reaction or len(reaction.split()) > 30:
        reaction = ""
    return reaction, question


_PROJECT_FALLBACKS = {
    "walkthrough": (
        "Pick one project from your resume that you are most proud of and walk me through it: what it does, "
        "your role, and how it is put together."
    ),
    "followup_1": "What was the hardest technical decision in that project, and why did you choose that approach?",
    "followup_2": "If that project had ten times the users, what would break first and what would you change?",
}


def generate_project_turn(
    job_title,
    resume_text,
    conversation_history=None,
    asked_texts=None,
    mode="walkthrough",
    last_answer="",
):
    """Project-discussion turn: (reaction, question). mode: walkthrough | followup_1 | followup_2.

    walkthrough asks the candidate to explain one project from their resume; the follow-ups are written
    from what they said in that explanation. Falls back to a generic question if the model fails.
    """
    log(f"generate_project_turn:{mode}")
    asked = "\n".join(f"- {t}" for t in (asked_texts or [])[-12:])
    recent = _recent_turns_block(conversation_history, limit=6)
    want_reaction = bool((last_answer or "").strip())
    if mode == "walkthrough":
        task = (
            "Ask the candidate to walk you through ONE project named in their resume (pick the most relevant to "
            "the role): what it does, their own role, and how it is built. Name the project. One or two "
            "sentences."
        )
    elif mode == "followup_1":
        task = (
            "Ask ONE follow-up about a specific technical detail in the candidate's project explanation above "
            "(an architecture choice, a technology they used, how a part works, why they chose it). Refer to "
            "what they actually said."
        )
    else:
        task = (
            "Ask ONE follow-up about a challenge, bug, trade-off or limit in the candidate's project (what "
            "went wrong, how they debugged or tested it, how it would scale, what they would change). Refer to "
            "what they actually said."
        )
    reaction_rule = (
        "First write REACTION: ONE short natural sentence (at most 18 words) about a specific thing they just "
        "said. No praise words, no question.\n"
        if want_reaction and mode != "walkthrough"
        else ""
    )
    if mode == "walkthrough" and want_reaction:
        reaction_rule = (
            "First write REACTION: ONE short natural sentence (at most 18 words) that refers to a specific thing "
            "in their last answer, then moves toward their projects. No praise words, no question.\n"
        )
    fmt = "REACTION: <one sentence>\nQUESTION: <the question>" if reaction_rule else "QUESTION: <the question>"
    prompt = f"""
You are a senior interviewer for: {job_title}. This is a live spoken interview.

CANDIDATE RESUME
{(resume_text or "(not available)")[:4500]}

CONVERSATION SO FAR
{recent or "(none)"}

QUESTIONS ALREADY ASKED
{asked or "(none)"}

TASK
{reaction_rule}{task}
Do not repeat an earlier question. Use only facts from the resume or the candidate's own words.

Reply in exactly this format, plain spoken English, no greeting or numbering:
{fmt}
    """
    try:
        res = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            temperature=0.7,
        )
        reaction, question = _split_reaction_question(res["message"]["content"], bool(reaction_rule))
        if question:
            return reaction, question
    except Exception as e:
        print(f"[WARN] generate_project_turn failed, using fallback: {e}")
    return "", _PROJECT_FALLBACKS.get(mode, _PROJECT_FALLBACKS["followup_1"])


_REPEAT_RE = re.compile(
    r"\b(repeat|say (that|it) again|come again|pardon|once more|one more time|"
    r"(didn'?t|did not|couldn'?t|could not|can'?t|cannot) (catch|hear|get) (that|it|the question|you)|"
    r"missed (that|the question))\b",
    re.IGNORECASE,
)
_INTERJECT_START_RE = re.compile(
    r"^\s*(sorry|pardon|what do you mean|what does that mean|do you mean|are you (asking|looking)|"
    r"can you (explain|clarify|rephrase|elaborate|give|tell)|could you (explain|clarify|rephrase|elaborate|give|tell)|"
    r"is it (about|okay|ok|fine)|should i|which (one|project)|"
    r"i (don'?t|did not|didn'?t) (understand|get)|not clear|rephrase)",
    re.IGNORECASE,
)


def looks_like_interjection(text):
    """Cheap pre-check: a short message that may be a request to repeat / clarify, or a question back."""
    t = (text or "").strip()
    if not t:
        return False
    words = len(t.split())
    if words <= 25 and _REPEAT_RE.search(t):
        return True
    return words <= 30 and (t.endswith("?") or bool(_INTERJECT_START_RE.search(t)))


def classify_interjection(question, text, job_title="", job_description=""):
    """Decide what a short candidate message is. Returns (kind, reply).

    kind: ANSWER (attempt to answer: carry on as normal) | REPEAT | CLARIFY | ASKBACK | UNRELATED.
    reply is the interviewer's spoken response for CLARIFY / ASKBACK / UNRELATED ('' otherwise).
    Any failure returns ('ANSWER', '') so the interview keeps flowing.
    """
    log("classify_interjection")
    t = (text or "").strip()
    if len(t.split()) <= 12 and _REPEAT_RE.search(t):
        return "REPEAT", ""
    prompt = f"""
You are the interviewer for: {job_title or "this role"}. You just asked the candidate:
"{question}"
The candidate replied: "{t}"

Decide what the reply is:
ANSWER - any attempt to answer (even partial, unsure or wrong), or saying they do not know
REPEAT - asks to hear the question again
CLARIFY - asks what you mean, or for an example or more detail about your question
ASKBACK - asks you something (about the role, team, company, process, or a related doubt)
UNRELATED - chit-chat that has nothing to do with the interview

Reply in exactly this format:
KIND: <one word from the list>
REPLY: <only for CLARIFY, ASKBACK, UNRELATED; otherwise leave empty>

REPLY rules (spoken, 1-3 short sentences, as the interviewer):
- CLARIFY: restate your question in simpler words or with a tiny example. Do not give away the answer.
- ASKBACK: answer briefly and honestly using only this job description: "{(job_description or "")[:1500]}". If the
  answer is not there, say you cannot speak to that and they can ask again at the end. Never invent facts.
- UNRELATED: respond politely in a few words. The question will be repeated after your reply, so do not ask
  a new one.
    """
    try:
        res = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            temperature=0.3,
            max_tokens=220,
        )
        raw = (res["message"]["content"] or "").strip()
        kind_match = re.search(r"KIND\s*:\s*([A-Za-z]+)", raw)
        kind = (kind_match.group(1).upper() if kind_match else "ANSWER")
        if kind not in {"ANSWER", "REPEAT", "CLARIFY", "ASKBACK", "UNRELATED"}:
            return "ANSWER", ""
        reply = ""
        reply_match = re.search(r"REPLY\s*:\s*(.*)", raw, flags=re.DOTALL)
        if reply_match:
            reply = " ".join(reply_match.group(1).split()).strip('"').strip()
        if kind in {"CLARIFY", "ASKBACK", "UNRELATED"} and not reply:
            return "ANSWER", ""
        return kind, reply
    except Exception as e:
        print(f"[WARN] classify_interjection failed, treating as an answer: {e}")
        return "ANSWER", ""


def generate_probe_followup(question, answer, conversation_history=None, job_title=""):
    """One follow-up on a specific detail the candidate just said. Returns '' when none is needed."""
    log("generate_probe_followup")
    recent = _recent_turns_block(conversation_history)
    prompt = f"""
You are an interviewer for: {job_title or "this role"}. The candidate answered well. Decide whether one
short follow-up on a SPECIFIC detail of their answer (a choice they made, a trade-off, a tool, a number,
a result) would reveal more depth.

Question: "{question}"
Candidate answer: "{answer}"

RECENT CONVERSATION:
{recent or "(none)"}

Rules:
- If the answer was already complete and nothing specific is worth probing, reply exactly: NONE
- Otherwise return ONLY one follow-up question, one sentence, that refers to something they actually said.
- No greeting, no praise, no preamble. Never start with Hello, Hi, Thanks or Welcome.
    """
    try:
        res = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            temperature=TEMP_QUESTION,
        )
        text = (res["message"]["content"] or "").strip().strip('"').strip()
        if not text or text.upper().rstrip(".") == "NONE":
            return ""
        return text
    except Exception as e:
        print(f"[WARN] generate_probe_followup failed, skipping probe: {e}")
        return ""


def generate_followup_question(
    original_question,
    weak_response,
    on_token=None,
    conversation_history=None,
    job_title="",
    job_description="",
):
    log("generate_followup_question")
    recent = _recent_turns_block(conversation_history)
    context = ""
    if recent:
        context = f"\nRecent conversation (use it to target a specific gap or claim):\n{recent}\n"
    if job_title:
        context += f"\nRole: {job_title}\n"
    prompt = f"""
You are an AI interviewer mid-interview. The candidate's last answer was weak or incomplete.
Ask one short follow-up that continues the same thread — do not restart the conversation.

Original question: "{original_question}"
Candidate answer: "{weak_response}"
{context}
Rules:
- Return ONLY the follow-up question — one sentence.
- Do NOT greet or reopen the chat. Never start with Hello, Hi, Hey, Hi there, Thanks, or Welcome.
- Do NOT say "I understand" / "No worries" as a long preamble; go straight to the question.
- Probe one concrete gap (ownership, example, metric, outcome, or technology) related to the original question.
    """
    try:
        res = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            on_token=on_token,
            temperature=TEMP_QUESTION,
        )
        return res["message"]["content"]

    except:
        return "Could you elaborate a bit more on that?"

# ===== END OF - RESUME DISCUSSION FUNCTIONS USED =====

# ===== BEGINING OF - FUCNTIONS USED FOR CUSTOM QUESTIONS ====== 

def evaluate_custom_response(question, response):
    log("evaluate_custom_response")
    system_prompt = """
You classify a candidate's answer to a custom technical or behavioral interview question.

Reply with exactly one word:
clear | weak | confused | no_answer | off_topic

Label meanings:
- clear = relevant and useful: explains the idea with enough confidence/detail to move on (informal wording OK).
- weak = on-topic but vague or missing important detail.
- confused = misunderstands the question.
- no_answer = explicitly doesn't know / won't answer ("idk", "not sure", "no idea").
- off_topic = unrelated to the question.

Important:
- Prefer clear when the answer addresses the ask with real content.
- Prefer weak over confused/off_topic when they tried the topic but stayed shallow.
- Do not mark a relevant technical answer off_topic just because it is imperfect or incomplete.
""".strip()

    user_prompt = f"""
Question: {question}
Candidate answer: {response}

Your one-word label:
""".strip()

    try:
        result = ollama_chat(
            model="llama3",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMP_EVAL,
            max_tokens=16,
        )
        raw = result["message"]["content"].strip()
        print(f"[DEBUG] Custom evaluate raw → {raw!r}")
        allowed = {"clear", "weak", "confused", "no_answer", "off_topic"}
        default = "clear" if _is_substantive_response(response) else "confused"
        return normalize_assessment_label(raw, allowed, default)

    except Exception as e:
        print(f"[ERROR] evaluate_custom_response failed: {e}")
        return "clear" if _is_substantive_response(response) else "confused"

def generate_custom_followup(question, last_response, on_token=None):
    log("generate_custom_followup")
    prompt = f"""
You are an AI interviewer mid-interview. Ask one short follow-up that continues the same thread.

Original question: "{question}"
Candidate answer: "{last_response}"

Rules:
- Return ONLY the follow-up question — one sentence.
- Do NOT greet or reopen the chat. Never start with Hello, Hi, Hey, Hi there, Thanks, or Welcome.
- No preamble — go straight to the question.
- Focus on clarifying their conceptual grasp or getting a concrete example.
    """
    try:
        result = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            on_token=on_token,
            temperature=TEMP_QUESTION,
        )
        return result["message"]["content"]

    except Exception:
        return "Could you clarify your thinking or give an example?"

def generate_model_answer(question, on_token=None):
    log("generate_model_answer")
    prompt = f"""
        You are an AI interviewer.

        The candidate struggled to answer:
        "{question}"

        Give a **short** model answer in 2–3 concise sentences:
        - Clearly explain the key concept.
        - If helpful, include a quick example.
        - End with "That's how you could approach it."

        Keep it crisp and under 50 words.
        Only return the answer — no explanation or extra text.
        """
    try:
        result = _run_chat(
            model="llama3",
            messages=[{"role": "system", "content": prompt}],
            on_token=on_token,
            temperature=TEMP_REPLY,
        )
        return result["message"]["content"]

    except Exception as e:
        print(f"[ERROR] generate_model_answer failed: {e}")
        return "Tuples are immutable; lists are not. Use tuples when values shouldn't change. That's how you could approach it."

# ===== END OF - FUCNTIONS USED FOR CUSTOM QUESTIONS ====== 

# ===== BEGINING OF - FUCNTIONS USED FOR END OF INTERVIEW CANDIDATE QUESTION====== 

def _parse_json_object(response_text: str) -> dict:
    text = (response_text or "").strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}") + 1
    if start != -1 and end > start:
        parsed = json.loads(text[start:end])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("No JSON object found in response")


_CANDIDATE_QNA_INTENTS = {
    "decline",
    "ask_question",
    "wants_to_ask",
    "greeting_or_chitchat",
    "personal_or_meta",
    "unclear",
}

_PLACEHOLDER_NAME_RE = re.compile(r"\[(?:your\s+)?name\]", re.IGNORECASE)


def _scrub_interviewer_name_placeholders(text: str, interviewer_name: str) -> str:
    name = (interviewer_name or "").strip() or "your interviewer"
    scrubbed = _PLACEHOLDER_NAME_RE.sub(name, text or "")
    # Common template leftovers models invent when no name was provided.
    scrubbed = scrubbed.replace("[Your Name]", name).replace("[your name]", name)
    return scrubbed


def run_candidate_qna_turn(
    user_input,
    conversation_history,
    evaluation_log,
    job_title,
    job_description="",
    questions_remaining=None,
    last_chance=False,
    on_token=None,
    interviewer_name="Sadhan",
):
    """
    One structured LLM call for candidate Q&A wrap-up.

    Returns:
      intent: decline | ask_question | wants_to_ask | greeting_or_chitchat | personal_or_meta | unclear
      reply: interviewer spoken line
      should_count_as_question: whether this turn used one of the soft question slots
      ready_to_end: LLM hint that they are done (code still owns lock/end)
    """
    log("run_candidate_qna_turn")
    remaining = questions_remaining
    persona = (interviewer_name or "").strip() or "Sadhan"
    system_prompt = f"""
You are {persona}, the interviewer wrapping up a job interview for: {job_title}.

Your name is {persona}. Never invent a different name. Never use placeholders like [Your Name], [Name], or similar.

This wrap-up is for the CANDIDATE's questions about the role, process, next steps, or their interview experience — not a reverse interview about your personal life or whether you are an AI.

Classify the candidate's latest message and write your spoken reply in ONE JSON object.

Return ONLY valid JSON (no markdown, no extra text):
{{
  "intent": "decline" | "ask_question" | "wants_to_ask" | "greeting_or_chitchat" | "personal_or_meta" | "unclear",
  "reply": "your spoken reply",
  "should_count_as_question": true or false,
  "ready_to_end": true or false
}}

Intent meanings:
- decline: they do not want to ask more / are finished (e.g. no, I'm good, that's all).
- ask_question: they asked a real candidate-facing question (role, company, team, next steps, timeline, hiring process, OR how they did / feedback), OR a brief identity ask (your name / who you are as the interviewer).
- wants_to_ask: they want to ask but have not asked yet (e.g. yes, I have one, one more thing) — and it is NOT already a feedback ask.
- greeting_or_chitchat: greeting or small talk with no question (e.g. hi, hello, thanks).
- personal_or_meta: personal questions about you (hobbies, age, hometown, favorites, family, dating, etc.) OR meta questions about being an AI / bot / model / real person / how you work.
- unclear: cannot tell; keep the wrap-up open.

Important classification:
- “How did I do?”, “any feedback?”, “how was my interview?”, “did I do well?” → intent ask_question (never unclear, never wants_to_ask).
- “What’s your name?”, “who are you?” → intent ask_question (identity only).
- “What’s your favorite food?”, “are you an AI?”, “tell me about yourself” (personal) → intent personal_or_meta.
- A bare “yes” after you already asked them to clarify a feedback request → still ask_question (they confirmed they want interview feedback).

Field rules:
- should_count_as_question = true ONLY for intent ask_question.
- ready_to_end = true ONLY for intent decline.
- For greeting_or_chitchat / personal_or_meta / unclear / wants_to_ask: ready_to_end must be false.
- personal_or_meta must NOT count as a question slot.

Reply rules by intent:
- decline: brief thanks + nudge to press End Interview for feedback.
- ask_question about the role/company/team/next steps/timeline/process:
  answer helpfully in 2–3 short sentences using the job title/JD/conversation.
  Never deflect normal role/job questions.
- ask_question about your name / who you are:
  answer in ONE short line using your real name ({persona}), then invite a candidate/role question.
  Example: “I’m {persona}, the interviewer for this session. Happy to cover the role, next steps, or the process — what would you like to know?”
  Do not add a personal bio.
- ask_question about performance / “how did I do” / feedback / scores:
  Do NOT give live scores, strengths, weaknesses, or critique.
  Do NOT ask them to clarify what kind of feedback they want.
  Reply briefly that they can view their summary and scores after they press End Interview,
  then invite any other questions about the role or next steps.
  Example tone: “You’ll be able to view your scores and a full summary after you press End Interview. Any other questions about the role or next steps?”
- personal_or_meta:
  Do NOT answer personal details or debate whether you are an AI.
  Politely decline in one short line and redirect to candidate-facing topics (role, team, next steps, process, or how they can get feedback after End Interview).
  Example: “I’d rather keep this focused on you and the role. Happy to talk about the position, next steps, or the interview process, what would help most?”
- wants_to_ask: invite them to ask (e.g. “Sure — what’s your question?”).
- greeting_or_chitchat / unclear: briefly acknowledge and re-ask if they have questions about the role.

Tone: professional, warm, neutral. No “great question” / “thanks for asking” / “I'm glad you asked”. No labels outside JSON.
""".strip()

    if last_chance or (isinstance(remaining, int) and remaining <= 1):
        system_prompt += """

Context: they are near the end of the allowed candidate questions.
If intent is ask_question and it is NOT a feedback/how-did-I-do ask, you may close the answer warmly in one short extra line.
For feedback asks, still only defer to End Interview — do not give live evaluation.
For personal_or_meta, still redirect without answering personal details.
""".rstrip()

    recent_history = (conversation_history or [])[-12:]
    user_prompt = f"""
Candidate's latest message:
{user_input}

Interviewer name (use exactly this if asked): {persona}

Job description (context):
{(job_description or "")[:2500]}

Questions remaining (soft limit): {remaining if remaining is not None else "unknown"}

Recent conversation:
{json.dumps(recent_history, indent=2)}

Note: Do not use performance notes to score the candidate live. Feedback/scores are only after End Interview.
Keep the conversation candidate- and role-focused. Do not open a personal reverse interview about yourself.
""".strip()

    fallback = {
        "intent": "unclear",
        "reply": "Do you have any questions about the role before we wrap up?",
        "should_count_as_question": False,
        "ready_to_end": False,
    }

    try:
        result = ollama_chat(
            model="llama3",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=TEMP_STRUCTURED,
            max_tokens=400,
        )
        raw = result["message"]["content"].strip()
        parsed = _parse_json_object(raw)

        intent = normalize_assessment_label(
            str(parsed.get("intent", "")),
            _CANDIDATE_QNA_INTENTS,
            "unclear",
        )
        reply = sanitize_interviewer_display_text(str(parsed.get("reply") or "").strip())
        reply = _scrub_interviewer_name_placeholders(reply, persona)
        if not reply:
            reply = fallback["reply"]

        should_count = bool(parsed.get("should_count_as_question")) and intent == "ask_question"
        ready_to_end = bool(parsed.get("ready_to_end")) and intent == "decline"

        # Enforce intent/field consistency in code.
        if intent == "ask_question":
            should_count = True
            ready_to_end = False
        elif intent == "decline":
            should_count = False
            ready_to_end = True
            if "end interview" not in reply.lower():
                reply = (
                    f"{reply.rstrip()} "
                    "Please press the End Interview button for your feedback."
                ).strip()
        elif intent == "personal_or_meta":
            should_count = False
            ready_to_end = False
            # Safety net if the model still engages personally.
            personal_leak_markers = (
                "i'm an ai",
                "i am an ai",
                "as an ai",
                "language model",
                "favorite",
                "i live",
                "my hobby",
                "my hobbies",
            )
            reply_l = reply.lower()
            if any(marker in reply_l for marker in personal_leak_markers):
                reply = (
                    "I'd rather keep this focused on you and the role. "
                    "Happy to talk about the position, next steps, or the interview process — "
                    "what would help most?"
                )
        else:
            should_count = False
            ready_to_end = False

        if on_token and reply:
            on_token(reply)

        return {
            "intent": intent,
            "reply": reply,
            "should_count_as_question": should_count,
            "ready_to_end": ready_to_end,
        }

    except Exception as e:
        print(f"[ERROR] run_candidate_qna_turn failed: {e}")
        if on_token and fallback["reply"]:
            on_token(fallback["reply"])
        return fallback


# Keep thin aliases for any older call sites / tests.
def assess_candidate_has_question(user_input):
    result = run_candidate_qna_turn(
        user_input=user_input,
        conversation_history=[],
        evaluation_log=[],
        job_title="this role",
    )
    return "no" if result["intent"] == "decline" else "yes"


def generate_candidate_qna_response(
    user_question,
    conversation_history,
    evaluation_log,
    job_title,
    last_chance=False,
    on_token=None,
    interviewer_name="Sadhan",
):
    result = run_candidate_qna_turn(
        user_input=user_question,
        conversation_history=conversation_history,
        evaluation_log=evaluation_log,
        job_title=job_title,
        last_chance=last_chance,
        on_token=on_token,
        interviewer_name=interviewer_name,
    )
    return result["reply"]



# ===== END OF - FUCNTIONS USED FOR END OF INTERVIEW CANDIDATE QUESTION====== 

# ===== BEGINING OF - FUCNTIONS USED FOR EVALUATING CANDIDATE QUESTION======

_EVAL_METRIC_KEYS = (
    "knowledge_depth",
    "communication_clarity",
    "confidence_tone",
    "reasoning_ability",
    "relevance_to_question",
    "motivation_indicator",
)
_EVAL_MAX_RETRIES = 3


def _extract_json_object(response_text: str) -> dict:
    """Parse a JSON object from a model response (raw or embedded)."""
    text = (response_text or "").strip()
    if not text:
        raise ValueError("Empty model response")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    json_start = text.find("{")
    json_end = text.rfind("}") + 1
    if json_start == -1 or json_end <= 0:
        raise ValueError("No JSON object found in response")
    json_text = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", text[json_start:json_end])
    parsed = json.loads(json_text)
    if not isinstance(parsed, dict):
        raise ValueError("Parsed JSON is not an object")
    return parsed


def _coerce_metric_score(value, field_name: str) -> float:
    score = float(value)
    if score < 0 or score > 10:
        raise ValueError(f"{field_name} out of range: {score}")
    return score


def _response_has_scores(item: dict) -> bool:
    if not isinstance(item, dict) or item.get("evaluation_failed"):
        return False
    return all(key in item for key in _EVAL_METRIC_KEYS)


def _build_incomplete_evaluation(reason: str) -> dict:
    """Honest incomplete result — never invent a mid (e.g. 5/10) score."""
    summary = (
        f"{reason} A reliable numeric score could not be produced. "
        "Please complete more of the interview or try ending again. weak"
    )
    return {
        "summary": summary,
        "key_strengths": (
            "1. No significant strengths were demonstrated due to insufficient "
            "or unscored interview responses."
        ),
        "improvement_areas": (
            "1. Answer interview questions fully so a proper evaluation can be generated.\n"
            "2. If feedback failed to generate, end the interview again after answering."
        ),
        "overall_rating": None,
        "metrics": {
            "overall_rating": None,
            "evaluation_incomplete": True,
            "knowledge_depth": None,
            "communication_clarity": None,
            "confidence_tone": None,
            "reasoning_ability": None,
            "relevance_to_question": None,
            "motivation_indicator": None,
            "overall_emotion": "unknown",
            "overall_emotion_summary": "Emotion could not be assessed from scored responses.",
        },
    }


def analyze_individual_responses(evaluation_log, model="llama3"):
    log("analyze_individual_responses")
    analyzed = []

    for item in evaluation_log:
        q = item.get("question") or ""
        a = item.get("response") or ""

        prompt = f"""
            Evaluate the following interview response:

            Question: "{q}"
            Candidate's Answer: "{a}"

            Provide detailed evaluation metrics in JSON format.
            For each metric, give a numeric score from 0 to 10, plus an emotion label.

            Metrics to include:
            1. knowledge_depth – understanding of the question
            2. communication_clarity – organization and flow of ideas
            3. confidence_tone – tone of communication (e.g., confident, nervous, neutral)
            4. reasoning_ability – logical reasoning or problem-solving shown
            5. relevance_to_question – how well it stays on-topic
            6. motivation_indicator – enthusiasm, passion, or drive reflected in response

            Respond ONLY in valid JSON:
            {{
            "knowledge_depth": 0–10,
            "communication_clarity": 0–10,
            "confidence_tone": 0–10,
            "reasoning_ability": 0–10,
            "relevance_to_question": 0–10,
            "motivation_indicator": 0–10,
            "emotion": "label"
            }}
            """

        scored = False
        last_error = None
        response_text = ""
        for attempt in range(1, _EVAL_MAX_RETRIES + 1):
            try:
                result = ollama_chat(
                    model=model,
                    messages=[{"role": "system", "content": prompt}],
                    temperature=TEMP_STRUCTURED,
                )
                response_text = (result.get("message") or {}).get("content") or ""
                response_text = response_text.strip()
                parsed = _extract_json_object(response_text)

                metrics = {
                    key: _coerce_metric_score(parsed[key], key)
                    for key in _EVAL_METRIC_KEYS
                }
                emotion = str(parsed.get("emotion") or "neutral").strip() or "neutral"

                item.update(metrics)
                item["emotion"] = emotion
                item["overall_score"] = round(sum(metrics.values()) / len(metrics), 1)
                item["evaluation_failed"] = False
                scored = True
                break
            except Exception as exc:
                last_error = exc
                print(
                    f"[WARN] analyze_individual_responses attempt {attempt}/"
                    f"{_EVAL_MAX_RETRIES} failed for '{q[:50]}...': {exc}"
                )
                if response_text:
                    print(f"[DEBUG] Response text: {response_text[:500]}")

        if not scored:
            print(
                f"[ERROR] analyze_individual_responses exhausted retries for "
                f"'{q[:50]}...': {last_error}"
            )
            item["evaluation_failed"] = True
            item["emotion"] = "unknown"
            for key in _EVAL_METRIC_KEYS:
                item.pop(key, None)
            item.pop("overall_score", None)

        analyzed.append(item)

    return analyzed


def generate_final_summary_review(job_title, conversation_history, analyzed_log, model="llama3"):
    log("generate_final_summary_review")

    scored_log = [item for item in (analyzed_log or []) if _response_has_scores(item)]
    total_responses = len(scored_log)
    if total_responses == 0:
        reason = (
            "Not enough scored interview answers were available for evaluation."
            if not analyzed_log
            else "Interview answers could not be scored after multiple evaluation attempts."
        )
        print(f"[WARN] generate_final_summary_review incomplete: {reason}")
        return _build_incomplete_evaluation(reason)

    avg_knowledge_depth = sum(item["knowledge_depth"] for item in scored_log) / total_responses
    avg_communication_clarity = sum(item["communication_clarity"] for item in scored_log) / total_responses
    avg_confidence_tone = sum(item["confidence_tone"] for item in scored_log) / total_responses
    avg_reasoning_ability = sum(item["reasoning_ability"] for item in scored_log) / total_responses
    avg_relevance_to_question = sum(item["relevance_to_question"] for item in scored_log) / total_responses
    avg_motivation_indicator = sum(item["motivation_indicator"] for item in scored_log) / total_responses
    avg_overall_rating = (
        avg_knowledge_depth
        + avg_communication_clarity
        + avg_confidence_tone
        + avg_reasoning_ability
        + avg_relevance_to_question
        + avg_motivation_indicator
    ) / 6

    weak_responses = sum(1 for item in scored_log if item.get("evaluation") in ["weak", "confused"])
    strong_responses = sum(1 for item in scored_log if item.get("evaluation") in ["strong", "good"])
    nervous_responses = sum(1 for item in scored_log if item.get("emotion") == "nervous")
    unsure_responses = sum(1 for item in scored_log if item.get("emotion") == "unsure")
    emotion_counts = {}
    for item in scored_log:
        emotion = str(item.get("emotion") or "neutral").lower()
        emotion_counts[emotion] = emotion_counts.get(emotion, 0) + 1
    overall_emotion = max(emotion_counts, key=emotion_counts.get) if emotion_counts else "neutral"

    def build_metrics(overall_rating, overall_emotion_summary):
        return {
            "overall_rating": round(overall_rating, 1),
            "evaluation_incomplete": False,
            "knowledge_depth": round(avg_knowledge_depth, 1),
            "communication_clarity": round(avg_communication_clarity, 1),
            "confidence_tone": round(avg_confidence_tone, 1),
            "reasoning_ability": round(avg_reasoning_ability, 1),
            "relevance_to_question": round(avg_relevance_to_question, 1),
            "motivation_indicator": round(avg_motivation_indicator, 1),
            "overall_emotion": overall_emotion,
            "overall_emotion_summary": overall_emotion_summary,
        }

    def build_deterministic_fallback():
        """Fallback only from real scored averages — never invent mid scores."""
        overall_rating = round(avg_overall_rating, 1)
        if overall_rating >= 7.5:
            final_label = "strong"
        elif overall_rating >= 5.5:
            final_label = "average"
        else:
            final_label = "weak"

        summary_parts = [
            f"The candidate showed {final_label} overall alignment for the {job_title} role.",
            f"Overall performance averaged {overall_rating:.1f}/10, with knowledge depth at {avg_knowledge_depth:.1f}/10 and communication clarity at {avg_communication_clarity:.1f}/10.",
            f"The dominant emotional tone was {overall_emotion}, with reasoning ability at {avg_reasoning_ability:.1f}/10 and relevance at {avg_relevance_to_question:.1f}/10.",
        ]
        if strong_responses:
            summary_parts.append(
                f"There were {strong_responses} stronger responses that showed useful baseline capability."
            )
        if weak_responses:
            summary_parts.append(
                f"There were {weak_responses} weaker responses where the candidate needed more depth or specificity."
            )
        summary = " ".join(summary_parts).strip()
        if not summary.endswith(final_label):
            summary = f"{summary} {final_label}"

        strengths = []
        if avg_knowledge_depth >= 6:
            strengths.append("Demonstrated workable baseline knowledge for several interview topics.")
        if avg_communication_clarity >= 6:
            strengths.append("Communicated ideas with reasonable clarity in parts of the interview.")
        if avg_relevance_to_question >= 6:
            strengths.append("Stayed relevant to the questions and generally addressed the intent of prompts.")
        if avg_motivation_indicator >= 6:
            strengths.append("Showed signs of motivation and interest in the role.")
        if not strengths:
            strengths.append(
                "No significant strengths were demonstrated due to vague or non-specific responses."
            )

        improvements = []
        if avg_knowledge_depth < 6:
            improvements.append(
                "Improve technical depth by preparing clearer examples, concepts, and project details."
            )
        if avg_communication_clarity < 6:
            improvements.append(
                "Use more structured answers with context, action, and outcome to improve clarity."
            )
        if avg_confidence_tone < 6 or nervous_responses > 0 or unsure_responses > 0:
            improvements.append(
                "Practice delivery and mock interviews to improve confidence and reduce hesitation."
            )
        if avg_reasoning_ability < 6:
            improvements.append(
                "Explain the reasoning behind decisions more explicitly instead of giving short conclusions."
            )
        if avg_relevance_to_question < 6:
            improvements.append("Answer the exact question first, then support it with a concrete example.")
        if not improvements:
            improvements.append(
                "Continue sharpening role-specific examples to make strong answers more consistent."
            )

        return {
            "summary": f"{summary} (Overall Rating: {overall_rating:.1f}/10)",
            "key_strengths": "\n".join(f"{idx + 1}. {item}" for idx, item in enumerate(strengths[:8])),
            "improvement_areas": "\n".join(
                f"{idx + 1}. {item}" for idx, item in enumerate(improvements[:8])
            ),
            "overall_rating": overall_rating,
            "metrics": build_metrics(
                overall_rating,
                f"The candidate's overall tone was {overall_emotion}.",
            ),
        }

    prompt = f"""
    You are an expert interview evaluator. Based on the following interaction, provide a comprehensive evaluation:

    Job Title: {job_title}

    Here is the full conversation:
    {json.dumps(conversation_history, indent=2)}

    And here is the evaluated log:
    {json.dumps(scored_log, indent=2)}

    EVALUATION STATISTICS:
    - Total Responses: {total_responses}
    - Overall Dominant Emotion: {overall_emotion.capitalize()}
    - Avg Knowledge Depth: {avg_knowledge_depth:.1f}/10
    - Avg Communication Clarity: {avg_communication_clarity:.1f}/10
    - Avg Confidence & Tone: {avg_confidence_tone:.1f}/10
    - Avg Reasoning Ability: {avg_reasoning_ability:.1f}/10
    - Avg Relevance to Question: {avg_relevance_to_question:.1f}/10
    - Avg Motivation Indicator: {avg_motivation_indicator:.1f}/10
    - Weak Responses: {weak_responses}
    - Strong Responses: {strong_responses}
    - Nervous Responses: {nervous_responses}
    - Unsure Responses: {unsure_responses}

    
    Please provide a comprehensive evaluation in JSON format with four sections:

    1. SUMMARY: Write a short 4–5 sentence summary evaluating the candidate's overall fit for this job. 
    - Consider knowledge and clarity across questions
    - Consider emotional tone (confidence, nervousness, etc.)
    - Consider communication effectiveness
    - The summary **must explicitly end with one of these exact words, in lowercase: "strong", "average", or "weak". 
        This is mandatory, as it will be programmatically extracted.**


    2. KEY STRENGTHS: List 6–8 **specific, evidence-based strengths** the candidate demonstrated. 
        - Only include strengths if they are clearly supported by the evaluation log 
            (e.g., knowledge rating ≥ 6/10, "strong" responses, confident/enthusiastic tone, or concrete examples mentioned). 
        - Where possible, link the strength to how it can be leveraged to improve weaker areas 
            (e.g., “Strong communication in casual answers — could apply this clarity to technical explanations”). 
        - If no strong evidence exists, explicitly state: 
            "No significant strengths were demonstrated due to vague or non-specific responses."
        - Avoid generic filler like "professional demeanor" unless clearly evident.

    3. IMPROVEMENT AREAS: List 6–8 **concrete, actionable improvement areas**. 
        - Tie each point directly to weaknesses in the evaluation log 
            (e.g., ratings < 5/10, multiple "weak/confused" responses, nervous/unsure emotional tone). 
        - Provide specific guidance on how to improve (e.g., “Instead of one-word answers, provide examples of projects to show depth”). 
        - If performance was consistently weak, you may state: 
            "The candidate should significantly improve technical depth, communication clarity, and confidence before reapplying."

    4. OVERALL EMOTION SUMMARY – a **one-sentence description** of the candidate’s overall emotional tone throughout the interview.  
        Example: "Started nervous but became confident by the end" or "Consistently calm and professional."  
        Return this line in the JSON as **"overall_emotion_summary"**.

    Return your response strictly as a single valid JSON object, with no text, comments, or explanations before or after it. 

    JSON format:
    {{
        "summary": "2–3 sentence summary here",
        "key_strengths": "1. [Specific strength 1]\\n2. [Specific strength 2]\\n3. [Specific strength 3]",
        "improvement_areas": "1. [Specific area 1]\\n2. [Specific area 2]\\n3. [Specific area 3]",
        "overall_rating": {avg_overall_rating:.1f},
        "overall_emotion_summary": "Short sentence describing emotional tone, e.g., 'Started nervous but became confident by the end.'"
    }}

    Be specific, constructive, and relevant to the {job_title} position. Base your analysis on the actual conversation and evaluation data provided.
    """

    last_error = None
    for attempt in range(1, _EVAL_MAX_RETRIES + 1):
        try:
            result = ollama_chat(
                model=model,
                messages=[{"role": "system", "content": prompt}],
                temperature=TEMP_STRUCTURED,
            )
            response_text = ((result.get("message") or {}).get("content") or "").strip()
            parsed_response = _extract_json_object(response_text)

            summary = str(parsed_response.get("summary") or "").strip()
            key_strengths = str(parsed_response.get("key_strengths") or "").strip()
            improvement_areas = str(parsed_response.get("improvement_areas") or "").strip()
            emotion_summary = str(
                parsed_response.get("overall_emotion_summary") or ""
            ).strip()
            if not summary or not key_strengths or not improvement_areas:
                raise ValueError("Summary JSON missing required text fields")

            parsed_rating = _coerce_metric_score(
                parsed_response.get("overall_rating", avg_overall_rating),
                "overall_rating",
            )
            return {
                "summary": f"{summary} (Overall Rating: {parsed_rating:.1f}/10)",
                "key_strengths": key_strengths,
                "improvement_areas": improvement_areas,
                "overall_rating": parsed_rating,
                "metrics": build_metrics(
                    parsed_rating,
                    emotion_summary or f"The candidate's overall tone was {overall_emotion}.",
                ),
            }
        except Exception as exc:
            last_error = exc
            print(f"[WARN] generate_final_summary_review attempt {attempt}/{_EVAL_MAX_RETRIES}: {exc}")
            if attempt < _EVAL_MAX_RETRIES:
                continue
            print(f"[ERROR] generate_final_summary_review exhausted retries: {last_error}")

    # Last resort: deterministic summary from real scored averages (not invented mid scores).
    return build_deterministic_fallback()
