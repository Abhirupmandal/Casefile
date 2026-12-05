import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { HealthView } from '../components/HealthView';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    getHealth: vi.fn(),
    getReadiness: vi.fn(),
  },
}));

vi.mock('../services/api', () => ({ api: apiMock }));

const health = {
  status: 'healthy',
  service: 'casefile-api',
  version: '0.1.0',
  timestamp: '2026-04-14T10:00:00Z',
};

const readiness = {
  ready: true,
  service: 'casefile-api',
  timestamp: '2026-04-14T10:00:00Z',
  checks: { database: 'ok' },
};

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getHealth.mockResolvedValue(health);
  apiMock.getReadiness.mockResolvedValue(readiness);
});

describe('HealthView', () => {
  it('renders liveness and readiness probe results', async () => {
    render(<HealthView />);

    expect(screen.getByText('Operational Health & Readiness Probes')).toBeInTheDocument();
    expect(await screen.findByText('HEALTHY')).toBeInTheDocument();
    expect(screen.getByText('READY')).toBeInTheDocument();
    expect(screen.getByText('casefile-api')).toBeInTheDocument();
    expect(screen.getByText('0.1.0')).toBeInTheDocument();
    expect(screen.getByText('GET /ready')).toBeInTheDocument();
  });

  it('reports DEGRADED when dependencies are not ready', async () => {
    apiMock.getReadiness.mockResolvedValue({ ...readiness, ready: false });
    render(<HealthView />);

    expect(await screen.findByText('DEGRADED')).toBeInTheDocument();
  });

  it('re-runs both probes when the operator re-checks status', async () => {
    render(<HealthView />);
    await screen.findByText('READY');

    fireEvent.click(screen.getByRole('button', { name: /Check Status/ }));

    await waitFor(() => expect(apiMock.getHealth).toHaveBeenCalledTimes(2));
    expect(apiMock.getReadiness).toHaveBeenCalledTimes(2);
  });

  it('shows the diagnostic error instead of stale probe data', async () => {
    apiMock.getHealth.mockRejectedValue(new Error('readiness probe timed out'));
    render(<HealthView />);

    expect(await screen.findByText('readiness probe timed out')).toBeInTheDocument();
  });
});
