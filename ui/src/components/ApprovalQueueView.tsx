import React, { useState } from 'react';
import { ApprovalItemResponse, UserRole } from '../types/api';
import {
  CheckCircle,
  AlertTriangle,
  XCircle,
  ShieldCheck,
  Clock,
  DollarSign,
  Flag,
  Shield,
  Bot,
  Eye,
  Settings,
  User,
  LogOut,
  Menu,
} from 'lucide-react';

interface ApprovalQueueViewProps {
  approvals: ApprovalItemResponse[];
  currentRole: UserRole;
  onDecide: (approvalId: string, decision: 'APPROVED' | 'REJECTED', reason: string) => Promise<void>;
  onSelectWorkflow: (workflowId: string) => void;
  onRefresh: () => void;
  onNavigateTab: (tab: string) => void;
}

const canDecide = [
  'CLAIM_REVIEWER',
  'SENIOR_REVIEWER',
  'CLAIM_SUPERVISOR',
  'ADMIN',
];

const variantStyles = {
  primary: {
    bg: 'rgba(99, 102, 241, 0.12)',
    border: 'rgba(99, 102, 241, 0.25)',
    text: '#818cf8',
    glow: 'rgba(99, 102, 241, 0.3)',
  },
  secondary: {
    bg: 'rgba(16, 185, 129, 0.12)',
    border: 'rgba(16, 185, 129, 0.25)',
    text: '#34d399',
    glow: 'rgba(16, 185, 129, 0.3)',
  },
  warning: {
    bg: 'rgba(245, 158, 11, 0.12)',
    border: 'rgba(245, 158, 11, 0.25)',
    text: '#fbbf24',
    glow: 'rgba(245, 158, 11, 0.3)',
  },
  danger: {
    bg: 'rgba(244, 63, 94, 0.12)',
    border: 'rgba(244, 63, 94, 0.25)',
    text: '#f87171',
    glow: 'rgba(244, 63, 94, 0.3)',
  },
};

const getVariant = (role: UserRole) => {
  if (canDecide.includes(role)) return 'primary';
  return 'danger';
};

