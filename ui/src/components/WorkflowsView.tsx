import React, { useState } from 'react';
import type { LucideIcon } from 'lucide-react';
import { WorkflowSummaryItem } from '../types/api';
import {
  Search,
  Filter,
  RefreshCw,
  GitBranch,
  CheckCircle,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Clock,
  DollarSign,
  TrendingUp,
  Menu,
  Settings,
  Shield,
  Eye,
} from 'lucide-react';

interface WorkflowsViewProps {
  workflows: WorkflowSummaryItem[];
  onSelectWorkflow: (id: string) => void;
  onRefresh: () => void;
  loading: boolean;
  onNavigateTab: (tab: string) => void;
}

const STATUS_CONFIG: Record<string, { bg: string; color: string; Icon: LucideIcon; tooltip: string }> = {
  RECEIVED: {
    bg: 'rgba(148, 163, 184, 0.15)',
    color: '#cbd5e1',
    Icon: Clock,
    tooltip: 'Claim received, awaiting extraction',
  },
  EXTRACTION: {
    bg: 'rgba(148, 163, 184, 0.15)',
    color: '#cbd5e1',
    Icon: Clock,
    tooltip: 'Extractor processing claim documents',
  },
  INVESTIGATION: {
    bg: 'rgba(99, 102, 241, 0.15)',
    color: '#818cf8',
    Icon: Clock,
    tooltip: 'Investigator gathering evidence',
  },
  REVIEW: {
    bg: 'rgba(16, 185, 129, 0.15)',
    color: '#34d399',
    Icon: CheckCircle2,
    tooltip: 'Reviewer evaluating investigation',
  },
  HUMAN_APPROVAL: {
    bg: 'rgba(245, 158, 11, 0.15)',
    color: '#fbbf24',
    Icon: AlertTriangle,
    tooltip: 'Awaiting human decision',
  },
  APPROVED: {
    bg: 'rgba(16, 185, 129, 0.18)',
    color: '#34d399',
    Icon: CheckCircle2,
    tooltip: 'Claim approved',
  },
  REJECTED: {
    bg: 'rgba(244, 63, 94, 0.18)',
    color: '#f87171',
    Icon: XCircle,
    tooltip: 'Claim rejected',
  },
  FAILED: {
    bg: 'rgba(244, 63, 94, 0.18)',
    color: '#f87171',
    Icon: XCircle,
    tooltip: 'Workflow failed',
  },
  EXCEEDED: {
    bg: 'rgba(245, 158, 11, 0.15)',
    color: '#fbbf24',
    Icon: AlertTriangle,
    tooltip: 'Budget or steps exceeded',
  },
  EXHAUSTED: {
    bg: 'rgba(244, 63, 94, 0.18)',
    color: '#f87171',
    Icon: XCircle,
    tooltip: 'Resource limit exhausted',
  },
};

const getStatusConfig = (state: string) => {
  // Exact match first
  if (STATUS_CONFIG[state]) return STATUS_CONFIG[state];
  
  // Terminal state checks
  if (state === 'APPROVED') return STATUS_CONFIG.APPROVED;
  if (state === 'REJECTED') return STATUS_CONFIG.REJECTED;
  if (state === 'FAILED') return STATUS_CONFIG.FAILED;
  
  // Prefix-based matching
  if (state.startsWith('APPROVED')) return STATUS_CONFIG.APPROVED;
  if (state.startsWith('REJECTED')) return STATUS_CONFIG.REJECTED;
  if (state.startsWith('FAILED')) return STATUS_CONFIG.FAILED;
  if (state.startsWith('EXCEEDED')) return STATUS_CONFIG.EXCEEDED;
  if (state.startsWith('EXHAUSTED')) return STATUS_CONFIG.EXHAUSTED;
  
  // Default
  return STATUS_CONFIG.RECEIVED;
};

