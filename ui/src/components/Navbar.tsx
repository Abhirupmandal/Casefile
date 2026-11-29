import React from 'react';
import { UserRole } from '../types/api';
import { CasefileMark } from './CasefileMark';
import {
  Activity,
  GitBranch,
  CheckCircle,
  RotateCcw,
  BarChart3,
  HeartPulse,
  UserCheck,
} from 'lucide-react';

interface NavbarProps {
  currentTab: string;
  onTabChange: (tab: string) => void;
  currentRole: UserRole;
  onRoleChange: (role: UserRole) => void;
  pendingApprovalsCount: number;
  isHealthy: boolean;
}

export const Navbar: React.FC<NavbarProps> = (
  {
    currentTab,
    onTabChange,
    currentRole,
    onRoleChange,
    pendingApprovalsCount,
    isHealthy,
  }
) => {
  const tabs = [
    { id: 'dashboard', label: 'Overview', icon: Activity },
    { id: 'workflows', label: 'Workflows', icon: GitBranch },
    {
      id: 'approvals',
      label: 'Approvals',
      icon: CheckCircle,
      badge: pendingApprovalsCount > 0 ? pendingApprovalsCount : undefined,
    },
    { id: 'replay', label: 'Replay Simulator', icon: RotateCcw },
    { id: 'evaluations', label: 'Evaluations', icon: BarChart3 },
    { id: 'health', label: 'System Health', icon: HeartPulse },
  ];

  // Define tab color variants for visual distinction

  return (
    <header
      style={{
        borderBottom: '1px solid var(--border-subtle)',
        background: 'rgba(16, 21, 34, 0.85)',
        backdropFilter: 'blur(12px)',
        position: 'sticky',
        top: 0,
        zIndex: 100,
      }}
    >
      <div
        style={{
          maxWidth: 1400,
          margin: '0 auto',
          padding: '0.75rem 1.5rem',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '0.75rem',
        }}
      >
        {/* Brand */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.65rem',
            paddingRight: '1.1rem',
            borderRight: '1px solid var(--border-subtle)',
          }}
        >
          <CasefileMark size={26} />
          <div style={{ lineHeight: 1.25 }}>
            <div
              style={{
                fontWeight: 600,
                fontSize: '1.02rem',
                letterSpacing: '-0.015em',
                color: 'var(--text-main)',
              }}
            >
              Casefile
            </div>
            <div
              style={{
                fontSize: '0.72rem',
                color: 'var(--text-dim)',
              }}
            >
              Operations console
            </div>
          </div>
        </div>

        {/* Navigation */}
        <nav
          style={{
            display: 'flex',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '0.25rem',
            minWidth: 0,
            overflowX: 'auto',
          }}
        >
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const active = currentTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => onTabChange(tab.id)}
                className="btn"
                style={{
                  background: active ? 'var(--bg-surface)' : 'transparent',
                  color: active ? 'var(--text-main)' : 'var(--text-muted)',
                  border: '1px solid',
                  borderColor: active
                    ? 'var(--border-strong)'
                    : 'transparent',
                  padding: '0.45rem 0.6rem',
                  fontSize: '0.85rem',
                  fontWeight: active ? 500 : 400,
                  whiteSpace: 'nowrap',
                  flexShrink: 0,
                  boxShadow: 'none',
                  transition: 'var(--transition-fast)',
                }}
              >
                <Icon
                  size={15}
                  strokeWidth={active ? 2 : 1.75}
                  color={active ? 'var(--accent-primary)' : 'currentColor'}
                />
                <span>{tab.label}</span>
                {tab.badge !== undefined && (
                  <span
                    style={{
                      background:
                        tab.id === 'approvals'
                          ? 'var(--accent-amber)'
                          : 'var(--accent-primary)',
                      color: '#000',
                      fontSize: '0.7rem',
                      fontWeight: 700,
                      padding: '0.05rem 0.4rem',
                      borderRadius: 'var(--radius-full)',
                      marginLeft: '0.25rem',
                    }}
                  >
                    {tab.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Right Tools: Role switcher & Health badge */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '1rem',
          }}
        >
          {/* Health indicator */}
          <div
            onClick={() => onTabChange('health')}
                        style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.4rem',
              fontSize: '0.7rem',
              color: 'var(--text-muted)',
              background: 'transparent',
              border: '1px solid var(--border-subtle)',
              padding: '0.2rem 0.55rem',
              borderRadius: 'var(--radius-full)',
              cursor: 'pointer',
              transition: 'var(--transition-fast)',
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.borderColor = 'var(--border-strong)';
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.borderColor = 'var(--border-subtle)';
            }}
            title={
              isHealthy
                ? 'All subsystems reporting healthy'
                : 'One or more subsystems are degraded'
            }
          >
            <span
              style={{
                width: 6,
                height: 6,
                borderRadius: '50%',
                background: isHealthy
                  ? 'var(--accent-emerald)'
                  : 'var(--accent-rose)',
                boxShadow: `0 0 0 2px ${
                  isHealthy
                    ? 'rgba(16, 185, 129, 0.18)'
                    : 'rgba(244, 63, 94, 0.18)'
                }`,
              }}
            />
            <span className="mono" style={{ letterSpacing: '0.02em' }}>
              {isHealthy ? 'ONLINE' : 'DEGRADED'}
            </span>
          </div>

          {/* Role selector */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <UserCheck size={16} color="var(--text-muted)" />
            <select
              value={currentRole}
              onChange={(e) => onRoleChange(e.target.value as UserRole)}
              className="select mono"
              style={{
                padding: '0.25rem 0.5rem',
                fontSize: '0.75rem',
                width: 'auto',
                fontWeight: 600,
                color: '#e2e8f0',
                border: '1px solid var(--border-subtle)',
                borderRadius: 'var(--radius-md)',
                background: 'var(--bg-surface)',
              }}
              title="Switch simulated operator role to test server-side authorization"
            >
              <option value="VIEWER">Role: VIEWER</option>
              <option value="OPERATOR">Role: OPERATOR</option>
              <option value="CLAIM_REVIEWER">Role: CLAIM_REVIEWER</option>
              <option value="SENIOR_REVIEWER">Role: SENIOR_REVIEWER</option>
              <option value="CLAIM_SUPERVISOR">Role: CLAIM_SUPERVISOR</option>
              <option value="ADMIN">Role: ADMIN</option>
            </select>
          </div>
        </div>
      </div>
    </header>
  );
};