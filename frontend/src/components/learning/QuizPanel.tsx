import React from "react";
import { Brain, CheckCircle, ChevronRight } from "lucide-react";

interface Question { id: string | number; question: string; }
interface Quiz { questions: Question[]; level: number; }
interface GradingResult { score: number; max_score: number; percent: number; overall_feedback: string; }

interface QuizPanelProps {
  quiz: Quiz | null;
  onGenerate: (level: number) => void;
  onGrade: (answers: string[]) => void;
  gradingResult: GradingResult | null;
}

export default function QuizPanel({ quiz, onGenerate, onGrade, gradingResult }: QuizPanelProps) {
  const [answers, setAnswers] = React.useState<string[]>([]);

  React.useEffect(() => {
    if (quiz?.questions) setAnswers(Array(quiz.questions.length).fill(""));
  }, [quiz]);

  const updateAnswer = (idx: number, value: string) => {
    setAnswers((prev) => { const next = [...prev]; next[idx] = value; return next; });
  };

  const levels = [
    { level: 1, label: "Recall", desc: "Basic facts" },
    { level: 2, label: "Apply", desc: "Use concepts" },
    { level: 3, label: "Analyze", desc: "Deep thinking" },
  ];

  return (
    <section className="rounded-xl border border-border bg-card p-4 space-y-4">
      <div className="flex items-center gap-2">
        <Brain size={15} className="text-accent" />
        <h4 className="font-serif font-semibold text-sm text-foreground">Understanding Check</h4>
      </div>

      <div className="grid grid-cols-3 gap-2">
        {levels.map(({ level, label, desc }) => (
          <button key={level} type="button" onClick={() => onGenerate(level)}
            className="flex flex-col items-center gap-0.5 px-2 py-3 rounded-xl border border-border bg-muted/40 hover:bg-accent/10 hover:border-accent/40 transition-all group">
            <span className="text-xs font-bold text-accent group-hover:text-accent">L{level}</span>
            <span className="text-xs font-medium text-foreground">{label}</span>
            <span className="text-xs text-muted-foreground">{desc}</span>
          </button>
        ))}
      </div>

      {quiz?.questions && quiz.questions.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <span className="px-2 py-0.5 rounded-full bg-accent/10 text-accent text-xs font-semibold border border-accent/20">Level {quiz.level}</span>
          </div>
          {quiz.questions.map((q, idx) => (
            <div key={q.id} className="space-y-1.5">
              <div className="flex gap-2 text-sm text-foreground">
                <span className="font-semibold text-accent shrink-0">{idx + 1}.</span>
                <span>{q.question}</span>
              </div>
              <textarea rows={2} value={answers[idx] || ""} onChange={(e) => updateAnswer(idx, e.target.value)}
                placeholder="Your answer…"
                className="w-full px-3 py-2 text-sm rounded-lg bg-muted/50 border border-border text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring resize-none transition-all" />
            </div>
          ))}
          <button type="button" onClick={() => onGrade(answers)}
            className="flex items-center justify-center gap-2 w-full py-2 rounded-xl text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90"
            style={{ background: "var(--gradient-primary)" }}>
            <CheckCircle size={14} /> Grade Answers
          </button>
        </div>
      )}

      {gradingResult && (
        <div className="rounded-xl border border-border bg-muted/30 p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-foreground">Score</span>
            <span className="text-sm font-bold text-primary">{gradingResult.score}/{gradingResult.max_score} ({gradingResult.percent}%)</span>
          </div>
          <div className="h-1.5 rounded-full bg-muted overflow-hidden">
            <div className="h-full rounded-full transition-all duration-700"
              style={{ width: `${gradingResult.percent}%`, background: "var(--gradient-primary)" }} />
          </div>
          <p className="text-xs text-muted-foreground leading-relaxed">{gradingResult.overall_feedback}</p>
        </div>
      )}
    </section>
  );
}
