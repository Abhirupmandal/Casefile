import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ApprovalQueueView } from '../components/ApprovalQueueView';
import { UserRole } from '../types/api';
import { makeApproval } from './fixtures';

type DecisionHandler = (
  approvalId: string,
  decision: 'APPROVED' | 'REJECTED',
  reason: string
) => Promise<void>;

const renderQueue = (overrides: {
  role?: UserRole;
  approvals?: ReturnType<typeof makeApproval>[];
  onDecide?: DecisionHandler;
  onSelectWorkflow?: (id: string) => void;
  onRefresh?: () => void;
  onNavigateTab?: (tab: string) => void;
} = {}) => {
  const onDecide = vi.fn();
  if (overrides.onDecide) {
    onDecide.mockImplementation(overrides.onDecide);
  } else {
    onDecide.mockResolvedValue(undefined);
  }
  const onSelectWorkflow = vi.fn();
  if (overrides.onSelectWorkflow) onSelectWorkflow.mockImplementation(overrides.onSelectWorkflow);
  const onRefresh = vi.fn();
  if (overrides.onRefresh) onRefresh.mockImplementation(overrides.onRefresh);
  const onNavigateTab = vi.fn();
  if (overrides.onNavigateTab) onNavigateTab.mockImplementation(overrides.onNavigateTab);
  const props = {
    approvals: overrides.approvals ?? [makeApproval()],
    currentRole: overrides.role ?? 'CLAIM_REVIEWER',
    onDecide,
    onSelectWorkflow,
    onRefresh,
    onNavigateTab,
  } as unknown as React.ComponentProps<typeof ApprovalQueueView>;
  render(<ApprovalQueueView {...props} />);
  return { onDecide, onSelectWorkflow, onRefresh, onNavigateTab };
};

describe('ApprovalQueueView', () => {
  it('shows a clear queue rather than an empty table when nothing is pending', () => {
    renderQueue({ approvals: [] });

    expect(screen.getByText('Queue Clear')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Adjudicate' })).not.toBeInTheDocument();
  });

  it('renders the pending item with payout, confidence and required role', () => {
    renderQueue();

    expect(screen.getByText('Human-in-the-Loop Approval Queue')).toBeInTheDocument();
    expect(screen.getByText('$1500.00')).toBeInTheDocument();
    expect(screen.getByText('95%')).toBeInTheDocument();
    expect(screen.getByText('CLAIM_REVIEWER')).toBeInTheDocument();
  });

  it('marks OPERATOR read-only and refuses to enable the decision submit', () => {
    renderQueue({ role: 'OPERATOR' });

    expect(screen.getByText(/Read-Only: OPERATOR cannot approve/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Adjudicate' }));
    expect(
      screen.getByText(/Your current role \(OPERATOR\) does not have permission/)
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Submit APPROVED/ })).toBeDisabled();
    // The reviewer-only recommendation panel must not leak to an unauthorized role.
    expect(screen.queryByText('Specialist Agent Recommendation')).not.toBeInTheDocument();
  });

  it('submits the chosen verdict with the reviewer rationale and refreshes', async () => {
    const { onDecide, onRefresh } = renderQueue({ role: 'CLAIM_REVIEWER' });

    expect(screen.getByText('Authorized to Decide: CLAIM_REVIEWER')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Adjudicate' }));

    expect(screen.getByText('Specialist Agent Recommendation')).toBeInTheDocument();
    expect(
      screen.getByText('Damaged front bumper estimate verified against market rates.')
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'REJECT' }));
    fireEvent.change(screen.getByPlaceholderText('Provide rationale for decision...'), {
      target: { value: 'Damage predates the policy inception date.' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Submit REJECTED/ }));

    await waitFor(() =>
      expect(onDecide).toHaveBeenCalledWith(
        'app-12345',
        'REJECTED',
        'Damage predates the policy inception date.'
      )
    );
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.queryByText('Adjudication Decision')).not.toBeInTheDocument()
    );
  });

  it('keeps the decision modal open and reports a failed adjudication', async () => {
    const onDecide = vi.fn(async () => {
      throw new Error('approval already expired');
    });
    renderQueue({ onDecide });

    fireEvent.click(screen.getByRole('button', { name: 'Adjudicate' }));
    fireEvent.change(screen.getByPlaceholderText('Provide rationale for decision...'), {
      target: { value: 'Looks fine.' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Submit APPROVED/ }));

    expect(await screen.findByText('approval already expired')).toBeInTheDocument();
    expect(screen.getByText('Adjudication Decision')).toBeInTheDocument();
  });

  it('opens the related workflow from the queue row', () => {
    const { onSelectWorkflow } = renderQueue();

    fireEvent.click(screen.getByRole('button', { name: 'wf-run-0...' }));

    expect(onSelectWorkflow).toHaveBeenCalledWith('wf-run-0001');
  });
});
