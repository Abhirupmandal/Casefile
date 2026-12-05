import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ReplayView } from '../components/ReplayView';
import { makeReplay, makeWorkflow } from './fixtures';

const { apiMock } = vi.hoisted(() => ({ apiMock: { replayWorkflow: vi.fn() } }));

vi.mock('../services/api', () => ({ api: apiMock }));

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.replayWorkflow.mockResolvedValue(makeReplay());
});

describe('ReplayView', () => {
  it('states the simulation safety boundary before anything is run', () => {
    render(<ReplayView workflows={[]} />);

    expect(screen.getByText('Deterministic Replay Simulator')).toBeInTheDocument();
    expect(screen.getByText(/REPLAY \/ SIMULATION MODE/)).toBeInTheDocument();
    expect(screen.getByText(/do not trigger real external payouts/)).toBeInTheDocument();
  });

  it('cannot start a replay until a workflow has been recorded', () => {
    render(<ReplayView workflows={[]} />);

    expect(screen.getByRole('button', { name: /Run Safe Replay/ })).toBeDisabled();
    expect(screen.getByRole('option', { name: 'No workflows recorded yet' })).toBeInTheDocument();
  });

  it('runs the simulation for the selected workflow and verifies the path', async () => {
    const workflow = makeWorkflow({ workflow_run_id: 'wf-run-0001' });
    render(<ReplayView workflows={[workflow]} />);

    const runButton = screen.getByRole('button', { name: /Run Safe Replay/ });
    expect(runButton).not.toBeDisabled();
    fireEvent.click(runButton);

    await waitFor(() => expect(apiMock.replayWorkflow).toHaveBeenCalledWith('wf-run-0001'));
    expect(await screen.findByText('SIMULATION VERIFIED')).toBeInTheDocument();
    expect(screen.getByText('replay-0001')).toBeInTheDocument();
    expect(screen.getByText('100% MATCHED')).toBeInTheDocument();
  });

  it('flags a divergent replay instead of claiming a match', async () => {
    apiMock.replayWorkflow.mockResolvedValue(makeReplay({ path_matched: false }));
    render(<ReplayView workflows={[makeWorkflow()]} />);

    fireEvent.click(screen.getByRole('button', { name: /Run Safe Replay/ }));

    expect(await screen.findByText('DIVERGED')).toBeInTheDocument();
    expect(screen.queryByText('100% MATCHED')).not.toBeInTheDocument();
  });

  it('reports a replay failure', async () => {
    apiMock.replayWorkflow.mockRejectedValue(new Error('checkpoint integrity invalid'));
    render(<ReplayView workflows={[makeWorkflow()]} />);

    fireEvent.click(screen.getByRole('button', { name: /Run Safe Replay/ }));

    expect(await screen.findByText('checkpoint integrity invalid')).toBeInTheDocument();
  });
});
