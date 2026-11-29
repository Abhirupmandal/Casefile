import React from 'react';

interface CasefileMarkProps {
  size?: number;
  className?: string;
  title?: string;
}

/**
 * CASEFILE app mark: a case file sheet with a folded corner and ruled lines.
 *
 * Deliberately line art with no gradient tile and no glow — a filled gradient
 * rounded square is the most over-used app-icon shape there is, and it turns to
 * mush at 16px. This stays legible at favicon size and reads as a document.
 * One accent rule in the data colour ties it to the console palette.
 */
export const CasefileMark: React.FC<CasefileMarkProps> = ({
  size = 28,
  className,
  title = 'CASEFILE',
}) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    role="img"
    aria-label={title}
    className={className}
    fill="none"
    strokeLinecap="round"
    strokeLinejoin="round"
    style={{ flexShrink: 0, display: 'block' }}
  >
    <title>{title}</title>
    {/* Sheet with a cut top-right corner */}
    <path
      d="M6.15 2.75h7.7l4.4 4.4v12.1a1.3 1.3 0 0 1-1.3 1.3H6.15a1.3 1.3 0 0 1-1.3-1.3V4.05a1.3 1.3 0 0 1 1.3-1.3Z"
      stroke="#c3cee0"
      strokeWidth={1.4}
    />
    {/* Folded corner */}
    <path d="M13.85 2.9v4.25h4.4" stroke="#7c8ba4" strokeWidth={1.3} />
    {/* Ruled content lines */}
    <path d="M7.6 11.4h8.8" stroke="#41506c" strokeWidth={1.4} />
    <path d="M7.6 14.3h6.2" stroke="#41506c" strokeWidth={1.4} />
    {/* Data accent */}
    <path d="M7.6 17.2h3.4" stroke="#22d3ee" strokeWidth={1.6} />
  </svg>
);

export default CasefileMark;
