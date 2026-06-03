import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  BACKEND_GATE_NAME_MAP,
  transformStatusResponse,
} from '../adapters/api/response-mapper.js';

describe('transformStatusResponse', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('maps Setup phase correctly and generates next action for incomplete setup step', () => {
    const result = transformStatusResponse({
      ApplicationIdentifier: 'app-1',
      AppId: '00000000-0000-0000-0000-000000000001',
      AppName: 'Demo App',
      RuntimeModel: 'B2',
      Setup: {
        IsReady: false,
        Steps: {
          BasicInfo: { Status: 'Complete', Missing: [] },
          TeamAndService: { Status: 'Incomplete', Missing: ['ServiceTreeId', 'IcmTeam'] },
        },
      },
    });

    expect(result.phase).toBe('Setup');
    expect(result.setup.isReady).toBe(false);
    expect(result.setup.steps).toEqual([
      { key: 'BasicInfo', status: 'Complete', missing: [] },
      { key: 'TeamAndService', status: 'Incomplete', missing: ['ServiceTreeId', 'IcmTeam'] },
    ]);
    expect(result.nextAction).toEqual({
      type: 'configure',
      target: 'TeamAndService',
      description: 'Complete TeamAndService setup',
    });
  });

  it('maps Reviews phase and generates next action for incomplete gate in active ring', () => {
    const result = transformStatusResponse({
      ApplicationIdentifier: 'app-2',
      AppId: '00000000-0000-0000-0000-000000000002',
      AppName: 'Review App',
      RuntimeModel: 'B2',
      Setup: { IsReady: true, Steps: {} },
      CurrentRing: 'SDFV2',
      Rings: [
        {
          Ring: 'SDFV2',
          Status: 'InReview',
          Gates: {
            Design: 'Complete',
            SecurityReview: 'Pending',
            Network: 'NotStarted',
          },
          Publish: 'NotStarted',
          BlockedBy: [],
        },
      ],
    });

    expect(result.phase).toBe('Reviews');
    expect(result.rings).toEqual([
      {
        name: 'SDFV2',
        status: 'InReview',
        gates: [
          { name: 'DesignReview', status: 'Completed' },
          { name: 'SecurityReview', status: 'Pending' },
          { name: 'NetworkReview', status: 'NotStarted' },
        ],
        publish: { taskName: 'Publish_SDFV2', status: 'NotStarted' },
        blockedBy: [],
      },
    ]);
    expect(result.nextAction).toEqual({
      type: 'gate',
      target: 'SecurityReview',
      ring: 'SDFV2',
      description: 'Submit SecurityReview for SDFV2',
    });
  });

  it('maps Completed phase and returns null nextAction when completed', () => {
    const result = transformStatusResponse({
      ApplicationIdentifier: 'app-3',
      AppId: '00000000-0000-0000-0000-000000000003',
      AppName: 'Done App',
      RuntimeModel: 'B2',
      Setup: { IsReady: true, Steps: {} },
      Rings: [
        {
          Ring: 'SDFV2',
          Status: 'Published',
          Gates: { DesignReview: 'Complete' },
          Publish: 'Completed',
          BlockedBy: [],
        },
        {
          Ring: 'MSIT',
          Status: 'Published',
          Gates: { DesignReview: 'Complete' },
          Publish: 'Completed',
          BlockedBy: [],
        },
      ],
    });

    expect(result.phase).toBe('Completed');
    expect(result.rings.every(ring => ring.status === 'Published')).toBe(true);
    expect(result.nextAction).toBeNull();
  });

  it('handles empty and missing fields gracefully', () => {
    const result = transformStatusResponse({});

    expect(result).toEqual({
      entityType: 'app',
      entityId: '',
      appId: '',
      entityName: '',
      model: 'B2',
      setup: {
        isReady: false,
        steps: [],
      },
      rings: [],
      currentRing: null,
      phase: 'Setup',
      overallProgress: '0/0 rings published',
      nextAction: null,
    });
  });
});

describe('BACKEND_GATE_NAME_MAP', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("maps 'Design' to 'DesignReview'", () => {
    expect(BACKEND_GATE_NAME_MAP.Design).toBe('DesignReview');
  });

  it("maps 'Network' to 'NetworkReview'", () => {
    expect(BACKEND_GATE_NAME_MAP.Network).toBe('NetworkReview');
  });

  it('passes through already-correct gate names', () => {
    expect(BACKEND_GATE_NAME_MAP.DesignReview).toBe('DesignReview');
    expect(BACKEND_GATE_NAME_MAP.NetworkReview).toBe('NetworkReview');
  });
});
