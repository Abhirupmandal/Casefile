import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { WorkflowsView } from '../components/WorkflowsView';
import { makeWorkflow } from './fixtures';

const approved = makeWorkflow({
  workflow_run_id: 'wf-approved-1',
  claim_id: 'claim-1111',
  current_state: 'APPROVED',
  is_terminal: true,
});
const waiting = makeWorkflow({
  workflow_run_id: 'wf-waiting-2',
  claim_id: 'claim-2222',
  current_state: 'HUMAN_APPROVAL',
  is_terminal: false,
});
const investigating = makeWorkflow({
  workflow_run_id: 'wf-active-3',
  claim_id: 'claim-3333',
  current_state: 'INVESTIGATION',
  is_terminal: false,
});

const renderWorkflows = (overrides: {
  loading?: boolean;
  onSelectWorkflow?: ReturnType<typeof vi.fn>;
  onRefresh?: ReturnType<typeof vi.fn>;
  onNavigateTab?: ReturnType<typeof vi.fn>;
} = {}) => {
  const onSelectWorkflow = overrides.onSelectWorkflow ?? vi.fn();
  const onRefresh = overrides.onRefresh ?? vi.fn();
  const onNavigateTab = overrides.onNavigateTab ?? vi.fn();
  const props = {
    workflows: [approved, waiting, investigating],
    onSelectWorkflow,
    onRefresh,
    loading: overrides.loading ?? false,
    onNavigateTab,
  } as unknown as React.ComponentProps<typeof WorkflowsView>;
  const utils = render(<WorkflowsView {...props} />);
  return { ...utils, onSelectWorkflow, onRefresh, onNavigateTab };
};

describe('WorkflowsView', () => {
  it('renders the registry with every workflow and the total state count', () => {
    renderWorkflows();

    expect(screen.getByText('Workflows & Claims Registry')).toBeInTheDocument();
    expect(screen.getByText('wf-approved-1')).toBeInTheDocument();
    expect(screen.getByText('wf-waiting-2')).toBeInTheDocument();
    expect(screen.getByText('wf-active-3')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'All States (3)' })).toBeInTheDocument();
  });

  it('filters rows by workflow id and by claim id as the operator types', () => {
    renderWorkflows();
    const search = screen.getByPlaceholderText('Search by workflow ID or claim ID...');

    fireEvent.change(search, { target: { value: 'claim-2222' } });
    expect(screen.getByText('wf-waiting-2')).toBeInTheDocument();
    expect(screen.queryByText('wf-approved-1')).not.toBeInTheDocument();
    expect(screen.queryByText('wf-active-3')).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: 'WF-ACTIVE' } }); // case-insensitive
    expect(screen.getByText('wf-active-3')).toBeInTheDocument();
    expect(screen.queryByText('wf-waiting-2')).not.toBeInTheDocument();
  });

  it('applies the state filter, including the in-flight definition that excludes waiting claims', () => {
    renderWorkflows();
    const filter = screen.getByRole('combobox');

    fireEvent.change(filter, { target: { value: 'WAITING' } });
    expect(screen.getByText('wf-waiting-2')).toBeInTheDocument();
    expect(screen.queryByText('wf-active-3')).not.toBeInTheDocument();

    fireEvent.change(filter, { target: { value: 'ACTIVE' } });
    expect(screen.getByText('wf-active-3')).toBeInTheDocument();
    expect(screen.queryByText('wf-waiting-2')).not.toBeInTheDocument();

    fireEvent.change(filter, { target: { value: 'APPROVED' } });
    expect(screen.getByText('wf-approved-1')).toBeInTheDocument();
    expect(screen.queryByText('wf-active-3')).not.toBeInTheDocument();
  });

  it('reports no matches instead of rendering an empty table body', () => {
    renderWorkflows();

    fireEvent.change(screen.getByPlaceholderText('Search by workflow ID or claim ID...'), {
      target: { value: 'no-such-workflow' },
    });

    expect(screen.getByText('No matching workflows found.')).toBeInTheDocument();
  });

  it('inspects the specific workflow in the row that was clicked', () => {
    const { onSelectWorkflow } = renderWorkflows();

    fireEvent.click(screen.getAllByRole('button', { name: /Inspect/ })[1]);

    expect(onSelectWorkflow).toHaveBeenCalledWith('wf-waiting-2');
  });

  it('disables Refresh while a load is in flight and fires it otherwise', () => {
    const first = renderWorkflows({ loading: true });
    expect(screen.getByRole('button', { name: /Refresh/ })).toBeDisabled();
    first.onRefresh.mockClear();

    first.unmount();
    const second = renderWorkflows({ loading: false });
    fireEvent.click(screen.getByRole('button', { name: /Refresh/ }));
    expect(second.onRefresh).toHaveBeenCalledTimes(1);
  });

  it('navigates back to the dashboard from the header', () => {
    const { onNavigateTab } = renderWorkflows();

    fireEvent.click(screen.getByRole('button', { name: /Navigate/ }));

    expect(onNavigateTab).toHaveBeenCalledWith('dashboard');
  });
});
