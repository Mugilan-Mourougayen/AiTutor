import re
from typing import Any, Callable, Dict, List, Optional


def generate_quiz(
    topic: str,
    level: int,
    llm: Optional[Any] = None,
    prompt_template_cls: Optional[Any] = None,
) -> Dict[str, Any]:
    if level not in {1, 2, 3}:
        raise ValueError("level must be 1, 2, or 3")

    if llm and prompt_template_cls:
        try:
            prompt = prompt_template_cls.from_template(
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


def grade_quiz(
    topic: str,
    level: int,
    questions: List[Dict[str, Any]],
    answers: List[str],
    tokenize_fn: Callable[[str], List[str]],
) -> Dict[str, Any]:
    feedback = []
    score = 0
    max_score = len(questions)

    topic_terms = set(tokenize_fn(topic))
    for idx, q in enumerate(questions):
        ans = (answers[idx] if idx < len(answers) else "").strip()
        if not ans:
            feedback.append({"question_id": q.get("id", idx + 1), "score": 0, "feedback": "No answer provided."})
            continue

        ans_tokens = set(tokenize_fn(ans))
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

