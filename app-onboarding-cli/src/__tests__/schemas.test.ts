import { describe, it, expect } from 'vitest';
import {
  CreateAppRequestSchema,
  CreateAppResponseSchema,
  OnboardingStatusResponseSchema,
  ConfigureTeamServiceRequestSchema,
  PerfScaleRequestSchema,
  CliConfigSchema,
  AppModelSchema,
  GateNameSchema,
  validate,
  safeValidate,
} from '../domain/schemas.js';

describe('AppModelSchema', () => {
  it('accepts valid models', () => {
    expect(AppModelSchema.parse('B2')).toBe('B2');
    expect(AppModelSchema.parse('D')).toBe('D');
  });

  it('rejects invalid model', () => {
    expect(() => AppModelSchema.parse('X')).toThrow();
  });
});

describe('GateNameSchema', () => {
  it('accepts valid gates', () => {
    expect(GateNameSchema.parse('DesignReview')).toBe('DesignReview');
    expect(GateNameSchema.parse('PerfScale')).toBe('PerfScale');
  });
});

describe('CreateAppRequestSchema', () => {
  it('validates a complete request', () => {
    const data = { name: 'MyApp', model: 'B2', description: 'Test app' };
    expect(CreateAppRequestSchema.parse(data)).toEqual(data);
  });

  it('rejects empty name', () => {
    expect(() => CreateAppRequestSchema.parse({ name: '', model: 'B2', description: 'x' })).toThrow();
  });

  it('rejects invalid model', () => {
    expect(() => CreateAppRequestSchema.parse({ name: 'App', model: 'Z', description: 'x' })).toThrow();
  });

  it('rejects missing description', () => {
    expect(() => CreateAppRequestSchema.parse({ name: 'App', model: 'B2' })).toThrow();
  });
});

describe('CreateAppResponseSchema', () => {
  it('validates a response', () => {
    const data = { identifier: 'abc-123', appId: 'APP001', name: 'MyApp', model: 'D' };
    expect(CreateAppResponseSchema.parse(data)).toEqual(data);
  });
});

describe('ConfigureTeamServiceRequestSchema', () => {
  it('validates', () => {
    const data = { serviceTreeId: 'svc-1', icmTeam: 'team-a' };
    expect(ConfigureTeamServiceRequestSchema.parse(data)).toEqual(data);
  });

  it('rejects empty serviceTreeId', () => {
    expect(() => ConfigureTeamServiceRequestSchema.parse({ serviceTreeId: '', icmTeam: 'x' })).toThrow();
  });
});

describe('PerfScaleRequestSchema', () => {
  it('validates', () => {
    const data = { estimatedRps: 100, estimatedStorageGb: 50 };
    expect(PerfScaleRequestSchema.parse(data)).toEqual(data);
  });

  it('rejects negative RPS', () => {
    expect(() => PerfScaleRequestSchema.parse({ estimatedRps: -1, estimatedStorageGb: 0 })).toThrow();
  });
});

describe('CliConfigSchema', () => {
  it('validates partial config', () => {
    const data = { env: 'ppe', authFlow: 'az-cli' };
    expect(CliConfigSchema.parse(data)).toEqual(data);
  });

  it('rejects invalid env', () => {
    expect(() => CliConfigSchema.parse({ env: 'staging' })).toThrow();
  });

  it('accepts empty object', () => {
    expect(CliConfigSchema.parse({})).toEqual({});
  });
});

describe('validate helper', () => {
  it('returns parsed data on success', () => {
    const result = validate(AppModelSchema, 'B2');
    expect(result).toBe('B2');
  });

  it('throws descriptive error on failure', () => {
    expect(() => validate(AppModelSchema, 'X', 'model')).toThrow('Validation failed (model)');
  });
});

describe('safeValidate helper', () => {
  it('returns success result', () => {
    const result = safeValidate(AppModelSchema, 'D');
    expect(result.success).toBe(true);
    if (result.success) expect(result.data).toBe('D');
  });

  it('returns error result', () => {
    const result = safeValidate(AppModelSchema, 'invalid');
    expect(result.success).toBe(false);
    if (!result.success) expect(result.error).toBeTruthy();
  });
});

describe('OnboardingStatusResponseSchema', () => {
  it('validates a full status response', () => {
    const data = {
      entityType: 'app',
      entityId: 'abc-123',
      appId: 'APP001',
      entityName: 'TestApp',
      model: 'B2',
      setup: {
        isReady: true,
        steps: [
          { key: 'BasicInfo', status: 'Complete', missing: [] },
        ],
      },
      rings: [
        {
          name: 'SDFV2',
          status: 'InReview',
          gates: [{ name: 'DesignReview', status: 'Completed' }],
          publish: { taskName: 'Publish_SDFV2', status: 'NotStarted' },
          blockedBy: [],
        },
      ],
      currentRing: 'SDFV2',
      phase: 'Reviews',
      overallProgress: '0/11 rings published',
      nextAction: { type: 'gate', target: 'SecurityReview', ring: 'SDFV2', description: 'Submit SecurityReview' },
    };
    expect(() => OnboardingStatusResponseSchema.parse(data)).not.toThrow();
  });
});
