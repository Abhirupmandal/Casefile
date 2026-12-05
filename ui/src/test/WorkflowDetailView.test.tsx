import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { WorkflowDetailView } from '../components/WorkflowDetailView';
import { makeReplay, makeStatus } from './fixtures';

const noopBack = vi.fn() as unknown as () => void;

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    getWorkflowStatus: vi.fn(),
    getWorkflowHistory: vi.fn(),
    getWorkflowAgents: vi.fn(),
    getWorkflowTools: vi.fn(),
    getWorkflowCheckpoints: vi.fn(),
    replayWorkflow: vi.fn(),
  },
}));

vi.mock('../services/api', () => ({ api: apiMock }));

const history = [
  {
    sequence_no: 1,
    from_state: 'RECEIVED',
    to_state: 'EXTRACTION',
    trigger: 'supervisor',
    actor: 'system',
    reason: 'Claim extracted and normalized',
    timestamp: '2026-04-14T10:01:00Z',
    correlation_id: 'corr-1234-5678',
  },
];

const agents = [
  {
    execution_id: 'exec-1',
    workflow_run_id: 'wf-run-0001',
    agent_type: 'EXTRACTOR',
    status: 'SUCCESS',
    started_at: '2026-04-14T10:01:00Z',
    completed_at: '2026-04-14T10:01:02Z',
    duration_ms: 120,
    retry_count: 0,
    failure_category: null,
    input_tokens: 900,
    output_tokens: 120,
    cost_usd: '0.0004',
    output_summary: { claim_amount: '2450.00' },
  },
];

const tools = [
  {
    invocation_id: 'inv-1',
    workflow_run_id: 'wf-run-0001',
    tool_name: 'policy_lookup',
    status: 'SUCCESS',
    duration_ms: 35,
    executed_at: '2026-04-14T10:01:01Z',
    provenance_agent: 'POLICY_LOOKUP',
    parameters_summary: {},
    output_summary: {},
  },
];

const checkpoints = [
  {
    checkpoint_id: 'cp-12345678',
    workflow_run_id: 'wf-run-0001',
    sequence_no: 1,
    state: 'EXTRACTION',
    kind: 'AUTO',
    created_at: '2026-04-14T10:01:00Z',
    integrity_valid: true,
    resumable: true,
  },
];

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getWorkflowStatus.mockResolvedValue(makeStatus());
  apiMock.getWorkflowHistory.mockResolvedValue({ transitions: history, total_transitions: 1 });
  apiMock.getWorkflowAgents.mockResolvedValue(agents);
  apiMock.getWorkflowTools.mockResolvedValue(tools);
  apiMock.getWorkflowCheckpoints.mockResolvedValue(checkpoints);
  apiMock.replayWorkflow.mockResolvedValue(makeReplay());
});

describe('WorkflowDetailView', () => {
  it('shows a loading state and then the workflow header with its stepper', async () => {
    render(<WorkflowDetailView workflowRunId="wf-run-0001" onBack={noopBack} />);

    expect(screen.getByText('Loading workflow execution state...')).toBeInTheDocument();
    expect(await screen.findByText('wf-run-0001')).toBeInTheDocument();
    expect(screen.getByText('claim-0001')).toBeInTheDocument();
    expect(screen.getByText('State Machine Progression')).toBeInTheDocument();
    expect(apiMock.getWorkflowStatus).toHaveBeenCalledWith('wf-run-0001');
  });

  it('renders the transition log on the default tab', async () => {
    render(<WorkflowDetailView workflowRunId="wf-run-0001" onBack={noopBack} />);

    expect(await screen.findByText('Append-Only Transition Log')).toBeInTheDocument();
    expect(screen.getByText('Claim extracted and normalized')).toBeInTheDocument();
    expect(screen.getByText('Trigger: supervisor')).toBeInTheDocument();
    expect(screen.getByText('Actor: system')).toBeInTheDocument();
  });

  it('switches to agent, tool, checkpoint and budget telemetry', async () => {
    render(<WorkflowDetailView workflowRunId="wf-run-0001" onBack={noopBack} />);
    await screen.findByText('Append-Only Transition Log');

    fireEvent.click(screen.getByRole('button', { name: /Agent Executions/ }));
    expect(screen.getByText('EXTRACTOR')).toBeInTheDocument();
    expect(screen.getByText('Sanitized Contract Summary')).toBeInTheDocument();
    expect(screen.getByText(/900/)).toBeInTheDocument(); // input tokens

    fireEvent.click(screen.getByRole('button', { name: /Tool Invocations/ }));
    expect(screen.getByText('policy_lookup')).toBeInTheDocument();
    expect(screen.getByText('POLICY_LOOKUP')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Checkpoints/ }));
    expect(screen.getByText('VALID')).toBeInTheDocument();
    expect(screen.getByText('YES')).toBeInTheDocument(); // resumable

    fireEvent.click(screen.getByRole('button', { name: /Budget & Cost/ }));
    expect(screen.getByText(/Estimated Cost: \$0\.0006/)).toBeInTheDocument();
    expect(screen.getByText('HEALTHY')).toBeInTheDocument();
  });

  it('runs a safe replay and hands the result to the replay view', async () => {
    const onNavigateToReplay = vi.fn();
    render(
      <WorkflowDetailView workflowRunId="wf-run-0001" onBack={noopBack} onNavigateToReplay={onNavigateToReplay} />
    );
    await screen.findByText('Append-Only Transition Log');

    fireEvent.click(screen.getByRole('button', { name: /Run Safe Replay/ }));

    await waitFor(() => expect(apiMock.replayWorkflow).toHaveBeenCalledWith('wf-run-0001'));
    expect(await screen.findByText('SAFE SIMULATION REPLAY COMPLETED')).toBeInTheDocument();
    expect(onNavigateToReplay).toHaveBeenCalledWith(makeReplay());
  });

  it('surfaces a failed load with a working back button', async () => {
    const onBack = vi.fn();
    apiMock.getWorkflowStatus.mockRejectedValueOnce(new Error('workflow exploded'));
    render(
      <WorkflowDetailView workflowRunId="wf-run-0001" onBack={onBack as unknown as () => void} />
    );

    expect(await screen.findByText('workflow exploded')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Back to Workflows/ }));
    expect(onBack).toHaveBeenCalled();
  });

  it('reports an empty timeline instead of rendering a blank panel', async () => {
    apiMock.getWorkflowHistory.mockResolvedValue({ transitions: [], total_transitions: 0 });
    render(<WorkflowDetailView workflowRunId="wf-run-0001" onBack={noopBack} />);

    expect(await screen.findByText('No transitions recorded yet.')).toBeInTheDocument();
  });
});
