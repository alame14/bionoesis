import Markdown from "react-markdown";

function safeAnswerUrl(url: string) {
  const authority = /^https?:\/\/([^/?#\\]+)/i.exec(url)?.[1];
  if (!authority || authority.includes("@") || /[\s\\]/.test(url)) return undefined;
  try {
    const parsed = new URL(url);
    if (!parsed.username && !parsed.password) return parsed.href;
  } catch {
    // Leave malformed links as plain text.
  }
  return undefined;
}

export function GeneratedAnswer({ finalAnswer, provisionalText }: {
  finalAnswer: string | null | undefined; provisionalText: string;
}) {
  if (finalAnswer === undefined) return <p className="verbatim">{provisionalText}</p>;
  if (finalAnswer === null) return null;
  return <div className="answer-markdown">
    <Markdown skipHtml disallowedElements={["img"]} urlTransform={safeAnswerUrl} components={{
      a: ({ href, children }) => href
        ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
        : <>{children}</>,
    }}>{finalAnswer}</Markdown>
  </div>;
}