export const ApprovalQueueView: React.FC<ApprovalQueueViewProps> = ({
  approvals,
  currentRole,
  onDecide,
  onSelectWorkflow,
  onRefresh,
  onNavigateTab,
}) => {
  const [selectedApproval, setSelectedApproval] = useState<ApprovalItemResponse | null>(null);
  const [decision, setDecision] = useState<'APPROVED' | 'REJECTED'>('APPROVED');
  const [reason, setReason] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const variant = getVariant(currentRole);

  const handleDecisionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedApproval) return;
    setSubmitting(true);
    setError(null);
    try {
      await onDecide(selectedApproval.approval_id, decision, reason);
      setSelectedApproval(null);
      onRefresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Approval submission failed');
    } finally {
      setSubmitting(false);
    }
  };

  const statusBadges: Record<string, { bg: string; color: string; icon: React.ComponentType }> = {
    PENDING: {
      bg: 'rgba(245, 158, 11, 0.15)',
      color: '#fbbf24',
      icon: AlertTriangle,
    },
    APPROVED: {
      bg: 'rgba(16, 185, 129, 0.15)',
      color: '#34d399',
      icon: CheckCircle,
    },
    REJECTED: {
      bg: 'rgba(244, 63, 94, 0.15)',
      color: '#fb7185',
      icon: XCircle,
    },
    UNDER_REVIEW: {
      bg: 'rgba(99, 102, 241, 0.15)',
      color: '#818cf8',
      icon: Clock,
    },
    EXPIRED: {
      bg: 'rgba(244, 63, 94, 0.15)',
      color: '#f87171',
      icon: AlertTriangle,
    },
  };

  const statusColor = (status: string) => {
    const s = statusBadges[status] || statusBadges.PENDING;
    return { bg: s.bg, color: s.color, Icon: s.icon };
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
          justifyContent: 'space-between',
          alignItems: 'center',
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
            <ShieldCheck size={24} color="var(--accent-amber)" />{' '}
            <span>Human-in-the-Loop Approval Queue</span>
          </h1>
          <p
            style={{
              color: 'var(--text-muted)',
              fontSize: '0.9rem',
              marginTop: '0.25rem',
            }}
          >
            Authoritative human adjudication gate. Only authorized claim reviewer roles may decide.
          </p>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
          <div
            style={{
              fontSize: '0.8rem',
              padding: '0.4rem 0.8rem',
              borderRadius: 'var(--radius-md)',
              background: variant === 'primary'
                ? 'rgba(16, 185, 129, 0.15)'
                : variant === 'danger'
                  ? 'rgba(244, 63, 94, 0.15)'
                  : 'rgba(99, 102, 241, 0.15)',
              border: `1px solid ${variant === 'primary'
                ? 'rgba(16, 185, 129, 0.3)'
                : variant === 'danger'
                  ? 'rgba(244, 63, 94, 0.3)'
                  : 'rgba(99, 102, 241, 0.3)'}`,
              color: variant === 'primary'
                ? '#34d399'
                : variant === 'danger'
                  ? '#fb7185'
                  : '#818cf8',
              fontWeight: 600,
            }}
          >
            {variant === 'primary'
              ? `Authorized to Decide: ${currentRole}`
              : variant === 'danger'
                ? `Read-Only: ${currentRole} cannot approve`
                : `Authorized to Decide: ${currentRole}`}
          </div>
          <button
            onClick={() => onNavigateTab('dashboard')}
            className="btn btn-secondary"
            style={{ fontSize: '0.75rem', padding: '0.3rem 0.6rem' }}
          >
            <Menu size={16} />{' '}Navigate
          </button>
        </div>
      </div>

      {/* Approvals Section */}
      <div
        className="glass-panel"
        style={{
          borderRadius: 'var(--radius-lg)',
          overflow: 'hidden',
        }}
      >
        {approvals.length === 0 ? (
          <div
            style={{
              padding: '3rem 2rem',
              textAlign: 'center',
              color: 'var(--text-dim)',
            }}
          >
            <ShieldCheck size={48} color="var(--accent-emerald)" style={{ margin: '0 auto 1rem auto' }} />
            <div
              style={{
                fontSize: '1.1rem',
                fontWeight: 600,
                color: 'var(--text-main)',
              }}
            >
              Queue Clear
            </div>
            <p
              style={{
                fontSize: '0.85rem',
                marginTop: '0.25rem',
                color: 'var(--text-dim)',
              }}
            >
              No pending human approvals currently awaiting decision.
            </p>
          </div>
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Approval ID</th>
                  <th>Workflow</th>
                  <th>Status</th>
                  <th>Payout</th>
                  <th>Confidence</th>
                  <th>Deadline</th>
                  <th>Role Required</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {approvals.map((app) => (
                  <tr
                    key={app.approval_id}
                    style={{
                      borderBottom: '1px solid rgba(36, 45, 69, 0.3)',
                      transition: 'background 0.15s ease',
                    }}
                  >
                    <td
                      className="mono"
                      style={{
                        color: 'var(--accent-cyan)',
                        fontSize: '0.85rem',
                        fontWeight: 500,
                      }}
                    >
                      {app.approval_id.slice(0, 8)}...
                    </td>
                    <td>
                      <button
                        onClick={() => onSelectWorkflow(app.workflow_run_id)}
                        style={{
                          background: 'none',
                          border: 'none',
                          color: '#818cf8',
                          cursor: 'pointer',
                          textDecoration: 'underline',
                          fontSize: '0.85rem',
                        }}
                        className="mono"
                      >
                        {app.workflow_run_id.slice(0, 8)}...
                      </button>
                    </td>
                    <td>
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '0.25rem',
                          padding: '0.3rem 0.6rem',
                          borderRadius: 'var(--radius-full)',
                          background: statusColor(app.status).bg,
                          color: statusColor(app.status).color,
                          fontSize: '0.7rem',
                          fontWeight: 600,
                        }}
                      >
                        {React.createElement(statusColor(app.status).Icon as React.ComponentType<{ size?: number }>, { size: 14 })}{' '}
                        {app.status}
                      </span>
                    </td>
                    <td
                      style={{
                        color: '#34d399',
                        fontWeight: 600,
                        fontSize: '0.9rem',
                      }}
                    >
                      {app.estimated_payout ? `$${app.estimated_payout}` : '—'}
                    </td>
                    <td
                      style={{
                        fontSize: '0.85rem',
                        color: 'var(--accent-emerald)',
                        fontWeight: 500,
                      }}
                    >
                      {(app.confidence * 100).toFixed(0)}%
                    </td>
                    <td
                      style={{
                        fontSize: '0.75rem',
                        color: 'var(--text-muted)',
                      }}
                    >
                      {new Date(app.deadline).toLocaleTimeString()}
                    </td>
                    <td>
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '0.25rem',
                          padding: '0.15rem 0.4rem',
                          background: variantStyles[variant].bg,
                          border: `1px solid ${variantStyles[variant].border}`,
                          borderRadius: 'var(--radius-full)',
                          fontSize: '0.65rem',
                          fontWeight: 600,
                          textTransform: 'uppercase',
                          letterSpacing: '0.03em',
                        }}
                      >
                        {app.required_role}
                      </span>
                    </td>
                    <td>
                      <button
                        onClick={() => {
                          setSelectedApproval(app);
                          setError(null);
                        }}
                        className="btn btn-icon"
                        style={{
                          padding: '0.3rem 0.6rem',
                          fontSize: '0.7rem',
                          background: variantStyles[variant].bg,
                          border: `1px solid ${variantStyles[variant].border}`,
                          color: variantStyles[variant].text,
                        }}
                      >
                        Adjudicate
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Decision Modal */}
      {selectedApproval && (
        <div
          className="modal-backdrop"
          onClick={() => !submitting && setSelectedApproval(null)}
        >
          <div
            className="glass-panel-elevated modal-content"
            onClick={(e) => e.stopPropagation()}
            style={{ padding: '2rem' }}
          >
            <h2
              style={{
                fontSize: '1.25rem',
                marginBottom: '0.5rem',
                display: 'flex',
                alignItems: 'center',
                gap: '0.35rem',
              }}
            >
              <Bot size={16} color="var(--accent-cyan)" />{' '}
              Adjudication Decision
            </h2>
            <p
              style={{
                color: 'var(--text-muted)',
                fontSize: '0.85rem',
                marginBottom: '1rem',
              }}
            >
              Review recommendation summary and submit authoritative human decision.
            </p>

            {error && (
              <div
                style={{
                  background: 'rgba(244, 63, 94, 0.15)',
                  border: '1px solid rgba(244, 63, 94, 0.3)',
                  color: '#fb7185',
                  padding: '0.875rem',
                  borderRadius: 'var(--radius-md)',
                  fontSize: '0.85rem',
                  marginBottom: '1rem',
                }}
              >
                {error}
              </div>
            )}

            {canDecide.includes(currentRole) && (
              <div style={{ background: 'rgba(10, 13, 20, 0.6)', padding: '1rem', borderRadius: 'var(--radius-md)', border: '1px solid var(--border-subtle)', marginBottom: '1.25rem' }}>
                <div
                  style={{
                    fontSize: '0.75rem',
                    color: 'var(--text-dim)',
                    textTransform: 'uppercase',
                    marginBottom: '0.5rem',
                  }}
                >
                  Specialist Agent Recommendation
                </div>
                <div
                  style={{
                    fontSize: '0.9rem',
                    color: '#f1f5f9',
                  }}
                >
                  {selectedApproval.recommendation_summary || 'Evidence corroborated and damage estimation within normal bounds.'}
                </div>
                <div
                  style={{
                    display: 'flex',
                    gap: '1.5rem',
                    marginTop: '0.75rem',
                    fontSize: '0.8rem',
                    color: 'var(--text-muted)',
                  }}
                >
                  <span>
                    Recommended Payout:
                    <strong
                      className="mono"
                      style={{ color: '#34d399' }}
                    >{selectedApproval.estimated_payout ? `$${selectedApproval.estimated_payout}` : '—'}</strong>
                  </span>
                  <span>
                    Reviewer Confidence:
                    <strong
                      className="mono"
                    >{(selectedApproval.confidence * 100).toFixed(0)}%</strong>
                  </span>
                </div>
              </div>
            )}

            {!canDecide.includes(currentRole) && (
              <div
                style={{
                  background: 'rgba(245, 158, 11, 0.15)',
                  border: '1px solid rgba(245, 158, 11, 0.3)',
                  color: '#fbbf24',
                  padding: '0.75rem',
                  borderRadius: 'var(--radius-md)',
                  fontSize: '0.85rem',
                  marginBottom: '1rem',
                  display: 'flex',
                  gap: '0.5rem',
                  alignItems: 'center',
                }}
              >
                <AlertTriangle size={18} />{' '}
                <span>
                  Your current role ({currentRole}) does not have permission to submit decisions. Switch role in top bar.
                </span>
              </div>
            )}

            <form onSubmit={handleDecisionSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
              <div>
                <label
                  style={{
                    fontSize: '0.75rem',
                    color: 'var(--text-muted)',
                    textTransform: 'uppercase',
                    display: 'block',
                    marginBottom: '0.5rem',
                  }}
                >
                  Verdict
                </label>
                <div
                  style={{
                    display: 'flex',
                    gap: '1rem',
                  }}
                >
                  <button
                    type="button"
                    onClick={() => setDecision('APPROVED')}
                    className="btn"
                    style={{
                      flex: 1,
                      background:
                        decision === 'APPROVED'
                          ? 'rgba(16, 185, 129, 0.25)'
                          : 'var(--bg-surface)',
                      border: `1px solid ${decision === 'APPROVED' ? '#10b981' : 'var(--border-subtle)'}`,
                      color: decision === 'APPROVED' ? '#34d399' : 'var(--text-muted)',
                      fontWeight: 600,
                    }}
                  >
                    <CheckCircle size={16} />{' '}
                    APPROVE
                  </button>
                  <button
                    type="button"
                    onClick={() => setDecision('REJECTED')}
                    className="btn"
                    style={{
                      flex: 1,
                      background:
                        decision === 'REJECTED'
                          ? 'rgba(244, 63, 94, 0.25)'
                          : 'var(--bg-surface)',
                      border: `1px solid ${decision === 'REJECTED' ? '#f43f5e' : 'var(--border-subtle)'}`,
                      color: decision === 'REJECTED' ? '#fb7185' : 'var(--text-muted)',
                      fontWeight: 600,
                    }}
                  >
                    <XCircle size={16} />{' '}
                    REJECT
                  </button>
                </div>
              </div>

              <div>
                <label
                  style={{
                    fontSize: '0.75rem',
                    color: 'var(--text-muted)',
                    textTransform: 'uppercase',
                    display: 'block',
                    marginBottom: '0.35rem',
                  }}
                >
                  Adjudication Reason / Notes
                </label>
                <textarea
                  rows={4}
                  required
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  className="textarea"
                  placeholder="Provide rationale for decision..."
                />
              </div>

              <div
                style={{
                  display: 'flex',
                  justifyContent: 'flex-end',
                  gap: '0.75rem',
                  marginTop: '0.5rem',
                }}
              >
                <button
                  type="button"
                  onClick={() => setSelectedApproval(null)}
                  disabled={submitting}
                  className="btn btn-secondary"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting || !canDecide.includes(currentRole)}
                  className="btn btn-primary"
                  id="btn-confirm-approval-decision"
                >
                  {submitting ? 'Submitting...' : `Submit ${decision}`}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};