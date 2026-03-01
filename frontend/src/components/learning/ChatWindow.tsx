import React from "react";
import { Volume2, VolumeX, Bot, User } from "lucide-react";

interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  source?: string;
  model?: string;
  voice?: string;
  audio?: any;
  metadata?: any;
}

interface Conversation {
  id: string;
  title: string;
  topic?: string;
}

interface ChatWindowProps {
  conversation: Conversation | null;
  messages: Message[];
  onReplayAudio?: (msg: Message) => void;
  chatHeight?: number;
}

export default function ChatWindow({ conversation, messages, onReplayAudio, chatHeight = 54 }: ChatWindowProps) {
  const bottomRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <section className="flex flex-col rounded-xl border border-border bg-card overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-border">
        <div>
          <h3 className="font-serif font-semibold text-foreground text-sm">
            {conversation?.title || "Select a conversation"}
          </h3>
        </div>
        {conversation?.topic && (
          <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-primary/10 text-primary border border-primary/20">
            {conversation.topic}
          </span>
        )}
      </div>

      {/* Messages */}
      <div
        className="overflow-y-auto p-4 space-y-3 flex-1"
        style={{ maxHeight: `${chatHeight}vh` }}
      >
        {messages.length === 0 && (
          <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
            <Bot size={32} className="mb-2 opacity-30" />
            <p className="text-sm">Start a conversation to begin learning</p>
          </div>
        )}
        {messages.map((m) => (
          <div
            key={m.id}
            className={`flex gap-3 animate-fade-in ${m.role === "user" ? "flex-row-reverse" : "flex-row"}`}
          >
            {/* Avatar */}
            <div className={`w-7 h-7 rounded-full flex items-center justify-center shrink-0 mt-0.5 ${
              m.role === "user"
                ? "bg-primary/20 text-primary"
                : "bg-accent/20 text-accent"
            }`}>
              {m.role === "user" ? <User size={14} /> : <Bot size={14} />}
            </div>

            {/* Bubble */}
            <div className={`flex flex-col max-w-[75%] gap-1 ${m.role === "user" ? "items-end" : "items-start"}`}>
              <div className={`px-3.5 py-2.5 rounded-2xl text-sm leading-relaxed ${
                m.role === "user"
                  ? "rounded-tr-sm text-foreground"
                  : "rounded-tl-sm text-foreground bg-muted"
              }`} style={m.role === "user" ? { background: "hsl(var(--user-bubble))", border: "1px solid hsl(var(--primary)/0.2)" } : {}}>
                <p className="whitespace-pre-wrap break-words">{m.content}</p>
              </div>
              <div className="flex items-center gap-2 px-1">
                <span className="text-xs text-muted-foreground">
                  {new Date(m.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                </span>
                {m.source && (
                  <span className="text-xs text-muted-foreground/60">{m.source}</span>
                )}
                {m.role === "assistant" && onReplayAudio && (
                  <button
                    type="button"
                    onClick={() => onReplayAudio(m)}
                    className="flex items-center gap-1 text-xs text-muted-foreground hover:text-primary transition-colors"
                  >
                    {m.audio ? <Volume2 size={12} /> : <VolumeX size={12} />}
                    <span>{m.audio ? "Replay" : "Generate"}</span>
                  </button>
                )}
              </div>
            </div>
          </div>
        ))}
        <div ref={bottomRef} />
      </div>
    </section>
  );
}
