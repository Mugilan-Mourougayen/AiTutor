import React from "react";
import { Send, Mic, MicOff, Square } from "lucide-react";

interface ComposerProps {
  text: string;
  setText: (v: string) => void;
  transcriptPreview?: string;
  onSendText: () => void;
  onRecordToggle: () => void;
  onStopAudio: () => void;
  isRecording: boolean;
  loading: boolean;
}

export default function Composer({
  text, setText, transcriptPreview, onSendText, onRecordToggle, onStopAudio, isRecording, loading
}: ComposerProps) {
  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (text.trim() && !loading) onSendText();
    }
  };

  return (
    <div className="rounded-xl border border-border bg-card overflow-hidden">
      {/* Transcript preview */}
      {transcriptPreview && (
        <div className="px-4 pt-3 pb-1">
          <div className="px-3 py-2 rounded-lg bg-muted/60 border border-border text-xs text-muted-foreground leading-relaxed">
            <span className="font-medium text-foreground/70">Transcript: </span>
            {transcriptPreview}
          </div>
        </div>
      )}

      {/* Recording indicator */}
      {isRecording && (
        <div className="px-4 pt-3 flex items-center gap-2">
          <div className="w-2 h-2 rounded-full bg-destructive animate-pulse" />
          <span className="text-xs text-destructive font-medium">Listening… auto-stop on silence</span>
        </div>
      )}

      {/* Input area */}
      <div className="p-3 flex gap-2 items-end">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          rows={2}
          placeholder="Ask your learning question… (Enter to send)"
          disabled={loading}
          className="flex-1 resize-none px-3 py-2.5 text-sm rounded-lg bg-muted/50 border border-border text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring transition-all disabled:opacity-50"
        />
        <div className="flex flex-col gap-2">
          {/* Record toggle */}
          <button
            type="button"
            onClick={onRecordToggle}
            disabled={loading}
            title={isRecording ? "Stop recording" : "Start listening"}
            className={`w-9 h-9 rounded-lg flex items-center justify-center transition-all disabled:opacity-40 ${
              isRecording
                ? "bg-destructive/20 text-destructive border border-destructive/40 animate-recording-ring"
                : "bg-muted border border-border text-muted-foreground hover:text-foreground hover:border-border"
            }`}
          >
            {isRecording ? <MicOff size={15} /> : <Mic size={15} />}
          </button>
          {/* Stop voice */}
          <button
            type="button"
            onClick={onStopAudio}
            disabled={loading}
            title="Stop voice playback"
            className="w-9 h-9 rounded-lg flex items-center justify-center bg-muted border border-border text-muted-foreground hover:text-foreground transition-all disabled:opacity-40"
          >
            <Square size={13} />
          </button>
          {/* Send */}
          <button
            type="button"
            onClick={onSendText}
            disabled={loading || !text.trim()}
            title="Send message"
            className="w-9 h-9 rounded-lg flex items-center justify-center text-primary-foreground transition-all disabled:opacity-40 hover:opacity-90"
            style={{ background: "var(--gradient-primary)" }}
          >
            {loading ? (
              <div className="w-4 h-4 border-2 border-primary-foreground/30 border-t-primary-foreground rounded-full animate-spin" />
            ) : (
              <Send size={14} />
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
