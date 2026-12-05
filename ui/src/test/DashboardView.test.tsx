import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { DashboardView } from '../components/DashboardView';
import { makeMetrics, makeWorkflow } from './fixtures';

type ClaimPayload = {
  policy_id: string;
  claimant_name: string;
  incident_date: string;
  claim_amount: string;
  description: string;
  documents?: string[];
};

const renderDashboard = (overrides: {
  metrics?: ReturnType<typeof makeMetrics> | null;
  recentWorkflows?: ReturnType<typeof makeWorkflow>[];
  onSubmitClaim?: (claim: ClaimPayload) => Promise<void>;
  onSelectWorkflow?: (id: string) => void;
  onNavigateTab?: (tab: string) => void;
} = {}) => {
  const onSubmitClaim = vi.fn();
  if (overrides.onSubmitClaim) {
    onSubmitClaim.mockImplementation(overrides.onSubmitClaim);
  } else {
    onSubmitClaim.mockResolvedValue(undefined);
  }
  const onSelectWorkflow = vi.fn();
  if (overrides.onSelectWorkflow) onSelectWorkflow.mockImplementation(overrides.onSelectWorkflow);
  const onNavigateTab = vi.fn();
  if (overrides.onNavigateTab) onNavigateTab.mockImplementation(overrides.onNavigateTab);
  const props = {
    metrics: overrides.metrics === undefined ? makeMetrics() : overrides.metrics,
    recentWorkflows: overrides.recentWorkflows ?? [],
    onSelectWorkflow,
    onSubmitClaim,
    onNavigateTab,
  } as unknown as React.ComponentProps<typeof DashboardView>;
  const utils = render(<DashboardView {...props} />);
  return { ...utils, onSubmitClaim, onSelectWorkflow, onNavigateTab };
};

describe('DashboardView', () => {
  it('renders every KPI with locale-formatted values and derived rates', () => {
    renderDashboard();

    expect(screen.getByText('Operations Control Surface')).toBeInTheDocument();
    expect(screen.getByText('Active Workflows')).toBeInTheDocument();
    expect(screen.getByText('1,234')).toBeInTheDocument(); // thousands separator
    expect(screen.getByText('7')).toBeInTheDocument(); // pending approvals
    expect(screen.getByText('14')).toBeInTheDocument(); // completed
    expect(screen.getByText('$0.0006')).toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument(); // 1.0 pass rate
  });

  it('degrades to unknown rather than fabricating cost or pass-rate numbers', () => {
    renderDashboard({
      metrics: makeMetrics({ average_cost_usd: null, evaluation_pass_rate: null }),
    });

    expect(screen.getAllByText('unknown')).toHaveLength(2);
    expect(screen.queryByText('$null')).not.toBeInTheDocument();
  });

  it('renders no KPI cards at all when metrics have not loaded', () => {
    renderDashboard({ metrics: null });

    expect(screen.queryByText('Active Workflows')).not.toBeInTheDocument();
    expect(screen.getByText('Operations Control Surface')).toBeInTheDocument();
  });

  it('points the operator at claim submission when nothing has run yet', () => {
    renderDashboard({ recentWorkflows: [] });

    expect(screen.getByText('No workflows executed yet.')).toBeInTheDocument();
    expect(screen.getByText(/Click "Submit Claim" to initiate/)).toBeInTheDocument();
  });

  it('lists recent workflows and inspects the one the operator picks', () => {
    const wf = makeWorkflow();
    const { onSelectWorkflow } = renderDashboard({ recentWorkflows: [wf] });

    expect(screen.getByText('WAITING REVIEW')).toBeInTheDocument(); // HUMAN_APPROVAL maps to this label
    fireEvent.click(screen.getByRole('button', { name: /Inspect/ }));

    expect(onSelectWorkflow).toHaveBeenCalledWith(wf.workflow_run_id);
  });

  it('submits a parsed claim payload and closes the modal on success', async () => {
    const { onSubmitClaim } = renderDashboard();

    fireEvent.click(screen.getByRole('button', { name: /Submit Claim/ }));
    expect(screen.getByText('Submit New Claim')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('estimate.pdf, police_report.pdf'), {
      target: { value: ' a.pdf, b.pdf , ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Submit & Execute/ }));

    await waitFor(() => expect(onSubmitClaim).toHaveBeenCalledTimes(1));
    expect(onSubmitClaim).toHaveBeenCalledWith({
      policy_id: 'POL-8840',
      claimant_name: 'Alice Morgan',
      incident_date: '2026-04-14',
      claim_amount: '2450.00',
      description: 'Intersection fender collision with damage to right bumper.',
      documents: ['a.pdf', 'b.pdf'], // split, trimmed, blanks dropped
    });
    await waitFor(() => expect(screen.queryByText('Submit New Claim')).not.toBeInTheDocument());
  });

  it('keeps the modal open and surfaces the server error when submission fails', async () => {
    const onSubmitClaim = vi.fn(async () => {
      throw new Error('policy POL-8840 is not in force');
    });
    renderDashboard({ onSubmitClaim });

    fireEvent.click(screen.getByRole('button', { name: /Submit Claim/ }));
    fireEvent.click(screen.getByRole('button', { name: /Submit & Execute/ }));

    expect(await screen.findByText('policy POL-8840 is not in force')).toBeInTheDocument();
    expect(screen.getByText('Submit New Claim')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Submit & Execute/ })).not.toBeDisabled();
  });

  it('closes the submission modal without submitting on Cancel', () => {
    const { onSubmitClaim } = renderDashboard();

    fireEvent.click(screen.getByRole('button', { name: /Submit Claim/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(screen.queryByText('Submit New Claim')).not.toBeInTheDocument();
    expect(onSubmitClaim).not.toHaveBeenCalled();
  });

  it('routes both quick-action buttons to their tabs', () => {
    const { onNavigateTab } = renderDashboard();
    const viewAllButtons = screen.getAllByRole('button', { name: /View All/ });
    expect(viewAllButtons).toHaveLength(2); // header + recent-workflow panel

    fireEvent.click(viewAllButtons[0]);
    fireEvent.click(viewAllButtons[1]);

    expect(onNavigateTab).toHaveBeenNthCalledWith(1, 'dashboard');
    expect(onNavigateTab).toHaveBeenNthCalledWith(2, 'workflows');
  });
});
