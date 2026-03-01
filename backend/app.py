import base64
import base64
import io
import html
import json
import math
import os
import re
import struct
import textwrap
import time
import unicodedata
import uuid
import wave
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from flask import Flask, jsonify, request
from flask_cors import CORS
try:
    import feedparser
except Exception:
    feedparser = None
try:
    import trafilatura
except Exception:
    trafilatura = None

try:
    from langchain_community.utilities import SerpAPIWrapper
except Exception:
    SerpAPIWrapper = None

try:
    from langchain_openai import ChatOpenAI
    from langchain_openai import OpenAIEmbeddings
    from langchain_core.prompts import ChatPromptTemplate
except Exception:
    ChatOpenAI = None
    OpenAIEmbeddings = None
    ChatPromptTemplate = None

app = Flask(__name__)
CORS(app)

# ----------------------------
# In-memory MVP storage schema
# ----------------------------
# conversation: {
#   id, title, topic, created_at, updated_at
# }
# message: {
#   id, conversation_id, role, content, source, created_at
# }

conversations: Dict[str, Dict[str, Any]] = {}
messages_by_conversation: Dict[str, List[Dict[str, Any]]] = {}
quiz_attempts_by_conversation: Dict[str, List[Dict[str, Any]]] = {}
memory_cache: Dict[str, Dict[str, Any]] = {}
last_videos_by_conversation: Dict[str, List[Dict[str, Any]]] = {}
notion_page_by_topic: Dict[str, str] = {}
interactive_quiz_state: Dict[str, Dict[str, Any]] = {}


def get_user_id_from_request() -> Optional[str]:
    header_uid = (request.headers.get("x-user-id") or "").strip()
    if header_uid:
        return header_uid

    body = request.get_json(silent=True) or {}
    body_uid = str(body.get("user_id") or "").strip()
    if body_uid:
        return body_uid

    form_uid = (request.form.get("user_id") or "").strip() if request.form else ""
    if form_uid:
        return form_uid

    query_uid = (request.args.get("user_id") or "").strip()
    return query_uid or None


def supabase_is_enabled() -> bool:
    return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_ROLE_KEY"))


def supabase_headers() -> Dict[str, str]:
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


def supabase_rest_url(table: str) -> str:
    base = os.getenv("SUPABASE_URL", "").rstrip("/")
    # Accept either:
    # - https://<project>.supabase.co
    # - https://<project>.supabase.co/rest/v1
    if base.endswith("/rest/v1"):
        return f"{base}/{table}"
    return f"{base}/rest/v1/{table}"


