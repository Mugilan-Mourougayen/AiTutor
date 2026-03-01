import React from "react";
import { ExternalLink, Film } from "lucide-react";

interface Blog {
  url: string;
  title: string;
  source?: string;
  snippet?: string;
}

interface VideosPanelProps {
  blogs: Blog[];
  loading: boolean;
  error: string;
  query: string;
  onRefresh: () => void;
  onSummarizeBlog: (url: string) => void;
}

export default function VideosPanel({
  blogs,
  loading,
  error,
  query,
  onRefresh,
  onSummarizeBlog,
}: VideosPanelProps) {
  const hasBlogs = Array.isArray(blogs) && blogs.length > 0;

  return (
    <section className="panel recommendations-panel">
      <div className="videos-header">
        <div>
          <div className="recommendations-title">
            <Film size={15} />
            <h4>Recommended Blog Posts</h4>
          </div>
          <p>
            Refined query: {query || "topic-based suggestions"}
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="ghost-btn"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {error && <div className="error">{error}</div>}
      {!hasBlogs && !loading && (
        <div className="flashcards-empty">
          No open-access blog posts found yet. Click refresh after more chat context.
        </div>
      )}

      <div className="resource-list-scroll">
        {hasBlogs && (
          <div className="blogs-block">
            <h5>Open-Access Posts</h5>
          {blogs.map((b, idx) => (
            <article key={`${b.url}-${idx}`} className="blog-item">
              <button
                type="button"
                onClick={() => onSummarizeBlog(b.url)}
                className="inline-link-btn"
              >
                {b.title}
                <ExternalLink size={11} />
              </button>
              {b.source && <div className="blog-source">{b.source}</div>}
              {b.snippet && <div className="blog-snippet">{b.snippet}</div>}
              <div className="video-actions">
                <button type="button" className="ghost-btn" onClick={() => onSummarizeBlog(b.url)}>
                  Summarize article
                </button>
              </div>
            </article>
          ))}
          </div>
        )}
      </div>
    </section>
  );
}
