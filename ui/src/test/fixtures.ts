import type {
  ApprovalItemResponse,
  OperationalMetricsResponse,
  ReplayResponse,
  WorkflowStatusResponse,
  WorkflowSummaryItem,
} from '../types/api';

export const makeMetrics = (
  overrides: Partial<OperationalMetricsResponse> = {}
): OperationalMetricsResponse => ({
  active_workflows: 1234,
  completed_workflows: 14,
  failed_workflows: 3,
  pending_approvals: 7,
  budget_exhausted_workflows: 1,
  average_duration_seconds: 12,
  average_cost_usd: '0.0006',
  evaluation_pass_rate: 1.0,
  system_health: 'healthy',
  ...overrides,
});

export const makeWorkflow = (
  overrides: Partial<WorkflowSummaryItem> = {}
): WorkflowSummaryItem => ({
  workflow_run_id: 'wf-run-0001',
  claim_id: 'claim-0001',
  current_state: 'HUMAN_APPROVAL',
  is_terminal: false,
  step_count: 4,
  rework_count: 1,
  created_at: '2026-04-14T10:00:00Z',
  updated_at: '2026-04-14T10:05:00Z',
  budget_exhausted: false,
  cost_usd: '0.0006',
  pending_approval: true,
  ...overrides,
});

export const makeApproval = (
  overrides: Partial<ApprovalItemResponse> = {}
): ApprovalItemResponse => ({
  approval_id: 'app-12345',
  workflow_run_id: 'wf-run-0001',
  claim_id: 'claim-0001',
  status: 'PENDING',
  required_role: 'CLAIM_REVIEWER',
  requested_at: '2026-04-14T10:00:00Z',
  deadline: '2026-04-15T10:00:00Z',
  recommendation_summary: 'Damaged front bumper estimate verified against market rates.',
  estimated_payout: '1500.00',
  confidence: 0.95,
  ...overrides,
});

export const makeStatus = (
  overrides: Partial<WorkflowStatusResponse> = {}
): WorkflowStatusResponse => ({
  workflow_run_id: 'wf-run-0001',
  claim_id: 'claim-0001',
  current_state: 'HUMAN_APPROVAL',
  is_terminal: false,
  current_step: 4,
  step_count: 4,
  rework_count: 1,
  retry_count: 0,
  created_at: '2026-04-14T10:00:00Z',
  updated_at: '2026-04-14T10:05:00Z',
  budget_usage: {
    input_tokens: 1200,
    output_tokens: 300,
    total_tokens: 1500,
    cost_usd: '0.0006',
    steps_completed: 4,
    rework_count: 1,
    is_exhausted: false,
    exhaustion_reason: null,
  },
  estimated_cost: '0.0006',
  pending_approval: true,
  checkpoint_count: 1,
  correlation_id: 'corr-1234-5678',
  ...overrides,
});

export const makeReplay = (overrides: Partial<ReplayResponse> = {}): ReplayResponse => ({
  replay_id: 'replay-0001',
  original_workflow_run_id: 'wf-run-0001',
  status: 'COMPLETED',
  terminal_state: 'APPROVED',
  path_matched: true,
  terminal_matched: true,
  deterministic_match: true,
  is_simulation: true,
  ...overrides,
});
