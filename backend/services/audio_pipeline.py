import base64
import json
import os
import time
from collections import Counter
from typing import Any, Callable, Dict, Optional

import requests


def _resolve_diarization_mode() -> str:
    mode = str(os.getenv("SPEECHMATICS_DIARIZATION_MODE", "speaker") or "").strip().lower()
    valid = {"none", "speaker", "channel", "speaker_change", "channel_and_speaker_change"}
    if mode not in valid:
        return "speaker"
    return mode


def _build_transcript_with_speaker_focus(results: Any) -> Dict[str, Any]:
    words = []
    speaker_counts = Counter()
    first_named_speaker = ""

    for item in list(results or []):
        if not isinstance(item, dict) or item.get("type") != "word":
            continue
        alt = (item.get("alternatives") or [{}])[0] or {}
        content = (alt.get("content") or "").strip()
        if not content:
            continue
        speaker = str(alt.get("speaker") or item.get("speaker") or "UU")
        words.append({"content": content, "speaker": speaker})
        if speaker and speaker != "UU":
            if not first_named_speaker:
                first_named_speaker = speaker
            speaker_counts[speaker] += 1

    transcript = " ".join([w["content"] for w in words]).strip()
    if not words:
        return {
            "transcript": transcript,
            "primary_speaker": "",
            "speaker_counts": {},
            "speaker_filtered": False,
            "selection_strategy": "none",
        }

    primary_speaker = ""
    selection_strategy = "none"
    first_speaker_min_words = 2
    if first_named_speaker and speaker_counts.get(first_named_speaker, 0) >= first_speaker_min_words:
        primary_speaker = first_named_speaker
        selection_strategy = "first_speaker"
    elif speaker_counts:
        primary_speaker = speaker_counts.most_common(1)[0][0]
        selection_strategy = "dominant_speaker"

    if primary_speaker:
        focused_words = [w["content"] for w in words if w["speaker"] == primary_speaker]
        focused_transcript = " ".join(focused_words).strip()
        if focused_transcript:
            return {
                "transcript": focused_transcript,
                "primary_speaker": primary_speaker,
                "speaker_counts": dict(speaker_counts),
                "speaker_filtered": True,
                "selection_strategy": selection_strategy,
            }

    return {
        "transcript": transcript,
        "primary_speaker": "",
        "speaker_counts": dict(speaker_counts),
        "speaker_filtered": False,
        "selection_strategy": "none",
    }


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


def vapi_tts(
    text: str,
    resolve_voice_choice: Callable[[str], str],
    voice_choice: str = "",
) -> Dict[str, Any]:
    selected_voice = resolve_voice_choice(voice_choice)
    api_key = os.getenv("VAPI_API_KEY")
    if api_key:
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


def speechmatics_transcribe(
    file_storage,
    topic: str = "",
    title: str = "",
    build_hints: Optional[Callable[[str, str], Any]] = None,
    normalize_transcript: Optional[Callable[[str], str]] = None,
    apply_topic_corrections: Optional[Callable[..., str]] = None,
) -> Dict[str, Any]:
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
    if mime.startswith("video/webm"):
        mime = "audio/webm"
    if mime == "application/octet-stream" and filename.lower().endswith(".webm"):
        mime = "audio/webm"

    hints = []
    if callable(build_hints):
        try:
            hints = list(build_hints(topic, title) or [])
        except Exception:
            hints = []

    config: Dict[str, Any] = {
        "type": "transcription",
        "transcription_config": {
            "language": "en",
            "operating_point": os.getenv("SPEECHMATICS_OPERATING_POINT", "standard"),
        },
    }
    diarization_mode = _resolve_diarization_mode()
    if diarization_mode != "none":
        config["transcription_config"]["diarization"] = diarization_mode
        if diarization_mode == "speaker":
            try:
                sens = float(os.getenv("SPEECHMATICS_SPEAKER_SENSITIVITY", "0.6"))
                sens = max(0.0, min(1.0, sens))
                config["transcription_config"]["speaker_diarization_config"] = {"speaker_sensitivity": sens}
            except Exception:
                pass
    if hints:
        config["transcription_config"]["additional_vocab"] = [{"content": h} for h in hints]

    submit = requests.post(
        "https://asr.api.speechmatics.com/v2/jobs/",
        headers={"Authorization": f"Bearer {api_key}"},
        files={"data_file": (filename, audio_bytes, mime)},
        data={"config": json.dumps(config)},
        timeout=45,
    )
    if not submit.ok and diarization_mode != "none":
        # Fallback: some projects/plans may reject diarization settings.
        config["transcription_config"].pop("diarization", None)
        config["transcription_config"].pop("speaker_diarization_config", None)
        diarization_mode = "none"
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
    focus = _build_transcript_with_speaker_focus(results)
    transcript = (focus.get("transcript") or "").strip()
    if not transcript:
        transcript = (transcript_payload.get("text") or "").strip()
    if not transcript:
        raise RuntimeError("Speechmatics returned empty transcript")

    if callable(normalize_transcript):
        transcript = normalize_transcript(transcript)
    if callable(apply_topic_corrections):
        transcript = apply_topic_corrections(transcript, topic=topic, title=title)

    return {
        "transcript": transcript,
        "provider": "speechmatics",
        "confidence": None,
        "job_id": job_id,
        "speaker_focus": {
            "enabled": diarization_mode != "none",
            "mode": diarization_mode,
            "primary_speaker": focus.get("primary_speaker") or "",
            "speaker_counts": focus.get("speaker_counts") or {},
            "speaker_filtered": bool(focus.get("speaker_filtered")),
            "selection_strategy": focus.get("selection_strategy") or "none",
        },
    }


def speechmatics_create_rt_jwt(ttl: int = 180) -> str:
    api_key = os.getenv("SPEECHMATICS_API_KEY")
    if not api_key:
        raise ValueError("SPEECHMATICS_API_KEY is missing")

    ttl = max(60, min(int(ttl), 3600))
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
