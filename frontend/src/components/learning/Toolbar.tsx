import React from "react";
import { LogOut, Layers, Settings, ChevronDown } from "lucide-react";

interface ToolbarProps {
  userEmail: string;
  voiceOptions: string[];
  modelOptions: string[];
  selectedVoice: string;
  selectedModel: string;
  sidebarWidth: number;
  chatHeight: number;
  loading: boolean;
  hasActiveConversation: boolean;
  onVoiceChange: (v: string) => void;
  onModelChange: (v: string) => void;
  onSidebarWidthChange: (v: number) => void;
  onChatHeightChange: (v: number) => void;
  onOpenFlashcards: () => void;
  onSignOut: () => void;
}

export default function Toolbar({
  userEmail, voiceOptions, modelOptions, selectedVoice, selectedModel,
  sidebarWidth, chatHeight, loading, hasActiveConversation,
  onVoiceChange, onModelChange, onSidebarWidthChange, onChatHeightChange,
  onOpenFlashcards, onSignOut,
}: ToolbarProps) {
  const [showSettings, setShowSettings] = React.useState(false);

  return (
    <div className="rounded-xl border border-border bg-card">
      {/* Main toolbar row */}
      <div className="flex items-center justify-between px-4 py-2.5">
        <div className="flex items-center gap-2">
          <div className="w-1.5 h-1.5 rounded-full bg-success" />
          <span className="text-xs text-muted-foreground">{userEmail}</span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onOpenFlashcards}
            disabled={!hasActiveConversation}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-primary border border-primary/30 bg-primary/10 hover:bg-primary/20 transition-colors disabled:opacity-40"
          >
            <Layers size={12} />
            Flashcard Game
          </button>
          <button
            type="button"
            onClick={() => setShowSettings(!showSettings)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${showSettings ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-muted/50"}`}
          >
            <Settings size={12} />
            <ChevronDown size={10} className={`transition-transform ${showSettings ? "rotate-180" : ""}`} />
          </button>
          <button
            type="button"
            onClick={onSignOut}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
          >
            <LogOut size={12} />
          </button>
        </div>
      </div>

      {/* Collapsible settings */}
      {showSettings && (
        <div className="px-4 pb-3 pt-1 border-t border-border grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3">
          {/* Voice */}
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground font-medium">Voice</span>
            <div className="relative">
              <select value={selectedVoice || ""} onChange={(e) => onVoiceChange(e.target.value)}
                disabled={loading || !voiceOptions.length}
                className="w-full appearance-none pl-2.5 pr-6 py-1.5 text-xs rounded-lg bg-muted/50 border border-border text-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-40">
                {voiceOptions.map((v) => <option key={v} value={v}>{v}</option>)}
              </select>
              <ChevronDown size={10} className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none" />
            </div>
          </label>
          {/* Model */}
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground font-medium">Model</span>
            <div className="relative">
              <select value={selectedModel || ""} onChange={(e) => onModelChange(e.target.value)}
                disabled={loading || !modelOptions.length}
                className="w-full appearance-none pl-2.5 pr-6 py-1.5 text-xs rounded-lg bg-muted/50 border border-border text-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-40">
                {modelOptions.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
              <ChevronDown size={10} className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none" />
            </div>
          </label>
          {/* Sidebar width */}
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground font-medium">Sidebar {sidebarWidth}px</span>
            <input type="range" min="260" max="460" step="10" value={sidebarWidth}
              onChange={(e) => onSidebarWidthChange(Number(e.target.value))}
              className="w-full h-1.5 accent-primary cursor-pointer" />
          </label>
          {/* Chat height */}
          <label className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground font-medium">Chat {chatHeight}vh</span>
            <input type="range" min="36" max="75" step="1" value={chatHeight}
              onChange={(e) => onChatHeightChange(Number(e.target.value))}
              className="w-full h-1.5 accent-primary cursor-pointer" />
          </label>
        </div>
      )}
    </div>
  );
}
