const API_BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:5000";
let currentUserId = "";

try {
  const persisted = localStorage.getItem("auth_user_id") || "";
  currentUserId = persisted;
} catch (_) {
  // ignore storage errors
}

async function req(path: string, options: RequestInit & { headers?: Record<string, string> } = {}) {
  let uid = currentUserId;
  if (!uid) {
    try { uid = localStorage.getItem("auth_user_id") || ""; } catch (_) {}
  }
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      ...(uid ? { "x-user-id": uid } : {}),
      ...(options.headers || {}),
    },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as any).error || `Request failed: ${res.status}`);
  return data;
}

export const api = {
  setUserId: (userId: string) => {
    currentUserId = userId || "";
    try {
      if (currentUserId) localStorage.setItem("auth_user_id", currentUserId);
      else localStorage.removeItem("auth_user_id");
    } catch (_) {}
  },
  getConversations: () => req("/api/conversations"),
  getGenerationOptions: () => req("/api/generation/options"),
  inferConversationFromUrl: (siteUrl: string) =>
    req("/api/conversations/infer", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ site_url: siteUrl, user_id: currentUserId || undefined }) }),
  createConversation: (payload: object) =>
    req("/api/conversations", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...payload, user_id: currentUserId || undefined }) }),
  getMessages: (conversationId: string) => req(`/api/conversations/${conversationId}/messages`),
  getFlashcards: (conversationId: string, limit = 5) =>
    req(`/api/conversations/${conversationId}/flashcards?limit=${encodeURIComponent(limit)}`),
  getRecommendations: (conversationId: string) =>
    req(`/api/conversations/${conversationId}/recommendations`),
  sendMessage: (conversationId: string, payload: object) =>
    req(`/api/conversations/${conversationId}/message`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...payload, user_id: currentUserId || undefined }) }),
  stt: async (audioBlob: Blob, meta: { topic?: string; title?: string } = {}) => {
    const blobType = (audioBlob?.type || "").toLowerCase();
    let filename = "recording.webm";
    if (blobType.includes("ogg")) filename = "recording.ogg";
    else if (blobType.includes("wav")) filename = "recording.wav";
    else if (blobType.includes("mpeg") || blobType.includes("mp3")) filename = "recording.mp3";
    const formData = new FormData();
    formData.append("audio", audioBlob, filename);
    if (meta.topic) formData.append("topic", meta.topic);
    if (meta.title) formData.append("title", meta.title);
    return req("/api/stt", { method: "POST", body: formData });
  },
  getSttToken: (payload: object = {}) =>
    req("/api/stt/token", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  tts: (text: string, opts: { voice?: string } = {}) =>
    req("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, voice: opts.voice || undefined }) }),
  getVideos: (conversationId: string, query?: string) =>
    req(`/api/conversations/${conversationId}/videos?query=${encodeURIComponent(query || "")}`),
  summarizeVideo: (conversationId: string, payload: object) =>
    req(`/api/conversations/${conversationId}/videos/summarize`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  summarizeYoutubeTranscript: (conversationId: string, payload: object) =>
    req(`/api/conversations/${conversationId}/youtube/transcript/summarize`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  scrapeSummarize: (conversationId: string, payload: object) =>
    req(`/api/conversations/${conversationId}/scrape/summarize`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  generateQuiz: (conversationId: string, level: number) =>
    req(`/api/conversations/${conversationId}/quiz/generate`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ level }) }),
  gradeQuiz: (conversationId: string, payload: object) =>
    req(`/api/conversations/${conversationId}/quiz/grade`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  upsertMe: (payload: object) =>
    req("/api/me", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
};