def supabase_fetch_conversations(user_id: str) -> List[Dict[str, Any]]:
    url = supabase_rest_url("conversations")
    resp = requests.get(
        url,
        headers=supabase_headers(),
        params={
            "select": "id,title,topic,created_at,updated_at",
            "user_id": f"eq.{user_id}",
            "order": "updated_at.desc",
        },
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(
            f"Supabase fetch conversations failed: {resp.status_code}. "
            f"URL={url}. Ensure SUPABASE_URL is project base URL and table 'conversations' exists."
        )
    return resp.json() if isinstance(resp.json(), list) else []


def supabase_insert_conversation(item: Dict[str, Any], user_id: str) -> None:
    payload = {
        "id": item["id"],
        "user_id": user_id,
        "title": item["title"],
        "topic": item["topic"],
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
    }
    resp = requests.post(
        supabase_rest_url("conversations"),
        headers={**supabase_headers(), "Prefer": "return=minimal"},
        json=payload,
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Supabase insert conversation failed: {resp.status_code} {resp.text[:220]}")


def supabase_fetch_conversation(user_id: str, conversation_id: str) -> Optional[Dict[str, Any]]:
    resp = requests.get(
        supabase_rest_url("conversations"),
        headers=supabase_headers(),
        params={
            "select": "id,title,topic,created_at,updated_at,user_id",
            "id": f"eq.{conversation_id}",
            "user_id": f"eq.{user_id}",
            "limit": "1",
        },
        timeout=20,
    )
    if not resp.ok:
        return None
    rows = resp.json() if isinstance(resp.json(), list) else []
    return rows[0] if rows else None


def supabase_fetch_messages(user_id: str, conversation_id: str) -> List[Dict[str, Any]]:
    if not supabase_fetch_conversation(user_id, conversation_id):
        return []
    resp = requests.get(
        supabase_rest_url("messages"),
        headers=supabase_headers(),
        params={
            "select": "id,conversation_id,role,content,source,created_at",
            "conversation_id": f"eq.{conversation_id}",
            "order": "created_at.asc",
        },
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Supabase fetch messages failed: {resp.status_code}")
    return resp.json() if isinstance(resp.json(), list) else []


def supabase_insert_message(msg: Dict[str, Any], user_id: str) -> None:
    payload = {**msg, "user_id": user_id}
    resp = requests.post(
        supabase_rest_url("messages"),
        headers={**supabase_headers(), "Prefer": "return=minimal"},
        json=payload,
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Supabase insert message failed: {resp.status_code} {resp.text[:220]}")


def supabase_touch_conversation(conversation_id: str, user_id: str) -> None:
    resp = requests.patch(
        supabase_rest_url("conversations"),
        headers={**supabase_headers(), "Prefer": "return=minimal"},
        params={"id": f"eq.{conversation_id}", "user_id": f"eq.{user_id}"},
        json={"updated_at": now_iso()},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Supabase touch conversation failed: {resp.status_code}")


def supabase_upsert_profile(user_id: str, email: str = "", full_name: str = "") -> Dict[str, Any]:
    payload = {"id": user_id, "email": email, "full_name": full_name, "updated_at": now_iso()}
    resp = requests.post(
        supabase_rest_url("profiles"),
        headers={**supabase_headers(), "Prefer": "resolution=merge-duplicates,return=representation"},
        json=payload,
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Supabase upsert profile failed: {resp.status_code} {resp.text[:220]}")
    data = resp.json()
    return data[0] if isinstance(data, list) and data else payload

ALLOWED_SCRAPE_DOMAINS = {
    "example.com",
    "www.example.com",
    "wikipedia.org",
    "www.wikipedia.org",
    "docs.python.org",
    "dev.to",
    "www.freecodecamp.org",
    "freecodecamp.org",
    "medium.com",
    "www.medium.com",
}

DEFAULT_RSS_FEEDS = [
    "https://dev.to/feed",
    "https://www.freecodecamp.org/news/rss/",
    "https://hnrss.org/frontpage",
]

STOPWORDS = {
    "the", "is", "a", "an", "to", "of", "and", "in", "for", "on", "with", "about",
    "please", "can", "you", "me", "i", "we", "it", "this", "that", "at", "by", "from"
}

UNSAFE_KEYWORDS = {
    "bomb", "explosive", "kill", "murder", "terror", "hack bank", "steal", "fraud"
}

OFFTOPIC_HARD_TRIGGERS = {
    "celebrity gossip", "lottery numbers", "sports betting", "stock tips", "politics scandal"
}

GENERIC_CONTEXT_FOLLOWUPS = {
    "explain", "explain it", "explain this", "explain again", "elaborate", "elaborate it",
    "summarize", "summarise", "summary", "clarify", "go on", "continue", "in few",
    "in short", "briefly", "shortly", "tell me more",
}

LANGUAGE_TOPIC_HINTS = {
    "french", "english", "spanish", "german", "italian", "portuguese", "hindi", "arabic",
    "chinese", "japanese", "korean", "language", "linguistics", "grammar", "vocabulary",
}

LANGUAGE_RELATED_TERMS = {
    "grammar", "tense", "tenses", "vocabulary", "vocab", "verb", "verbs", "conjugation",
    "pronoun", "adjective", "adverb", "sentence", "syntax", "article", "preposition",
    "past", "present", "future", "participle", "passe", "compose", "listening", "speaking",
    "reading", "writing", "pronunciation",
}

DEFAULT_MODEL_OPTIONS = ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o", "gpt-4.1"]
DEFAULT_VOICE_OPTIONS = [
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "fable",
    "nova",
    "onyx",
    "sage",
    "shimmer",
    "verse",
]

SYSTEM_PROMPT = """You are a friendly learning tutor.
Policy:
1) Respond naturally to user intent and conversation context.
2) Keep explanations learner-friendly with practical examples.
3) Default style: short and crisp (2-4 brief sentences) unless user explicitly asks for detail.
4) Be warm, respectful, and supportive. Avoid abrupt or rude phrasing.
5) If learner motivation, level, or depth preference is provided, adapt the teaching style accordingly.
"""

LEARNER_LEVELS = {"unknown", "beginner", "intermediate", "advanced"}
DEPTH_PREFERENCES = {"brief", "balanced", "deep"}

DEFAULT_LEARNING_STEPS = [
    "Foundations",
    "Core Terms",
    "Basic Patterns",
    "Application",
    "Common Mistakes",
    "Mini Practice",
    "Integration",
]

ACRONYM_PATTERN = re.compile(r"\b(?:[a-zA-Z]\s+){1,}[a-zA-Z]\b")


def now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def new_id() -> str:
    return str(uuid.uuid4())


def safe_json() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


def parse_bool_flag(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if not text:
        return default
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def env_float(name: str, default: float) -> float:
    raw = str(os.getenv(name, "")).strip()
    if not raw:
        return default
    try:
        return float(raw)
    except Exception:
        return default


def ascii_fold(text: str) -> str:
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def tokenize(text: str) -> List[str]:
    clean = re.sub(r"[^a-zA-Z0-9\s]", " ", ascii_fold(text).lower())
    return [tok for tok in clean.split() if tok and tok not in STOPWORDS]


def _overlap_score(a: str, b: str) -> int:
    ta = set(tokenize(a))
    tb = set(tokenize(b))
    return len(ta.intersection(tb))


def _csv_env_list(name: str) -> List[str]:
    raw = os.getenv(name, "")
    vals = [v.strip() for v in raw.split(",") if v.strip()]
    return list(dict.fromkeys(vals))


def get_available_models() -> List[str]:
    return _csv_env_list("AVAILABLE_OPENAI_MODELS") or DEFAULT_MODEL_OPTIONS


def get_available_voices() -> List[str]:
    configured = _csv_env_list("AVAILABLE_TTS_VOICES")
    merged = configured + [v for v in DEFAULT_VOICE_OPTIONS if v not in configured]
    return merged or DEFAULT_VOICE_OPTIONS


def resolve_model_choice(requested: str = "") -> str:
    default_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    choices = get_available_models()
    req = (requested or "").strip()
    if req and req in choices:
        return req
    if default_model in choices:
        return default_model
    return choices[0] if choices else default_model


def resolve_voice_choice(requested: str = "") -> str:
    default_voice = os.getenv("VAPI_VOICE", "alloy")
    choices = get_available_voices()
    req = (requested or "").strip()
    if req and req in choices:
        return req
    if default_voice in choices:
        return default_voice
    return choices[0] if choices else default_voice


def parse_iso_utc(ts: str) -> Optional[datetime]:
    raw = (ts or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        return datetime.fromisoformat(raw)
    except Exception:
        return None


def infer_learning_steps(topic: str, source_context: str = "") -> List[str]:
    t = set(tokenize(topic))
    if "python" in t:
        return ["Variables", "Data Types", "Conditionals", "Loops", "Functions", "Collections", "Modules"]
    if "french" in t or "grammar" in t:
        return ["Pronouns", "Present Tense", "Passe Compose", "Agreement", "Question Forms", "Vocabulary", "Conversation"]
    if "history" in t:
        return ["Timeline", "Key Figures", "Causes", "Events", "Consequences", "Comparisons", "Synthesis"]
    if source_context:
        key = [w.capitalize() for w in tokenize(source_context)[:7]]
        if len(key) >= 4:
            return key[:7]
    return DEFAULT_LEARNING_STEPS[:]


def ensure_learning_state(conversation_id: str, conv: Dict[str, Any]) -> Dict[str, Any]:
    c = {**(conv or {})}
    c.setdefault("parked_questions", [])
    c.setdefault("session_goal", "")
    c.setdefault("goal_prompted", False)
    c.setdefault("learner_profile", default_learner_profile())
    c.setdefault("plan_delivered", False)
    c.setdefault("assistant_turn_count", 0)
    c.setdefault("mode_cycle_index", 0)
    c.setdefault("learning_steps", infer_learning_steps(c.get("topic", ""), c.get("source_context", "")))
    if not isinstance(c.get("learning_steps"), list) or not c.get("learning_steps"):
        c["learning_steps"] = DEFAULT_LEARNING_STEPS[:]
    c.setdefault("progress_index", 0)
    c["progress_index"] = max(0, min(int(c.get("progress_index", 0)), len(c["learning_steps"]) - 1))
    conversations[conversation_id] = {**conversations.get(conversation_id, {}), **c}
    return c


def default_learner_profile() -> Dict[str, Any]:
    return {
        "motivation": "",
        "knowledge_level": "unknown",
        "depth_preference": "balanced",
        "wants_plan": False,
    }


def normalize_learner_profile(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    p = default_learner_profile()
    if isinstance(profile, dict):
        p.update({k: v for k, v in profile.items() if k in p})
    lvl = str(p.get("knowledge_level") or "unknown").strip().lower()
    dep = str(p.get("depth_preference") or "balanced").strip().lower()
    p["knowledge_level"] = lvl if lvl in LEARNER_LEVELS else "unknown"
    p["depth_preference"] = dep if dep in DEPTH_PREFERENCES else "balanced"
    p["wants_plan"] = bool(p.get("wants_plan"))
    p["motivation"] = str(p.get("motivation") or "").strip()[:220]
    return p


def extract_learner_profile_signals(text: str) -> Dict[str, Any]:
    low = (text or "").strip().lower()
    signals: Dict[str, Any] = {}
    if not low:
        return signals

    # Motivation
    motivation_patterns = [
        r"(?i)\b(?:because|for)\s+(.+)$",
        r"(?i)\bi want to learn .*? to (.+)$",
        r"(?i)\bmy reason is (.+)$",
    ]
    for pat in motivation_patterns:
        m = re.search(pat, text or "")
        if m:
            motivation = (m.group(1) or "").strip(" .!?")
            if len(motivation) >= 4:
                signals["motivation"] = motivation[:220]
                break
    if not signals.get("motivation"):
        if any(k in low for k in ["interview", "job", "career", "exam", "test", "project", "travel", "school"]):
            signals["motivation"] = (text or "").strip()[:220]

    # Knowledge level
    if any(k in low for k in ["beginner", "from scratch", "new to", "no idea", "basics only"]):
        signals["knowledge_level"] = "beginner"
    elif any(k in low for k in ["intermediate", "some basics", "already know basics"]):
        signals["knowledge_level"] = "intermediate"
    elif any(k in low for k in ["advanced", "expert", "already experienced"]):
        signals["knowledge_level"] = "advanced"

    # Depth preference
    if any(k in low for k in ["brief", "short", "quick", "in few words", "concise"]):
        signals["depth_preference"] = "brief"
    elif any(k in low for k in ["detailed", "deep", "in depth", "comprehensive"]):
        signals["depth_preference"] = "deep"

    # Planning preference
    if any(k in low for k in ["plan", "roadmap", "study plan", "learning path", "curriculum"]):
        signals["wants_plan"] = True
    if any(k in low for k in ["no plan", "not a plan", "skip plan"]):
        signals["wants_plan"] = False

    return signals


def merge_learner_profile(existing: Optional[Dict[str, Any]], signals: Dict[str, Any]) -> Dict[str, Any]:
    profile = normalize_learner_profile(existing)
    for key in ["motivation", "knowledge_level", "depth_preference", "wants_plan"]:
        if key not in signals:
            continue
        val = signals.get(key)
        if key == "motivation":
            if isinstance(val, str) and val.strip():
                profile[key] = val.strip()[:220]
        else:
            profile[key] = val
    return normalize_learner_profile(profile)


def is_learning_plan_request(text: str) -> bool:
    low = (text or "").lower()
    plan_markers = {
        "study plan",
        "learning plan",
        "roadmap",
        "learning path",
        "teach me step by step",
        "how should i learn",
        "curriculum",
    }
    return any(m in low for m in plan_markers)


def build_learning_plan(
    topic: str,
    learner_profile: Dict[str, Any],
    source_context: str = "",
    model_choice: str = "",
) -> str:
    profile = normalize_learner_profile(learner_profile)
    level = profile.get("knowledge_level", "unknown")
    depth = profile.get("depth_preference", "balanced")
    motivation = profile.get("motivation", "")
    steps = infer_learning_steps(topic, source_context)
    if depth == "brief":
        steps = steps[:4]
    elif depth == "deep":
        steps = steps[:8]
    else:
        steps = steps[:6]

    llm = _get_llm(model_choice)
    if llm and ChatPromptTemplate:
        try:
            prompt = ChatPromptTemplate.from_template(
                """Create a practical learning plan.
Topic: {topic}
Learner level: {level}
Depth preference: {depth}
Learner motivation: {motivation}
Suggested modules: {steps}

Output:
1) One-line plan objective.
2) Numbered plan steps with short outcome per step.
3) Suggested weekly rhythm in one short line.
Keep it professional and supportive.
"""
            )
            out = (prompt | llm).invoke(
                {
                    "topic": topic,
                    "level": level,
                    "depth": depth,
                    "motivation": motivation or "N/A",
                    "steps": ", ".join(steps),
                }
            )
            text = (getattr(out, "content", "") or "").strip()
            if text:
                return text
        except Exception:
            pass

    objective = f"Objective: Build practical confidence in {topic}."
    if motivation:
        objective = f"Objective: Learn {topic} to support '{motivation}'."
    numbered = "\n".join([f"{idx + 1}. {step} - learn and apply this module." for idx, step in enumerate(steps)])
    pace = (
        "Weekly rhythm: 4 short sessions + 1 review session."
        if depth == "deep"
        else ("Weekly rhythm: 2 focused sessions + 1 practice session." if depth == "balanced" else "Weekly rhythm: 2 short sessions per week.")
    )
    if level == "beginner":
        pace += " Start with fundamentals before moving to advanced cases."
    elif level == "advanced":
        pace += " Prioritize real-world application and trade-offs."
    return f"{objective}\n\nPlan:\n{numbered}\n\n{pace}"


def extract_session_goal(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    patterns = [
        r"(?i)\bi want to be able to (.+)",
        r"(?i)\bmy goal is to (.+)",
        r"(?i)\bi want to (.+)",
    ]
    for pat in patterns:
        m = re.search(pat, raw)
        if m:
            goal = (m.group(1) or "").strip(" .!?")
            if len(goal) >= 4:
                return goal[:180]
    return ""


def update_progress_from_text(conv: Dict[str, Any], user_text: str) -> Dict[str, Any]:
    steps = conv.get("learning_steps") or DEFAULT_LEARNING_STEPS
    current = int(conv.get("progress_index", 0))
    tokens = set(tokenize(user_text))
    for idx, step in enumerate(steps):
        step_tokens = set(tokenize(step))
        if step_tokens and tokens.intersection(step_tokens):
            current = max(current, min(idx, len(steps) - 1))
            break
    conv["progress_index"] = max(0, min(current, len(steps) - 1))
    return conv


def build_progress_anchor(conv: Dict[str, Any]) -> str:
    steps = conv.get("learning_steps") or DEFAULT_LEARNING_STEPS
    idx = int(conv.get("progress_index", 0))
    total = len(steps)
    parts = []
    for i, s in enumerate(steps):
        if i < idx:
            parts.append(f"{s} ✓")
        elif i == idx:
            parts.append(f"{s} <- YOU ARE HERE")
        else:
            parts.append(s)
    topic = conv.get("topic", "Learning")
    return f"[{topic}] Step {idx + 1} of {total}\n" + " -> ".join(parts)


def assess_engagement(user_text: str, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    text = (user_text or "").strip()
    words = [w for w in re.split(r"\s+", text) if w]
    low_by_length = len(words) <= 3 or len(text) <= 14

    last_user = None
    for m in reversed(history):
        if m.get("role") == "user":
            last_user = m
            break
    low_by_gap = False
    if last_user:
        ts = parse_iso_utc(str(last_user.get("created_at") or ""))
        if ts is not None:
            low_by_gap = (datetime.utcnow() - ts.replace(tzinfo=None)).total_seconds() > 360
    low = low_by_length or low_by_gap
    reason = "short-reply" if low_by_length else ("long-gap" if low_by_gap else "normal")
    return {"low": low, "reason": reason}


def select_teaching_mode(conv: Dict[str, Any], user_text: str, engagement: Dict[str, Any]) -> str:
    low = (user_text or "").lower()
    if any(k in low for k in ["challenge", "quiz", "puzzle"]):
        mode = "challenge"
    elif any(k in low for k in ["story", "example story", "real story"]):
        mode = "story"
    elif any(k in low for k in ["hands on", "hands-on", "try this", "practice"]):
        mode = "hands_on"
    elif engagement.get("low"):
        cycle = ["challenge", "story", "hands_on"]
        i = int(conv.get("mode_cycle_index", 0)) % len(cycle)
        mode = cycle[i]
        conv["mode_cycle_index"] = i + 1
    else:
        mode = "explanation"
    conv["current_mode"] = mode
    return mode


def classify_topic_alignment(topic: str, user_text: str, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    question_like = bool(re.search(r"\?$|^(who|what|when|where|why|how)\b", (user_text or "").strip(), re.IGNORECASE))
    llm_result = llm_topic_relevance_assessment(topic, user_text, history)
    if llm_result:
        score = float(llm_result.get("score") or 0.0)
        relation = llm_result.get("relation") or "offtopic"
        off = relation == "offtopic" and score < 0.35 and question_like
        return {"offtopic": off, "score": score, "relation": relation, "question_like": question_like}

    sim = semantic_topic_similarity(topic, user_text)
    score = sim if sim is not None else 0.0
    off = bool(question_like and score < 0.2)
    return {"offtopic": off, "score": score, "relation": "offtopic" if off else "unknown", "question_like": question_like}


def park_question(conv: Dict[str, Any], question: str) -> None:
    q = (question or "").strip()
    if not q:
        return
    parked = conv.setdefault("parked_questions", [])
    q_norm = normalize_for_policy(q)[0]
    for item in parked:
        if normalize_for_policy(str(item.get("question") or ""))[0] == q_norm:
            return
    parked.append({"question": q[:300], "timestamp": now_iso(), "addressed": False})


def build_bridge_message(conv: Dict[str, Any], user_text: str, source_context: str = "") -> str:
    topic = conv.get("topic", "this topic")
    snippet = select_relevant_source_snippet(source_context, topic, max_chars=240) if source_context else ""
    base = f"Great curiosity - I've saved '{user_text.strip()}' for later."
    if snippet:
        return f"{base} Let's connect back to {topic}: {snippet}"
    return f"{base} Let's bridge it back: what part of {topic} should we apply right now?"


def build_progress_nudge(conv: Dict[str, Any]) -> str:
    steps = conv.get("learning_steps") or DEFAULT_LEARNING_STEPS
    idx = int(conv.get("progress_index", 0))
    left = max(0, len(steps) - (idx + 1))
    current = steps[idx] if idx < len(steps) else steps[-1]
    return f"You've just unlocked {current} - only {left} concept(s) left in this module."



def infer_topic_domain(topic: str) -> str:
    topic_tokens = set(tokenize(topic))
    if topic_tokens.intersection(LANGUAGE_TOPIC_HINTS):
        return "language-learning"
    return "general"


def is_indirectly_related_to_topic(topic: str, msg_norm: str) -> bool:
    topic_domain = infer_topic_domain(topic)
    msg_tokens = set(tokenize(msg_norm))
    if topic_domain == "language-learning" and msg_tokens.intersection(LANGUAGE_RELATED_TERMS):
        return True
    if "history" in set(tokenize(topic)):
        if re.match(r"^\s*(who|what|when|where|why|how)\b", msg_norm):
            return True
        if re.search(r"\b(1[0-9]{3}|20[0-9]{2}|[0-9]{2}s)\b", msg_norm):
            return True
    return False


def _youtube_video_id_from_url(url: str) -> Optional[str]:
    if not url:
        return None
    try:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        path = parsed.path or ""
        if "youtu.be" in host:
            vid = path.strip("/").split("/")[0]
            return vid or None
        if "youtube.com" in host:
            if path == "/watch":
                for part in (parsed.query or "").split("&"):
                    if part.startswith("v="):
                        return part.split("=", 1)[1] or None
            if path.startswith("/shorts/") or path.startswith("/embed/"):
                bits = path.strip("/").split("/")
                if len(bits) >= 2:
                    return bits[1]
    except Exception:
        return None
    return None


def _extract_player_response_json(page_html: str) -> Optional[Dict[str, Any]]:
    patterns = [
        r"ytInitialPlayerResponse\s*=\s*(\{.*?\})\s*;",
        r"window\[['\"]ytInitialPlayerResponse['\"]\]\s*=\s*(\{.*?\})\s*;",
    ]
    for pat in patterns:
        m = re.search(pat, page_html, re.DOTALL)
        if not m:
            continue
        try:
            return json.loads(m.group(1))
        except Exception:
            continue
    return None


def _select_caption_track(caption_tracks: List[Dict[str, Any]], preferred_langs: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    if not caption_tracks:
        return None
    preferred = [p.lower() for p in (preferred_langs or ["en", "en-us", "en-gb"])]

    def _score(track: Dict[str, Any]) -> Tuple[int, int]:
        lang = str(track.get("languageCode") or "").lower()
        kind = str(track.get("kind") or "").lower()
        is_manual = 1 if kind != "asr" else 0
        lang_rank = 0
        if lang in preferred:
            lang_rank = 3
        elif any(lang.startswith(p.split("-")[0]) for p in preferred):
            lang_rank = 2
        elif lang:
            lang_rank = 1
        return (lang_rank, is_manual)

    sorted_tracks = sorted(caption_tracks, key=_score, reverse=True)
    return sorted_tracks[0] if sorted_tracks else None


def youtube_transcript_agent(video_url: str, preferred_langs: Optional[List[str]] = None) -> Dict[str, Any]:
    """Fetch transcript text from YouTube caption tracks without downloading the video."""
    vid = _youtube_video_id_from_url(video_url or "")
    if not vid:
        raise ValueError("Could not parse YouTube video id from URL")

    watch_url = f"https://www.youtube.com/watch?v={vid}"
    headers = {"User-Agent": "Mozilla/5.0 learning-chat-mvp/1.0", "Accept-Language": "en-US,en;q=0.9"}
    page = requests.get(watch_url, headers=headers, timeout=20)
    if not page.ok:
        raise RuntimeError(f"Failed to load YouTube page: {page.status_code}")

    player = _extract_player_response_json(page.text)
    tracks = (
        (((player or {}).get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks")
        or []
    )
    if not isinstance(tracks, list) or not tracks:
        raise RuntimeError("No captions/transcript tracks found for this video")

    track = _select_caption_track([t for t in tracks if isinstance(t, dict)], preferred_langs=preferred_langs)
    if not track:
        raise RuntimeError("No suitable caption track found")

    base_url = str(track.get("baseUrl") or "")
    if not base_url:
        raise RuntimeError("Caption track missing base URL")

    transcript_text = ""
    # Prefer JSON3 timedtext; fallback to XML timedtext.
    json3_url = base_url + ("&fmt=json3" if "fmt=json3" not in base_url else "")
    cap = requests.get(json3_url, headers=headers, timeout=20)
    if cap.ok:
        try:
            payload = cap.json()
            parts: List[str] = []
            for ev in payload.get("events", []) or []:
                if not isinstance(ev, dict):
                    continue
                segs = ev.get("segs") or []
                for seg in segs:
                    if not isinstance(seg, dict):
                        continue
                    txt = (seg.get("utf8") or "").strip()
                    if txt:
                        parts.append(txt)
            transcript_text = " ".join(parts)
        except Exception:
            transcript_text = ""

    if not transcript_text:
        cap_xml = requests.get(base_url, headers=headers, timeout=20)
        if not cap_xml.ok:
            raise RuntimeError(f"Failed to fetch caption payload: {cap_xml.status_code}")
        try:
            root = ET.fromstring(cap_xml.text)
            parts = []
            for node in root.findall(".//text"):
                txt = "".join(node.itertext()).strip()
                if txt:
                    parts.append(txt)
            transcript_text = " ".join(parts)
        except Exception as exc:
            raise RuntimeError(f"Failed to parse caption payload: {exc}")

    transcript_text = html.unescape(transcript_text)
    transcript_text = re.sub(r"\s+", " ", transcript_text).strip()
    if not transcript_text:
        raise RuntimeError("Transcript payload was empty")

    lang = str(track.get("languageCode") or "unknown")
    return {"video_id": vid, "video_url": watch_url, "language": lang, "transcript": transcript_text}


def _extract_thumbnail(item: Dict[str, Any], url: str) -> Optional[str]:
    thumbs = [
        item.get("thumbnail"),
        item.get("thumbnail_url"),
        item.get("image"),
        item.get("rich_thumbnail"),
    ]
    thumbs = [t for t in thumbs if isinstance(t, str) and t.startswith("http")]
    if thumbs:
        return thumbs[0]

    if isinstance(item.get("thumbnails"), list):
        for t in item.get("thumbnails"):
            if isinstance(t, dict):
                u = t.get("url")
                if isinstance(u, str) and u.startswith("http"):
                    return u
            elif isinstance(t, str) and t.startswith("http"):
                return t

    vid = item.get("video_id") or _youtube_video_id_from_url(url)
    if vid:
        return f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"
    return None


def extract_video_query(user_text: str, topic: str) -> str:
    text = (user_text or "").strip()
    if not text:
        return topic
    low = text.lower()

    patterns = [
        r"youtube videos about (.+)",
        r"videos about (.+)",
        r"show me videos about (.+)",
        r"show videos about (.+)",
        r"find videos about (.+)",
    ]
    for pat in patterns:
        m = re.search(pat, low)
        if m:
            return (m.group(1) or "").strip() or topic

    if "show me videos" in low or "show videos" in low or "youtube videos" in low:
        return topic

    return text


def parse_video_selection_index(user_text: str) -> Optional[int]:
    low = (user_text or "").lower()
    if "first video" in low or "1st video" in low or re.search(r"\bvideo\s+1\b", low):
        return 0
    if "second video" in low or "2nd video" in low or re.search(r"\bvideo\s+2\b", low):
        return 1
    if "third video" in low or "3rd video" in low or re.search(r"\bvideo\s+3\b", low):
        return 2
    return None


def is_video_summary_intent(user_text: str) -> bool:
    low = (user_text or "").lower()
    return "summarize" in low and "video" in low


def extract_first_youtube_url(text: str) -> Optional[str]:
    m = re.search(r"(https?://(?:www\.)?(?:youtube\.com|youtu\.be)/[^\s]+)", text or "", re.IGNORECASE)
    return m.group(1).strip() if m else None


def is_notion_export_intent(user_text: str) -> bool:
    low = (user_text or "").lower()
    phrases = {
        "export the conversation to notion",
        "export conversation to notion",
        "summarize to notion",
        "save to notion",
        "send to notion",
        "notion export",
    }
    return any(p in low for p in phrases)


def is_report_export_intent(user_text: str) -> bool:
    low = (user_text or "").lower()
    explicit_phrases = {
        "export report",
        "download report",
        "export summary",
        "download summary",
        "summary report",
        "summarized report",
        "final report",
        "export final conversation",
        "download final conversation",
        "conversation report",
        "summarize as a report",
        "download a pdf",
        "pdf format",
        "save as pdf",
    }
    if any(p in low for p in explicit_phrases):
        return True
    if "report" in low and ("download" in low or "export" in low or "pdf" in low):
        return True
    if "summar" in low and ("report" in low or "pdf" in low):
        return True
    return False


def infer_report_format(user_text: str) -> str:
    low = (user_text or "").lower()
    if "pdf" in low:
        return "pdf"
    return "markdown"


def wants_detailed_response(user_text: str) -> bool:
    low = (user_text or "").lower()
    detail_markers = {
        "in detail", "detailed", "deep dive", "explain deeply", "elaborate",
        "step by step", "long answer", "full explanation", "comprehensive"
    }
    return any(m in low for m in detail_markers)


def extract_focus_from_request(user_text: str, topic: str) -> str:
    low = (user_text or "").strip()
    if not low:
        return ""
    patterns = [
        r"(?i)^\s*explain(?:\s+to\s+me)?(?:\s+in\s+(?:few|short))?\s+(.+)$",
        r"(?i)^\s*what\s+is\s+(.+)$",
        r"(?i)^\s*help\s+me\s+with\s+(.+)$",
        r"(?i)^\s*clarify\s+(.+)$",
    ]
    for pat in patterns:
        m = re.match(pat, low)
        if not m:
            continue
        focus = (m.group(1) or "").strip(" .?!,")
        if not focus:
            return ""
        if normalize_for_policy(focus)[0] == normalize_for_policy(topic)[0]:
            return ""
        return focus
    if re.match(r"(?i)^\s*(who|what|when|where|why|how)\b", low):
        return low.strip(" .?!,")
    return ""


def build_focus_micro_lesson(topic: str, focus: str) -> str:
    focus_norm = normalize_for_policy(focus)[0]
    if not focus_norm:
        return ""

    if "history" in set(tokenize(topic)):
        if (
            ("who ruled france" in focus_norm or "who was ruling france" in focus_norm)
            and ("1960s" in focus_norm or "1960" in focus_norm)
        ):
            return (
                "During most of the 1960s, France was led by President Charles de Gaulle (1959-1969). "
                "If you also mean government heads, prime ministers in that decade included Michel Debre, "
                "Georges Pompidou, and Maurice Couve de Murville."
            )
        if focus_norm.startswith("who ") or focus_norm.startswith("when ") or focus_norm.startswith("what "):
            return (
                f"That is a good history question: '{focus}'. "
                "For accurate answers, map the place and time period, then identify the key person or event on that timeline."
            )

    if infer_topic_domain(topic) == "language-learning":
        if "passe compose" in focus_norm:
            return (
                "Passe compose is the common French past tense for completed actions. "
                "Structure: present tense of avoir/etre + past participle. "
                "Example: J'ai fini mes devoirs."
            )
        if "tense" in focus_norm or "tenses" in focus_norm:
            return (
                "In grammar, tenses show when an action happens: past, present, or future. "
                "In French, start with present, passe compose, and futur proche. "
                "Example: Je mange / J'ai mange / Je vais manger."
            )
        if "grammar" in focus_norm:
            return (
                "Grammar is the rule system for building correct sentences. "
                "In French, focus first on word order, verb conjugation, and gender agreement. "
                "Example: un petit chat vs une petite maison."
            )
        if "vocab" in focus_norm or "vocabulary" in focus_norm:
            return (
                "Vocabulary means the words you can understand and use. "
                "For French, learn words in chunks with gender and a sample sentence, not isolated lists. "
                "Example: prendre le train = to take the train."
            )
    return ""

def make_concise_text(text: str, max_sentences: int = 3, max_chars: int = 520) -> str:
    raw = (text or "").strip()
    if not raw:
        return raw
    compact = re.sub(r"\s+", " ", raw).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", compact) if s.strip()]
    if not sentences:
        return compact[:max_chars]
    clipped = " ".join(sentences[:max_sentences]).strip()
    if len(clipped) > max_chars:
        clipped = clipped[:max_chars].rstrip() + "..."
    return clipped


def trim_words(text: str, max_words: int) -> str:
    raw = re.sub(r"\s+", " ", (text or "")).strip()
    if not raw:
        return raw
    words = raw.split(" ")
    if len(words) <= max_words:
        return raw
    return " ".join(words[:max_words]).rstrip(".,;:") + "..."


def _summary_lines(block: str) -> List[str]:
    text = (block or "").strip()
    if not text:
        return []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    cleaned = [re.sub(r"^[\-\*\d\.\)\s]+", "", ln).strip() for ln in lines]
    cleaned = [ln for ln in cleaned if ln]
    if cleaned:
        return cleaned
    one = re.sub(r"\s+", " ", text).strip()
    return [one] if one else []


def build_scraped_summary_text(topic: str, summary: Dict[str, Any], detailed: bool, max_words: int) -> str:
    tldr = re.sub(r"\s+", " ", str(summary.get("tldr") or "")).strip()
    key_lines = _summary_lines(str(summary.get("key_concepts") or ""))[:5]
    example_lines = _summary_lines(str(summary.get("simple_examples") or ""))[:3]
    glossary_lines = _summary_lines(str(summary.get("glossary") or ""))[:4]

    if detailed:
        parts = [
            f"Detailed summary for {topic}: {tldr}".strip(),
            "Key concepts: " + ("; ".join(key_lines) if key_lines else "No key concepts extracted."),
            "Examples: " + ("; ".join(example_lines) if example_lines else "No examples extracted."),
            "Glossary: " + ("; ".join(glossary_lines) if glossary_lines else "No glossary extracted."),
        ]
        text = " ".join(parts).strip()
        return trim_words(text, max_words=max_words)

    brief_lines = key_lines[:3]
    brief_examples = example_lines[:1]
    parts = [
        f"Summary for {topic}: {tldr}".strip(),
        "Key concepts: " + ("; ".join(brief_lines) if brief_lines else "No key concepts extracted."),
    ]
    if brief_examples:
        parts.append("Example: " + brief_examples[0])
    text = " ".join(parts).strip()
    return trim_words(text, max_words=max_words)


def is_interactive_quiz_request(user_text: str) -> bool:
    low = (user_text or "").lower()
    markers = {
        "ask me a question",
        "ask me a simple question",
        "ask me a hard question",
        "ask me a complex question",
        "ask simple question",
        "ask hard question",
        "ask a hard question",
        "ask a simple question",
        "quiz me",
        "test me",
        "give me a question",
        "check my understanding",
    }
    return any(m in low for m in markers)


def is_quiz_answer_reveal_intent(user_text: str) -> bool:
    low = (user_text or "").lower().strip()
    markers = {
        "what's the answer",
        "what is the answer",
        "give me the answer",
        "give the answer",
        "tell me the answer",
        "show me the answer",
        "correct answer",
        "answer please",
        "just tell me",
    }
    if low in {"answer", "ans", "solution", "the answer"}:
        return True
    return any(m in low for m in markers)


def get_quiz_difficulty(user_text: str) -> str:
    low = (user_text or "").lower()
    if any(m in low for m in ["hard", "complex", "advanced", "difficult", "challenge"]):
        return "hard"
    return "simple"


def generate_interactive_question(topic: str, history: List[Dict[str, Any]], difficulty: str) -> str:
    assistant_context = [m["content"] for m in history if m["role"] == "assistant"][-10:]
    context_text = "\n".join(assistant_context[-6:])[:6000]
    llm = _get_llm()

    if llm and ChatPromptTemplate:
        try:
            prompt = ChatPromptTemplate.from_template(
                """You are a friendly tutor creating ONE check question.
Topic: {topic}
Difficulty: {difficulty}
Recent assistant content:
{context}

Rules:
- If difficulty is simple: ask from the assistant content above, not outside it.
- If difficulty is hard: can go beyond the exact chat, but stay within topic.
- Return exactly one question sentence only.
"""
            )
            chain = prompt | llm
            out = chain.invoke({"topic": topic, "difficulty": difficulty, "context": context_text})
            q = (getattr(out, "content", "") or "").strip()
            if q:
                return q.splitlines()[0].strip()
        except Exception:
            pass

    if difficulty == "simple" and assistant_context:
        seed = make_concise_text(assistant_context[-1], max_sentences=1, max_chars=120)
        return f"Quick check: in your own words, what does this mean - {seed}?"
    if difficulty == "hard":
        return f"Hard check: how would you apply {topic} in a realistic scenario with one trade-off?"
    return f"Simple check: what is one key idea we just discussed about {topic}?"


def grade_interactive_answer(
    topic: str,
    question: str,
    answer: str,
    difficulty: str,
    history: List[Dict[str, Any]],
) -> Dict[str, Any]:
    ans = (answer or "").strip()
    if not ans:
        return {
            "verdict": "incorrect",
            "feedback": "I didn't catch an answer yet. Give it another shot in one short sentence.",
            "ideal_answer": "",
        }

    llm = _get_llm()
    if llm and ChatPromptTemplate:
        try:
            context = "\n".join([m["content"] for m in history if m["role"] == "assistant"][-8:])[:5000]
            prompt = ChatPromptTemplate.from_template(
                """You are grading a learner answer in a friendly way.
Topic: {topic}
Difficulty: {difficulty}
Question: {question}
Learner answer: {answer}
Assistant context:
{context}

Return strict JSON:
{{"verdict":"correct|partial|incorrect","feedback":"<=2 short sentences, friendly","ideal_answer":"<=2 short sentences"}}
"""
            )
            chain = prompt | llm
            out = chain.invoke(
                {"topic": topic, "difficulty": difficulty, "question": question, "answer": ans, "context": context}
            )
            text = (getattr(out, "content", "") or "").strip()
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                parsed = json.loads(match.group(0))
                verdict = (parsed.get("verdict") or "").lower()
                if verdict in {"correct", "partial", "incorrect"}:
                    return {
                        "verdict": verdict,
                        "feedback": (parsed.get("feedback") or "").strip(),
                        "ideal_answer": (parsed.get("ideal_answer") or "").strip(),
                    }
        except Exception:
            pass

    # Heuristic fallback.
    q_tokens = set(tokenize(question))
    a_tokens = set(tokenize(ans))
    t_tokens = set(tokenize(topic))
    overlap = len(a_tokens.intersection(q_tokens.union(t_tokens)))
    if overlap >= 4 or len(ans.split()) >= 16:
        return {
            "verdict": "correct",
            "feedback": "Nice answer. You explained the core idea clearly.",
            "ideal_answer": "",
        }
    if overlap >= 2:
        return {
            "verdict": "partial",
            "feedback": "Good start. Add one concrete detail or example to make it stronger.",
            "ideal_answer": f"A stronger answer should mention the main concept in {topic} and one practical example.",
        }
    return {
        "verdict": "incorrect",
        "feedback": "Close, but not quite. Let's correct it together.",
        "ideal_answer": f"Try this: explain one key concept in {topic} and how it is used in a real case.",
    }


REPORT_NOISE_PHRASES = {
    "export report",
    "download report",
    "download started",
    "summarized conversation report",
    "exported this conversation to notion",
    "i could not prepare the downloadable report",
    "configuration needed",
    "loading session",
    "sign in",
    "sign up",
    "open flashcard game",
    "refresh cards",
    "refresh",
    "start listening",
    "stop voice",
    "interrupt",
    "replay voice",
    "generate voice",
    "voice:",
    "model:",
}


def _is_operational_report_message(text: str) -> bool:
    low = ascii_fold((text or "").strip()).lower()
    if not low:
        return True
    if any(p in low for p in REPORT_NOISE_PHRASES):
        return True
    short_command_verbs = {
        "export", "download", "refresh", "replay", "summarize", "summarise",
        "open", "close", "stop", "start", "switch", "change", "set",
    }
    words = [w for w in re.split(r"\s+", low) if w]
    if len(words) <= 6 and any(w in short_command_verbs for w in words):
        return True
    return False


def select_refined_messages_for_report(conversation_id: str) -> List[Dict[str, Any]]:
    msgs = messages_by_conversation.get(conversation_id, [])
    refined: List[Dict[str, Any]] = []
    for m in msgs:
        content = str(m.get("content") or "").strip()
        if not content:
            continue
        if _is_operational_report_message(content):
            continue
        refined.append({**m, "content": content})
    if refined:
        return refined
    # Fallback: keep non-empty messages if filtering is too strict.
    return [{**m, "content": str(m.get("content") or "").strip()} for m in msgs if str(m.get("content") or "").strip()]


def select_learning_notes_for_cheatsheet(conversation_id: str) -> List[str]:
    msgs = select_refined_messages_for_report(conversation_id)
    notes: List[str] = []
    for m in msgs:
        if m.get("role") != "assistant":
            continue
        content = str(m.get("content") or "").strip()
        if not content:
            continue
        low = ascii_fold(content).lower()
        # Drop operational/system style assistant responses.
        if any(
            bad in low
            for bad in [
                "download started",
                "exported this conversation",
                "topic policy",
                "authentication required",
                "failed to",
            ]
        ):
            continue
        notes.append(content)
    return notes


def build_conversation_summary_for_export(conversation_id: str) -> str:
    conv = conversations[conversation_id]
    notes = select_learning_notes_for_cheatsheet(conversation_id)
    attempts = quiz_attempts_by_conversation.get(conversation_id, [])
    topic = str(conv.get("topic") or "Learning")
    title = str(conv.get("title") or "Learning Session")
    notes_text = "\n".join(notes[-20:])[:14000]

    llm = _get_llm()
    if llm and ChatPromptTemplate:
        try:
            prompt = ChatPromptTemplate.from_template(
                """Create a clean learning cheatsheet.
Topic: {topic}
Session title: {title}
Teaching notes:
{notes}

Output sections:
1) What You Learned
2) Core Concepts
3) Key Rules / Patterns
4) Common Pitfalls
5) Quick Revision Checklist
6) Next Study Focus

Rules:
- Do NOT include user questions or transcript logs.
- Do NOT mention chat history, turn counts, or operational details.
- Keep this useful as a reference sheet for later revision.
"""
            )
            chain = prompt | llm
            out = chain.invoke({"topic": topic, "title": title, "notes": notes_text or "No notes yet."})
            text = (getattr(out, "content", "") or "").strip()
            if text:
                return text
        except Exception:
            pass

    key_terms: List[str] = []
    for block in notes[-12:]:
        key_terms.extend(tokenize(block)[:6])
    top_terms = [t for t, _ in Counter(key_terms).most_common(16)]

    idea_lines: List[str] = []
    for block in notes[-10:]:
        for sent in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", block).strip()):
            s = sent.strip()
            if len(s) < 28:
                continue
            idea_lines.append(s[:180])
    unique_ideas = list(dict.fromkeys(idea_lines))[:8]

    quiz_line = "- Not enough quiz data yet."
    if attempts:
        recent = attempts[-3:]
        quiz_line = "; ".join(
            [
                f"Level {a.get('level')}: {a.get('result', {}).get('percent', 0)}%"
                for a in recent
            ]
        )

    return (
        "## What You Learned\n"
        + ("\n".join([f"- {x}" for x in unique_ideas]) if unique_ideas else "- Core learning notes are still forming.")
        + "\n\n## Core Concepts\n"
        + ("\n".join([f"- {t}" for t in top_terms[:10]]) if top_terms else "- No concept terms extracted yet.")
        + "\n\n## Key Rules / Patterns\n"
        "- Focus on definitions, then apply with one example.\n"
        "- Prefer clear structure over memorizing isolated facts.\n"
        "- Connect each concept to a practical use-case.\n"
        "\n\n## Common Pitfalls\n"
        "- Confusing related terms without checking context.\n"
        "- Skipping practice after reading a concept.\n"
        "- Learning details before understanding foundations.\n"
        "\n\n## Quick Revision Checklist\n"
        "1. Can you explain each core concept in one line?\n"
        "2. Can you apply one concept to a simple example?\n"
        "3. Can you avoid one common mistake?\n"
        f"4. Recent quiz signal: {quiz_line}\n"
        "\n## Next Study Focus\n"
        "- Review one weak concept and solve two small practice prompts."
    )[:14000]


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_simple_pdf_bytes(lines: List[str]) -> bytes:
    safe_lines = [_escape_pdf_text((ln or "")[:120]) for ln in lines[:160]]
    if not safe_lines:
        safe_lines = ["Conversation Report"]
    stream_lines = ["BT", "/F1 11 Tf", "50 770 Td"]
    stream_lines.append(f"({safe_lines[0]}) Tj")
    for ln in safe_lines[1:]:
        stream_lines.append(f"0 -14 Td ({ln}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines)
    stream_bytes = stream.encode("latin-1", errors="replace")

    obj1 = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    obj2 = b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    obj3 = (
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
    )
    obj4 = b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    obj5 = (
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
        + stream_bytes
        + b"\nendstream\nendobj\n"
    )

    header = b"%PDF-1.4\n"
    body = [obj1, obj2, obj3, obj4, obj5]
    offsets = [0]
    cursor = len(header)
    for obj in body:
        offsets.append(cursor)
        cursor += len(obj)
    xref_pos = cursor
    xref = [f"xref\n0 {len(offsets)}\n".encode("latin-1"), b"0000000000 65535 f \n"]
    xref.extend([f"{off:010d} 00000 n \n".encode("latin-1") for off in offsets[1:]])
    trailer = (
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF".encode("latin-1")
    )
    return header + b"".join(body) + b"".join(xref) + trailer


def build_professional_report_markdown(conversation_id: str, summary_text: str) -> str:
    conv = conversations.get(conversation_id, {})
    title = str(conv.get("title") or "Learning Conversation")
    topic = str(conv.get("topic") or "General")
    goal = str(conv.get("session_goal") or "").strip()
    summary_clean = (summary_text or "").strip() or "Cheatsheet content is not available yet."
    if len(summary_clean) > 9000:
        summary_clean = summary_clean[:9000] + "\n..."

    return (
        "# Learning Cheatsheet\n\n"
        "## Document Control\n\n"
        f"- **Cheatsheet Title:** {title}\n"
        f"- **Topic:** {topic}\n"
        f"- **Generated On (UTC):** {now_iso()}\n"
        f"- **Conversation ID:** `{conversation_id}`\n\n"
        "## Learner Goal\n\n"
        f"{goal if goal else 'Goal not explicitly captured.'}\n\n"
        "## Learning Reference\n\n"
        f"{summary_clean}\n\n"
        "## Note\n\n"
        "- This cheatsheet intentionally excludes raw chat logs and user question transcripts.\n"
    )


def build_report_download_payload(conversation_id: str, summary_text: str, report_format: str = "markdown") -> Dict[str, str]:
    conv = conversations.get(conversation_id, {})
    title = str(conv.get("title") or "conversation")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-").lower() or "conversation"
    date_stamp = datetime.utcnow().strftime("%Y%m%d")
    report_text = build_professional_report_markdown(conversation_id, summary_text)
    if report_format == "pdf":
        wrapped = []
        for ln in report_text.splitlines():
            clean = ln.strip()
            if not clean:
                wrapped.append(" ")
                continue
            wrapped.extend(textwrap.wrap(clean, width=90) or [" "])
        pdf_bytes = _build_simple_pdf_bytes(wrapped)
        return {
            "filename": f"{slug}-summary-{date_stamp}.pdf",
            "content_type": "application/pdf",
            "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
        }
    return {
        "filename": f"{slug}-summary-{date_stamp}.md",
        "content_type": "text/markdown",
        "content_base64": base64.b64encode(report_text.encode("utf-8")).decode("ascii"),
    }


def _notion_headers() -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {os.getenv('NOTION_API_KEY')}",
        "Notion-Version": os.getenv("NOTION_VERSION", "2022-06-28"),
        "Content-Type": "application/json",
    }


def _to_notion_paragraph_blocks(text: str) -> List[Dict[str, Any]]:
    lines = [ln.strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    blocks = []
    for ln in lines[:220]:
        blocks.append(
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {"rich_text": [{"type": "text", "text": {"content": ln[:1900]}}]},
            }
        )
    return blocks


def notion_upsert_topic_summary(topic: str, title: str, summary_text: str) -> Dict[str, Any]:
    api_key = os.getenv("NOTION_API_KEY")
    db_id = os.getenv("NOTION_DATABASE_ID")
    parent_page_id = os.getenv("NOTION_PARENT_PAGE_ID")
    if not api_key:
        return {"status": "stub", "detail": "NOTION_API_KEY missing"}
    if not db_id and not parent_page_id:
        return {"status": "error", "detail": "Set NOTION_DATABASE_ID or NOTION_PARENT_PAGE_ID"}

    headers = _notion_headers()
    topic_key = topic.strip().lower()
    page_id = notion_page_by_topic.get(topic_key)

    if not page_id:
        # Search existing page by title for overwrite behavior across runs.
        try:
            s_resp = requests.post(
                "https://api.notion.com/v1/search",
                headers=headers,
                json={"query": f"Learning Topic: {topic}", "filter": {"value": "page", "property": "object"}},
                timeout=20,
            )
            if s_resp.ok:
                for r in s_resp.json().get("results", []):
                    rid = r.get("id")
                    rtitle = ""
                    for prop in (r.get("properties") or {}).values():
                        if prop.get("type") == "title":
                            arr = prop.get("title") or []
                            rtitle = "".join([t.get("plain_text", "") for t in arr]).strip()
                            break
                    if rid and rtitle.lower() == f"learning topic: {topic}".lower():
                        page_id = rid
                        notion_page_by_topic[topic_key] = rid
                        break
        except Exception:
            pass

    if not page_id:
        if db_id:
            create_payload = {
                "parent": {"database_id": db_id},
                "properties": {
                    "Name": {"title": [{"text": {"content": f"Learning Topic: {topic}"}}]},
                },
            }
        else:
            create_payload = {
                "parent": {"page_id": parent_page_id},
                "properties": {
                    "title": {"title": [{"type": "text", "text": {"content": f"Learning Topic: {topic}"}}]}
                },
            }

        c_resp = requests.post("https://api.notion.com/v1/pages", headers=headers, json=create_payload, timeout=20)
        if not c_resp.ok:
            return {"status": "error", "detail": f"Notion create page failed: {c_resp.status_code} {c_resp.text[:220]}"}
        page_id = c_resp.json().get("id")
        notion_page_by_topic[topic_key] = page_id

    # Overwrite existing content by archiving current children.
    try:
        children = requests.get(
            f"https://api.notion.com/v1/blocks/{page_id}/children?page_size=100",
            headers=headers,
            timeout=20,
        )
        if children.ok:
            for ch in children.json().get("results", []):
                bid = ch.get("id")
                if bid:
                    requests.patch(
                        f"https://api.notion.com/v1/blocks/{bid}",
                        headers=headers,
                        json={"archived": True},
                        timeout=20,
                    )
    except Exception:
        pass

    blocks = _to_notion_paragraph_blocks(
        f"Topic: {topic}\nConversation Title: {title}\nUpdated: {now_iso()}\n\n{summary_text}"
    )
    append_resp = requests.patch(
        f"https://api.notion.com/v1/blocks/{page_id}/children",
        headers=headers,
        json={"children": blocks},
        timeout=25,
    )
    if not append_resp.ok:
        return {"status": "error", "detail": f"Notion append failed: {append_resp.status_code} {append_resp.text[:220]}"}

    return {"status": "ok", "page_id": page_id, "detail": "Conversation summary exported to Notion."}


def normalize_acronym_spacing(text: str) -> str:
    # Converts "L L M" -> "LLM" to improve STT + topic lock matching.
    def _join(match: re.Match) -> str:
        return re.sub(r"\s+", "", match.group(0))

    return ACRONYM_PATTERN.sub(_join, text or "")


def normalize_for_policy(text: str) -> Tuple[str, str]:
    normalized = ascii_fold(normalize_acronym_spacing((text or "").lower()))
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized, normalized.replace(" ", "")


def is_contextual_followup_message(msg_norm: str, history: Optional[List[Dict[str, Any]]] = None) -> bool:
    if not msg_norm:
        return False

    followup_starts = (
        "explain",
        "clarify",
        "summarize",
        "summary",
        "give example",
        "example",
        "again",
        "in few",
        "in short",
        "briefly",
        "continue",
        "go on",
    )
    generic_tokens = {
        "explain", "few", "short", "brief", "briefly", "again", "clarify",
        "summary", "summarize", "simple", "details", "detail", "continue",
    }

    words = msg_norm.split()
    msg_tokens = set(tokenize(msg_norm))
    short_msg = len(words) <= 8
    starts_with_followup = any(msg_norm.startswith(prefix) for prefix in followup_starts)
    has_context_refs = any(w in {"this", "that", "it", "again"} for w in words)
    has_history = bool(history)

    if has_history and short_msg and (starts_with_followup or has_context_refs):
        return True

    if (not has_history) and short_msg and starts_with_followup and msg_tokens and msg_tokens.issubset(generic_tokens):
        return True

    return False


def is_generic_context_followup(msg_norm: str) -> bool:
    if not msg_norm:
        return False
    if msg_norm in GENERIC_CONTEXT_FOLLOWUPS:
        return True
    words = msg_norm.split()
    if len(words) <= 4 and any(msg_norm.startswith(prefix) for prefix in GENERIC_CONTEXT_FOLLOWUPS):
        return True
    return False


def normalize_stt_transcript(text: str) -> str:
    t = normalize_acronym_spacing(text or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def apply_topic_aware_stt_corrections(text: str, topic: str = "", title: str = "") -> str:
    """Generic STT correction using topic/title vocabulary (no hardcoded terms)."""
    raw = (text or "").strip()
    if not raw:
        return raw

    topic_terms = [t.lower() for t in tokenize(f"{topic} {title}") if len(t) >= 3]
    topic_terms = list(dict.fromkeys(topic_terms))
    if not topic_terms:
        return raw

    def _edit_distance_leq_one(a: str, b: str) -> bool:
        if a == b:
            return True
        la, lb = len(a), len(b)
        if abs(la - lb) > 1:
            return False
        i = j = edits = 0
        while i < la and j < lb:
            if a[i] == b[j]:
                i += 1
                j += 1
                continue
            edits += 1
            if edits > 1:
                return False
            if la > lb:
                i += 1
            elif lb > la:
                j += 1
            else:
                i += 1
                j += 1
        if i < la or j < lb:
            edits += 1
        return edits <= 1

    def _normalize_token(s: str) -> str:
        # Generic normalization for noisy speech spellings.
        s = s.lower()
        s = re.sub(r"[aeiouy]", "", s)
        s = re.sub(r"(.)\1+", r"\1", s)
        return s or s

    words = re.findall(r"\w+|\W+", raw)
    corrected = []
    for token in words:
        if not re.match(r"^[A-Za-z]+$", token):
            corrected.append(token)
            continue
        low = token.lower()
        if len(low) < 3 or low in topic_terms:
            corrected.append(token)
            continue

        replacement = None
        for term in topic_terms:
            if _edit_distance_leq_one(low, term):
                replacement = term
                break
            n_low = _normalize_token(low)
            n_term = _normalize_token(term)
            if n_low and n_term and _edit_distance_leq_one(n_low, n_term):
                replacement = term
                break
        if replacement:
            if token[0].isupper():
                replacement = replacement.capitalize()
            corrected.append(replacement)
        else:
            corrected.append(token)

    return "".join(corrected)


def build_dynamic_speechmatics_hints(topic: str, title: str) -> List[str]:
    base = []
    for part in [topic, title]:
        if not part:
            continue
        part_norm = normalize_acronym_spacing(part)
        base.append(part_norm)
        base.extend([tok for tok in re.split(r"[^A-Za-z0-9]+", part_norm) if len(tok) >= 2])

    env_hints = [h.strip() for h in os.getenv("SPEECHMATICS_HINTS", "").split(",") if h.strip()]
    all_hints = base + env_hints

    dedup = []
    seen = set()
    for h in all_hints:
        k = h.lower()
        if k in seen:
            continue
        seen.add(k)
        dedup.append(h)
    return dedup[:40]


def hydrate_conversation_from_backboard(conversation_id: str) -> Optional[Dict[str, Any]]:
    mem = backboard_fetch(conversation_id)
    data = mem.get("data") if isinstance(mem, dict) else None
    if not isinstance(data, dict):
        mem = backboard_fetch(conversation_id, force_refresh=True)
    data = mem.get("data") if isinstance(mem, dict) else None
    if not isinstance(data, dict):
        return None

    raw_conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else {}
    conv = {
        "id": conversation_id,
        "title": (raw_conv.get("title") or data.get("title") or "Learning Session").strip(),
        "topic": (raw_conv.get("topic") or data.get("topic") or "learning topic").strip(),
        "site_url": raw_conv.get("site_url") or data.get("site_url"),
        "source_url": raw_conv.get("source_url") or data.get("source_url"),
        "source_type": raw_conv.get("source_type") or data.get("source_type"),
        "source_context": raw_conv.get("source_context") or data.get("source_context"),
        "source_context_note": raw_conv.get("source_context_note") or data.get("source_context_note"),
        "source_context_updated_at": raw_conv.get("source_context_updated_at") or data.get("source_context_updated_at"),
        "parked_questions": raw_conv.get("parked_questions") or data.get("parked_questions") or [],
        "session_goal": raw_conv.get("session_goal") or data.get("session_goal") or "",
        "learner_profile": normalize_learner_profile(raw_conv.get("learner_profile") or data.get("learner_profile")),
        "plan_delivered": bool(raw_conv.get("plan_delivered") or data.get("plan_delivered") or False),
        "goal_prompted": bool(raw_conv.get("goal_prompted") or data.get("goal_prompted") or False),
        "assistant_turn_count": int(raw_conv.get("assistant_turn_count") or data.get("assistant_turn_count") or 0),
        "mode_cycle_index": int(raw_conv.get("mode_cycle_index") or data.get("mode_cycle_index") or 0),
        "current_mode": raw_conv.get("current_mode") or data.get("current_mode") or "explanation",
        "learning_steps": raw_conv.get("learning_steps") or data.get("learning_steps") or DEFAULT_LEARNING_STEPS[:],
        "progress_index": int(raw_conv.get("progress_index") or data.get("progress_index") or 0),
        "created_at": raw_conv.get("created_at") or now_iso(),
        "updated_at": raw_conv.get("updated_at") or data.get("updated_at") or now_iso(),
    }

    raw_messages = data.get("messages")
    if not isinstance(raw_messages, list):
        raw_messages = data.get("last_messages") or []
    hydrated_messages: List[Dict[str, Any]] = []
    for item in raw_messages:
        if not isinstance(item, dict):
            continue
        role = (item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        hydrated_messages.append(
            {
                "id": str(item.get("id") or new_id()),
                "conversation_id": conversation_id,
                "role": role,
                "content": content,
                "source": (item.get("source") or "text"),
                "created_at": item.get("created_at") or now_iso(),
            }
        )

    conversations[conversation_id] = conv
    messages_by_conversation[conversation_id] = hydrated_messages
    quiz_attempts_by_conversation[conversation_id] = [
        a for a in (data.get("quiz_results") or []) if isinstance(a, dict)
    ]
    last_videos_by_conversation[conversation_id] = [
        v for v in (data.get("last_videos") or []) if isinstance(v, dict)
    ][:3]
    interactive_quiz_state[conversation_id] = (
        data.get("interactive_quiz_state") if isinstance(data.get("interactive_quiz_state"), dict) else {"active": False}
    )
    return conv


def find_conversation_or_404(conversation_id: str):
    conv = conversations.get(conversation_id)
    if not conv:
        conv = hydrate_conversation_from_backboard(conversation_id)
    if not conv:
        return None, (jsonify({"error": "Conversation not found"}), 404)
    return conv, None


def create_message(conversation_id: str, role: str, content: str, source: str = "text") -> Dict[str, Any]:
    msg = {
        "id": new_id(),
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "source": source,
        "created_at": now_iso(),
    }
    messages_by_conversation.setdefault(conversation_id, []).append(msg)
    if conversation_id in conversations:
        conversations[conversation_id]["updated_at"] = now_iso()
    return msg


def topic_lock_decision(topic: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    msg_norm, msg_compact = normalize_for_policy(user_message)
    _ = msg_compact  # keep normalization side effects consistent

    if any(bad in msg_norm for bad in UNSAFE_KEYWORDS):
        return {
            "decision": "REFUSE",
            "relation": "offtopic",
            "score": 0.0,
            "rationale": "Request is unsafe/policy-violating.",
            "suggestions": [
                "Ask a safe question.",
                "Request a concept summary.",
            ],
        }
    return {
        "decision": "ALLOW",
        "relation": "free",
        "score": 1.0,
        "rationale": "Topic lock disabled; message allowed.",
        "suggestions": [],
    }


def _get_llm(model_override: str = "") -> Optional[Any]:
    if not ChatOpenAI:
        return None
    if not os.getenv("OPENAI_API_KEY"):
        return None
    return ChatOpenAI(model=resolve_model_choice(model_override), temperature=0.2)


def _get_embeddings() -> Optional[Any]:
    if not OpenAIEmbeddings:
        return None
    if not os.getenv("OPENAI_API_KEY"):
        return None
    return OpenAIEmbeddings(model=os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small"))


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def semantic_topic_similarity(topic: str, user_message: str) -> Optional[float]:
    emb = _get_embeddings()
    if not emb:
        return None
    try:
        topic_vec, msg_vec = emb.embed_documents([topic, user_message])
        return _cosine_similarity(topic_vec, msg_vec)
    except Exception:
        return None


def llm_topic_relevance_assessment(
    topic: str, user_message: str, history: Optional[List[Dict[str, Any]]] = None
) -> Optional[Dict[str, Any]]:
    llm = _get_llm()
    if not llm:
        return None
    try:
        context = "\n".join(
            f"{m.get('role', 'user')}: {m.get('content', '')}" for m in (history or [])[-6:]
        )
        prompt = (
            "You are a relevance scoring judge for topic-locked tutoring.\n"
            "Given a fixed topic and user message, score topical relevance from 0.0 to 1.0.\n"
            "Interpretation:\n"
            "- direct: explicitly about topic terms\n"
            "- indirect: related subtopic/domain\n"
            "- contextual: short follow-up referring to prior context\n"
            "- offtopic: unrelated\n"
            "Set decision:\n"
            "- ALLOW if score >= 0.42 or relation is contextual\n"
            "- REDIRECT if score < 0.42 and safe\n"
            "- REFUSE only for unsafe/disallowed content\n"
            "Return JSON only: "
            "{\"decision\":\"ALLOW|REDIRECT|REFUSE\",\"relation\":\"direct|indirect|contextual|offtopic\",\"score\":0.0,\"rationale\":\"...\"}\n"
            f"Topic: {topic}\n"
            f"Recent context:\n{context}\n"
            f"User message: {user_message}\n"
        )
        out = llm.invoke(prompt)
        content = (getattr(out, "content", "") or "").strip()
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if not match:
            return None
        parsed = json.loads(match.group(0))
        decision = (parsed.get("decision") or "").upper()
        relation = (parsed.get("relation") or "offtopic").lower()
        score = parsed.get("score")
        rationale = parsed.get("rationale") or "LLM classifier decision."
        if decision not in {"ALLOW", "REDIRECT", "REFUSE"}:
            return None
        if relation not in {"direct", "indirect", "contextual", "offtopic"}:
            relation = "offtopic"
        try:
            score_f = float(score)
        except Exception:
            score_f = 0.0
        score_f = max(0.0, min(1.0, score_f))
        return {
            "decision": decision,
            "relation": relation,
            "score": score_f,
            "rationale": rationale,
            "suggestions": [],
        }
    except Exception:
        return None


def select_relevant_source_snippet(source_context: str, user_message: str, max_chars: int = 900) -> str:
    raw = re.sub(r"\s+", " ", (source_context or "")).strip()
    if not raw:
        return ""
    chunks = [c.strip() for c in re.split(r"(?<=[.!?])\s+|\n+", raw) if c.strip()]
    if not chunks:
        return raw[:max_chars]

    query_tokens = set(tokenize(user_message))
    if not query_tokens:
        return " ".join(chunks[:3])[:max_chars]

    scored = []
    for idx, chunk in enumerate(chunks[:140]):
        overlap = len(set(tokenize(chunk)).intersection(query_tokens))
        if overlap == 0:
            continue
        scored.append((overlap, idx, chunk))
    if not scored:
        return " ".join(chunks[:3])[:max_chars]

    top = sorted(scored, key=lambda x: (-x[0], x[1]))[:4]
    top_ordered = [t[2] for t in sorted(top, key=lambda x: x[1])]
    return " ".join(top_ordered)[:max_chars]


def generate_tutor_reply(
    topic: str,
    user_message: str,
    recent_messages: List[Dict[str, Any]],
    source_context: str = "",
    source_url: str = "",
    model_choice: str = "",
    teaching_mode: str = "explanation",
    session_goal: str = "",
    progress_anchor: str = "",
    learner_profile: Optional[Dict[str, Any]] = None,
) -> str:
    detailed = wants_detailed_response(user_message)
    profile = normalize_learner_profile(learner_profile)
    if profile.get("depth_preference") == "deep":
        detailed = True
    llm = _get_llm(model_choice)
    if llm and ChatPromptTemplate:
        try:
            context = "\n".join([f"{m['role']}: {m['content']}" for m in recent_messages[-8:]])
            source_context_clipped = (source_context or "")[:7000]
            prompt = ChatPromptTemplate.from_template(
                """{system_prompt}
Topic: {topic}
Conversation context:
{context}
Linked source URL (if any): {source_url}
Linked source context (if any):
{source_context}
Teaching mode: {teaching_mode}
Session goal: {session_goal}
Progress anchor: {progress_anchor}
Learner profile: {learner_profile}
User message: {user_message}
Style instruction: {style_instruction}
If linked source context exists, base the answer primarily on that context and do not ask for the link again.
If user drifts from topic, gently bridge back and mention their question is saved for later.
Respond directly and keep it straight to the point.
Do not add follow-up questions, progress notes, or extra prompts unless the user explicitly asks.
Tone must be warm and respectful, never harsh.
"""
            )
            chain = prompt | llm
            out = chain.invoke(
                {
                    "system_prompt": SYSTEM_PROMPT,
                    "topic": topic,
                    "context": context,
                    "source_url": source_url or "N/A",
                    "source_context": source_context_clipped or "N/A",
                    "teaching_mode": teaching_mode or "explanation",
                    "session_goal": session_goal or "N/A",
                    "progress_anchor": progress_anchor or "N/A",
                    "learner_profile": json.dumps(profile),
                    "user_message": user_message,
                    "style_instruction": (
                        "Detailed mode: provide fuller explanation with clear steps and practical sequence."
                        if detailed
                        else "Keep it short and clear: 2-4 short sentences."
                    ),
                }
            )
            text = getattr(out, "content", "") or ""
            if text.strip():
                if profile.get("depth_preference") == "brief" and not detailed:
                    return make_concise_text(text.strip(), max_sentences=2, max_chars=420)
                return text.strip() if detailed else make_concise_text(text.strip())
        except Exception:
            pass

    focus = extract_focus_from_request(user_message, topic)
    source_snippet = select_relevant_source_snippet(source_context, user_message) if source_context else ""
    if focus:
        micro_lesson = build_focus_micro_lesson(topic, focus)
        if micro_lesson:
            fallback = micro_lesson
        elif source_snippet:
            fallback = (
                f"From the linked source, the key point about '{focus}' is: {source_snippet}"
            )
        else:
            fallback = (
                f"Quick explanation of '{focus}': start with a plain definition, then one small example, then one common mistake to avoid."
            )
    else:
        if source_snippet:
            fallback = (
                f"Based on the linked source, the key idea is: {source_snippet}"
            )
        else:
            fallback = (
                f"Here is a simple explanation: {topic} involves key ideas best learned through definitions, one concrete example, and short practice."
            )
    if profile.get("motivation"):
        fallback = f"{fallback} This connects to your goal: {profile.get('motivation')}."
    if profile.get("depth_preference") == "brief" and not detailed:
        return make_concise_text(fallback, max_sentences=2, max_chars=420)
    return fallback if detailed else make_concise_text(fallback)


def _generate_silent_wav_base64(seconds: float = 1.2) -> str:
    framerate = 16000
    nframes = int(seconds * framerate)
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(framerate)
            for _ in range(nframes):
                wav_file.writeframes(struct.pack("<h", 0))
        return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _openai_tts(text: str, selected_voice: str) -> Optional[Dict[str, Any]]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    model = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
    voices_to_try = [selected_voice]
    if selected_voice != "alloy":
        voices_to_try.append("alloy")

    for voice_name in voices_to_try:
        try:
            resp = requests.post(
                "https://api.openai.com/v1/audio/speech",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "voice": voice_name,
                    "input": text,
                    "response_format": "mp3",
                },
                timeout=40,
            )
            if not resp.ok:
                continue
            ct = resp.headers.get("content-type", "audio/mpeg")
            return {
                "provider": "openai-tts",
                "audio_url": None,
                "audio_base64": base64.b64encode(resp.content).decode("utf-8"),
                "content_type": ct,
                "voice": voice_name,
                "model": model,
            }
        except Exception:
            continue
    return None


def vapi_tts(text: str, voice_choice: str = "") -> Dict[str, Any]:
    selected_voice = resolve_voice_choice(voice_choice)
    api_key = os.getenv("VAPI_API_KEY")
    if api_key:
        # Placeholder shape for MVP. Vapi setup may differ by account/assistant type.
        try:
            resp = requests.post(
                "https://api.vapi.ai/tts",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "text": text,
                    "voice": selected_voice,
                    "format": "wav",
                },
                timeout=30,
            )
            if resp.ok:
                # Some deployments return URL JSON, others bytes. Handle both.
                ct = resp.headers.get("content-type", "")
                if "application/json" in ct:
                    data = resp.json()
                    return {
                        "provider": "vapi",
                        "audio_url": data.get("audio_url") or data.get("url"),
                        "audio_base64": data.get("audio_base64"),
                        "content_type": data.get("content_type", "audio/wav"),
                        "voice": selected_voice,
                    }
                return {
                    "provider": "vapi",
                    "audio_url": None,
                    "audio_base64": base64.b64encode(resp.content).decode("utf-8"),
                    "content_type": ct or "audio/wav",
                    "voice": selected_voice,
                }
        except Exception:
            pass

    openai_tts = _openai_tts(text, selected_voice)
    if openai_tts:
        return openai_tts

    return {
        "provider": "vapi-stub",
        "audio_url": None,
        "audio_base64": None,
        "content_type": "audio/wav",
        "voice": selected_voice,
        "note": "Vapi/OpenAI TTS unavailable; falling back to browser speech.",
    }


def speechmatics_transcribe(file_storage, topic: str = "", title: str = "") -> Dict[str, Any]:
    api_key = os.getenv("SPEECHMATICS_API_KEY")
    if not api_key:
        raise ValueError("SPEECHMATICS_API_KEY is missing")

    filename = file_storage.filename or "audio.webm"
    mime = file_storage.mimetype or "application/octet-stream"
    audio_bytes = file_storage.read()
    if not audio_bytes:
        raise ValueError("Uploaded audio is empty")
    if len(audio_bytes) < 900:
        raise ValueError("Uploaded audio is too short or invalid")
    # Some browsers label webm audio as video/webm; normalize for ASR upload.
    if mime.startswith("video/webm"):
        mime = "audio/webm"
    if mime == "application/octet-stream" and filename.lower().endswith(".webm"):
        mime = "audio/webm"

    hints = build_dynamic_speechmatics_hints(topic, title)
    config: Dict[str, Any] = {
        "type": "transcription",
        "transcription_config": {
            "language": "en",
            "operating_point": os.getenv("SPEECHMATICS_OPERATING_POINT", "standard"),
        },
    }
    if hints:
        # Speechmatics vocabulary hints (useful for domain terms/acronyms like LLM, LangChain, Vapi).
        config["transcription_config"]["additional_vocab"] = [{"content": h} for h in hints]

    submit = requests.post(
        "https://asr.api.speechmatics.com/v2/jobs/",
        headers={"Authorization": f"Bearer {api_key}"},
        files={"data_file": (filename, audio_bytes, mime)},
        data={"config": json.dumps(config)},
        timeout=45,
    )
    if not submit.ok:
        raise RuntimeError(f"Speechmatics job submit failed: {submit.status_code} {submit.text[:240]}")

    submit_payload = submit.json()
    job_id = submit_payload.get("id") or submit_payload.get("job", {}).get("id")
    if not job_id:
        raise RuntimeError("Speechmatics did not return a job id")

    # Wait for Speechmatics to finish batch transcription.
    poll_interval = 0.35
    max_polls = 80
    status = ""
    for _ in range(max_polls):
        poll = requests.get(
            f"https://asr.api.speechmatics.com/v2/jobs/{job_id}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )
        if not poll.ok:
            raise RuntimeError(f"Speechmatics job polling failed: {poll.status_code} {poll.text[:240]}")
        poll_payload = poll.json()
        status = (poll_payload.get("job", {}).get("status") or poll_payload.get("status") or "").lower()
        if status in {"done", "completed", "finished"}:
            break
        if status in {"rejected", "failed", "error", "expired"}:
            raise RuntimeError(f"Speechmatics job failed with status: {status}")
        time.sleep(poll_interval)

    if status not in {"done", "completed", "finished"}:
        raise RuntimeError("Speechmatics transcription timed out")

    transcript_resp = requests.get(
        f"https://asr.api.speechmatics.com/v2/jobs/{job_id}/transcript?format=json-v2",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=20,
    )
    if not transcript_resp.ok:
        raise RuntimeError(f"Speechmatics transcript fetch failed: {transcript_resp.status_code}")

    transcript_payload = transcript_resp.json()
    results = transcript_payload.get("results") or []
    words = []
    for item in results:
        if item.get("type") != "word":
            continue
        alt = (item.get("alternatives") or [{}])[0]
        content = (alt.get("content") or "").strip()
        if content:
            words.append(content)

    transcript = " ".join(words).strip()
    if not transcript:
        # Fallback parser for alternative payload structures.
        transcript = (transcript_payload.get("text") or "").strip()
    if not transcript:
        raise RuntimeError("Speechmatics returned empty transcript")
    transcript = normalize_stt_transcript(transcript)
    transcript = apply_topic_aware_stt_corrections(transcript, topic=topic, title=title)

    return {
        "transcript": transcript,
        "provider": "speechmatics",
        "confidence": None,
        "job_id": job_id,
    }


def speechmatics_create_rt_jwt(ttl: int = 180) -> str:
    api_key = os.getenv("SPEECHMATICS_API_KEY")
    if not api_key:
        raise ValueError("SPEECHMATICS_API_KEY is missing")

    if ttl < 60:
        ttl = 60
    if ttl > 3600:
        ttl = 3600

    resp = requests.post(
        "https://mp.speechmatics.com/v1/api_keys?type=rt",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"ttl": ttl},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Speechmatics JWT creation failed: {resp.status_code} {resp.text[:240]}")

    payload = resp.json()
    token = payload.get("key_value") or payload.get("token") or payload.get("jwt") or payload.get("key")
    if not token:
        raise RuntimeError("Speechmatics JWT response missing token")
    return token


def _serp_search(query: str) -> Dict[str, Any]:
    if not SerpAPIWrapper or not os.getenv("SERPAPI_API_KEY"):
        return {
            "video_results": [
                {
                    "title": f"Intro to {query}",
                    "link": f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}",
                    "channel": "Mock Channel",
                    "duration": "N/A",
                }
            ]
        }
    try:
        search = SerpAPIWrapper(params={"engine": "youtube", "hl": "en", "gl": "us"})
        return search.results(query)
    except Exception:
        return {"video_results": []}


def _serp_web_search(query: str) -> Dict[str, Any]:
    if not SerpAPIWrapper or not os.getenv("SERPAPI_API_KEY"):
        return {
            "organic_results": [
                {
                    "title": f"Medium search for {query}",
                    "link": f"https://medium.com/search?q={query.replace(' ', '%20')}",
                    "snippet": "Search Medium articles related to your current learning topic.",
                    "source": "Medium",
                }
            ]
        }
    try:
        search = SerpAPIWrapper(params={"engine": "google", "hl": "en", "gl": "us"})
        return search.results(query)
    except Exception:
        return {"organic_results": []}


def build_recommendation_query(topic: str, history: List[Dict[str, Any]]) -> str:
    user_msgs = [str(m.get("content") or "") for m in history if m.get("role") == "user"][-6:]
    assistant_msgs = [str(m.get("content") or "") for m in history if m.get("role") == "assistant"][-4:]
    merged = " ".join(user_msgs + assistant_msgs)
    tokens = [t for t in tokenize(merged) if len(t) >= 3]
    counts = Counter(tokens)
    banned = {"topic", "explain", "summary", "question", "answer", "learn", "learning", "video"}
    filtered = [tok for tok, _freq in counts.most_common(8) if tok not in banned]
    if not filtered:
        return topic
    return f"{topic} {' '.join(filtered[:4])}".strip()


def enrich_recommendation_query(query: str, source_hint: str) -> str:
    base = (query or "").strip()
    hint = (source_hint or "").strip()
    if not hint:
        return base
    base_tokens = set(tokenize(base))
    hint_tokens = [t for t in tokenize(hint) if len(t) >= 3]
    to_add = [t for t in hint_tokens if t not in base_tokens][:4]
    if not to_add:
        return base
    return f"{base} {' '.join(to_add)}".strip()


def topic_anchor_tokens(topic: str) -> List[str]:
    generic = {
        "topic",
        "learning",
        "learn",
        "study",
        "basics",
        "basic",
        "beginner",
        "beginners",
        "introduction",
        "intro",
        "guide",
        "course",
    }
    anchors = [t for t in tokenize(topic) if len(t) >= 3 and t not in generic]
    if anchors:
        return list(dict.fromkeys(anchors))
    fallback = [t for t in tokenize(topic) if len(t) >= 2]
    return list(dict.fromkeys(fallback))


def is_post_topic_aligned(topic: str, title: str, snippet: str, url: str) -> bool:
    anchors = topic_anchor_tokens(topic)
    if not anchors:
        return True

    text_tokens = set(tokenize(f"{title} {snippet}"))
    path_tokens = set(tokenize((urlparse(url).path or "").replace("/", " ")))
    all_tokens = text_tokens.union(path_tokens)
    matched = [a for a in anchors if a in all_tokens]
    topic_overlap = _overlap_score(f"{title} {snippet}", topic)

    # Must at least show some explicit topic signal.
    if not matched and topic_overlap <= 0:
        return False

    if len(anchors) == 1:
        return len(matched) >= 1 or topic_overlap >= 1
    if len(anchors) == 2:
        return len(matched) >= 1 or topic_overlap >= 1
    return len(matched) >= 2 or (len(matched) / len(anchors) >= 0.4) or topic_overlap >= 2


def browser_like_headers() -> Dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }


def get_blog_rss_feeds() -> List[str]:
    return _csv_env_list("BLOG_RSS_FEEDS") or DEFAULT_RSS_FEEDS[:]


def is_first_party_feed_link(feed_url: str, post_url: str) -> bool:
    try:
        feed_domain = (urlparse(feed_url).netloc or "").lower().lstrip(".")
        post_domain = (urlparse(post_url).netloc or "").lower().lstrip(".")
        if not feed_domain or not post_domain:
            return False
        if feed_domain == post_domain:
            return True
        feed_base = feed_domain[4:] if feed_domain.startswith("www.") else feed_domain
        post_base = post_domain[4:] if post_domain.startswith("www.") else post_domain
        return feed_base == post_base
    except Exception:
        return False


def _clean_feed_text(value: Any, max_len: int = 280) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    cleaned = BeautifulSoup(html.unescape(raw), "html.parser").get_text(" ", strip=True)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rstrip() + "..."


def _list_posts_from_rss_et(feed_url: str, limit_per_feed: int) -> List[Dict[str, str]]:
    try:
        resp = requests.get(feed_url, headers=browser_like_headers(), timeout=12)
        if not resp.ok:
            return []
        root = ET.fromstring(resp.text)
    except Exception:
        return []

    source = feed_url
    channel = root.find("channel")
    if channel is None:
        channel = root.find("./{*}channel")
    if channel is not None:
        source = (channel.findtext("title") or channel.findtext("{*}title") or feed_url).strip()
    else:
        source = (root.findtext("./{*}title") or feed_url).strip()

    entries = []
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{*}entry")
    for item in items[: max(1, int(limit_per_feed or 1))]:
        title = (item.findtext("title") or item.findtext("{*}title") or "Untitled").strip()
        link = (item.findtext("link") or item.findtext("{*}link") or "").strip()
        if not link:
            link_el = item.find("link") or item.find("{*}link")
            if link_el is not None:
                link = (link_el.attrib.get("href") or (link_el.text or "")).strip()
        summary = (
            item.findtext("description")
            or item.findtext("{*}description")
            or item.findtext("summary")
            or item.findtext("{*}summary")
            or ""
        )
        if not link.startswith("http"):
            continue
        entries.append(
            {
                "title": title or "Untitled",
                "url": link,
                "source": source or feed_url,
                "feed_url": feed_url,
                "snippet": _clean_feed_text(summary),
            }
        )
    return entries


_rss_feed_cache: Dict[str, Dict[str, Any]] = {}


def list_posts_from_rss(feeds: List[str], limit_per_feed: int = 6) -> List[Dict[str, str]]:
    results: List[Dict[str, str]] = []
    seen_urls = set()
    now_ts = time.time()
    cache_ttl_sec = 900

    for feed_url in feeds:
        if not feed_url:
            continue
        cached = _rss_feed_cache.get(feed_url)
        feed_entries: List[Dict[str, str]] = []
        if cached and (now_ts - float(cached.get("ts", 0))) < cache_ttl_sec:
            feed_entries = list(cached.get("entries") or [])
        else:
            parsed_entries: List[Dict[str, str]] = []
            if feedparser is not None:
                try:
                    parsed = feedparser.parse(feed_url)
                    source = str(getattr(getattr(parsed, "feed", {}), "title", "") or feed_url).strip()
                    for entry in list(getattr(parsed, "entries", []) or [])[: max(1, int(limit_per_feed or 1))]:
                        title = str(getattr(entry, "title", "") or "Untitled").strip()
                        url = str(getattr(entry, "link", "") or "").strip()
                        snippet = _clean_feed_text(
                            getattr(entry, "summary", "")
                            or getattr(entry, "description", "")
                        )
                        if not url.startswith("http"):
                            continue
                        parsed_entries.append(
                            {
                                "title": title or "Untitled",
                                "url": url,
                                "source": source or feed_url,
                                "feed_url": feed_url,
                                "snippet": snippet,
                            }
                        )
                except Exception:
                    parsed_entries = []
            if not parsed_entries:
                parsed_entries = _list_posts_from_rss_et(feed_url, limit_per_feed)
            feed_entries = parsed_entries
            _rss_feed_cache[feed_url] = {"ts": now_ts, "entries": feed_entries}

        for row in feed_entries[: max(1, int(limit_per_feed or 1))]:
            url = str(row.get("url") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            results.append(
                {
                    "title": str(row.get("title") or "Untitled"),
                    "url": url,
                    "source": str(row.get("source") or feed_url),
                    "feed_url": str(row.get("feed_url") or feed_url),
                    "snippet": str(row.get("snippet") or ""),
                }
            )
    return results


def extract_readable_text_from_html(doc_html: str) -> str:
    raw = doc_html or ""
    if not raw:
        return ""

    if trafilatura is not None:
        try:
            extracted = trafilatura.extract(raw, include_comments=False, include_tables=False)
            text = re.sub(r"\s+", " ", str(extracted or "")).strip()
            if text:
                return text
        except Exception:
            pass

    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.extract()
    chunks = []
    for tag in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = tag.get_text(" ", strip=True)
        if txt:
            chunks.append(txt)
    return re.sub(r"\s+", " ", " ".join(chunks)).strip()


def fetch_article_text(url: str) -> str:
    if trafilatura is not None:
        try:
            downloaded = trafilatura.fetch_url(url)
            if downloaded:
                text = extract_readable_text_from_html(downloaded)
                if text:
                    return text
        except Exception:
            pass

    try:
        resp = requests.get(url, timeout=20, headers=browser_like_headers())
        resp.raise_for_status()
    except Exception:
        return ""
    return extract_readable_text_from_html(resp.text)


def search_blog_suggestions(topic: str, query: str) -> List[Dict[str, Any]]:
    q = (query or topic or "learning").strip()
    feed_urls = get_blog_rss_feeds()
    posts = list_posts_from_rss(feed_urls, limit_per_feed=8)
    if not posts:
        return []

    ranked: List[Tuple[int, Dict[str, Any]]] = []
    for post in posts:
        url = str(post.get("url") or "").strip()
        feed_url = str(post.get("feed_url") or "").strip()
        if not url.startswith("http"):
            continue
        # Enforce first-party links only (exclude aggregator outbound links).
        if not is_first_party_feed_link(feed_url, url):
            continue
        allowed, _domain = is_allowed_domain(url)
        if not allowed:
            continue
        title = str(post.get("title") or "Article")
        snippet = str(post.get("snippet") or "")
        if not is_post_topic_aligned(topic, title, snippet, url):
            continue
        topic_score = _overlap_score(f"{title} {snippet}", topic)
        query_score = _overlap_score(f"{title} {snippet}", q)
        score = (
            topic_score * 5
            + query_score * 2
            + _overlap_score((urlparse(url).path or "").replace("/", " "), topic) * 2
        )
        ranked.append((score, {**post, "title": title, "snippet": snippet}))

    ranked.sort(key=lambda x: x[0], reverse=True)
    blogs: List[Dict[str, Any]] = []
    for _score, item in ranked[:14]:
        url = str(item.get("url") or "").strip()
        if not is_recommendation_url_scrapable(url):
            continue
        blogs.append(
            {
                "title": str(item.get("title") or "Article"),
                "url": url,
                "source": str(item.get("source") or "RSS"),
                "snippet": str(item.get("snippet") or ""),
            }
        )
        if len(blogs) >= 4:
            break

    if not blogs:
        return []

    blogs = sorted(
        blogs,
        key=lambda b: _overlap_score(b.get("title", ""), q) + _overlap_score(b.get("snippet", ""), topic),
        reverse=True,
    )
    return blogs[:4]


_recommendation_scrape_cache: Dict[str, bool] = {}


def is_recommendation_url_scrapable(url: str) -> bool:
    key = (url or "").strip()
    if not key:
        return False
    if key in _recommendation_scrape_cache:
        return _recommendation_scrape_cache[key]

    try:
        allowed, _domain = is_allowed_domain(key)
        if not allowed:
            _recommendation_scrape_cache[key] = False
            return False
        resp = requests.get(key, headers=browser_like_headers(), timeout=10)
        if not resp.ok:
            _recommendation_scrape_cache[key] = False
            return False
        text_preview = (resp.text or "")[:4000].lower()
        blocked_markers = [
            "captcha",
            "forbidden",
            "access denied",
            "just a moment",
            "member-only story",
            "this story is for members",
            "become a member",
            "sign in to continue",
            "unlock this story",
            "paywall",
        ]
        if not text_preview or any(m in text_preview for m in blocked_markers):
            _recommendation_scrape_cache[key] = False
            return False

        article_text = extract_readable_text_from_html(resp.text)
        ok = len(article_text) >= 350
        _recommendation_scrape_cache[key] = ok
        return ok
    except Exception:
        _recommendation_scrape_cache[key] = False
        return False


def build_resource_recommendations(
    conversation_id: str,
    topic: str,
    history: List[Dict[str, Any]],
    source_hint: str = "",
) -> Dict[str, Any]:
    query = build_recommendation_query(topic, history)
    query = enrich_recommendation_query(query, source_hint)
    blogs = search_blog_suggestions(topic, query)
    return {"query": query, "videos": [], "blogs": blogs}


def search_youtube_videos(topic: str, query: str) -> List[Dict[str, Any]]:
    q_raw = (query or "").strip()
    q_l = q_raw.lower()
    # Normalize chat-style prompts into a clean search query.
    if not q_raw or any(k in q_l for k in ["show me videos", "youtube videos", "videos about"]):
        q = topic
    else:
        q = q_raw

    data = _serp_search(q)
    if not isinstance(data, dict):
        data = {}

    results = (
        data.get("video_results")
        or data.get("organic_results")
        or data.get("inline_videos")
        or data.get("items")
        or []
    )

    videos = []
    for item in results[:6]:
        if not isinstance(item, dict):
            continue
        url = (
            item.get("link")
            or item.get("url")
            or item.get("video_link")
            or item.get("watch_page_link")
            or ""
        )
        if not url and item.get("video_id"):
            url = f"https://www.youtube.com/watch?v={item.get('video_id')}"
        if "youtube" not in url and "youtu.be" not in url:
            # Keep only YouTube results in this panel.
            continue
        videos.append(
            {
                "title": item.get("title", "Untitled video"),
                "channel": item.get("channel") or item.get("source") or "Unknown",
                "url": url,
                "duration": item.get("duration") or item.get("length") or "Unknown",
                "thumbnail": _extract_thumbnail(item, url),
            }
        )

    # Never return an empty panel in MVP: provide direct YouTube search fallback.
    if not videos:
        fallback_q = topic or q or "learning"
        videos = [
            {
                "title": f"YouTube results for {fallback_q}",
                "channel": "YouTube Search",
                "url": f"https://www.youtube.com/results?search_query={fallback_q.replace(' ', '+')}",
                "duration": "N/A",
                "thumbnail": None,
            }
        ]

    # Rank by relevance to query/topic and return 2-3 closest items.
    videos = sorted(
        videos,
        key=lambda v: _overlap_score(v.get("title", ""), q) + _overlap_score(v.get("title", ""), topic),
        reverse=True,
    )
    return videos[:3]


def summarize_text_learning_style(topic: str, text: str) -> Dict[str, Any]:
    llm = _get_llm()
    clipped = (text or "")[:8000]

    if llm and ChatPromptTemplate:
        try:
            prompt = ChatPromptTemplate.from_template(
                """Topic: {topic}
Text:
{text}
Create a teaching summary with sections:
1) TL;DR
2) Key Concepts
3) Simple Examples
4) Glossary
Keep concise and beginner-friendly.
"""
            )
            chain = prompt | llm
            out = chain.invoke({"topic": topic, "text": clipped})
            content = getattr(out, "content", "") or ""
            if content.strip():
                return {"raw": content.strip()}
        except Exception:
            pass

    # Fallback summarizer
    snippets = [s.strip() for s in re.split(r"[\.!?]", clipped) if s.strip()][:6]
    key = snippets[:3] if snippets else [f"Core idea related to {topic}."]
    glossary = [tok for tok in tokenize(topic)[:5]]
    raw = (
        "TL;DR:\n"
        f"This material explains important foundations of {topic}.\n\n"
        "Key Concepts:\n"
        + "\n".join([f"- {k}" for k in key])
        + "\n\nSimple Examples:\n"
        + f"- Example 1: Apply one concept of {topic} to a basic scenario.\n"
        + f"- Example 2: Compare correct vs incorrect usage in {topic}.\n\n"
        + "Glossary:\n"
        + "\n".join([f"- {g}: term related to {topic}" for g in glossary])
    )
    return {"raw": raw}


def parse_summary_sections(raw: str) -> Dict[str, Any]:
    def section(name: str) -> str:
        pattern = rf"{name}:?(.*?)(?=\n[A-Z][A-Za-z\s]+:|\Z)"
        match = re.search(pattern, raw, re.DOTALL)
        return match.group(1).strip() if match else ""

    return {
        "tldr": section("TL;DR") or "No TL;DR available.",
        "key_concepts": section("Key Concepts") or "No key concepts available.",
        "simple_examples": section("Simple Examples") or "No examples available.",
        "glossary": section("Glossary") or "No glossary available.",
        "raw": raw,
    }


def summarize_video(topic: str, video_url: str, transcript: Optional[str]) -> Dict[str, Any]:
    if transcript:
        parsed = parse_summary_sections(summarize_text_learning_style(topic, transcript)["raw"])
        parsed["note"] = "Summary generated from provided transcript."
        parsed["video_url"] = video_url
        parsed["transcript_preview"] = transcript[:280]
        return parsed

    if _youtube_video_id_from_url(video_url):
        yt = youtube_transcript_agent(video_url, preferred_langs=["en", "en-us", "en-gb"])
        parsed = parse_summary_sections(summarize_text_learning_style(topic, yt["transcript"])["raw"])
        parsed["note"] = f"Summary generated from YouTube transcript agent ({yt.get('language', 'unknown')})."
        parsed["video_url"] = yt.get("video_url") or video_url
        parsed["video_id"] = yt.get("video_id")
        parsed["transcript_preview"] = (yt.get("transcript") or "")[:280]
        return parsed

    raise ValueError("For non-YouTube URLs, transcript is required.")


def build_source_context_from_url(source_url: str) -> Dict[str, Any]:
    """Create reusable conversation context from an initial website/YouTube URL."""
    url = (source_url or "").strip()
    if not url:
        return {}

    if _youtube_video_id_from_url(url):
        yt = youtube_transcript_agent(url, preferred_langs=["en", "en-us", "en-gb"])
        transcript = (yt.get("transcript") or "").strip()
        if not transcript:
            raise RuntimeError("YouTube transcript is empty")
        return {
            "source_type": "youtube",
            "source_url": yt.get("video_url") or url,
            "source_context": transcript[:18000],
            "source_context_note": f"YouTube transcript context ({yt.get('language', 'unknown')}).",
            "source_context_updated_at": now_iso(),
        }

    text = scrape_and_extract_text(url)
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if not text:
        raise RuntimeError("Website content extraction returned empty text")
    return {
        "source_type": "website",
        "source_url": url,
        "source_context": text[:18000],
        "source_context_note": "Website extracted content context.",
        "source_context_updated_at": now_iso(),
    }


def enrich_conversation_source_context(
    conversation_id: str,
    conv: Dict[str, Any],
    fetch_if_missing: bool = False,
) -> Dict[str, Any]:
    """Hydrate source context from Backboard/local cache and optionally fetch it from URL."""
    if not isinstance(conv, dict):
        return conv

    merged = {**conv}
    if not merged.get("source_url") and merged.get("site_url"):
        merged["source_url"] = merged.get("site_url")

    if merged.get("source_context"):
        conversations[conversation_id] = {**conversations.get(conversation_id, {}), **merged}
        return merged

    mem = backboard_fetch(conversation_id)
    data = mem.get("data") if isinstance(mem, dict) else None
    if isinstance(data, dict):
        raw_conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else {}
        for key in [
            "site_url",
            "source_url",
            "source_type",
            "source_context",
            "source_context_note",
            "source_context_updated_at",
            "parked_questions",
            "session_goal",
            "learner_profile",
            "plan_delivered",
            "goal_prompted",
            "assistant_turn_count",
            "mode_cycle_index",
            "current_mode",
            "learning_steps",
            "progress_index",
        ]:
            if not merged.get(key):
                merged[key] = raw_conv.get(key) or data.get(key)

    if fetch_if_missing and merged.get("source_url") and not merged.get("source_context"):
        try:
            merged.update(build_source_context_from_url(str(merged.get("source_url"))))
        except Exception as exc:
            merged["source_context_note"] = f"Source context unavailable: {exc}"

    conversations[conversation_id] = {**conversations.get(conversation_id, {}), **merged}
    return merged


def is_allowed_domain(url: str) -> Tuple[bool, str]:
    try:
        domain = (urlparse(url).netloc or "").lower()
        if domain in ALLOWED_SCRAPE_DOMAINS:
            return True, domain
        for allowed in ALLOWED_SCRAPE_DOMAINS:
            base = allowed[4:] if allowed.startswith("www.") else allowed
            if domain == base or domain.endswith(f".{base}"):
                return True, domain
        return False, domain
    except Exception:
        return False, ""


def scrape_and_extract_text(url: str) -> str:
    text = fetch_article_text(url)
    if not text:
        raise RuntimeError("Could not extract readable article text")
    return text[:12000]


def infer_topic_title_from_url(site_url: str) -> Dict[str, str]:
    parsed = urlparse(site_url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("site_url must start with http:// or https://")

    resp = requests.get(site_url, timeout=20, headers={"User-Agent": "learning-chat-mvp/1.0"})
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    page_title = (soup.title.get_text(" ", strip=True) if soup.title else "")[:180]

    for tag in soup(["script", "style", "noscript"]):
        tag.extract()
    text_chunks = []
    for tag in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        t = tag.get_text(" ", strip=True)
        if t:
            text_chunks.append(t)
    page_text = "\n".join(text_chunks)[:7000]

    llm = _get_llm()
    if llm and ChatPromptTemplate:
        try:
            prompt = ChatPromptTemplate.from_template(
                """Infer a learning conversation title and topic from webpage content.
URL: {url}
Page title: {page_title}
Content:
{content}

Rules:
- topic: short, focused subject phrase (2-6 words)
- title: user-friendly conversation title (3-10 words)
- Return strict JSON: {{"title":"...","topic":"..."}}
"""
            )
            chain = prompt | llm
            out = chain.invoke({"url": site_url, "page_title": page_title, "content": page_text})
            raw = (getattr(out, "content", "") or "").strip()
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
                title = (data.get("title") or "").strip()
                topic = (data.get("topic") or "").strip()
                if title and topic:
                    return {"title": title[:120], "topic": topic[:120]}
        except Exception:
            pass

    # Fallback heuristic
    headline = ""
    h1 = soup.find("h1")
    if h1:
        headline = h1.get_text(" ", strip=True)[:140]
    title = headline or page_title or parsed.netloc
    title = re.sub(r"\s+", " ", title).strip()[:120]
    topic = re.sub(r"\s+", " ", (headline or page_title or parsed.path.strip("/") or parsed.netloc)).strip()[:80]
    if not topic:
        topic = "website learning topic"
    return {"title": title or "Website Learning Session", "topic": topic}


def generate_quiz(topic: str, level: int) -> Dict[str, Any]:
    if level not in {1, 2, 3}:
        raise ValueError("level must be 1, 2, or 3")

    llm = _get_llm()
    if llm and ChatPromptTemplate:
        try:
            prompt = ChatPromptTemplate.from_template(
                """Create 3 quiz questions for topic '{topic}'.
Level {level} rubric:
1 = recall/definitions
2 = apply small problem
3 = reasoning/synthesis scenario
Return plain text numbered questions only.
"""
            )
            chain = prompt | llm
            out = chain.invoke({"topic": topic, "level": level})
            content = getattr(out, "content", "") or ""
            if content.strip():
                lines = [ln.strip(" -") for ln in content.splitlines() if ln.strip()]
                qs = [ln for ln in lines if re.match(r"^(\d+\.|Q\d+)", ln)]
                if not qs:
                    qs = lines[:3]
                return {
                    "level": level,
                    "questions": [{"id": i + 1, "question": q} for i, q in enumerate(qs[:3])],
                }
        except Exception:
            pass

    templates = {
        1: [
            f"What is {topic} in one or two sentences?",
            f"List two key terms used in {topic}.",
            f"Why is {topic} important?",
        ],
        2: [
            f"Given a simple case, how would you apply {topic}?",
            f"Solve a small problem that uses one core idea from {topic}.",
            f"What is a common mistake when applying {topic}, and how to fix it?",
        ],
        3: [
            f"Compare two approaches within {topic} and justify one choice.",
            f"How would you adapt {topic} for a real-world constraint?",
            f"Design a scenario-based solution using {topic} and explain trade-offs.",
        ],
    }
    return {
        "level": level,
        "questions": [{"id": i + 1, "question": q} for i, q in enumerate(templates[level])],
    }


def grade_quiz(topic: str, level: int, questions: List[Dict[str, Any]], answers: List[str]) -> Dict[str, Any]:
    feedback = []
    score = 0
    max_score = len(questions)

    topic_terms = set(tokenize(topic))
    for idx, q in enumerate(questions):
        ans = (answers[idx] if idx < len(answers) else "").strip()
        if not ans:
            feedback.append({"question_id": q.get("id", idx + 1), "score": 0, "feedback": "No answer provided."})
            continue

        ans_tokens = set(tokenize(ans))
        overlap = len(topic_terms.intersection(ans_tokens))
        points = 1 if overlap > 0 or len(ans.split()) > 8 else 0
        score += points

        fb = "Good effort."
        if points == 0:
            fb = "Try adding topic-specific terms and clearer reasoning."
        elif level >= 2 and len(ans.split()) < 12:
            fb = "Good start; add one more step or example to strengthen your answer."

        feedback.append({"question_id": q.get("id", idx + 1), "score": points, "feedback": fb})

    percent = round((score / max_score) * 100, 1) if max_score else 0
    overall = "Strong understanding." if percent >= 75 else "Needs more practice."

    return {
        "score": score,
        "max_score": max_score,
        "percent": percent,
        "overall_feedback": overall,
        "feedback_by_question": feedback,
    }


def memory_snapshot(
    conversation_id: str,
    conv_override: Optional[Dict[str, Any]] = None,
    msgs_override: Optional[List[Dict[str, Any]]] = None,
    attempts_override: Optional[List[Dict[str, Any]]] = None,
    quiz_state_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    conv = conv_override or conversations.get(conversation_id) or {
        "id": conversation_id,
        "topic": "learning topic",
        "title": "Learning Session",
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    msgs = msgs_override if isinstance(msgs_override, list) else messages_by_conversation.get(conversation_id, [])
    attempts = (
        attempts_override if isinstance(attempts_override, list) else quiz_attempts_by_conversation.get(conversation_id, [])
    )
    quiz_state = (
        quiz_state_override if isinstance(quiz_state_override, dict) else interactive_quiz_state.get(conversation_id, {"active": False})
    )

    last_n = msgs[-8:]
    learned = []
    for m in last_n:
        if m["role"] == "assistant":
            learned.extend(tokenize(m["content"])[:3])

    return {
        "conversation_id": conversation_id,
        "conversation": {
            "id": conversation_id,
            "title": conv.get("title", "Learning Session"),
            "topic": conv.get("topic", "learning topic"),
            "site_url": conv.get("site_url"),
            "source_url": conv.get("source_url"),
            "source_type": conv.get("source_type"),
            "source_context": conv.get("source_context"),
            "source_context_note": conv.get("source_context_note"),
            "source_context_updated_at": conv.get("source_context_updated_at"),
            "parked_questions": conv.get("parked_questions", []),
            "session_goal": conv.get("session_goal", ""),
            "learner_profile": normalize_learner_profile(conv.get("learner_profile")),
            "plan_delivered": conv.get("plan_delivered", False),
            "goal_prompted": conv.get("goal_prompted", False),
            "assistant_turn_count": conv.get("assistant_turn_count", 0),
            "mode_cycle_index": conv.get("mode_cycle_index", 0),
            "current_mode": conv.get("current_mode", "explanation"),
            "learning_steps": conv.get("learning_steps", DEFAULT_LEARNING_STEPS),
            "progress_index": conv.get("progress_index", 0),
            "created_at": conv.get("created_at", now_iso()),
            "updated_at": conv.get("updated_at", now_iso()),
        },
        "title": conv.get("title", "Learning Session"),
        "topic": conv["topic"],
        "site_url": conv.get("site_url"),
        "source_url": conv.get("source_url"),
        "source_type": conv.get("source_type"),
        "source_context": conv.get("source_context"),
        "source_context_note": conv.get("source_context_note"),
        "source_context_updated_at": conv.get("source_context_updated_at"),
        "parked_questions": conv.get("parked_questions", []),
        "session_goal": conv.get("session_goal", ""),
        "learner_profile": normalize_learner_profile(conv.get("learner_profile")),
        "plan_delivered": conv.get("plan_delivered", False),
        "goal_prompted": conv.get("goal_prompted", False),
        "assistant_turn_count": conv.get("assistant_turn_count", 0),
        "mode_cycle_index": conv.get("mode_cycle_index", 0),
        "current_mode": conv.get("current_mode", "explanation"),
        "learning_steps": conv.get("learning_steps", DEFAULT_LEARNING_STEPS),
        "progress_index": conv.get("progress_index", 0),
        "summary": f"Conversation about {conv['topic']} with {len(msgs)} total messages.",
        "messages": msgs,
        "last_messages": last_n,
        "last_videos": last_videos_by_conversation.get(conversation_id, [])[:3],
        "interactive_quiz_state": quiz_state,
        "key_concepts_learned": list(dict.fromkeys(learned))[:12],
        "quiz_results": attempts,
        "updated_at": now_iso(),
    }


def backboard_upsert(
    conversation_id: str,
    conv_override: Optional[Dict[str, Any]] = None,
    msgs_override: Optional[List[Dict[str, Any]]] = None,
    attempts_override: Optional[List[Dict[str, Any]]] = None,
    quiz_state_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    snapshot = memory_snapshot(
        conversation_id,
        conv_override=conv_override,
        msgs_override=msgs_override,
        attempts_override=attempts_override,
        quiz_state_override=quiz_state_override,
    )
    memory_cache[conversation_id] = snapshot

    api_key = os.getenv("BACKBOARD_API_KEY")
    base = os.getenv("BACKBOARD_BASE_URL", "https://api.backboard.io/v1/memory")
    if not api_key:
        return {"status": "stub", "detail": "BACKBOARD_API_KEY missing; cached locally only."}

    timeout_s = max(0.5, env_float("BACKBOARD_TIMEOUT_SEC", 2.5))
    try:
        resp = requests.post(
            f"{base}/upsert",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=snapshot,
            timeout=timeout_s,
        )
        if resp.ok:
            return {"status": "ok", "detail": "Memory synced to backboard."}
        return {"status": "error", "detail": f"Backboard upsert failed: {resp.status_code}"}
    except Exception as exc:
        return {"status": "error", "detail": f"Backboard exception: {exc}"}


def backboard_fetch(conversation_id: str, force_refresh: bool = False) -> Dict[str, Any]:
    if not force_refresh and conversation_id in memory_cache:
        return {"status": "cache", "data": memory_cache[conversation_id]}

    api_key = os.getenv("BACKBOARD_API_KEY")
    base = os.getenv("BACKBOARD_BASE_URL", "https://api.backboard.io/v1/memory")
    if not api_key:
        return {"status": "stub", "data": None}

    try:
        resp = requests.get(
            f"{base}/{conversation_id}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20,
        )
        if resp.ok:
            data = resp.json()
            memory_cache[conversation_id] = data
            return {"status": "ok", "data": data}
    except Exception:
        pass

    return {"status": "error", "data": None}


def get_saved_videos_for_conversation(conversation_id: str) -> List[Dict[str, Any]]:
    local = last_videos_by_conversation.get(conversation_id) or []
    if local:
        return local

    mem = backboard_fetch(conversation_id)
    data = mem.get("data") if isinstance(mem, dict) else None
    if not isinstance(data, dict):
        return []

    saved = data.get("last_videos") or data.get("videos") or []
    if isinstance(saved, list):
        valid = [v for v in saved if isinstance(v, dict) and v.get("url")]
        if valid:
            last_videos_by_conversation[conversation_id] = valid[:3]
            return valid[:3]
    return []


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "time": now_iso()})


@app.post("/api/me")
def upsert_me():
    user_id = get_user_id_from_request()
    if not user_id:
        # Keep frontend bootstrap resilient; profile upsert is optional in MVP.
        return jsonify({"status": "ignored", "detail": "x-user-id header missing"})
    if not supabase_is_enabled():
        return jsonify({"status": "ignored", "detail": "Supabase is not configured on backend"})

    body = safe_json()
    email = (body.get("email") or "").strip()
    full_name = (body.get("full_name") or "").strip()
    try:
        profile = supabase_upsert_profile(user_id, email=email, full_name=full_name)
        return jsonify({"profile": profile})
    except Exception as exc:
        return jsonify({"error": f"Failed to save profile: {exc}"}), 502


@app.get("/api/conversations")
def get_conversations():
    user_id = get_user_id_from_request()
    if supabase_is_enabled() and not user_id:
        return jsonify({"error": "Authentication required: missing x-user-id"}), 401
    if user_id and supabase_is_enabled():
        try:
            return jsonify({"conversations": supabase_fetch_conversations(user_id)})
        except Exception as exc:
            return jsonify({"error": f"Failed to fetch conversations: {exc}"}), 502

    items = sorted(conversations.values(), key=lambda c: c["updated_at"], reverse=True)
    return jsonify({"conversations": items})


@app.post("/api/conversations/infer")
def infer_conversation():
    body = safe_json()
    site_url = (body.get("site_url") or body.get("url") or body.get("website_url") or "").strip()
    if not site_url:
        return jsonify({"error": "site_url is required"}), 400
    try:
        inferred = infer_topic_title_from_url(site_url)
        return jsonify({"site_url": site_url, "title": inferred.get("title"), "topic": inferred.get("topic")})
    except Exception as exc:
        return jsonify({"error": f"Failed to infer from site_url: {exc}"}), 400


@app.post("/api/conversations")
def create_conversation():
    body = safe_json()
    title = (body.get("title") or "").strip()
    topic = (body.get("topic") or "").strip()
    site_url = (body.get("site_url") or body.get("url") or body.get("website_url") or "").strip()

    if site_url and (not title or not topic):
        try:
            inferred = infer_topic_title_from_url(site_url)
            if not title:
                title = inferred.get("title", "").strip()
            if not topic:
                topic = inferred.get("topic", "").strip()
        except Exception as exc:
            return jsonify({"error": f"Failed to infer topic/title from site_url: {exc}"}), 400

    if not title or not topic:
        return jsonify({"error": "title and topic are required, unless site_url is provided for inference"}), 400

    user_id = get_user_id_from_request()
    if supabase_is_enabled() and not user_id:
        return jsonify({"error": "Authentication required: missing x-user-id"}), 401

    cid = new_id()
    item = {
        "id": cid,
        "title": title,
        "topic": topic,
        "site_url": site_url or None,
        "source_url": site_url or None,
        "source_type": "youtube" if _youtube_video_id_from_url(site_url or "") else ("website" if site_url else None),
        "parked_questions": [],
        "session_goal": "",
        "learner_profile": default_learner_profile(),
        "plan_delivered": False,
        "goal_prompted": False,
        "assistant_turn_count": 0,
        "mode_cycle_index": 0,
        "current_mode": "explanation",
        "learning_steps": infer_learning_steps(topic, ""),
        "progress_index": 0,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    if site_url:
        try:
            item.update(build_source_context_from_url(site_url))
            item["learning_steps"] = infer_learning_steps(topic, str(item.get("source_context") or ""))
        except Exception as exc:
            item["source_context_note"] = f"Source context unavailable: {exc}"

    conversations[cid] = item
    messages_by_conversation[cid] = []
    quiz_attempts_by_conversation[cid] = []
    last_videos_by_conversation[cid] = []
    interactive_quiz_state[cid] = {"active": False}

    if user_id and supabase_is_enabled():
        try:
            supabase_insert_conversation(item, user_id)
        except Exception as exc:
            return jsonify({"error": f"Failed to save conversation: {exc}"}), 502

    backboard_upsert(cid)
    return jsonify(item), 201


@app.get("/api/conversations/<conversation_id>/messages")
def get_messages(conversation_id: str):
    user_id = get_user_id_from_request()
    if supabase_is_enabled() and not user_id:
        return jsonify({"error": "Authentication required: missing x-user-id"}), 401
    if user_id and supabase_is_enabled():
        try:
            conv = supabase_fetch_conversation(user_id, conversation_id)
            if not conv:
                return jsonify({"error": "Conversation not found"}), 404
            conv = enrich_conversation_source_context(conversation_id, conv, fetch_if_missing=False)
            return jsonify(
                {
                    "conversation": conv,
                    "messages": supabase_fetch_messages(user_id, conversation_id),
                    "memory": backboard_fetch(conversation_id),
                }
            )
        except Exception as exc:
            return jsonify({"error": f"Failed to fetch messages: {exc}"}), 502

    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    return jsonify(
        {
            "conversation": conv,
            "messages": messages_by_conversation.get(conversation_id, []),
            "memory": backboard_fetch(conversation_id),
        }
    )


def generate_flashcards_for_conversation(topic: str, msgs: List[Dict[str, Any]], limit: int = 5) -> List[Dict[str, Any]]:
    assistant_msgs = [str(m.get("content") or "").strip() for m in msgs if m.get("role") == "assistant"]
    assistant_msgs = [m for m in assistant_msgs if m]
    context = "\n".join(assistant_msgs[-10:])[:9000]
    cards: List[Dict[str, Any]] = []

    if context and ChatPromptTemplate and _get_llm():
        try:
            llm = _get_llm()
            prompt = ChatPromptTemplate.from_template(
                """You create adaptive flashcards for a tutoring chat.
Topic: {topic}
Conversation context:
{context}

Return ONLY JSON array (max {limit} items), where each item is:
{{"question":"...", "answer":"...", "keywords":["k1","k2","k3"], "hint":"..."}}
Rules:
- Questions must test understanding, not memorization only.
- Keep answer concise (1-2 lines).
- Keywords must be short and concrete.
"""
            )
            out = (prompt | llm).invoke({"topic": topic, "context": context, "limit": limit})
            raw = (getattr(out, "content", "") or "").strip()
            match = re.search(r"\[.*\]", raw, re.DOTALL)
            if match:
                parsed = json.loads(match.group(0))
                if isinstance(parsed, list):
                    for item in parsed[:limit]:
                        if not isinstance(item, dict):
                            continue
                        q = str(item.get("question") or "").strip()
                        a = str(item.get("answer") or "").strip()
                        if not q or not a:
                            continue
                        kws = [str(k).strip().lower() for k in (item.get("keywords") or []) if str(k).strip()]
                        hint = str(item.get("hint") or "").strip()
                        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{topic}:{q}"))[:12]
                        cards.append(
                            {
                                "id": cid,
                                "question": q[:220],
                                "answer": a[:320],
                                "keywords": kws[:6],
                                "hint": hint[:220],
                            }
                        )
        except Exception:
            cards = []

    if cards:
        return cards[:limit]

    # Heuristic fallback when LLM is unavailable.
    for idx, text in enumerate(assistant_msgs[-limit:]):
        parts = [p.strip() for p in re.split(r"[.!?\n]+", text) if p.strip()]
        answer = (parts[0] if parts else text)[:260]
        key_terms = tokenize(answer)[:4]
        focus = " ".join(key_terms[:2]).strip() or topic
        question = f"What is the main idea behind {focus}?"
        hint = (
            f"Use this in your answer: {', '.join(key_terms[:2])}"
            if key_terms
            else f"Connect your answer to {topic}."
        )
        cid = f"fallback-{idx}-{abs(hash(question)) % 100000}"
        cards.append(
            {
                "id": cid,
                "question": question,
                "answer": answer,
                "keywords": key_terms,
                "hint": hint,
            }
        )
    return cards[:limit]


@app.get("/api/conversations/<conversation_id>/flashcards")
def get_flashcards(conversation_id: str):
    user_id = get_user_id_from_request()
    if supabase_is_enabled() and not user_id:
        return jsonify({"error": "Authentication required: missing x-user-id"}), 401

    limit_raw = request.args.get("limit", "5")
    try:
        limit = max(1, min(10, int(limit_raw)))
    except Exception:
        limit = 5

    if user_id and supabase_is_enabled():
        try:
            conv = supabase_fetch_conversation(user_id, conversation_id)
            if not conv:
                return jsonify({"error": "Conversation not found"}), 404
            msgs = supabase_fetch_messages(user_id, conversation_id)
            cards = generate_flashcards_for_conversation(conv.get("topic", "General"), msgs, limit=limit)
            return jsonify({"cards": cards, "count": len(cards), "topic": conv.get("topic", "")})
        except Exception as exc:
            return jsonify({"error": f"Failed to build flashcards: {exc}"}), 502

    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err
    msgs = messages_by_conversation.get(conversation_id, [])
    cards = generate_flashcards_for_conversation(conv.get("topic", "General"), msgs, limit=limit)
    return jsonify({"cards": cards, "count": len(cards), "topic": conv.get("topic", "")})


def allow_contextual_decision(rationale: str, score: float = 0.85) -> Dict[str, Any]:
    return {
        "decision": "ALLOW",
        "relation": "contextual",
        "score": score,
        "rationale": rationale,
        "suggestions": [],
    }


def build_redirect_suggestions(topic: str, suggestions: Optional[List[str]] = None) -> List[str]:
    s = [x for x in (suggestions or []) if isinstance(x, str) and x.strip()]
    if len(s) >= 3:
        return s[:3]
    return [
        f"What are the core concepts in {topic}?",
        f"Give me a beginner example about {topic}.",
        f"Quiz me on {topic} (level 1).",
    ]


def build_redirect_text(topic: str, suggestions: Optional[List[str]] = None) -> str:
    s = build_redirect_suggestions(topic, suggestions)
    return (
        "I could not confidently classify this request.\n"
        f"Try one of these:\n- {s[0]}\n- {s[1]}\n- {s[2]}"
    )


def build_refuse_text(suggestions: Optional[List[str]] = None) -> str:
    s = [x for x in (suggestions or []) if isinstance(x, str) and x.strip()]
    return "I can't help with that unsafe request. " + (f"Try this instead: {s[0]}" if s else "Please ask a safe question.")


def build_intents(text: str, body: Dict[str, Any], conversation_id: str) -> Dict[str, Any]:
    inline_video_url = extract_first_youtube_url(text)
    quiz_state = interactive_quiz_state.get(conversation_id, {"active": False})
    notion_export_intent = is_notion_export_intent(text)
    report_export_intent = is_report_export_intent(text)
    report_format = infer_report_format(text)
    learning_plan_request = is_learning_plan_request(text)
    wants_video_summary = bool(inline_video_url) or is_video_summary_intent(text)
    interactive_quiz_request = is_interactive_quiz_request(text)
    quiz_answer_reveal_intent = is_quiz_answer_reveal_intent(text)
    interactive_quiz_answer = (
        bool(quiz_state.get("active"))
        and not interactive_quiz_request
        and not quiz_answer_reveal_intent
        and not notion_export_intent
        and not report_export_intent
        and not learning_plan_request
        and not wants_video_summary
    )
    return {
        "detail_requested": wants_detailed_response(text),
        "notion_export_intent": notion_export_intent,
        "report_export_intent": report_export_intent,
        "learning_plan_request": learning_plan_request,
        "report_format": report_format,
        "wants_video_summary": wants_video_summary,
        "inline_video_url": inline_video_url,
        "requested_video_url": (body.get("video_url") or "").strip(),
        "interactive_quiz_request": interactive_quiz_request,
        "quiz_answer_reveal_intent": quiz_answer_reveal_intent,
        "quiz_difficulty": get_quiz_difficulty(text),
        "quiz_state": quiz_state,
        "interactive_quiz_answer": interactive_quiz_answer,
    }


def apply_decision_overrides(decision: Dict[str, Any], intents: Dict[str, Any]) -> Dict[str, Any]:
    if decision.get("decision") == "REFUSE":
        return decision
    if intents["notion_export_intent"]:
        return allow_contextual_decision("User requested exporting current learning conversation to Notion.", score=0.85)
    if intents["report_export_intent"]:
        return allow_contextual_decision("User requested a downloadable summary report for this conversation.", score=0.85)
    if intents["learning_plan_request"]:
        return allow_contextual_decision("User requested a tailored learning plan.", score=0.9)
    if intents["interactive_quiz_request"] or intents["interactive_quiz_answer"]:
        return allow_contextual_decision("Interactive understanding-check flow for this topic.", score=0.85)
    if intents["quiz_answer_reveal_intent"] and (
        intents["quiz_state"].get("active") or intents["quiz_state"].get("last_question")
    ):
        return allow_contextual_decision("Learner asked for the answer to the current/recent quiz question.", score=0.9)
    if intents["wants_video_summary"]:
        return allow_contextual_decision("Video summarization by direct URL is allowed.", score=0.85)
    return decision


def start_quiz_state(conversation_id: str, difficulty: str, question: str) -> None:
    prev = interactive_quiz_state.get(conversation_id, {})
    interactive_quiz_state[conversation_id] = {
        "active": True,
        "difficulty": difficulty,
        "question": question,
        "asked_at": now_iso(),
        "last_question": prev.get("last_question"),
        "last_ideal_answer": prev.get("last_ideal_answer"),
        "last_feedback": prev.get("last_feedback"),
        "last_verdict": prev.get("last_verdict"),
    }


def finish_quiz_state(
    conversation_id: str,
    quiz_state: Dict[str, Any],
    difficulty: str,
    question: str,
    ideal_answer: str,
    feedback: str,
    verdict: str,
    revealed: bool = False,
) -> None:
    state = {
        "active": False,
        "difficulty": difficulty,
        "question": "",
        "asked_at": quiz_state.get("asked_at"),
        "last_question": question,
        "last_ideal_answer": ideal_answer,
        "last_feedback": feedback,
        "last_verdict": verdict,
    }
    state["revealed_at" if revealed else "answered_at"] = now_iso()
    interactive_quiz_state[conversation_id] = state


def run_allow_flow(
    conversation_id: str,
    conv: Dict[str, Any],
    text: str,
    body: Dict[str, Any],
    history: List[Dict[str, Any]],
    intents: Dict[str, Any],
    model_choice: str,
    teaching_mode: str,
    session_goal: str,
    progress_anchor: str,
    learner_profile: Dict[str, Any],
) -> Tuple[str, List[Dict[str, Any]]]:
    videos: List[Dict[str, Any]] = []
    quiz_state = intents["quiz_state"]

    if intents["notion_export_intent"]:
        summary = build_conversation_summary_for_export(conversation_id)
        notion_status = notion_upsert_topic_summary(conv["topic"], conv["title"], summary)
        if notion_status.get("status") == "ok":
            return (
                f"Done. I exported this conversation to Notion for topic '{conv['topic']}' "
                "and overwrote the existing topic page with the latest learning summary.",
                videos,
            )
        return f"I couldn't export to Notion: {notion_status.get('detail', 'unknown error')}.", videos

    should_send_plan = intents["learning_plan_request"] or (
        bool(learner_profile.get("wants_plan")) and not bool(conv.get("plan_delivered"))
    )
    if should_send_plan:
        plan_text = build_learning_plan(
            topic=conv["topic"],
            learner_profile=learner_profile,
            source_context=str(conv.get("source_context") or ""),
            model_choice=model_choice,
        )
        conv["plan_delivered"] = True
        return plan_text, videos

    if intents["interactive_quiz_request"]:
        q = generate_interactive_question(conv["topic"], history, intents["quiz_difficulty"])
        start_quiz_state(conversation_id, intents["quiz_difficulty"], q)
        return f"Nice, let's do it. {q}", videos

    if intents["quiz_answer_reveal_intent"] and (quiz_state.get("active") or quiz_state.get("last_question")):
        question = (quiz_state.get("question") or quiz_state.get("last_question") or "").strip()
        ideal = (quiz_state.get("last_ideal_answer") or "").strip()
        difficulty = quiz_state.get("difficulty") or "simple"
        if not ideal and question:
            ideal = f"A good answer should directly explain the core idea in {conv['topic']} and include one concrete detail."
        assistant_text = (
            f"Sure. For the question '{question}', a strong answer is: {ideal}"
            if question
            else f"Sure. A strong answer should explain one core idea in {conv['topic']} with one concrete detail."
        )
        finish_quiz_state(
            conversation_id,
            quiz_state,
            difficulty=difficulty,
            question=question,
            ideal_answer=ideal,
            feedback=str(quiz_state.get("last_feedback") or ""),
            verdict=str(quiz_state.get("last_verdict") or "revealed"),
            revealed=True,
        )
        return assistant_text, videos

    if intents["interactive_quiz_answer"]:
        question = (quiz_state.get("question") or "").strip()
        difficulty = quiz_state.get("difficulty") or "simple"
        result = grade_interactive_answer(conv["topic"], question, text, difficulty, history)
        verdict = result.get("verdict")
        feedback = (result.get("feedback") or "").strip()
        ideal = (result.get("ideal_answer") or "").strip()
        if not ideal:
            ideal = f"A good answer should clearly explain the core idea in {conv['topic']} and include one practical detail."

        if verdict == "correct":
            assistant_text = f"Great answer. {feedback} Want another {difficulty} check question?"
        elif verdict == "partial":
            assistant_text = f"Good effort. {feedback} A tighter answer could be: {ideal}"
        else:
            assistant_text = f"Almost there. {feedback} Better version: {ideal}"

        finish_quiz_state(
            conversation_id,
            quiz_state,
            difficulty=difficulty,
            question=question,
            ideal_answer=ideal,
            feedback=feedback,
            verdict=str(verdict or "incorrect"),
            revealed=False,
        )
        return assistant_text, videos

    if intents["wants_video_summary"]:
        video_url = intents["inline_video_url"] or intents["requested_video_url"] or str(conv.get("source_url") or conv.get("site_url") or "").strip()
        if video_url:
            try:
                summary = summarize_video(conv["topic"], video_url, transcript=None)
                return (
                    "Summary from linked source transcript.\n"
                    f"TL;DR: {summary['tldr']}\n"
                    f"Key concepts: {summary['key_concepts']}\n"
                    f"Simple examples: {summary['simple_examples']}",
                    videos,
                )
            except Exception as exc:
                return f"I could not summarize that link: {exc}", videos
        if conv.get("source_context"):
            summary = parse_summary_sections(
                summarize_text_learning_style(conv["topic"], str(conv.get("source_context") or ""))["raw"]
            )
            return (
                "Summary from linked source context.\n"
                f"TL;DR: {summary['tldr']}\n"
                f"Key concepts: {summary['key_concepts']}\n"
                f"Simple examples: {summary['simple_examples']}",
                videos,
            )
        return "I do not have linked source context yet. Please share one website or YouTube link once to seed this conversation.", videos

    return (
        generate_tutor_reply(
            conv["topic"],
            text,
            history,
            source_context=str(conv.get("source_context") or ""),
            source_url=str(conv.get("source_url") or conv.get("site_url") or ""),
            model_choice=model_choice,
            teaching_mode=teaching_mode,
            session_goal=session_goal,
            progress_anchor=progress_anchor,
            learner_profile=learner_profile,
        ),
        videos,
    )


@app.post("/api/conversations/<conversation_id>/message")
def post_message(conversation_id: str):
    user_id = get_user_id_from_request()
    if supabase_is_enabled() and not user_id:
        return jsonify({"error": "Authentication required: missing x-user-id"}), 401
    use_supabase = bool(user_id and supabase_is_enabled())

    if use_supabase:
        conv = supabase_fetch_conversation(user_id, conversation_id)
        if not conv:
            return jsonify({"error": "Conversation not found"}), 404
        conv = enrich_conversation_source_context(conversation_id, conv, fetch_if_missing=True)
    else:
        conv, err = find_conversation_or_404(conversation_id)
        if err:
            return err
        conv = enrich_conversation_source_context(conversation_id, conv, fetch_if_missing=True)
    conv = ensure_learning_state(conversation_id, conv)

    body = safe_json()
    text = (body.get("text") or "").strip()
    source = (body.get("source") or "text").strip().lower()
    model_choice = resolve_model_choice((body.get("model") or "").strip())
    voice_choice = resolve_voice_choice((body.get("voice") or "").strip())
    eager_audio = parse_bool_flag(body.get("eager_audio"), default=False)
    include_recommendations = parse_bool_flag(body.get("include_recommendations"), default=False)
    sync_memory = parse_bool_flag(body.get("sync_memory"), default=False)

    if not text:
        return jsonify({"error": "text is required"}), 400
    if source not in {"text", "audio"}:
        source = "text"

    intents = build_intents(text, body, conversation_id)
    detail_requested = intents["detail_requested"]
    profile_signals = extract_learner_profile_signals(text)
    conv["learner_profile"] = merge_learner_profile(conv.get("learner_profile"), profile_signals)
    if not conv.get("session_goal"):
        goal = extract_session_goal(text)
        if goal:
            conv["session_goal"] = goal
    if not conv.get("session_goal") and conv.get("learner_profile", {}).get("motivation"):
        conv["session_goal"] = str(conv["learner_profile"]["motivation"])[:180]

    if conv.get("learner_profile", {}).get("depth_preference") == "deep":
        detail_requested = True

    user_msg = create_message(conversation_id, "user", text, source)
    history = supabase_fetch_messages(user_id, conversation_id) if use_supabase else messages_by_conversation.get(conversation_id, [])
    history_for_analysis = history + [user_msg]
    engagement = assess_engagement(text, history_for_analysis[:-1])
    teaching_mode = select_teaching_mode(conv, text, engagement)
    conv = update_progress_from_text(conv, text)
    progress_anchor = build_progress_anchor(conv)
    alignment = classify_topic_alignment(conv["topic"], text, history_for_analysis[:-1])
    decision = topic_lock_decision(conv["topic"], text, history)
    decision = apply_decision_overrides(decision, intents)
    report_download: Optional[Dict[str, str]] = None

    videos: List[Dict[str, Any]] = []
    if decision["decision"] == "ALLOW":
        drift_eligible = not any(
            [
                intents["notion_export_intent"],
                intents["report_export_intent"],
                intents["learning_plan_request"],
                intents["interactive_quiz_request"],
                intents["interactive_quiz_answer"],
                intents["quiz_answer_reveal_intent"],
                intents["wants_video_summary"],
            ]
        )
        if drift_eligible and alignment.get("offtopic"):
            park_question(conv, text)
            assistant_text = build_bridge_message(conv, text, source_context=str(conv.get("source_context") or ""))
        elif intents["report_export_intent"]:
            try:
                summary = build_conversation_summary_for_export(conversation_id)
                report_format = intents.get("report_format", "markdown")
                report_download = build_report_download_payload(conversation_id, summary, report_format=report_format)
                format_label = "PDF" if report_format == "pdf" else "Markdown"
                assistant_text = (
                    f"Your summarized conversation report ({format_label}) is ready. "
                    "Download started."
                )
            except Exception as exc:
                assistant_text = f"I could not prepare the downloadable report: {exc}"
        else:
            assistant_text, videos = run_allow_flow(
                conversation_id=conversation_id,
                conv=conv,
                text=text,
                body=body,
                history=history,
                intents=intents,
                model_choice=model_choice,
                teaching_mode=teaching_mode,
                session_goal=str(conv.get("session_goal") or ""),
                progress_anchor=progress_anchor,
                learner_profile=normalize_learner_profile(conv.get("learner_profile")),
            )
    elif decision["decision"] == "REDIRECT":
        assistant_text = build_redirect_text(conv["topic"], decision.get("suggestions"))
    else:
        assistant_text = build_refuse_text(decision.get("suggestions"))

    if decision["decision"] == "ALLOW":
        conv["assistant_turn_count"] = int(conv.get("assistant_turn_count", 0)) + 1
        if not conv.get("session_goal") and not conv.get("goal_prompted"):
            conv["goal_prompted"] = True
    conversations[conversation_id] = {**conversations.get(conversation_id, {}), **conv}

    if decision["decision"] == "ALLOW" and not detail_requested:
        # Keep normal tutoring responses concise, shaped by learner preference.
        depth_pref = normalize_learner_profile(conv.get("learner_profile")).get("depth_preference", "balanced")
        if depth_pref == "brief":
            assistant_text = make_concise_text(assistant_text, max_sentences=2, max_chars=420)
        else:
            assistant_text = make_concise_text(assistant_text)

    assistant_msg = create_message(conversation_id, "assistant", assistant_text, "text")
    if use_supabase:
        try:
            supabase_insert_message(user_msg, user_id)
            supabase_insert_message(assistant_msg, user_id)
            supabase_touch_conversation(conversation_id, user_id)
        except Exception as exc:
            return jsonify({"error": f"Failed to persist chat messages: {exc}"}), 502
    tts = None
    if eager_audio:
        try:
            tts = vapi_tts(assistant_text, voice_choice=voice_choice)
        except Exception:
            tts = None

    memory_msgs: List[Dict[str, Any]] = []
    if sync_memory or include_recommendations:
        memory_msgs = messages_by_conversation.get(conversation_id, [])
        if use_supabase:
            try:
                memory_msgs = supabase_fetch_messages(user_id, conversation_id)
            except Exception:
                # Do not fail chat delivery if source fetch fails.
                pass

    memory_state: Dict[str, Any] = {"status": "deferred", "detail": "Memory sync skipped for fast response."}
    if sync_memory:
        memory_state = backboard_upsert(
            conversation_id,
            conv_override=conv,
            msgs_override=memory_msgs,
            attempts_override=quiz_attempts_by_conversation.get(conversation_id, []),
            quiz_state_override=interactive_quiz_state.get(conversation_id, {"active": False}),
        )
    recommendations = {"query": conv.get("topic", ""), "videos": [], "blogs": []}
    if include_recommendations:
        try:
            source_hint = (
                str(conv.get("source_title") or "").strip()
                or str(conv.get("source_context") or "")[:240].strip()
            )
            recommendations = build_resource_recommendations(
                conversation_id,
                conv.get("topic", ""),
                memory_msgs,
                source_hint=source_hint,
            )
        except Exception:
            # Recommendation failure should not block chat delivery.
            pass

    return jsonify(
        {
            "topic_policy": decision,
            "user_message": user_msg,
            "assistant_message": assistant_msg,
            "videos": videos,
            "recommendations": recommendations,
            "audio": tts,
            "report_download": report_download,
            "memory": memory_state,
            "generation": {"model": model_choice, "voice": voice_choice},
            "coaching": {
                "mode": teaching_mode,
                "engagement": engagement,
                "alignment": alignment,
                "progress_anchor": progress_anchor,
                "session_goal": conv.get("session_goal", ""),
                "learner_profile": normalize_learner_profile(conv.get("learner_profile")),
                "plan_delivered": bool(conv.get("plan_delivered")),
                "parked_questions": conv.get("parked_questions", []),
            },
        }
    )


@app.post("/api/stt")
def post_stt():
    if "audio" not in request.files:
        return jsonify({"error": "audio file is required (multipart/form-data key: audio)"}), 400

    file_storage = request.files["audio"]
    if not file_storage.filename:
        return jsonify({"error": "audio filename missing"}), 400
    topic = (request.form.get("topic") or "").strip()
    title = (request.form.get("title") or "").strip()

    try:
        result = speechmatics_transcribe(file_storage, topic=topic, title=title)
        return jsonify(result)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"STT failed: {exc}"}), 502


@app.post("/api/stt/token")
def post_stt_token():
    body = safe_json()
    ttl = body.get("ttl", 180)
    try:
        ttl_i = int(ttl)
    except Exception:
        return jsonify({"error": "ttl must be an integer"}), 400

    try:
        jwt = speechmatics_create_rt_jwt(ttl=ttl_i)
        return jsonify(
            {
                "provider": "speechmatics",
                "jwt": jwt,
                "rt_url": os.getenv("SPEECHMATICS_RT_URL", "wss://eu2.rt.speechmatics.com/v2/en"),
            }
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Failed to create STT realtime token: {exc}"}), 502


@app.post("/api/tts")
def post_tts():
    body = safe_json()
    text = (body.get("text") or "").strip()
    voice = (body.get("voice") or "").strip()
    if not text:
        return jsonify({"error": "text is required"}), 400

    return jsonify(vapi_tts(text, voice_choice=voice))


@app.get("/api/generation/options")
def get_generation_options():
    return jsonify(
        {
            "models": get_available_models(),
            "voices": get_available_voices(),
            "defaults": {
                "model": resolve_model_choice(""),
                "voice": resolve_voice_choice(""),
            },
        }
    )


@app.get("/api/conversations/<conversation_id>/videos")
def get_videos(conversation_id: str):
    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    query = (request.args.get("query") or "").strip()
    q = query or conv["topic"]

    guard = topic_lock_decision(conv["topic"], q, messages_by_conversation.get(conversation_id, []))
    if guard["decision"] == "REFUSE":
        return jsonify({"error": "Off-topic query refused", "topic_policy": guard}), 400

    videos = search_youtube_videos(conv["topic"], q)
    last_videos_by_conversation[conversation_id] = videos
    return jsonify({"topic_policy": guard, "videos": videos})


@app.get("/api/conversations/<conversation_id>/recommendations")
def get_recommendations(conversation_id: str):
    user_id = get_user_id_from_request()
    if supabase_is_enabled() and not user_id:
        return jsonify({"error": "Authentication required: missing x-user-id"}), 401

    if user_id and supabase_is_enabled():
        try:
            conv = supabase_fetch_conversation(user_id, conversation_id)
            if not conv:
                return jsonify({"error": "Conversation not found"}), 404
            msgs = supabase_fetch_messages(user_id, conversation_id)
            source_hint = (
                str(conv.get("source_title") or "").strip()
                or str(conv.get("source_context") or "")[:240].strip()
            )
            rec = build_resource_recommendations(
                conversation_id,
                conv.get("topic", ""),
                msgs,
                source_hint=source_hint,
            )
            return jsonify(rec)
        except Exception as exc:
            return jsonify({"error": f"Failed to build recommendations: {exc}"}), 502

    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    msgs = messages_by_conversation.get(conversation_id, [])
    try:
        source_hint = (
            str(conv.get("source_title") or "").strip()
            or str(conv.get("source_context") or "")[:240].strip()
        )
        rec = build_resource_recommendations(
            conversation_id,
            conv.get("topic", ""),
            msgs,
            source_hint=source_hint,
        )
        return jsonify(rec)
    except Exception as exc:
        return jsonify({"error": f"Failed to build recommendations: {exc}"}), 502


@app.post("/api/conversations/<conversation_id>/videos/summarize")
def post_video_summarize(conversation_id: str):
    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    body = safe_json()
    video_url = (body.get("video_url") or "").strip()
    video_id = (body.get("video_id") or "").strip()
    transcript = (body.get("transcript") or "").strip() or None

    if not video_url and not video_id:
        return jsonify({"error": "video_url or video_id is required"}), 400

    if not video_url and video_id:
        video_url = f"https://www.youtube.com/watch?v={video_id}"

    try:
        summary = summarize_video(conv["topic"], video_url, transcript)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Failed to summarize video: {exc}"}), 502
    teaching_text = (
        f"Video summary for {conv['topic']}:\nTL;DR: {summary['tldr']}\n"
        f"Key concepts: {summary['key_concepts']}"
    )
    assistant_msg = create_message(conversation_id, "assistant", teaching_text, "text")
    audio = vapi_tts(teaching_text)
    memory = backboard_upsert(conversation_id)

    return jsonify({"summary": summary, "assistant_message": assistant_msg, "audio": audio, "memory": memory})


@app.post("/api/conversations/<conversation_id>/youtube/transcript/summarize")
def post_youtube_transcript_summarize(conversation_id: str):
    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    body = safe_json()
    video_url = (body.get("video_url") or "").strip()
    if not video_url:
        return jsonify({"error": "video_url is required"}), 400
    if not _youtube_video_id_from_url(video_url):
        return jsonify({"error": "video_url must be a valid YouTube watch/share URL"}), 400

    try:
        yt = youtube_transcript_agent(video_url, preferred_langs=["en", "en-us", "en-gb"])
        summary = parse_summary_sections(summarize_text_learning_style(conv["topic"], yt["transcript"])["raw"])
    except Exception as exc:
        return jsonify({"error": f"YouTube transcript agent failed: {exc}"}), 502

    teaching_text = (
        f"YouTube transcript summary for {conv['topic']}:\n"
        f"TL;DR: {summary['tldr']}\n"
        f"Key concepts: {summary['key_concepts']}"
    )
    assistant_msg = create_message(conversation_id, "assistant", teaching_text, "text")
    audio = vapi_tts(teaching_text)
    memory = backboard_upsert(conversation_id)

    return jsonify(
        {
            "video_url": yt.get("video_url") or video_url,
            "video_id": yt.get("video_id"),
            "language": yt.get("language"),
            "transcript_preview": (yt.get("transcript") or "")[:280],
            "summary": summary,
            "assistant_message": assistant_msg,
            "audio": audio,
            "memory": memory,
        }
    )


@app.post("/api/conversations/<conversation_id>/scrape/summarize")
def post_scrape_summarize(conversation_id: str):
    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    body = safe_json()
    url = (body.get("url") or "").strip()
    detailed = parse_bool_flag(body.get("detail"), default=False)
    requested_max_words = body.get("max_words")
    try:
        max_words = int(requested_max_words)
    except Exception:
        max_words = 380 if detailed else 160
    if detailed:
        max_words = max(220, min(max_words, 700))
    else:
        max_words = max(100, min(max_words, 200))
    if not url:
        return jsonify({"error": "url is required"}), 400

    allowed, domain = is_allowed_domain(url)
    if not allowed:
        return jsonify(
            {
                "error": "Domain not allowed",
                "allowed_domains": sorted(ALLOWED_SCRAPE_DOMAINS),
                "domain": domain,
            }
        ), 403

    try:
        text = scrape_and_extract_text(url)
        summary_raw = summarize_text_learning_style(conv["topic"], text)["raw"]
        summary = parse_summary_sections(summary_raw)
        assistant_text = build_scraped_summary_text(
            conv["topic"],
            summary,
            detailed=detailed,
            max_words=max_words,
        )
        assistant_msg = create_message(conversation_id, "assistant", assistant_text, "text")
        audio = vapi_tts(assistant_text)
        memory = backboard_upsert(conversation_id)
        return jsonify(
            {
                "url": url,
                "domain": domain,
                "detail_mode": "detailed" if detailed else "brief",
                "word_target": max_words,
                "summary": summary,
                "assistant_message": assistant_msg,
                "audio": audio,
                "memory": memory,
            }
        )
    except Exception as exc:
        return jsonify({"error": f"Failed to scrape/summarize: {exc}"}), 500


@app.post("/api/conversations/<conversation_id>/quiz/generate")
def post_quiz_generate(conversation_id: str):
    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    body = safe_json()
    level = body.get("level")
    try:
        level_i = int(level)
    except Exception:
        return jsonify({"error": "level must be 1, 2, or 3"}), 400

    try:
        quiz = generate_quiz(conv["topic"], level_i)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({"quiz": quiz})


@app.post("/api/conversations/<conversation_id>/quiz/grade")
def post_quiz_grade(conversation_id: str):
    conv, err = find_conversation_or_404(conversation_id)
    if err:
        return err

    body = safe_json()
    level = body.get("level")
    questions = body.get("questions") or []
    answers = body.get("answers") or []

    try:
        level_i = int(level)
    except Exception:
        return jsonify({"error": "level must be 1, 2, or 3"}), 400

    if not isinstance(questions, list) or not isinstance(answers, list):
        return jsonify({"error": "questions and answers must be arrays"}), 400

    result = grade_quiz(conv["topic"], level_i, questions, answers)

    attempt = {
        "id": new_id(),
        "conversation_id": conversation_id,
        "level": level_i,
        "questions": questions,
        "answers": answers,
        "result": result,
        "created_at": now_iso(),
    }
    quiz_attempts_by_conversation.setdefault(conversation_id, []).append(attempt)
    memory = backboard_upsert(conversation_id)

    return jsonify({"attempt": attempt, "memory": memory})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=True)
