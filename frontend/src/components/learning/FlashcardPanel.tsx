import React from "react";
import { X, RefreshCw, Layers, Shuffle } from "lucide-react";

function shuffle<T>(values: T[]): T[] {
  const arr = [...values];
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

interface Card { id: string; question: string; answer: string; }

interface FlashcardPanelProps {
  open: boolean;
  onClose: () => void;
  cards: Card[];
  loading: boolean;
  error: string;
  onRefresh: () => void;
}

export default function FlashcardPanel({ open, onClose, cards, loading, error, onRefresh }: FlashcardPanelProps) {
  const [mode, setMode] = React.useState<"pick" | "match">("pick");
  const [pickSelections, setPickSelections] = React.useState<Record<string, string>>({});
  const [matchSelections, setMatchSelections] = React.useState<Record<string, string>>({});
  const [activeQuestionId, setActiveQuestionId] = React.useState("");

  const cardsSafe = Array.isArray(cards) ? cards : [];
  const cardsKey = React.useMemo(() => cardsSafe.map((c) => `${c.id}:${(c.answer || "").length}`).join("|"), [cardsSafe]);

  React.useEffect(() => {
    if (!open) return;
    setPickSelections({}); setMatchSelections({}); setActiveQuestionId("");
  }, [open, cardsKey]);

  const optionsByQuestion = React.useMemo(() => {
    const map: Record<string, { id: string; answer: string }[]> = {};
    for (const card of cardsSafe) {
      const distractors = shuffle(cardsSafe.filter((c) => c.id !== card.id)).slice(0, 3).map((c) => ({ id: c.id, answer: c.answer }));
      map[card.id] = shuffle([{ id: card.id, answer: card.answer }, ...distractors]);
    }
    return map;
  }, [cardsSafe]);

  const matchAnswerCards = React.useMemo(() => shuffle(cardsSafe), [cardsSafe]);

  const scorePick = React.useMemo(() => {
    let correct = 0;
    for (const card of cardsSafe) { if ((pickSelections[card.id] || "") === card.id) correct++; }
    return { correct, total: cardsSafe.length };
  }, [cardsSafe, pickSelections]);

  const scoreMatch = React.useMemo(() => {
    let correct = 0;
    for (const card of cardsSafe) { if ((matchSelections[card.id] || "") === card.id) correct++; }
    return { correct, total: cardsSafe.length };
  }, [cardsSafe, matchSelections]);

  if (!open) return null;

  const score = mode === "pick" ? scorePick : scoreMatch;
  const pct = score.total > 0 ? Math.round((score.correct / score.total) * 100) : 0;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" style={{ background: "hsl(var(--background)/0.85)", backdropFilter: "blur(8px)" }}>
      <div className="w-full max-w-3xl max-h-[90vh] flex flex-col rounded-2xl border border-border bg-card shadow-lg overflow-hidden">
        {/* Header */}
        <div className="flex items-start justify-between px-5 py-4 border-b border-border">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl flex items-center justify-center" style={{ background: "var(--gradient-primary)" }}>
              <Layers size={16} className="text-primary-foreground" />
            </div>
            <div>
              <h3 className="font-serif font-semibold text-foreground">Flashcard Game</h3>
              <p className="text-xs text-muted-foreground mt-0.5">Test your knowledge with interactive cards</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={onRefresh} disabled={loading}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs text-muted-foreground hover:text-foreground bg-muted/50 hover:bg-muted transition-colors disabled:opacity-40">
              <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
              Refresh
            </button>
            <button type="button" onClick={onClose}
              className="w-7 h-7 flex items-center justify-center rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors">
              <X size={14} />
            </button>
          </div>
        </div>

        {/* Mode switcher */}
        <div className="px-5 pt-4 flex gap-2">
          {(["pick", "match"] as const).map((m) => (
            <button key={m} type="button" onClick={() => setMode(m)}
              className={`flex-1 py-2 rounded-xl text-sm font-medium transition-all ${
                mode === m
                  ? "text-primary-foreground shadow-glow"
                  : "bg-muted text-muted-foreground hover:text-foreground"
              }`}
              style={mode === m ? { background: "var(--gradient-primary)" } : {}}>
              {m === "pick" ? "Pick Correct Answer" : "Match Cards"}
            </button>
          ))}
        </div>

        {/* Score bar */}
        {score.total > 0 && (
          <div className="px-5 pt-3">
            <div className="flex items-center justify-between text-xs mb-1.5">
              <span className="text-muted-foreground">Score</span>
              <span className="font-semibold text-foreground">{score.correct}/{score.total} — {pct}%</span>
            </div>
            <div className="h-1.5 rounded-full bg-muted overflow-hidden">
              <div className="h-full rounded-full transition-all duration-500"
                style={{ width: `${pct}%`, background: pct === 100 ? "hsl(var(--success))" : "var(--gradient-primary)" }} />
            </div>
          </div>
        )}

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-5">
          {error && <div className="mb-3 px-3 py-2 rounded-lg bg-destructive/10 border border-destructive/20 text-xs text-destructive">{error}</div>}
          {!cardsSafe.length && (
            <div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
              <Shuffle size={32} className="mb-2 opacity-30" />
              <p className="text-sm">No cards yet — ask a few learning questions first.</p>
            </div>
          )}

          {mode === "pick" && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {cardsSafe.map((card, index) => {
                const selected = pickSelections[card.id] || "";
                return (
                  <article key={card.id} className="rounded-xl border border-border bg-muted/30 p-4 space-y-3">
                    <div className="flex items-start gap-2">
                      <span className="px-1.5 py-0.5 rounded-md bg-primary/10 text-primary text-xs font-bold shrink-0">Q{index + 1}</span>
                      <p className="text-sm font-medium text-foreground leading-relaxed">{card.question}</p>
                    </div>
                    <div className="grid grid-cols-1 gap-1.5">
                      {(optionsByQuestion[card.id] || []).map((opt) => {
                        const isPicked = selected === opt.id;
                        const isCorrect = selected && opt.id === card.id;
                        const isWrongPick = isPicked && opt.id !== card.id;
                        return (
                          <button key={opt.id} type="button"
                            onClick={() => setPickSelections((prev) => ({ ...prev, [card.id]: opt.id }))}
                            className={`text-left px-3 py-2 rounded-lg text-xs transition-all border ${
                              isCorrect ? "bg-success/15 border-success/40 text-foreground"
                              : isWrongPick ? "bg-destructive/15 border-destructive/40 text-foreground"
                              : "bg-muted/50 border-border text-muted-foreground hover:border-primary/40 hover:text-foreground"
                            }`}>
                            {opt.answer}
                          </button>
                        );
                      })}
                    </div>
                  </article>
                );
              })}
            </div>
          )}

          {mode === "match" && (
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <div className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">Questions</div>
                {cardsSafe.map((card, index) => {
                  const status = matchSelections[card.id];
                  return (
                    <button key={card.id} type="button" onClick={() => setActiveQuestionId(card.id)}
                      className={`w-full text-left px-3 py-2.5 rounded-xl text-xs border transition-all ${
                        activeQuestionId === card.id ? "border-primary/50 bg-primary/10 text-foreground"
                        : status === card.id ? "border-success/40 bg-success/10 text-foreground"
                        : status ? "border-destructive/40 bg-destructive/10 text-foreground"
                        : "border-border bg-muted/30 text-muted-foreground hover:text-foreground"
                      }`}>
                      <span className="font-bold text-primary mr-1.5">Q{index + 1}</span>
                      {card.question}
                      {status && (
                        <span className={`ml-1.5 font-medium ${status === card.id ? "text-success" : "text-destructive"}`}>
                          {status === card.id ? "✓" : "✗"}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
              <div className="space-y-2">
                <div className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">Answers</div>
                {matchAnswerCards.map((card) => (
                  <button key={card.id} type="button"
                    onClick={() => { if (!activeQuestionId) return; setMatchSelections((prev) => ({ ...prev, [activeQuestionId]: card.id })); }}
                    className="w-full text-left px-3 py-2.5 rounded-xl text-xs border border-border bg-muted/30 text-muted-foreground hover:text-foreground hover:border-accent/40 hover:bg-accent/10 transition-all">
                    {card.answer}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
