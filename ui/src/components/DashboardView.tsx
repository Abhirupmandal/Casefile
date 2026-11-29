import React, { useState } from 'react';
import { OperationalMetricsResponse, WorkflowSummaryItem } from '../types/api';
import {
  Activity,
  CheckCircle2,
  AlertTriangle,
  Clock,
  DollarSign,
  PlusCircle,
  FileText,
  ArrowRight,
  TrendingUp,
  Menu,
  Settings,
  Shield,
  Flag,
  LucideIcon,
} from 'lucide-react';

interface DashboardViewProps {
  metrics: OperationalMetricsResponse | null;
  recentWorkflows: WorkflowSummaryItem[];
  onSelectWorkflow: (id: string) => void;
  onSubmitClaim: (claim: {
    policy_id: string;
    claimant_name: string;
    incident_date: string;
    claim_amount: string;
    description: string;
    documents?: string[];
  }) => Promise<void>;
  onNavigateTab: (tab: string) => void;
}

interface KPICardProps {
  title: string;
  value: string | number;
  subtitle: string;
  icon: LucideIcon;
  variant?: 'primary' | 'success' | 'warning' | 'info' | 'danger';
  accentColor?: string;
}

const KPICard: React.FC<KPICardProps> = ({
  title,
  value,
  subtitle,
  icon,
  variant = 'primary',
  accentColor,
}) => {
  const variantStyles = {
    primary: {
      accent: 'var(--accent-primary)',
      bg: 'rgba(99, 102, 241, 0.12)',
      border: 'rgba(99, 102, 241, 0.25)',
    },
    success: {
      accent: 'var(--accent-emerald)',
      bg: 'rgba(16, 185, 129, 0.12)',
      border: 'rgba(16, 185, 129, 0.25)',
    },
    warning: {
      accent: 'var(--accent-amber)',
      bg: 'rgba(245, 158, 11, 0.12)',
      border: 'rgba(245, 158, 11, 0.25)',
    },
    info: {
      accent: 'var(--accent-cyan)',
      bg: 'rgba(6, 182, 212, 0.12)',
      border: 'rgba(6, 182, 212, 0.25)',
    },
    danger: {
      accent: 'var(--accent-rose)',
      bg: 'rgba(244, 63, 94, 0.12)',
      border: 'rgba(244, 63, 94, 0.25)',
    },
  };

  const style = variantStyles[variant];
  const Color = variant === 'danger' ? 'var(--accent-rose)' : 'var(--accent-primary)';
  const Icon = icon;

  return (
    <div
      className="glass-panel"
      style={{
        padding: '1.25rem',
        border: `1px solid ${style.border}`,
        borderRadius: 'var(--radius-md)',
        background: style.bg,
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: '0.75rem',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Icon key={icon.toString()} size={20} color={style.accent} />
          <span style={{ fontSize: '0.75rem', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', color: variant === 'danger' ? '#f87171' : 'var(--text-muted)' }}>{title}</span>
        </div>
        <span style={{ fontSize: '0.7rem', color: variant === 'danger' ? '#f87171' : 'var(--text-dim)' }}>
          {subtitle}
        </span>
      </div>

      <div style={{ fontSize: '2rem', fontWeight: 700, color: style.accent, marginBottom: '0.25rem' }}>
        {typeof value === 'number' ? value.toLocaleString() : value}
      </div>
    </div>
  );
};

const getStatusBadge = (state: string) => {
  const stateMap: Record<string, { bg: string; color: string; text: string }> = {
    APPROVED: { bg: 'rgba(16, 185, 129, 0.2)', color: '#34d399', text: 'APPROVED' },
    REJECTED: { bg: 'rgba(244, 63, 94, 0.2)', color: '#fb7185', text: 'REJECTED' },
    HUMAN_APPROVAL: { bg: 'rgba(245, 158, 11, 0.15)', color: '#fbbf24', text: 'WAITING REVIEW' },
    FAILED: { bg: 'rgba(244, 63, 94, 0.15)', color: '#fb7185', text: 'FAILED' },
    EXCEEDED: { bg: 'rgba(245, 158, 11, 0.15)', color: '#fbbf24', text: 'EXCEEDED' },
    EXHAUSTED: { bg: 'rgba(244, 63, 94, 0.15)', color: '#fb7185', text: 'EXHAUSTED' },
    ACTIVE: { bg: 'rgba(6, 182, 212, 0.15)', color: '#67e8f9', text: 'ACTIVE' },
    RECEIVED: { bg: 'rgba(148, 163, 184, 0.12)', color: '#cbd5e1', text: 'RECEIVED' },
    EXTRACTION: { bg: 'rgba(148, 163, 184, 0.12)', color: '#cbd5e1', text: 'EXTRACTION' },
    INVESTIGATION: { bg: 'rgba(148, 163, 184, 0.12)', color: '#cbd5e1', text: 'INVESTIGATION' },
    REVIEW: { bg: 'rgba(148, 163, 184, 0.12)', color: '#cbd5e1', text: 'REVIEW' },
    APPROVING: { bg: 'rgba(99, 102, 241, 0.15)', color: '#818cf8', text: 'APPROVING' },
  };

  const s = stateMap[state] || { bg: 'rgba(148, 163, 184, 0.12)', color: '#cbd5e1', text: state };
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '0.375rem',
        padding: '0.25rem 0.5rem',
        background: s.bg,
        color: s.color,
        borderRadius: 'var(--radius-full)',
        fontSize: '0.65rem',
        fontWeight: 600,
        letterSpacing: '0.03em',
        textTransform: 'uppercase',
      }}
    >
      {s.text}
    </span>
  );
};

export const DashboardView: React.FC<DashboardViewProps> = ({
  metrics,
  recentWorkflows,
  onSelectWorkflow,
  onSubmitClaim,
  onNavigateTab,
}) => {
  const [showSubmitModal, setShowSubmitModal] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  // Form state
  const [policyId, setPolicyId] = useState('POL-8840');
  const [claimantName, setClaimantName] = useState('Alice Morgan');
  const [incidentDate, setIncidentDate] = useState('2026-04-14');
  const [claimAmount, setClaimAmount] = useState('2450.00');
  const [description, setDescription] = useState('Intersection fender collision with damage to right bumper.');
  const [documents, setDocuments] = useState('estimate_8840.pdf');

  const handleFormSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setSubmitError(null);
    try {
      const docList = documents.split(',').map((d) => d.trim()).filter(Boolean);
      await onSubmitClaim({
        policy_id: policyId,
        claimant_name: claimantName,
        incident_date: incidentDate,
        claim_amount: claimAmount,
        description,
        documents: docList.length > 0 ? docList : undefined,
      });
      setShowSubmitModal(false);
    } catch (err: unknown) {
      setSubmitError(err instanceof Error ? err.message : 'Claim submission failed');
    } finally {
      setSubmitting(false);
    }
  };

  // Render KPI cards
  const kpiCards = metrics && (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
        gap: '1rem',
        marginBottom: '1.5rem',
      }}
    >
      {/* Active Workflows */}
      <KPICard
        title="Active Workflows"
        value={metrics.active_workflows ?? 0}
        subtitle="In-flight state transitions"
        icon={Activity}
        variant="primary"
      />
      {/* Pending Approvals */}
      <KPICard
        title="Pending Approvals"
        value={metrics.pending_approvals ?? 0}
        subtitle="Awaiting human decision"
        icon={AlertTriangle}
        variant="warning"
      />
      {/* Completed Claims */}
      <KPICard
        title="Completed Claims"
        value={metrics.completed_workflows ?? 0}
        subtitle="Adjudicated terminal claims"
        icon={CheckCircle2}
        variant="success"
      />
      {/* Average Cost */}
      <KPICard
        title="Avg Cost / Run"
        value={metrics?.average_cost_usd != null ? `$${metrics.average_cost_usd}` : 'unknown'}
        subtitle="Budget consumption rate"
        icon={DollarSign}
        variant="info"
      />
      {/* Eval Pass Rate */}
      <KPICard
        title="Eval Pass Rate"
        value={metrics?.evaluation_pass_rate != null ? `${(metrics.evaluation_pass_rate * 100).toFixed(0)}%` : 'unknown'}
        subtitle="From recorded evaluation results"
        icon={TrendingUp}
        variant="success"
      />
    </div>
  );

  return (
    <div
      style={{
        padding: '2rem 1.5rem',
        maxWidth: 1400,
        margin: '0 auto',
        display: 'flex',
        flexDirection: 'column',
        gap: '2rem',
      }}
    >
      {/* Title & Quick Actions */}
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
            <Shield size={24} color="var(--accent-primary)" />{' '}
            <span>Operations Control Surface</span>
          </h1>
          <p
            style={{
              color: 'var(--text-muted)',
              fontSize: '0.9rem',
              marginTop: '0.25rem',
            }}
          >
            Real-time telemetry, state machine progression, and human-in-the-loop decisioning.
          </p>
        </div>

        <div style={{ display: 'flex', gap: '0.75rem' }}>
          {/* Submit Claim Button */}
          <button
            onClick={() => setShowSubmitModal(true)}
            className="btn btn-primary"
            style={{ boxShadow: '0 2px 10px rgba(99, 102, 241, 0.3)' }}
          >
            <PlusCircle size={16} />{' '}
            <span>Submit Claim</span>
          </button>

          {/* Navigate Tabs Button */}
          <button
            onClick={() => onNavigateTab('dashboard')}
            className="btn btn-secondary"
            style={{ fontSize: '0.8rem', padding: '0.35rem 0.75rem' }}
          >
            <Menu size={16} />{' '}
            View All
          </button>
        </div>
      </div>

      {/* KPI Cards Grid */}
      {kpiCards}

      {/* Recent Workflows Section */}
      <div
        className="glass-panel"
        style={{
          padding: '1.5rem',
          borderRadius: 'var(--radius-lg)',
          background: 'rgba(16, 21, 34, 0.5)',
          border: '1px solid var(--border-subtle)',
        }}
      >
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            marginBottom: '1rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <FileText size={18} color="var(--accent-cyan)" />
            <h2
              style={{
                fontSize: '1.1rem',
                fontWeight: 600,
              }}
            >
              Recent Workflows
            </h2>
          </div>
          <button
            onClick={() => onNavigateTab('workflows')}
            className="btn btn-secondary"
            style={{
              fontSize: '0.8rem',
              padding: '0.35rem 0.75rem',
            }}
          >
            <ArrowRight size={14} />{' '}
            View All
          </button>
        </div>

        {recentWorkflows.length === 0 ? (
          <div
            style={{
              padding: '2.5rem',
              textAlign: 'center',
              color: 'var(--text-dim)',
            }}
          >
            <p style={{ fontSize: '1rem', marginBottom: '0.5rem' }}>
              No workflows executed yet.
            </p>
            <p style={{ fontSize: '0.875rem' }}>
              Click &quot;Submit Claim&quot; to initiate multi-agent adjudication.
            </p>
          </div>
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Workflow Run ID</th>
                  <th>Claim ID</th>
                  <th>State</th>
                  <th>Steps</th>
                  <th>Cost</th>
                  <th>Created</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {recentWorkflows
                  .slice(0, 8)
                  .map((wf) => (
                    <tr
                      key={wf.workflow_run_id}
                      style={{
                        borderBottom: '1px solid rgba(36, 45, 69, 0.3)',
                        transition: 'background 0.15s ease',
                      }}
                    >
                      <td
                        className="mono"
                        style={{
                          fontSize: '0.75rem',
                          color: 'var(--accent-cyan)',
                          fontWeight: 500,
                        }}
                      >
                        {wf.workflow_run_id.slice(0, 8)}...
                      </td>
                      <td
                        className="mono"
                        style={{
                          fontSize: '0.75rem',
                        }}
                      >
                        {wf.claim_id.slice(0, 8)}...
                      </td>
                      <td>
                        {getStatusBadge(wf.current_state)}
                      </td>
                      <td className="mono">{wf.step_count}</td>
                      <td className="mono">
                        {wf.cost_usd != null && wf.cost_usd !== '' ? `$${wf.cost_usd}` : '—'}
                      </td>
                      <td
                        style={{
                          fontSize: '0.75rem',
                          color: 'var(--text-muted)',
                        }}
                      >
                        {new Date(wf.created_at).toLocaleString()}
                      </td>
                      <td>
                        <button
                          onClick={() => onSelectWorkflow(wf.workflow_run_id)}
                          className="btn btn-info"
                          style={{
                            padding: '0.25rem 0.5rem',
                            fontSize: '0.7rem',
                            background: 'rgba(99, 102, 241, 0.1)',
                            color: '#818cf8',
                            border: '1px solid rgba(99, 102, 241, 0.3)',
                          }}
                        >
                          Inspect
                        </button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Claim Submission Modal */}
      {showSubmitModal && (
        <div
          className="modal-backdrop"
          onClick={() => !submitting && setShowSubmitModal(false)}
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
              <PlusCircle size={16} style={{ color: 'var(--accent-primary)' }} />{' '}
              Submit New Claim
            </h2>
            <p
              style={{
                color: 'var(--text-muted)',
                fontSize: '0.85rem',
                marginBottom: '1.5rem',
              }}
            >
              Initiates supervisor orchestration through Extractor, Investigator,
              and Reviewer agents.
            </p>

            {submitError && (
              <div
                style={{
                  background: 'rgba(244, 63, 94, 0.15)',
                  border: '1px solid rgba(244, 63, 94, 0.3)',
                  color: '#fb7185',
                  padding: '0.875rem',
                  borderRadius: 'var(--radius-md)',
                  fontSize: '0.85rem',
                  marginBottom: '1.25rem',
                }}
              >
                {submitError}
              </div>
            )}

            <form onSubmit={handleFormSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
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
                    Policy ID
                  </label>
                  <input
                    type="text"
                    required
                    value={policyId}
                    onChange={(e) => setPolicyId(e.target.value)}
                    className="input mono"
                    placeholder="POL-1234"
                  />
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
                    Claimant Name
                  </label>
                  <input
                    type="text"
                    required
                    value={claimantName}
                    onChange={(e) => setClaimantName(e.target.value)}
                    className="input"
                    placeholder="Jane Doe"
                  />
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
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
                    Incident Date
                  </label>
                  <input
                    type="date"
                    required
                    value={incidentDate}
                    onChange={(e) => setIncidentDate(e.target.value)}
                    className="input mono"
                  />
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
                    Claim Amount (USD)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    required
                    value={claimAmount}
                    onChange={(e) => setClaimAmount(e.target.value)}
                    className="input mono"
                    placeholder="2500.00"
                  />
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
                  Incident Description
                </label>
                <textarea
                  rows={3}
                  required
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="textarea"
                  placeholder="Describe the incident..."
                />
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
                  Documents (Comma separated)
                </label>
                <input
                  type="text"
                  value={documents}
                  onChange={(e) => setDocuments(e.target.value)}
                  className="input mono"
                  placeholder="estimate.pdf, police_report.pdf"
                />
              </div>

              <div
                style={{
                  display: 'flex',
                  justifyContent: 'flex-end',
                  gap: '0.75rem',
                  marginTop: '1rem',
                }}
              >
                <button
                  type="button"
                  onClick={() => setShowSubmitModal(false)}
                  disabled={submitting}
                  className="btn btn-secondary"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="btn btn-primary"
                  id="btn-submit-claim-modal"
                >
                  {submitting ? 'Orchestrating...' : 'Submit & Execute'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};