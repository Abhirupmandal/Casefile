import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { Navbar } from '../components/Navbar';
import { UserRole } from '../types/api';

const renderNavbar = (overrides: {
  currentTab?: string;
  pendingApprovalsCount?: number;
  isHealthy?: boolean;
} = {}) => {
  const onTabChange = vi.fn();
  const onRoleChange = vi.fn();
  const props = {
    currentTab: overrides.currentTab ?? 'dashboard',
    onTabChange,
    currentRole: 'OPERATOR' as const,
    onRoleChange,
    pendingApprovalsCount: overrides.pendingApprovalsCount ?? 0,
    isHealthy: overrides.isHealthy ?? true,
  } as unknown as React.ComponentProps<typeof Navbar>;
  const utils = render(<Navbar {...props} />);
  return { ...utils, onTabChange, onRoleChange };
};

describe('Navbar', () => {
  it('exposes every console tab and reports the active one', () => {
    const { onTabChange } = renderNavbar();

    for (const label of [
      'Overview',
      'Workflows',
      'Approvals',
      'Replay Simulator',
      'Evaluations',
      'System Health',
    ]) {
      expect(screen.getByRole('button', { name: new RegExp(label) })).toBeInTheDocument();
    }

    fireEvent.click(screen.getByRole('button', { name: /System Health/ }));
    expect(onTabChange).toHaveBeenCalledWith('health');
  });

  it('badges the approvals tab only when something is actually pending', () => {
    const withPending = renderNavbar({ pendingApprovalsCount: 4 });
    expect(screen.getByRole('button', { name: /Approvals 4/ })).toBeInTheDocument();

    withPending.unmount();
    renderNavbar({ pendingApprovalsCount: 0 });
    expect(screen.getByRole('button', { name: /Approvals/ }).textContent).toBe('Approvals');
  });

  it('shows ONLINE or DEGRADED and routes the health chip to the probes', () => {
    const healthy = renderNavbar({ isHealthy: true });
    expect(screen.getByText('ONLINE')).toBeInTheDocument();
    fireEvent.click(screen.getByText('ONLINE'));
    expect(healthy.onTabChange).toHaveBeenCalledWith('health');

    healthy.unmount();
    renderNavbar({ isHealthy: false });
    expect(screen.getByText('DEGRADED')).toBeInTheDocument();
  });

  it('hands the selected role to the caller so the API client can be re-keyed', () => {
    const { onRoleChange } = renderNavbar();

    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'ADMIN' as UserRole } });

    expect(onRoleChange).toHaveBeenCalledWith('ADMIN');
  });
});
