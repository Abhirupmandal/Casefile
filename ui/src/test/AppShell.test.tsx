import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App } from '../App';
import { makeApproval, makeMetrics, makeReplay, makeStatus, makeWorkflow } from './fixtures';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    setRole: vi.fn(),
    getHealth: vi.fn(),
    getReadiness: vi.fn(),
    getMetrics: vi.fn(),
    listWorkflows: vi.fn(),
    listApprovals: vi.fn(),
    submitClaim: vi.fn(),
    decideApproval: vi.fn(),
    getWorkflowStatus: vi.fn(),
    getWorkflowHistory: vi.fn(),
    getWorkflowAgents: vi.fn(),
    getWorkflowTools: vi.fn(),
    getWorkflowCheckpoints: vi.fn(),
    getEvaluationSummary: vi.fn(),
    replayWorkflow: vi.fn(),
  },
}));

vi.mock('../services/api', () => ({ api: apiMock }));

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getHealth.mockResolvedValue({
    status: 'healthy',
    service: 'casefile-api',
    version: '0.1.0',
    timestamp: '2026-04-14T10:00:00Z',
  });
  apiMock.getReadiness.mockResolvedValue({
    ready: true,
    service: 'casefile-api',
    timestamp: '2026-04-14T10:00:00Z',
    checks: {},
  });
  apiMock.getMetrics.mockResolvedValue(makeMetrics());
  apiMock.listWorkflows.mockResolvedValue([makeWorkflow()]);
  apiMock.listApprovals.mockResolvedValue([makeApproval()]);
  apiMock.getWorkflowStatus.mockResolvedValue(makeStatus());
  apiMock.getWorkflowHistory.mockResolvedValue({ transitions: [], total_transitions: 0 });
  apiMock.getWorkflowAgents.mockResolvedValue([]);
  apiMock.getWorkflowTools.mockResolvedValue([]);
  apiMock.getWorkflowCheckpoints.mockResolvedValue([]);
  apiMock.getEvaluationSummary.mockResolvedValue({
    total_cases: 0,
    passed: 0,
    failed: 0,
    pass_rate: null,
    path_accuracy: null,
    terminal_state_accuracy: null,
    replay_determinism_rate: null,
    budget_enforcement_rate: null,
    approval_safety_rate: null,
    failure_containment_rate: null,
    average_cost: null,
    average_steps: null,
    cases: [],
  });
  apiMock.replayWorkflow.mockResolvedValue(makeReplay());
});

describe('Console shell', () => {
  it('boots on the dashboard with live telemetry', async () => {
    render(<App />);

    expect(await screen.findByText('Operations Control Surface')).toBeInTheDocument();
    expect(await screen.findByText('1,234')).toBeInTheDocument();
    expect(apiMock.listApprovals).toHaveBeenCalledWith('PENDING');
  });

  it('routes through the nav and drills into a workflow from the registry', async () => {
    render(<App />);
    await screen.findByText('Operations Control Surface');

    fireEvent.click(screen.getByRole('button', { name: 'Workflows' }));
    expect(await screen.findByText('Workflows & Claims Registry')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Inspect/ }));
    expect(await screen.findByText('wf-run-0001')).toBeInTheDocument();
    expect(apiMock.getWorkflowStatus).toHaveBeenCalledWith('wf-run-0001');
  });

  it('re-keys the API client when the operator switches role', async () => {
    render(<App />);
    await screen.findByText('Operations Control Surface');

    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'ADMIN' } });

    expect(apiMock.setRole).toHaveBeenCalledWith('ADMIN');
  });

  it('shows the pending approval count on the nav badge', async () => {
    apiMock.listApprovals.mockResolvedValue([
      makeApproval(),
      makeApproval({ approval_id: 'app-99999', workflow_run_id: 'wf-run-0002' }),
    ]);
    render(<App />);

    expect(await screen.findByRole('button', { name: /Approvals 2/ })).toBeInTheDocument();
  });

  it('submits a claim and lands on the workflow it created', async () => {
    apiMock.submitClaim.mockResolvedValue({
      workflow_run_id: 'wf-run-0001',
      claim_id: 'claim-0001',
      current_state: 'RECEIVED',
      status_url: '/api/v1/workflows/wf-run-0001',
    });
    render(<App />);
    await screen.findByText('Operations Control Surface');

    fireEvent.click(screen.getByRole('button', { name: /Submit Claim/ }));
    fireEvent.click(screen.getByRole('button', { name: /Submit & Execute/ }));

    await waitFor(() => expect(apiMock.submitClaim).toHaveBeenCalledTimes(1));
    expect(apiMock.submitClaim.mock.calls[0][0]).toMatchObject({
      policy_id: 'POL-8840',
      claim_amount: '2450.00',
    });
    expect(await screen.findByText('wf-run-0001')).toBeInTheDocument();
  });

  it('renders every console view reachable from the nav', async () => {
    render(<App />);
    await screen.findByText('Operations Control Surface');

    fireEvent.click(screen.getByRole('button', { name: /Approvals/ }));
    expect(await screen.findByText('Human-in-the-Loop Approval Queue')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Replay Simulator/ }));
    expect(await screen.findByText('Deterministic Replay Simulator')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Evaluations/ }));
    expect(
      await screen.findByText('Evaluation & Failure Engineering Benchmark')
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /System Health/ }));
    expect(
      await screen.findByText('Operational Health & Readiness Probes')
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Overview/ }));
    expect(await screen.findByText('Operations Control Surface')).toBeInTheDocument();
  });

  it('opens the probe view from the health chip', async () => {
    render(<App />);
    await screen.findByText('Operations Control Surface');

    fireEvent.click(screen.getByText('ONLINE'));

    expect(
      await screen.findByText('Operational Health & Readiness Probes')
    ).toBeInTheDocument();
  });
});