export const WorkflowsView: React.FC<WorkflowsViewProps> = ({
  workflows,
  onSelectWorkflow,
  onRefresh,
  loading,
  onNavigateTab,
}) => {
  const [search, setSearch] = useState('');
  const [filterState, setFilterState] = useState<string>('ALL');

  const filtered = workflows.filter((wf) => {
    const matchesSearch =
      wf.workflow_run_id.toLowerCase().includes(search.toLowerCase()) ||
      wf.claim_id.toLowerCase().includes(search.toLowerCase());

    if (!matchesSearch) return false;
    if (filterState === 'ALL') return true;
    if (filterState === 'ACTIVE') return !wf.is_terminal && wf.current_state !== 'HUMAN_APPROVAL';
    if (filterState === 'WAITING') return wf.current_state === 'HUMAN_APPROVAL';
    if (filterState === 'APPROVED') return wf.current_state === 'APPROVED';
    if (filterState === 'REJECTED') return wf.current_state === 'REJECTED';
    if (filterState === 'FAILED')
      return wf.is_terminal && wf.current_state !== 'APPROVED' && wf.current_state !== 'REJECTED';
    return true;
  });

  const getStatusBadge = (state: string) => {
    const config = getStatusConfig(state);
    return (
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: '0.25rem',
          padding: '0.2rem 0.5rem',
          background: config.bg,
          color: config.color,
          borderRadius: 'var(--radius-full)',
          fontSize: '0.65rem',
          fontWeight: 600,
          letterSpacing: '0.03em',
          textTransform: 'uppercase',
        }}
      >
        {React.createElement(config.Icon, { size: 12 })}{' '}
        {state}
      </span>
    );
  };

  return (
    <div
      style={{
        padding: '2rem 1.5rem',
        maxWidth: 1400,
        margin: '0 auto',
        display: 'flex',
        flexDirection: 'column',
        gap: '1.5rem',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '1rem',
        }}
      >
        <div>
          <h1
            style={{
              fontSize: '1.75rem',
              fontWeight: 700,
              display: 'flex',
              alignItems: 'center',
              gap: '0.5rem',
            }}
          >
            <GitBranch size={24} color="var(--accent-cyan)" />{' '}
            <span>Workflows & Claims Registry</span>
          </h1>
          <p
            style={{
              color: 'var(--text-muted)',
              fontSize: '0.9rem',
              marginTop: '0.25rem',
            }}
          >
            Inspect state transitions, agent telemetry, checkpoints, and budget utilization.
          </p>
        </div>

        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <button
            onClick={onRefresh}
            disabled={loading}
            className="btn btn-secondary"
            style={{ fontSize: '0.85rem' }}
          >
            <RefreshCw size={14} className={loading ? 'spin' : ''} />{' '}
            Refresh
          </button>

          <button
            onClick={() => onNavigateTab('dashboard')}
            className="btn btn-secondary"
            style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
          >
            <Menu size={16} />{' '}Navigate
          </button>
        </div>
      </div>

      {/* Filter and Search Bar */}
      <div
        className="glass-panel"
        style={{
          padding: '1rem',
          display: 'flex',
          gap: '1rem',
          alignItems: 'center',
          flexWrap: 'wrap',
          borderRadius: 'var(--radius-md)',
          border: '1px solid var(--border-subtle)',
        }}
      >
        <div
          style={{
            position: 'relative',
            flex: 1,
            minWidth: 260,
          }}
        >
          <Search
            size={16}
            color="var(--text-dim)"
            style={{
              position: 'absolute',
              left: 12,
              top: '50%',
              transform: 'translateY(-50%)',
            }}
          />
          <input
            type="text"
            placeholder="Search by workflow ID or claim ID..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="input mono"
            style={{
              paddingLeft: '2.25rem',
              fontSize: '0.85rem',
            }}
          />
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
          }}
        >
          <Filter size={16} color="var(--text-dim)" />
          <select
            value={filterState}
            onChange={(e) => setFilterState(e.target.value)}
            className="select"
            style={{
              width: 'auto',
              fontSize: '0.85rem',
            }}
          >
            <option value="ALL">All States ({workflows.length})</option>
            <option value="ACTIVE">In-Flight / Active</option>
            <option value="WAITING">Awaiting Review</option>
            <option value="APPROVED">Approved</option>
            <option value="REJECTED">Rejected</option>
            <option value="FAILED">Failed / Exhausted</option>
          </select>
        </div>
      </div>

      {/* Workflows Table */}
      <div className="glass-panel" style={{ borderRadius: 'var(--radius-lg)' }}>
        <div className="table-container">
          <table className="data-table">
            <thead>
              <tr>
                <th>Workflow ID</th>
                <th>Claim ID</th>
                <th>Current State</th>
                <th>Terminal</th>
                <th>Steps</th>
                <th>Rework</th>
                <th>Cost</th>
                <th>Created At</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={9}
                    style={{
                      textAlign: 'center',
                      padding: '3rem',
                      color: 'var(--text-dim)',
                    }}
                  >
                    No matching workflows found.
                  </td>
                </tr>
              ) : (
                filtered.map((wf) => (
                  <tr
                    key={wf.workflow_run_id}
                    style={{
                      borderBottom: '1px solid rgba(36, 45, 69, 0.3)',
                      transition: 'background 0.15s ease',
                      cursor: 'pointer',
                    }}
                    onMouseOver={(e) => {
                      e.currentTarget.style.background = 'rgba(31, 39, 61, 0.4)';
                    }}
                    onMouseOut={(e) => {
                      e.currentTarget.style.background = '';
                    }}
                  >
                    <td
                      className="mono"
                      style={{
                        color: 'var(--accent-cyan)',
                        fontWeight: 600,
                        fontSize: '0.85rem',
                      }}
                    >
                      {wf.workflow_run_id}
                    </td>
                    <td className="mono">{wf.claim_id}</td>
                    <td>{getStatusBadge(wf.current_state)}</td>
                    <td>
                      {wf.is_terminal ? (
                        <span
                          style={{
                            color: '#34d399',
                            fontSize: '0.8rem',
                            fontWeight: 600,
                          }}
                        >
                          YES
                        </span>
                      ) : (
                        <span
                          style={{
                            color: '#fbbf24',
                            fontSize: '0.8rem',
                            fontWeight: 600,
                          }}
                        >
                          NO
                        </span>
                      )}
                    </td>
                    <td className="mono">{wf.step_count}</td>
                    <td className="mono">{wf.rework_count}</td>
                    <td className="mono">
                      {wf.cost_usd != null && wf.cost_usd !== '' ? `$${wf.cost_usd}` : '—'}
                    </td>
                    <td
                      style={{
                        fontSize: '0.8rem',
                        color: 'var(--text-muted)',
                      }}
                    >
                      {new Date(wf.created_at).toLocaleString()}
                    </td>
                    <td>
                      <button
                        onClick={() => onSelectWorkflow(wf.workflow_run_id)}
                        className="btn btn-icon"
                        style={{
                          padding: '0.3rem 0.7rem',
                          fontSize: '0.75rem',
                          background: 'rgba(99, 102, 241, 0.1)',
                          color: '#818cf8',
                          border: '1px solid rgba(99, 102, 241, 0.3)',
                        }}
                      >
                        <Eye size={14} /> Inspect
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};