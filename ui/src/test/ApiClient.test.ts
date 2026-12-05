import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api, ROLE_TOKENS } from '../services/api';

const fetchMock = vi.fn();

type MockResponse = {
  ok?: boolean;
  status?: number;
  statusText?: string;
  body?: unknown;
  jsonThrows?: boolean;
};

const response = ({
  ok = true,
  status = 200,
  statusText = 'OK',
  body = {},
  jsonThrows = false,
}: MockResponse = {}) => ({
  ok,
  status,
  statusText,
  json: async () => {
    if (jsonThrows) throw new Error('unexpected end of JSON input');
    return body;
  },
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('fetch', fetchMock);
  api.setRole('OPERATOR');
});

afterEach(() => {
  vi.unstubAllGlobals();
  api.setRole('OPERATOR');
});

describe('ApiClient', () => {
  it('sends the bearer token of the currently simulated role', async () => {
    fetchMock.mockResolvedValue(response({ body: { status: 'healthy', service: 'casefile-api' } }));

    await api.getHealth();
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/health',
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: `Bearer ${ROLE_TOKENS.OPERATOR}` }),
      })
    );

    api.setRole('ADMIN');
    await api.getHealth();
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/health',
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: `Bearer ${ROLE_TOKENS.ADMIN}` }),
      })
    );
  });

  it('unwraps the workflows collection and its total', async () => {
    const workflow = { workflow_run_id: 'wf-run-0001', current_state: 'RECEIVED' };
    fetchMock.mockResolvedValue(response({ body: { workflows: [workflow], total: 1 } }));

    await expect(api.listWorkflows()).resolves.toEqual([workflow]);
  });

  it('posts an approval decision as JSON with the bearer header', async () => {
    fetchMock.mockResolvedValue(response({ body: { status: 'APPROVED', outcome: 'approved' } }));

    await api.decideApproval('app-12345', 'APPROVED', 'Coverage verified');

    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/approvals/app-12345/decision',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ decision: 'APPROVED', reason: 'Coverage verified' }),
        headers: expect.objectContaining({
          'Content-Type': 'application/json',
          Authorization: `Bearer ${ROLE_TOKENS.OPERATOR}`,
        }),
      })
    );
  });

  it('targets the documented path and verb for every console endpoint', async () => {
    fetchMock.mockResolvedValue(
      response({
        body: {
          workflows: [],
          approvals: [],
          executions: [],
          invocations: [],
          checkpoints: [],
          total: 0,
        },
      })
    );

    await api.getReadiness();
    await api.getMetrics();
    await api.listApprovals('PENDING');
    await api.listApprovals();
    await api.getWorkflowHistory('wf-1');
    await api.getWorkflowAgents('wf-1');
    await api.getWorkflowTools('wf-1');
    await api.getWorkflowCheckpoints('wf-1');
    await api.submitClaim({
      policy_id: 'POL-1',
      claimant_name: 'Alice',
      incident_date: '2026-04-14',
      claim_amount: '10.00',
      description: 'test',
    });
    await api.replayWorkflow('wf-1');
    await api.getEvaluationSummary();

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/ready',
      '/api/v1/metrics',
      '/api/v1/approvals?status=PENDING',
      '/api/v1/approvals',
      '/api/v1/workflows/wf-1/history',
      '/api/v1/workflows/wf-1/agents',
      '/api/v1/workflows/wf-1/tools',
      '/api/v1/workflows/wf-1/checkpoints',
      '/api/v1/claims',
      '/api/v1/workflows/wf-1/replay',
      '/api/v1/evaluations',
    ]);

    const verbs = fetchMock.mock.calls.map(
      (call) => (call[1] as RequestInit | undefined)?.method ?? 'GET'
    );
    expect(verbs[8]).toBe('POST'); // submitClaim
    expect(verbs[9]).toBe('POST'); // replayWorkflow
    expect(verbs.filter((verb) => verb === 'GET')).toHaveLength(9);
  });

  it('uses error.message from a structured authorization failure', async () => {
    fetchMock.mockResolvedValue(
      response({
        ok: false,
        status: 403,
        statusText: 'Forbidden',
        body: { error: { message: 'Role OPERATOR may not decide approvals' } },
      })
    );

    await expect(api.decideApproval('app-1', 'APPROVED', 'x')).rejects.toThrow(
      'Role OPERATOR may not decide approvals'
    );
  });

  it('falls back to detail, then to the HTTP status when the body is not JSON', async () => {
    fetchMock.mockResolvedValueOnce(
      response({ ok: false, status: 404, statusText: 'Not Found', body: { detail: 'workflow not found' } })
    );
    await expect(api.getWorkflowStatus('missing')).rejects.toThrow('workflow not found');

    fetchMock.mockResolvedValueOnce(
      response({ ok: false, status: 500, statusText: 'Internal Server Error', jsonThrows: true })
    );
    await expect(api.getWorkflowStatus('broken')).rejects.toThrow('HTTP 500 Internal Server Error');
  });
});
