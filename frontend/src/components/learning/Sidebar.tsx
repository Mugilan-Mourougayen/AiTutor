import React from "react";
import { Plus, Link, Loader2, BookOpen, Clock, ChevronRight } from "lucide-react";

interface Conversation {
  id: string;
  title: string;
  topic: string;
  updated_at: string;
}

interface SidebarProps {
  conversations: Conversation[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onCreate: (data: { title: string; topic: string; site_url: string }) => void;
  onInfer?: (url: string) => Promise<{ title?: string; topic?: string }>;
}

export default function Sidebar({ conversations, selectedId, onSelect, onCreate, onInfer }: SidebarProps) {
  const [title, setTitle] = React.useState("");
  const [topic, setTopic] = React.useState("");
  const [siteUrl, setSiteUrl] = React.useState("");
  const [inferLoading, setInferLoading] = React.useState(false);
  const [inferError, setInferError] = React.useState("");
  const [preview, setPreview] = React.useState<{ title: string; topic: string } | null>(null);
  const [isExpanded, setIsExpanded] = React.useState(true);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const hasManual = title.trim() && topic.trim();
    const hasUrl = siteUrl.trim();
    if (!hasManual && !hasUrl) return;
    onCreate({ title: title.trim(), topic: topic.trim(), site_url: siteUrl.trim() });
    setTitle(""); setTopic(""); setSiteUrl(""); setPreview(null); setInferError("");
  };

  const infer = async () => {
    if (!siteUrl.trim() || !onInfer) return;
    try {
      setInferLoading(true); setInferError("");
      const res = await onInfer(siteUrl.trim());
      const p = { title: (res?.title || "").trim(), topic: (res?.topic || "").trim() };
      setPreview(p);
      if (p.title) setTitle(p.title);
      if (p.topic) setTopic(p.topic);
    } catch (e: any) {
      setInferError(e.message || "Failed to infer from URL");
    } finally {
      setInferLoading(false);
    }
  };

  return (
    <aside className="flex flex-col h-full bg-sidebar border-r border-sidebar-border overflow-hidden">
      {/* Header */}
      <div className="px-4 pt-5 pb-3 flex items-center gap-2">
        <div className="w-7 h-7 rounded-lg flex items-center justify-center" style={{ background: "var(--gradient-primary)" }}>
          <BookOpen size={14} className="text-primary-foreground" />
        </div>
        <h1 className="font-serif font-semibold text-sidebar-accent-foreground text-[15px]">LearnAI</h1>
      </div>

      {/* New Conversation */}
      <div className="px-3 mb-2">
        <button
          type="button"
          onClick={() => setIsExpanded(!isExpanded)}
          className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-xs font-semibold uppercase tracking-widest text-muted-foreground hover:text-sidebar-accent-foreground hover:bg-sidebar-accent transition-colors"
        >
          <span className="flex items-center gap-2"><Plus size={12} />New Conversation</span>
          <ChevronRight size={12} className={`transition-transform ${isExpanded ? "rotate-90" : ""}`} />
        </button>
      </div>

      {isExpanded && (
        <form className="px-3 pb-3 flex flex-col gap-2" onSubmit={submit}>
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Title (optional)"
            className="w-full px-3 py-2 text-sm rounded-lg bg-sidebar-accent border border-sidebar-border text-sidebar-accent-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-sidebar-ring transition-all"
          />
          <input
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="Topic (optional)"
            className="w-full px-3 py-2 text-sm rounded-lg bg-sidebar-accent border border-sidebar-border text-sidebar-accent-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-sidebar-ring transition-all"
          />
          <div className="flex gap-2">
            <input
              value={siteUrl}
              onChange={(e) => setSiteUrl(e.target.value)}
              placeholder="Website URL (auto-fill)"
              className="flex-1 min-w-0 px-3 py-2 text-sm rounded-lg bg-sidebar-accent border border-sidebar-border text-sidebar-accent-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-sidebar-ring transition-all"
            />
            <button
              type="button"
              onClick={infer}
              disabled={!siteUrl.trim() || inferLoading}
              className="px-2.5 py-2 rounded-lg bg-sidebar-accent border border-sidebar-border text-muted-foreground hover:text-sidebar-accent-foreground disabled:opacity-40 transition-colors"
              title="Infer from URL"
            >
              {inferLoading ? <Loader2 size={14} className="animate-spin" /> : <Link size={14} />}
            </button>
          </div>
          {preview && (
            <div className="px-3 py-2 rounded-lg bg-sidebar-accent/60 border border-sidebar-border text-xs space-y-0.5">
              <div className="text-muted-foreground">Suggested: <span className="text-sidebar-accent-foreground">{preview.title || "—"}</span></div>
              <div className="text-muted-foreground">Topic: <span className="text-sidebar-accent-foreground">{preview.topic || "—"}</span></div>
            </div>
          )}
          {inferError && <div className="text-xs text-destructive px-1">{inferError}</div>}
          <button
            type="submit"
            className="w-full py-2 rounded-lg text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-40"
            style={{ background: "var(--gradient-primary)" }}
          >
            Create
          </button>
        </form>
      )}

      {/* Divider */}
      <div className="px-3 mb-1">
        <div className="px-3 py-1 text-xs font-semibold uppercase tracking-widest text-muted-foreground">
          Recent
        </div>
      </div>

      {/* Conversation list */}
      <div className="flex-1 overflow-y-auto px-3 pb-4 space-y-1">
        {conversations.length === 0 && (
          <div className="px-3 py-6 text-center text-xs text-muted-foreground">
            No conversations yet
          </div>
        )}
        {conversations.map((c) => (
          <button
            key={c.id}
            className={`w-full text-left px-3 py-2.5 rounded-lg transition-all group ${
              selectedId === c.id
                ? "bg-sidebar-primary/15 border border-sidebar-primary/30 text-sidebar-accent-foreground"
                : "hover:bg-sidebar-accent border border-transparent text-sidebar-foreground"
            }`}
            onClick={() => onSelect(c.id)}
          >
            <div className="font-medium text-sm truncate">{c.title || "Untitled"}</div>
            <div className="flex items-center gap-1 mt-0.5">
              <span className="text-xs text-muted-foreground truncate flex-1">{c.topic}</span>
              <span className="flex items-center gap-0.5 text-xs text-muted-foreground/60 shrink-0">
                <Clock size={9} />
                {new Date(c.updated_at).toLocaleDateString()}
              </span>
            </div>
          </button>
        ))}
      </div>
    </aside>
  );
}
