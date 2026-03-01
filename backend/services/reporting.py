import base64
import re
import textwrap
from datetime import datetime
from typing import Any, Callable, Dict, List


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


def build_professional_report_markdown(
    conversation_id: str,
    summary_text: str,
    conversation: Dict[str, Any],
    now_iso_fn: Callable[[], str],
) -> str:
    title = str(conversation.get("title") or "Learning Conversation")
    topic = str(conversation.get("topic") or "General")
    goal = str(conversation.get("session_goal") or "").strip()
    summary_clean = (summary_text or "").strip() or "Cheatsheet content is not available yet."
    if len(summary_clean) > 9000:
        summary_clean = summary_clean[:9000] + "\n..."

    return (
        "# Learning Cheatsheet\n\n"
        "## Document Control\n\n"
        f"- **Cheatsheet Title:** {title}\n"
        f"- **Topic:** {topic}\n"
        f"- **Generated On (UTC):** {now_iso_fn()}\n"
        f"- **Conversation ID:** `{conversation_id}`\n\n"
        "## Learner Goal\n\n"
        f"{goal if goal else 'Goal not explicitly captured.'}\n\n"
        "## Learning Reference\n\n"
        f"{summary_clean}\n\n"
        "## Note\n\n"
        "- This cheatsheet intentionally excludes raw chat logs and user question transcripts.\n"
    )


def build_report_download_payload(
    conversation_id: str,
    summary_text: str,
    conversation: Dict[str, Any],
    report_format: str = "markdown",
    now_iso_fn: Callable[[], str] = lambda: "",
) -> Dict[str, str]:
    title = str(conversation.get("title") or "conversation")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-").lower() or "conversation"
    date_stamp = datetime.utcnow().strftime("%Y%m%d")
    report_text = build_professional_report_markdown(conversation_id, summary_text, conversation, now_iso_fn=now_iso_fn)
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

