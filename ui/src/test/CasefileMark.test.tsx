import React from 'react';
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { CasefileMark } from '../components/CasefileMark';

describe('CasefileMark component', () => {
  it('renders the CASEFILE mark SVG with correct structure', () => {
    render(<CasefileMark />);
    const svg = screen.getByRole('img', {
      name: 'CASEFILE',
    });
    expect(svg).toBeInTheDocument();
    expect(svg).toHaveAttribute('aria-label', 'CASEFILE');
    expect(svg).toHaveAttribute('viewBox', '0 0 24 24');
  });

  it('renders with default size', () => {
    render(<CasefileMark />);
    const svg = screen.getByRole('img', {
      name: 'CASEFILE',
    });
    expect(svg).toHaveAttribute('width', '28');
    expect(svg).toHaveAttribute('height', '28');
  });

  it('accepts custom props', () => {
    render(<CasefileMark size={42} title="Custom Mark" className="custom" />);
    const svg = screen.getByRole('img', {
      name: 'Custom Mark',
    });
    expect(svg).toHaveAttribute('width', '42');
    expect(svg).toHaveAttribute('height', '42');
    expect(svg).toHaveAttribute('class', 'custom');
  });
});
