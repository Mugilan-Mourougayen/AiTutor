import React from "react";
import Sidebar from "@/components/learning/Sidebar";
import ChatWindow from "@/components/learning/ChatWindow";
import Composer from "@/components/learning/Composer";
import FlashcardPanel from "@/components/learning/FlashcardPanel";
import VideosPanel from "@/components/learning/VideosPanel";
import { api } from "@/services/api";
import { supabase } from "@/services/supabase";

function getPlayableAudioSrc(audio) {
  if (!audio) return null;
  if (audio.audio_url) return audio.audio_url;
  if (!audio.audio_base64) return null;
  const raw = (audio.audio_base64 || "").trim();
  if (!raw) return null;
  if (raw.startsWith("data:audio")) return raw;
  const contentType = audio.content_type || "audio/wav";
  return `data:${contentType};base64,${raw}`;
}

function getMainPoint(text) {
  const clean = (text || "")
    .replace(/#{1,6}\s*/g, "")
    .replace(/\*\*/g, "")
    .replace(/`/g, "")
    .replace(/[-*]\s+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!clean) return "";
  // Keep list structure audible and avoid cutting on numeric markers like "1."
  const listFriendly = clean
    .replace(/(\d+)\.\s+/g, "$1) ")
    .replace(/:\s+/g, ". ");
  return listFriendly.slice(0, 900);
}

function extractTranscriptText(msg) {
  if (!msg) return "";
  if (typeof msg.metadata?.transcript === "string") return msg.metadata.transcript;
  if (typeof msg.metadata?.text === "string") return msg.metadata.text;
  if (typeof msg.transcript === "string") return msg.transcript;
  if (Array.isArray(msg.results)) {
    const words = [];
    for (const item of msg.results) {
      if (item?.type !== "word") continue;
      const alt = (item.alternatives || [])[0] || {};
      if (typeof alt.content === "string" && alt.content.trim()) {
        words.push(alt.content.trim());
      }
    }
    return words.join(" ");
  }
  return "";
}

function extractTranscriptSegments(msg) {
  if (!msg) return [];
  if (Array.isArray(msg.results)) {
    const segments = [];
    for (const item of msg.results) {
      if (item?.type !== "word") continue;
      const alt = (item.alternatives || [])[0] || {};
      const content = typeof alt.content === "string" ? alt.content.trim() : "";
      if (!content) continue;
      const speaker = String(
        alt.speaker || item.speaker || alt.speaker_tag || item.speaker_tag || "UU"
      ).trim();
      segments.push({ content, speaker });
    }
    if (segments.length > 0) return segments;
  }
  const fallback = extractTranscriptText(msg).trim();
  return fallback ? [{ content: fallback, speaker: "UU" }] : [];
}

function mergeTranscript(baseText, incomingText) {
  const base = (baseText || "").replace(/\s+/g, " ").trim();
  const incoming = (incomingText || "").replace(/\s+/g, " ").trim();
  if (!incoming) return base;
  if (!base) return incoming;
  const baseLow = base.toLowerCase();
  const incLow = incoming.toLowerCase();
  if (baseLow === incLow || baseLow.endsWith(incLow)) return base;
  if (incLow.startsWith(baseLow)) return incoming;

  const baseWords = baseLow.split(" ");
  const incWords = incLow.split(" ");
  const maxOverlap = Math.min(baseWords.length, incWords.length, 12);
  for (let k = maxOverlap; k >= 1; k -= 1) {
    const baseTail = baseWords.slice(baseWords.length - k).join(" ");
    const incHead = incWords.slice(0, k).join(" ");
    if (baseTail === incHead) {
      const remainder = incoming.split(/\s+/).slice(k).join(" ");
      return `${base} ${remainder}`.replace(/\s+/g, " ").trim();
    }
  }
  return `${base} ${incoming}`.replace(/\s+/g, " ").trim();
}

function isMeaningfulTranscript(text) {
  const clean = (text || "").trim();
  if (!clean) return false;
  const words = clean.split(/\s+/).filter(Boolean);
  const alphaChars = (clean.match(/[a-z]/gi) || []).length;
  if (words.length >= 2 && alphaChars >= 4) return true;
  if (words.length >= 1 && alphaChars >= 8) return true;
  return false;
}

function chooseRecorderMimeType() {
  if (typeof MediaRecorder === "undefined" || !MediaRecorder.isTypeSupported) return "";
  const candidates = [
    "audio/ogg;codecs=opus",
    "audio/webm;codecs=opus",
    "audio/webm",
  ];
  for (const mime of candidates) {
    if (MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return "";
}

function buildClientFallbackRecommendations(topic) {
  const q = (topic || "learning").trim() || "learning";
  return {
    query: q,
    videos: [],
    blogs: [],
  };
}

function wantsDetailedSummaryFromHistory(messages) {
  const lastUser = [...(messages || [])].reverse().find((m) => m?.role === "user");
  const low = String(lastUser?.content || "").toLowerCase();
  return /(in detail|detailed|elaborate|deep dive|comprehensive|explain deeply|more detail)/.test(low);
}

export default function App() {
  const [authUser, setAuthUser] = React.useState(null);
  const [authReady, setAuthReady] = React.useState(false);
  const [authEmail, setAuthEmail] = React.useState("");
  const [authPassword, setAuthPassword] = React.useState("");
  const [authLoading, setAuthLoading] = React.useState(false);
  const [authMode, setAuthMode] = React.useState("signin");
  const [modelOptions, setModelOptions] = React.useState([]);
  const [voiceOptions, setVoiceOptions] = React.useState([]);
  const [selectedModel, setSelectedModel] = React.useState("");
  const [selectedVoice, setSelectedVoice] = React.useState("");
  const fixedChatHeight = 54;
  const [resourcesOpen, setResourcesOpen] = React.useState(() => {
    try {
      return window.localStorage.getItem("ui_resources_open") !== "0";
    } catch (_) {
      return true;
    }
  });

  const [conversations, setConversations] = React.useState([]);
  const [selectedId, setSelectedId] = React.useState(null);
  const [messages, setMessages] = React.useState([]);
  const [flashcards, setFlashcards] = React.useState([]);
  const [flashLoading, setFlashLoading] = React.useState(false);
  const [flashError, setFlashError] = React.useState("");
  const [flashModalOpen, setFlashModalOpen] = React.useState(false);
  const [recommendedBlogs, setRecommendedBlogs] = React.useState([]);
  const [recommendationQuery, setRecommendationQuery] = React.useState("");
  const [recommendationsLoading, setRecommendationsLoading] = React.useState(false);
  const [recommendationsError, setRecommendationsError] = React.useState("");
  const [text, setText] = React.useState("");
  const [transcriptPreview, setTranscriptPreview] = React.useState("");
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState("");
  const [isRecording, setIsRecording] = React.useState(false);
  const currentPlayerRef = React.useRef(null);
  const audioUnlockedRef = React.useRef(false);

  const mediaRecorderRef = React.useRef(null);
  const mediaStreamRef = React.useRef(null);
  const rtSocketRef = React.useRef(null);
  const transcriptPartsRef = React.useRef([]);
  const partialTranscriptRef = React.useRef("");
  const seenFinalChunksRef = React.useRef(new Set());
  const finalizedRef = React.useRef(false);
  const chunksRef = React.useRef([]);
  const audioContextRef = React.useRef(null);
  const analyserRef = React.useRef(null);
  const dataArrayRef = React.useRef(null);
  const animationRef = React.useRef(null);
  const silenceSinceRef = React.useRef(null);
  const recordingStartedAtRef = React.useRef(null);
  const rtFinalSignalRef = React.useRef({ done: false, waiters: [] });
  const recorderMimeTypeRef = React.useRef("audio/webm");
  const audioInterruptTokenRef = React.useRef(0);
  const speechDetectedRef = React.useRef(false);
  const speechFramesRef = React.useRef(0);
  const noiseFloorRef = React.useRef(0.008);
  const recordingAbortRef = React.useRef(false);
  const realtimeUnsupportedRef = React.useRef(false);
  const rtSpeakerWordCountsRef = React.useRef({});
  const rtPreferredSpeakerRef = React.useRef("");

  const selectedConversation = conversations.find((c) => c.id === selectedId) || null;
  const hasActiveConversation = Boolean(selectedConversation?.id);

  React.useEffect(() => {
    if (!supabase) {
      setAuthReady(true);
      return undefined;
    }
    supabase.auth.getSession().then(({ data }) => {
      const u = data?.session?.user || null;
      setAuthUser(u);
      api.setUserId(u?.id || "");
      if (u?.id) {
        api.upsertMe({ email: u.email || "" }).catch(() => {});
      }
      setAuthReady(true);
    });
    const { data: listener } = supabase.auth.onAuthStateChange((_event, session) => {
      const u = session?.user || null;
      setAuthUser(u);
      api.setUserId(u?.id || "");
      setConversations([]);
      setMessages([]);
      setFlashcards([]);
      setFlashModalOpen(false);
      setRecommendedBlogs([]);
      setRecommendationQuery("");
      setSelectedId(null);
      if (u?.id) {
        api.upsertMe({ email: u.email || "" }).catch(() => {});
      }
      setAuthReady(true);
    });
    return () => listener?.subscription?.unsubscribe();
  }, []);

  React.useEffect(() => {
    api.getGenerationOptions()
      .then((opts) => {
        const models = Array.isArray(opts?.models) ? opts.models : [];
        const voices = Array.isArray(opts?.voices) ? opts.voices : [];
        setModelOptions(models);
        setVoiceOptions(voices);
        let savedModel = "";
        let savedVoice = "";
        try {
          savedModel = window.localStorage.getItem("ui_model") || "";
          savedVoice = window.localStorage.getItem("ui_voice") || "";
        } catch (_) {
          // ignore storage issues
        }
        const defaultModel = opts?.defaults?.model || models[0] || "";
        const defaultVoice = opts?.defaults?.voice || voices[0] || "";
        const resolvedModel = models.includes(savedModel) ? savedModel : defaultModel;
        const resolvedVoice = voices.includes(savedVoice) ? savedVoice : defaultVoice;
        setSelectedModel((prev) => prev || resolvedModel);
        setSelectedVoice((prev) => prev || resolvedVoice);
      })
      .catch(() => {
        // keep app usable if options endpoint is unavailable
      });
  }, []);

  React.useEffect(() => {
    try {
      window.localStorage.setItem("ui_resources_open", resourcesOpen ? "1" : "0");
    } catch (_) {
      // ignore storage issues
    }
  }, [resourcesOpen]);

  React.useEffect(() => {
    if (!selectedModel && !selectedVoice) return;
    try {
      if (selectedModel) window.localStorage.setItem("ui_model", selectedModel);
      if (selectedVoice) window.localStorage.setItem("ui_voice", selectedVoice);
    } catch (_) {
      // ignore storage issues
    }
  }, [selectedModel, selectedVoice]);

  const handleSignUp = async () => {
    if (!supabase) {
      setError("Supabase is not configured in frontend env.");
      return;
    }
    try {
      setAuthLoading(true);
      setError("");
      const { error: signErr } = await supabase.auth.signUp({
        email: authEmail.trim(),
        password: authPassword,
      });
      if (signErr) throw signErr;
    } catch (e) {
      setError(e.message);
    } finally {
      setAuthLoading(false);
    }
  };

  const handleSignIn = async () => {
    if (!supabase) {
      setError("Supabase is not configured in frontend env.");
      return;
    }
    try {
      setAuthLoading(true);
      setError("");
      const { error: signErr } = await supabase.auth.signInWithPassword({
        email: authEmail.trim(),
        password: authPassword,
      });
      if (signErr) throw signErr;
      const { data } = await supabase.auth.getSession();
      const u = data?.session?.user || null;
      setAuthUser(u);
      api.setUserId(u?.id || "");
    } catch (e) {
      setError(e.message);
    } finally {
      setAuthLoading(false);
    }
  };

  const handleSignOut = async () => {
    if (!supabase) return;
    await supabase.auth.signOut();
    setConversations([]);
    setMessages([]);
    setFlashcards([]);
    setFlashModalOpen(false);
    setRecommendedBlogs([]);
    setRecommendationQuery("");
    setSelectedId(null);
  };

  const unlockAudioPlayback = React.useCallback(async () => {
    if (audioUnlockedRef.current) return true;
    try {
      const primer = new Audio(
        "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA="
      );
      primer.muted = true;
      await primer.play();
      primer.pause();
      audioUnlockedRef.current = true;
      return true;
    } catch (_) {
      return false;
    }
  }, []);

  const speakFallback = React.useCallback((text) => {
    if (!("speechSynthesis" in window)) return;
    const utterance = new SpeechSynthesisUtterance(getMainPoint(text));
    utterance.rate = 1.0;
    utterance.pitch = 1.0;
    const key = (selectedVoice || "").toLowerCase();
    const voices = window.speechSynthesis.getVoices() || [];
    const voiceHints = {
      alloy: ["alloy", "aria", "female", "samantha", "zira"],
      ash: ["ash", "male", "david", "guy"],
      ballad: ["ballad", "male", "narrator"],
      coral: ["coral", "female", "jenny"],
      echo: ["echo", "male", "daniel"],
      fable: ["fable", "female", "story"],
      nova: ["nova", "female", "emma", "sara"],
      onyx: ["onyx", "male", "deep"],
      sage: ["sage", "female", "calm"],
      shimmer: ["shimmer", "female", "soft"],
      verse: ["verse", "male", "narrator"],
    };
    const hints = voiceHints[key] || [key];
    const selectedBrowserVoice = voices.find((v) => {
      const hay = `${v.name} ${v.lang}`.toLowerCase();
      return hints.some((hint) => hint && hay.includes(hint));
    });
    if (selectedBrowserVoice) {
      utterance.voice = selectedBrowserVoice;
    }
    if (["ash", "echo", "onyx", "verse", "ballad"].includes(key)) {
      utterance.pitch = 0.9;
    }
    if (["nova", "sage", "shimmer", "coral", "fable"].includes(key)) {
      utterance.pitch = 1.15;
    }
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  }, [selectedVoice]);

  const stopAudioPlayback = React.useCallback(() => {
    audioInterruptTokenRef.current += 1;
    if (currentPlayerRef.current) {
      currentPlayerRef.current.pause();
      currentPlayerRef.current.currentTime = 0;
      currentPlayerRef.current = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }, []);

  const triggerReportDownload = React.useCallback((report) => {
    if (!report?.content_base64) return;
    try {
      const raw = window.atob(report.content_base64);
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i += 1) {
        bytes[i] = raw.charCodeAt(i);
      }
      const blob = new Blob([bytes], {
        type: report.content_type || "text/markdown;charset=utf-8",
      });
      const url = window.URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = report.filename || "conversation-summary.md";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.URL.revokeObjectURL(url);
    } catch (e) {
      setError(`Report download failed: ${e.message}`);
    }
  }, []);

  const playAssistantAudio = React.useCallback(async (audioPayload, textForTts = "", messageId = null, voiceForTts = "") => {
    const playbackToken = audioInterruptTokenRef.current;
    let audio = audioPayload;
    let src = getPlayableAudioSrc(audio);

    if (audio?.provider === "vapi-stub") {
      if (textForTts.trim()) {
        if (playbackToken !== audioInterruptTokenRef.current) return;
        speakFallback(textForTts);
        return;
      }
    }

    if (!src && textForTts.trim()) {
      try {
        const tts = await api.tts(textForTts.trim(), { voice: voiceForTts || selectedVoice || "" });
        if (playbackToken !== audioInterruptTokenRef.current) return;
        audio = tts;
        if (audio?.provider === "vapi-stub") {
          speakFallback(textForTts);
          return;
        }
        src = getPlayableAudioSrc(audio);
        if (messageId && src) {
          setMessages((prev) =>
            prev.map((m) => (m.id === messageId ? { ...m, audio } : m))
          );
        }
      } catch (e) {
        setError(`TTS failed: ${e.message}`);
        if (textForTts.trim()) speakFallback(textForTts);
        return;
      }
    }

    if (!src) {
      setError("No playable audio returned.");
      if (playbackToken !== audioInterruptTokenRef.current) return;
      if (textForTts.trim()) speakFallback(textForTts);
      return;
    }

    try {
      if (playbackToken !== audioInterruptTokenRef.current) return;
      if (currentPlayerRef.current) {
        stopAudioPlayback();
      }
      const player = new Audio(src);
      currentPlayerRef.current = player;
      if (playbackToken !== audioInterruptTokenRef.current) return;
      await player.play();
    } catch (e) {
      const unlocked = await unlockAudioPlayback();
      if (unlocked) {
        try {
          if (playbackToken !== audioInterruptTokenRef.current) return;
          const retry = new Audio(src);
          currentPlayerRef.current = retry;
          if (playbackToken !== audioInterruptTokenRef.current) return;
          await retry.play();
          return;
        } catch (_) {
          // continue to fallback
        }
      }
      setError(`Audio playback failed: ${e.message}`);
      if (playbackToken !== audioInterruptTokenRef.current) return;
      if (textForTts.trim()) speakFallback(textForTts);
    }
  }, [selectedVoice, speakFallback, stopAudioPlayback, unlockAudioPlayback]);

  React.useEffect(() => {
    if (!selectedVoice) return;
    setMessages((prev) => {
      let changed = false;
      const next = prev.map((m) => {
        if (m.role !== "assistant") return m;
        if (m.voice === selectedVoice) return m;
        changed = true;
        return { ...m, voice: selectedVoice, audio: null };
      });
      return changed ? next : prev;
    });
  }, [selectedVoice, selectedId, messages]);

  React.useEffect(() => {
    const onFirstInteraction = () => {
      unlockAudioPlayback().catch(() => {});
      window.removeEventListener("pointerdown", onFirstInteraction);
      window.removeEventListener("keydown", onFirstInteraction);
    };
    window.addEventListener("pointerdown", onFirstInteraction, { once: true });
    window.addEventListener("keydown", onFirstInteraction, { once: true });
    return () => {
      window.removeEventListener("pointerdown", onFirstInteraction);
      window.removeEventListener("keydown", onFirstInteraction);
    };
  }, [unlockAudioPlayback]);

  const loadConversations = React.useCallback(async () => {
    const data = await api.getConversations();
    setConversations(data.conversations || []);
    if (!selectedId && data.conversations?.[0]?.id) {
      setSelectedId(data.conversations[0].id);
    }
  }, [selectedId]);

  const loadFlashcards = React.useCallback(async (conversationId) => {
    if (!conversationId) {
      setFlashcards([]);
      return;
    }
    try {
      setFlashLoading(true);
      setFlashError("");
      const data = await api.getFlashcards(conversationId, 5);
      setFlashcards(data.cards || []);
    } catch (e) {
      setFlashError(e.message || "Failed to load flashcards");
    } finally {
      setFlashLoading(false);
    }
  }, []);

  const loadRecommendations = React.useCallback(async (conversationId) => {
    if (!conversationId) {
      setRecommendedBlogs([]);
      setRecommendationQuery("");
      return;
    }
    const topic = (conversations.find((c) => c.id === conversationId)?.topic || "learning").trim();
    try {
      setRecommendationsLoading(true);
      setRecommendationsError("");
      const data = await api.getRecommendations(conversationId);
      const blogs = Array.isArray(data?.blogs) ? data.blogs : [];
      if (!blogs.length) {
        const fallback = buildClientFallbackRecommendations(topic);
        setRecommendationQuery(fallback.query);
        setRecommendedBlogs(fallback.blogs);
      } else {
        setRecommendationQuery(data?.query || topic);
        setRecommendedBlogs(blogs);
      }
    } catch (e) {
      setRecommendationsError(e.message || "Failed to load recommendations");
      const fallback = buildClientFallbackRecommendations(topic);
      setRecommendationQuery(fallback.query);
      setRecommendedBlogs(fallback.blogs);
    } finally {
      setRecommendationsLoading(false);
    }
  }, [conversations]);

  const loadMessages = React.useCallback(async (conversationId) => {
    if (!conversationId) return;
    try {
      const data = await api.getMessages(conversationId);
      setMessages(data.messages || []);
      loadFlashcards(conversationId).catch(() => {});
      loadRecommendations(conversationId).catch(() => {});
    } catch (e) {
      if ((e.message || "").toLowerCase().includes("conversation not found")) {
        setSelectedId(null);
        setMessages([]);
        setFlashcards([]);
        setFlashModalOpen(false);
        setRecommendedBlogs([]);
        setRecommendationQuery("");
        await loadConversations().catch(() => {});
        setError("This conversation is no longer available. Please select one from the list.");
        return;
      }
      throw e;
    }
  }, [loadConversations, loadFlashcards, loadRecommendations]);

  React.useEffect(() => {
    if (supabase && !authUser) return;
    loadConversations().catch((e) => setError(e.message));
  }, [authUser, loadConversations]);

  React.useEffect(() => {
    if (!selectedId) return;
    if (!selectedConversation) {
      // Selected id is stale (e.g. after auth switch/restart). Clear it before any message fetch.
      setSelectedId(null);
      setMessages([]);
      setFlashcards([]);
      setFlashModalOpen(false);
      setRecommendedBlogs([]);
      setRecommendationQuery("");
      return;
    }
    loadMessages(selectedId).catch((e) => setError(e.message));
  }, [selectedConversation, selectedId, loadMessages]);

  const createConversation = async (payload) => {
    if (supabase && !authReady) {
      setError("Auth session is loading. Please wait a second.");
      return;
    }
    if (supabase && !authUser?.id) {
      setError("Please sign in first.");
      return;
    }
    try {
      setError("");
      const created = await api.createConversation(payload);
      await loadConversations();
      setFlashcards([]);
      setFlashModalOpen(false);
      setRecommendedBlogs([]);
      setRecommendationQuery("");
      setSelectedId(created.id);
    } catch (e) {
      setError(e.message);
    }
  };

  const inferConversationFromUrl = async (siteUrl) => {
    const res = await api.inferConversationFromUrl(siteUrl);
    return res;
  };

  const sendMessage = React.useCallback(async ({ value, source }) => {
    if (!selectedId || !value.trim()) return;
    try {
      setLoading(true);
      setError("");
      const res = await api.sendMessage(selectedId, {
        text: value.trim(),
        source,
        model: selectedModel || undefined,
        voice: selectedVoice || undefined,
        eager_audio: false,
        include_recommendations: false,
        sync_memory: false,
      });
      const assistantWithAudio = {
        ...res.assistant_message,
        audio: res.audio || null,
        model: res?.generation?.model || selectedModel || "",
        voice: res?.generation?.voice || selectedVoice || "",
      };
      if (res?.recommendations) {
        setRecommendationQuery(res.recommendations.query || "");
        setRecommendedBlogs(Array.isArray(res.recommendations.blogs) ? res.recommendations.blogs : []);
      }
      if (res?.report_download) {
        triggerReportDownload(res.report_download);
      }
      setMessages((prev) => [...prev, res.user_message, assistantWithAudio]);
      playAssistantAudio(
        res.audio,
        res.assistant_message?.content || "",
        assistantWithAudio.id,
        assistantWithAudio.voice
      ).catch(() => {});
      setText("");
      setTranscriptPreview("");
      loadConversations().catch(() => {});
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [selectedId, selectedModel, selectedVoice, loadConversations, playAssistantAudio, triggerReportDownload]);

  const summarizeSelectedBlog = React.useCallback(async (articleUrl) => {
    if (!selectedId || !articleUrl) return;
    const detailed = wantsDetailedSummaryFromHistory(messages);
    try {
      setLoading(true);
      setError("");
      const res = await api.scrapeSummarize(selectedId, {
        url: articleUrl,
        detail: detailed,
        max_words: detailed ? 420 : 170,
      });
      if (res?.assistant_message) {
        const assistantWithAudio = {
          ...res.assistant_message,
          audio: res.audio || null,
          model: selectedModel || "",
          voice: selectedVoice || "",
        };
        setMessages((prev) => [...prev, assistantWithAudio]);
        playAssistantAudio(
          res.audio,
          res.assistant_message?.content || "",
          assistantWithAudio.id,
          selectedVoice
        ).catch(() => {});
      }
      loadConversations().catch(() => {});
    } catch (e) {
      setError(e.message || "Failed to summarize article");
    } finally {
      setLoading(false);
    }
  }, [loadConversations, messages, playAssistantAudio, selectedId, selectedModel, selectedVoice]);

  const stopRecording = React.useCallback(async ({ closeSocket = true } = {}) => {
    if (animationRef.current) {
      cancelAnimationFrame(animationRef.current);
      animationRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close().catch(() => {});
      audioContextRef.current = null;
    }
    analyserRef.current = null;
    dataArrayRef.current = null;
    silenceSinceRef.current = null;
    recordingStartedAtRef.current = null;

    const recorder = mediaRecorderRef.current;
    let stopPromise = Promise.resolve();
    if (recorder && recorder.state !== "inactive") {
      stopPromise = new Promise((resolve) => {
        const prevOnStop = recorder.onstop;
        recorder.onstop = (event) => {
          try {
            if (typeof prevOnStop === "function") prevOnStop(event);
          } finally {
            recorder.onstop = prevOnStop;
            resolve();
          }
        };
      });
      recorder.stop();
    }
    if (rtSocketRef.current && closeSocket && rtSocketRef.current.readyState === WebSocket.OPEN) {
      try {
        rtSocketRef.current.send(JSON.stringify({ message: "EndOfStream" }));
      } catch (_) {
        // no-op
      }
    }
    if (rtSocketRef.current && closeSocket) {
      try {
        rtSocketRef.current.close();
      } catch (_) {
        // no-op
      }
      rtSocketRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }
    mediaRecorderRef.current = null;
    await stopPromise;
    setIsRecording(false);
  }, []);

  const flushRealtimeFinals = React.useCallback(async (timeoutMs = 120) => {
    const ws = rtSocketRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    if (!rtFinalSignalRef.current.done) {
      try {
        ws.send(JSON.stringify({ message: "EndOfStream" }));
      } catch (_) {
        // no-op
      }
      await new Promise((resolve) => {
        const timeout = setTimeout(resolve, timeoutMs);
        rtFinalSignalRef.current.waiters.push(() => {
          clearTimeout(timeout);
          resolve();
        });
      });
    }
    try {
      ws.close();
    } catch (_) {
      // no-op
    }
    if (rtSocketRef.current === ws) {
      rtSocketRef.current = null;
    }
  }, []);

  const finalizeRealtimeTranscript = React.useCallback(async () => {
    if (finalizedRef.current) return;
    finalizedRef.current = true;
    await flushRealtimeFinals();
    let transcript = transcriptPartsRef.current.reduce((acc, part) => mergeTranscript(acc, part), "");
    transcript = mergeTranscript(transcript, partialTranscriptRef.current || "");
    setTranscriptPreview(transcript);
    await stopRecording({ closeSocket: false });

    if (!transcript && chunksRef.current.length > 0) {
      try {
        const blobType = recorderMimeTypeRef.current || chunksRef.current[0]?.type || "audio/webm";
        const audioBlob = new Blob(chunksRef.current, { type: blobType });
        const sttResult = await api.stt(audioBlob, {
          topic: selectedConversation?.topic || "",
          title: selectedConversation?.title || "",
        });
        transcript = (sttResult.transcript || "").trim();
        if (!isMeaningfulTranscript(transcript) && !speechDetectedRef.current) {
          transcript = "";
        }
        setTranscriptPreview(transcript);
      } catch (e) {
        setError(`Fallback STT failed: ${e.message}`);
      }
    }

    if (recordingAbortRef.current) {
      recordingAbortRef.current = false;
      return;
    }

    if (!isMeaningfulTranscript(transcript) && !speechDetectedRef.current) {
      transcript = "";
    }

    if (!transcript) {
      setError("No speech detected. Please try again.");
      return;
    }
    await sendMessage({ value: transcript, source: "audio" });
  }, [flushRealtimeFinals, selectedConversation, sendMessage, stopRecording]);

  const monitorSilence = React.useCallback(() => {
    const analyser = analyserRef.current;
    const dataArray = dataArrayRef.current;
    if (!analyser || !dataArray || finalizedRef.current) return;

    analyser.getByteTimeDomainData(dataArray);
    let sum = 0;
    for (let i = 0; i < dataArray.length; i += 1) {
      const normalized = (dataArray[i] - 128) / 128;
      sum += normalized * normalized;
    }
    const rms = Math.sqrt(sum / dataArray.length);
    const now = Date.now();
    noiseFloorRef.current = noiseFloorRef.current * 0.96 + rms * 0.04;
    const silenceThreshold = Math.max(0.017, noiseFloorRef.current * 2.4);
    const minSpeechMsBeforeAutoStop = 700;
    const silenceMsToStop = 1300;
    const maxListenMs = 15000;
    const startedAt = recordingStartedAtRef.current || now;
    const speechNow = rms > silenceThreshold;
    if (speechNow) {
      speechDetectedRef.current = true;
      speechFramesRef.current += 1;
    }

    if (!speechNow) {
      if (!silenceSinceRef.current) silenceSinceRef.current = now;
      const enoughSpeechTime = speechDetectedRef.current && now - startedAt > minSpeechMsBeforeAutoStop;
      const silentLongEnough = now - silenceSinceRef.current > silenceMsToStop;
      if (enoughSpeechTime && silentLongEnough) {
        finalizeRealtimeTranscript().catch((e) => setError(e.message));
        return;
      }
    } else {
      silenceSinceRef.current = null;
    }

    if (now - startedAt > maxListenMs) {
      finalizeRealtimeTranscript().catch((e) => setError(e.message));
      return;
    }

    animationRef.current = requestAnimationFrame(monitorSilence);
  }, [finalizeRealtimeTranscript]);

  const startRecording = React.useCallback(async () => {
    if (isRecording || loading) return;
    if (!selectedConversation) {
      setError("Create or select a conversation before recording.");
      return;
    }
    try {
      await unlockAudioPlayback();
      setError("");
      setTranscriptPreview("");
      transcriptPartsRef.current = [];
      partialTranscriptRef.current = "";
      seenFinalChunksRef.current = new Set();
      finalizedRef.current = false;
      chunksRef.current = [];
      rtFinalSignalRef.current = { done: false, waiters: [] };
      speechDetectedRef.current = false;
      speechFramesRef.current = 0;
      noiseFloorRef.current = 0.008;
      recordingAbortRef.current = false;
      rtSpeakerWordCountsRef.current = {};
      rtPreferredSpeakerRef.current = "";

      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      mediaStreamRef.current = stream;

      const preferredMimeType = chooseRecorderMimeType();
      const recorder = preferredMimeType
        ? new MediaRecorder(stream, { mimeType: preferredMimeType })
        : new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;
      recorderMimeTypeRef.current = recorder.mimeType || preferredMimeType || "audio/webm";

      recorder.ondataavailable = (ev) => {
        if (ev.data.size === 0) return;
        if (ev.data.type) recorderMimeTypeRef.current = ev.data.type;
        chunksRef.current.push(ev.data);
        if (!rtSocketRef.current || rtSocketRef.current.readyState !== WebSocket.OPEN) return;
        ev.data.arrayBuffer().then((buffer) => {
          if (rtSocketRef.current && rtSocketRef.current.readyState === WebSocket.OPEN) {
            rtSocketRef.current.send(buffer);
          }
        });
      };

      recorder.onstop = () => {
        if (mediaStreamRef.current) {
          mediaStreamRef.current.getTracks().forEach((track) => track.stop());
          mediaStreamRef.current = null;
        }
      };

      const topicTerms = (selectedConversation.topic || "")
        .split(/[^A-Za-z0-9]+/)
        .map((s) => s.trim())
        .filter((s) => s.length >= 2);

      if (!realtimeUnsupportedRef.current) {
        try {
          const tokenRes = await api.getSttToken({ ttl: 180 });
          const rtBase = tokenRes.rt_url || "wss://eu2.rt.speechmatics.com/v2/en";
          const wsUrl = `${rtBase}?jwt=${encodeURIComponent(tokenRes.jwt)}`;
          const ws = new WebSocket(wsUrl);
          rtSocketRef.current = ws;

          await new Promise((resolve, reject) => {
            let opened = false;
            ws.onerror = () => reject(new Error("Speechmatics websocket connection failed"));
            ws.onopen = () => {
              opened = true;
              ws.send(
                JSON.stringify({
                  message: "StartRecognition",
                  audio_format: { type: "file" },
                  transcription_config: {
                    language: "en",
                    operating_point: "enhanced",
                    enable_partials: true,
                    max_delay: 1.0,
                    diarization: "speaker",
                    additional_vocab: topicTerms.slice(0, 20).map((content) => ({ content })),
                  },
                })
              );
              resolve();
            };
            ws.onmessage = (event) => {
              let msg;
              try {
                msg = JSON.parse(event.data);
              } catch (_) {
                return;
              }
              const type = msg.message || msg.type || msg.message_type || "";
              if (type === "AddTranscript" || type === "AddPartialTranscript") {
                const segments = extractTranscriptSegments(msg);
                if (!segments.length) return;

                const speakerCounts = rtSpeakerWordCountsRef.current || {};
                for (const seg of segments) {
                  const words = String(seg.content || "").split(/\s+/).filter(Boolean).length;
                  const speaker = String(seg.speaker || "UU");
                  if (!words || !speaker || speaker === "UU") continue;
                  speakerCounts[speaker] = (speakerCounts[speaker] || 0) + words;
                }
                rtSpeakerWordCountsRef.current = speakerCounts;

                if (!rtPreferredSpeakerRef.current) {
                  const firstNamedSpeaker = segments.find((seg) => {
                    const speaker = String(seg.speaker || "UU");
                    return speaker && speaker !== "UU";
                  });
                  if (firstNamedSpeaker) {
                    rtPreferredSpeakerRef.current = String(firstNamedSpeaker.speaker);
                  }
                }

                if (!rtPreferredSpeakerRef.current) {
                  let topSpeaker = "";
                  let topScore = 0;
                  for (const [speaker, score] of Object.entries(speakerCounts)) {
                    if (score > topScore) {
                      topScore = score;
                      topSpeaker = speaker;
                    }
                  }
                  if (topSpeaker) rtPreferredSpeakerRef.current = topSpeaker;
                }

                const preferredSpeaker = rtPreferredSpeakerRef.current;
                const focusedText = preferredSpeaker
                  ? segments
                      .filter((seg) => String(seg.speaker || "") === preferredSpeaker)
                      .map((seg) => seg.content)
                      .join(" ")
                  : "";
                const unknownText = segments
                  .filter((seg) => String(seg.speaker || "UU") === "UU")
                  .map((seg) => seg.content)
                  .join(" ");
                const allText = segments.map((seg) => seg.content).join(" ");
                const textPart = (focusedText || unknownText || allText).replace(/\s+/g, " ").trim();
                if (!textPart) return;
                if (!speechDetectedRef.current && !isMeaningfulTranscript(textPart)) {
                  return;
                }
                if (type === "AddPartialTranscript") {
                  partialTranscriptRef.current = textPart;
                  const combinedPreview = mergeTranscript(
                    transcriptPartsRef.current.reduce((acc, part) => mergeTranscript(acc, part), ""),
                    textPart
                  );
                  setTranscriptPreview(combinedPreview);
                  return;
                }

                const normalized = textPart.toLowerCase();
                if (!seenFinalChunksRef.current.has(normalized)) {
                  seenFinalChunksRef.current.add(normalized);
                  transcriptPartsRef.current.push(textPart);
                  const mergedFinal = transcriptPartsRef.current.reduce((acc, part) => mergeTranscript(acc, part), "");
                  setTranscriptPreview(mergedFinal);
                }
                return;
              }
              if (type === "EndOfUtterance" || type === "EndOfTranscript") {
                rtFinalSignalRef.current.done = true;
                const waiters = rtFinalSignalRef.current.waiters || [];
                rtFinalSignalRef.current.waiters = [];
                waiters.forEach((fn) => {
                  try {
                    fn();
                  } catch (_) {
                    // no-op
                  }
                });
                finalizeRealtimeTranscript().catch((e) => setError(e.message));
                return;
              }
              if (type === "Error") {
                const details = String(msg?.reason || JSON.stringify(msg));
                const detailLow = details.toLowerCase();
                if (
                  detailLow.includes("invalid audio type")
                  || detailLow.includes("could not determine type of stream")
                  || detailLow.includes("transcription_config.diarization")
                  || detailLow.includes("speaker_diarization")
                  || detailLow.includes("diarization")
                ) {
                  realtimeUnsupportedRef.current = true;
                  rtFinalSignalRef.current.done = true;
                  const waiters = rtFinalSignalRef.current.waiters || [];
                  rtFinalSignalRef.current.waiters = [];
                  waiters.forEach((fn) => {
                    try {
                      fn();
                    } catch (_) {
                      // no-op
                    }
                  });
                  try {
                    ws.close();
                  } catch (_) {
                    // no-op
                  }
                  if (rtSocketRef.current === ws) {
                    rtSocketRef.current = null;
                  }
                  return;
                }
                if (!opened) reject(new Error(details));
              }
            };
          });
        } catch (_) {
          realtimeUnsupportedRef.current = true;
          if (rtSocketRef.current) {
            try {
              rtSocketRef.current.close();
            } catch (_) {
              // no-op
            }
            rtSocketRef.current = null;
          }
        }
      }

      recorder.start(120);
      setIsRecording(true);

      const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      audioContextRef.current = audioCtx;
      const source = audioCtx.createMediaStreamSource(stream);
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 2048;
      source.connect(analyser);
      analyserRef.current = analyser;
      dataArrayRef.current = new Uint8Array(analyser.fftSize);
      recordingStartedAtRef.current = Date.now();
      animationRef.current = requestAnimationFrame(monitorSilence);
    } catch (e) {
      setError(`Recording failed: ${e.message}`);
      await stopRecording();
    }
  }, [finalizeRealtimeTranscript, isRecording, loading, monitorSilence, selectedConversation, stopRecording, unlockAudioPlayback]);

  const toggleRecording = async () => {
    if (isRecording) {
      await finalizeRealtimeTranscript();
      return;
    }
    await startRecording();
  };

  const interruptNow = React.useCallback(async () => {
    recordingAbortRef.current = true;
    finalizedRef.current = true;
    transcriptPartsRef.current = [];
    partialTranscriptRef.current = "";
    chunksRef.current = [];
    setTranscriptPreview("");
    stopAudioPlayback();
    if (isRecording) {
      await stopRecording({ closeSocket: true });
    }
  }, [isRecording, stopAudioPlayback, stopRecording]);

  React.useEffect(() => () => {
    if (currentPlayerRef.current) {
      stopAudioPlayback();
    }
    if (animationRef.current) {
      cancelAnimationFrame(animationRef.current);
    }
    if (audioContextRef.current) {
      audioContextRef.current.close().catch(() => {});
    }
    if (rtSocketRef.current) {
      try {
        rtSocketRef.current.close();
      } catch (_) {
        // no-op
      }
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
    }
  }, [stopAudioPlayback]);

  return (
    <>
      {!supabase && (
        <div className="auth-page">
          <div className="auth-card">
            <h2>Configuration needed</h2>
            <p>Set `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` to enable auth.</p>
          </div>
        </div>
      )}
      {supabase && !authReady && (
        <div className="auth-page">
          <div className="auth-card">
            <h2>Loading session...</h2>
          </div>
        </div>
      )}
      {supabase && authReady && !authUser && (
        <div className="auth-page">
          <div className="auth-card">
            <h2>{authMode === "signin" ? "Sign In" : "Sign Up"}</h2>
            <input
              placeholder="Email"
              value={authEmail}
              onChange={(e) => setAuthEmail(e.target.value)}
            />
            <input
              type="password"
              placeholder="Password"
              value={authPassword}
              onChange={(e) => setAuthPassword(e.target.value)}
            />
            {authMode === "signin" ? (
              <button type="button" onClick={handleSignIn} disabled={authLoading}>
                Sign In
              </button>
            ) : (
              <button type="button" onClick={handleSignUp} disabled={authLoading}>
                Sign Up
              </button>
            )}
            <button
              type="button"
              className="ghost-btn"
              onClick={() => setAuthMode((m) => (m === "signin" ? "signup" : "signin"))}
              disabled={authLoading}
            >
              {authMode === "signin" ? "Need an account? Sign Up" : "Already have an account? Sign In"}
            </button>
            {error && <div className="error">{error}</div>}
          </div>
        </div>
      )}
      {supabase && authReady && authUser && (
        <div className="app-shell">
          <Sidebar
            conversations={conversations}
            selectedId={selectedId}
            onSelect={setSelectedId}
            onCreate={createConversation}
            onInfer={inferConversationFromUrl}
          />

          <main className="main">
            <section className="panel top-toolbar">
              <div className="toolbar-row">
                <div className="toolbar-user">
                  <span className="source-tag">Signed in</span>
                  <strong>{authUser.email}</strong>
                </div>
                <div className="toolbar-actions">
                  <button
                    type="button"
                    className="ghost-btn"
                    onClick={() => setResourcesOpen((open) => !open)}
                    disabled={!hasActiveConversation}
                  >
                    {resourcesOpen ? "Hide Resources" : "Show Resources"}
                  </button>
                  <button
                    type="button"
                    className="ghost-btn"
                    onClick={() => {
                      setFlashModalOpen(true);
                      if (selectedId) loadFlashcards(selectedId).catch((e) => setFlashError(e.message));
                    }}
                    disabled={!hasActiveConversation}
                  >
                    Open Flashcard Game
                  </button>
                  <button type="button" className="ghost-btn" onClick={handleSignOut}>
                    Sign Out
                  </button>
                </div>
              </div>
              <div className="toolbar-grid">
                <label>
                  Voice
                  <select
                    value={selectedVoice || ""}
                    onChange={(e) => setSelectedVoice(e.target.value)}
                    disabled={loading || !voiceOptions.length}
                  >
                    {voiceOptions.map((voice) => (
                      <option key={voice} value={voice}>{voice}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Model
                  <select
                    value={selectedModel || ""}
                    onChange={(e) => setSelectedModel(e.target.value)}
                    disabled={loading || !modelOptions.length}
                  >
                    {modelOptions.map((model) => (
                      <option key={model} value={model}>{model}</option>
                    ))}
                  </select>
                </label>
              </div>
            </section>
            {!hasActiveConversation && (
              <section className="panel">
                <h3>Start Or Continue A Conversation</h3>
                <p>Create a new conversation with title + topic from the left sidebar, or select any previous conversation to continue learning.</p>
              </section>
            )}
            {hasActiveConversation && (
              <>
                <section className={`workspace ${resourcesOpen ? "resources-open" : "resources-closed"}`}>
                  <div className="chat-stack">
                    <ChatWindow
                      conversation={selectedConversation}
                      messages={messages}
                      chatHeight={fixedChatHeight}
                      onReplayAudio={(message) =>
                        unlockAudioPlayback()
                          .then(() => playAssistantAudio(null, message.content || "", message.id, selectedVoice))
                          .catch(() => playAssistantAudio(null, message.content || "", message.id, selectedVoice))
                      }
                    />
                    <Composer
                      text={text}
                      setText={setText}
                      transcriptPreview={transcriptPreview}
                      onSendText={() =>
                        unlockAudioPlayback()
                          .then(() => sendMessage({ value: text, source: "text" }))
                          .catch(() => sendMessage({ value: text, source: "text" }))
                      }
                      onRecordToggle={() => toggleRecording().catch((e) => setError(e.message))}
                      onStopAudio={() => interruptNow().catch((e) => setError(e.message))}
                      isRecording={isRecording}
                      loading={loading}
                    />
                  </div>
                  <aside className={`resources-drawer ${resourcesOpen ? "open" : "closed"}`} aria-hidden={!resourcesOpen}>
                    <VideosPanel
                      blogs={recommendedBlogs}
                      loading={recommendationsLoading}
                      error={recommendationsError}
                      query={recommendationQuery}
                      onRefresh={() => loadRecommendations(selectedId).catch((e) => setRecommendationsError(e.message))}
                      onSummarizeBlog={(url) => summarizeSelectedBlog(url).catch((e) => setError(e.message))}
                    />
                  </aside>
                </section>
                <FlashcardPanel
                  open={flashModalOpen}
                  onClose={() => setFlashModalOpen(false)}
                  cards={flashcards}
                  loading={flashLoading}
                  error={flashError}
                  onRefresh={() => loadFlashcards(selectedId).catch((e) => setFlashError(e.message))}
                />
              </>
            )}

            {error && <div className="error">{error}</div>}
          </main>
        </div>
      )}
    </>
  );
}

