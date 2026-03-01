import React from "react";
import { BookOpen, Loader2 } from "lucide-react";

interface AuthPageProps {
  mode: "signin" | "signup";
  email: string;
  password: string;
  loading: boolean;
  error: string;
  onEmailChange: (v: string) => void;
  onPasswordChange: (v: string) => void;
  onSignIn: () => void;
  onSignUp: () => void;
  onToggleMode: () => void;
}

export default function AuthPage({
  mode, email, password, loading, error,
  onEmailChange, onPasswordChange, onSignIn, onSignUp, onToggleMode
}: AuthPageProps) {
  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (mode === "signin") onSignIn();
    else onSignUp();
  };

  return (
    <div className="min-h-screen flex items-center justify-center p-4" style={{ background: "var(--gradient-surface)" }}>
      <div className="w-full max-w-sm">
        {/* Logo */}
        <div className="flex flex-col items-center mb-8">
          <div className="w-12 h-12 rounded-2xl flex items-center justify-center mb-4 shadow-glow" style={{ background: "var(--gradient-primary)" }}>
            <BookOpen size={22} className="text-primary-foreground" />
          </div>
          <h1 className="font-serif text-2xl font-semibold text-foreground">LearnAI</h1>
          <p className="text-sm text-muted-foreground mt-1">Your AI-powered learning companion</p>
        </div>

        {/* Card */}
        <div className="rounded-2xl border border-border bg-card p-6 shadow-lg">
          <h2 className="font-serif text-lg font-semibold text-foreground mb-1">
            {mode === "signin" ? "Welcome back" : "Create account"}
          </h2>
          <p className="text-xs text-muted-foreground mb-5">
            {mode === "signin" ? "Sign in to continue your learning journey" : "Get started with AI-powered learning"}
          </p>

          <form onSubmit={handleSubmit} className="space-y-3">
            <div>
              <label className="text-xs font-medium text-muted-foreground mb-1.5 block">Email</label>
              <input
                type="email"
                value={email}
                onChange={(e) => onEmailChange(e.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
                className="w-full px-3.5 py-2.5 text-sm rounded-xl bg-muted/50 border border-border text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring transition-all"
              />
            </div>
            <div>
              <label className="text-xs font-medium text-muted-foreground mb-1.5 block">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => onPasswordChange(e.target.value)}
                placeholder="••••••••"
                autoComplete={mode === "signin" ? "current-password" : "new-password"}
                className="w-full px-3.5 py-2.5 text-sm rounded-xl bg-muted/50 border border-border text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring transition-all"
              />
            </div>
            {error && (
              <div className="px-3 py-2 rounded-xl bg-destructive/10 border border-destructive/20 text-xs text-destructive">
                {error}
              </div>
            )}
            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 rounded-xl text-sm font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50 flex items-center justify-center gap-2 mt-1"
              style={{ background: "var(--gradient-primary)" }}
            >
              {loading && <Loader2 size={14} className="animate-spin" />}
              {mode === "signin" ? "Sign In" : "Create Account"}
            </button>
          </form>

          <div className="mt-4 pt-4 border-t border-border text-center">
            <button
              type="button"
              onClick={onToggleMode}
              disabled={loading}
              className="text-xs text-muted-foreground hover:text-primary transition-colors"
            >
              {mode === "signin" ? "Don't have an account? Sign up →" : "Already have an account? Sign in →"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
