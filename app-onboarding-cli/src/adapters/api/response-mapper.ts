import type {
  Gate,
  GateName,
  GateStatus,
  OnboardingStatusResponse,
  Phase,
  Ring,
  RingName,
  RingStatus,
  SetupStep,
} from '../../domain/types.js';

export const BACKEND_GATE_NAME_MAP: Record<string, GateName> = {
  Design: 'DesignReview',
  DesignReview: 'DesignReview',
  SecurityReview: 'SecurityReview',
  PrivacyReview: 'PrivacyReview',
  ComplianceReview: 'ComplianceReview',
  PerfScale: 'PerfScale',
  Network: 'NetworkReview',
  NetworkReview: 'NetworkReview',
};

/**
 * Transform PascalCase backend response → camelCase CLI OnboardingStatusResponse.
 */
export function transformStatusResponse(raw: any): OnboardingStatusResponse {
  const setupStepsObj = raw.Setup?.Steps || {};
  const steps: SetupStep[] = Object.entries(setupStepsObj).map(([key, val]: [string, any]) => ({
    key: key as any,
    status: val.Status || 'Incomplete',
    missing: val.Missing || [],
  }));

  const setupReady = raw.Setup?.IsReady ?? false;
  const ringsPublished = (raw.Rings || []).filter((r: any) => r.Status === 'Published').length;
  const totalRings = (raw.Rings || []).length;
  let phase: Phase = 'Setup';
  if (setupReady && ringsPublished >= totalRings && totalRings > 0) phase = 'Completed';
  else if (setupReady && ringsPublished > 0) phase = 'Publish';
  else if (setupReady) phase = 'Reviews';

  const rings: Ring[] = (raw.Rings || []).map((r: any) => {
    const gatesObj = r.Gates || {};
    const gates: Gate[] = Object.entries(gatesObj).map(([name, status]: [string, any]) => ({
      name: BACKEND_GATE_NAME_MAP[name] || name as GateName,
      status: (status === 'Complete' ? 'Completed' : status) as GateStatus,
    }));

    const statusMap: Record<string, RingStatus> = {
      Published: 'Published',
      InReview: 'InReview',
      ReviewComplete: 'ReviewComplete',
      Locked: 'Locked',
    };

    return {
      name: r.Ring as RingName,
      status: statusMap[r.Status] || 'Locked' as RingStatus,
      gates,
      publish: { taskName: `Publish_${r.Ring}`, status: r.Publish || 'NotStarted' },
      blockedBy: (r.BlockedBy || []).map((b: any) => ({ name: b.Name, reason: b.Reason })),
    };
  });

  let nextAction = null;
  if (!setupReady) {
    const incomplete = steps.find(s => s.status === 'Incomplete');
    if (incomplete) {
      nextAction = {
        type: 'configure',
        target: incomplete.key,
        description: `Complete ${incomplete.key} setup`,
      };
    }
  } else {
    const activeRing = rings.find(r => r.status === 'InReview');
    if (activeRing) {
      const incompleteGate = activeRing.gates.find(g => g.status !== 'Completed');
      if (incompleteGate) {
        nextAction = {
          type: 'gate',
          target: incompleteGate.name,
          ring: activeRing.name,
          description: `Submit ${incompleteGate.name} for ${activeRing.name}`,
        };
      }
    }
  }

  return {
    entityType: 'app',
    entityId: raw.ApplicationIdentifier || '',
    appId: raw.AppId || '',
    entityName: raw.AppName || '',
    model: raw.RuntimeModel || 'B2',
    setup: {
      isReady: setupReady,
      steps,
    },
    rings,
    currentRing: raw.CurrentRing || null,
    phase,
    overallProgress: raw.OverallProgress || `${ringsPublished}/${totalRings} rings published`,
    nextAction,
  };
}

export type GateRoute = 'DesignReview' | 'TrustReview' | 'NetworkReview';

export const GATE_ROUTE_MAP: Record<GateName, GateRoute> = {
  DesignReview: 'DesignReview',
  SecurityReview: 'TrustReview',
  PrivacyReview: 'TrustReview',
  ComplianceReview: 'TrustReview',
  PerfScale: 'DesignReview',
  NetworkReview: 'NetworkReview',
};
