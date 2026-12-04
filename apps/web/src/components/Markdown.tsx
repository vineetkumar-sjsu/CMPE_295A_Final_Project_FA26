import ReactMarkdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";

/** Sanitized markdown (agent descriptions, prompts, previews, results are untrusted). */
export function Markdown({ children, className = "" }: { children: string; className?: string }) {
  return (
    <div className={`markdown text-sm text-gray-900 ${className}`}>
      <ReactMarkdown rehypePlugins={[rehypeSanitize]}>{children}</ReactMarkdown>
    </div>
  );
}
