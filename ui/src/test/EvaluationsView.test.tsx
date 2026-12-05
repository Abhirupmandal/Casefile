import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { EvaluationsView } from '../components/EvaluationsView';

const { apiMock } = vi.hoisted(() => ({ apiMock: { getEvaluationSummary: vi.fn() } }));

vi.mock('../services/api', () => ({ api: apiMock }));

const summary = {
  total_cases: 3,
  passed: 2,
  failed: 1,
  pass_rate: 0.667,
  path_accuracy: 1.0,
  terminal_state_accuracy: 1.0,
  replay_determinism_rate: null,
  budget_enforcement_rate: 0.5,
  approval_safety_rate: 1.0,
  failure_containment_rate: 0,
  average_cost: '0.0006',
  average_steps: 4,
  cases: [
    {
      case_id: 'case-nominal-1',
      scenario_name: 'Clean fender bender',
      category: 'NOMINAL',
      status: 'PASSED',
      expected_terminal_state: 'APPROVED',
      terminal_state: 'APPROVED',
      path_matched: true,
      terminal_matched: true,
      cost_usd: '0.0006',
      steps: 5,
    },
    {
      case_id: 'case-nominal-2',
      scenario_name: 'Second clean claim',
      category: 'NOMINAL_REWORK',
      status: 'PASSED',
      expected_terminal_state: 'APPROVED',
      terminal_state: 'APPROVED',
      path_matched: true,
      terminal_matched: true,
      cost_usd: '0.0007',
      steps: 6,
    },
    {
      case_id: 'case-failure-1',
      scenario_name: 'Provider timeout injection',
      category: 'FAILURE_INJECTION',
      status: 'FAILED',
      expected_terminal_state: 'FAILED',
      terminal_state: 'FAILED',
      path_matched: false,
      terminal_matched: true,
      cost_usd: '0.0002',
      steps: 2,
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getEvaluationSummary.mockResolvedValue(summary);
});

describe('EvaluationsView', () => {
  it('renders the benchmark metrics from recorded cases', async () => {
    render(<EvaluationsView />);

    expect(screen.getByText('Evaluation & Failure Engineering Benchmark')).toBeInTheDocument();
    expect(await screen.findByText('66.7%')).toBeInTheDocument(); // pass rate, 1 dp
    expect(screen.getAllByText('100%')).toHaveLength(2); // path accuracy + approval safety
    expect(screen.getByText('unknown')).toBeInTheDocument(); // null determinism, not 0%
    expect(screen.getByText('2 passed / 3 recorded scenarios')).toBeInTheDocument();
  });

  it('filters the case matrix into nominal and injected-failure subsets', async () => {
    render(<EvaluationsView />);
    await screen.findByText('case-nominal-1');

    expect(screen.getByRole('button', { name: 'All (3)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Nominal (2)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Injected Failures (1)' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Injected Failures (1)' }));
    expect(screen.getByText('case-failure-1')).toBeInTheDocument();
    expect(screen.queryByText('case-nominal-1')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Nominal (2)' }));
    expect(screen.getByText('case-nominal-1')).toBeInTheDocument();
    expect(screen.getByText('case-nominal-2')).toBeInTheDocument();
    expect(screen.queryByText('case-failure-1')).not.toBeInTheDocument();
  });

  it('renders headline metrics without cases when the summary fails to load', async () => {
    apiMock.getEvaluationSummary.mockRejectedValue(new Error('no evaluation report'));
    render(<EvaluationsView />);

    expect(await screen.findByText('Evaluation & Failure Engineering Benchmark')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'All (0)' })).toBeInTheDocument();
  });
});
