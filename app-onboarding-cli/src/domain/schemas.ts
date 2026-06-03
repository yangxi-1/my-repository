/**
 * Zod schemas for runtime validation at system boundaries.
 *
 * Used to validate:
 * - API responses (never trust the wire)
 * - User input / CLI flags
 * - Configuration values
 */

import { z } from 'zod';

// ───── Enums & primitives ─────

export const EntityTypeSchema = z.enum(['app', 'agent']);
export const AppModelSchema = z.enum(['B2', 'D']);
export const PhaseSchema = z.enum(['Setup', 'Reviews', 'Publish', 'Completed']);
export const OutputFormatSchema = z.enum(['text', 'json', 'table']);

export const SetupStepNameSchema = z.enum([
  'BasicInfo', 'TeamAndService', 'RuntimeModel', 'CodeRepo', 'Document',
]);

export const GateNameSchema = z.enum([
  'DesignReview', 'SecurityReview', 'PrivacyReview',
  'ComplianceReview', 'PerfScale', 'NetworkReview',
]);

export const RingNameSchema = z.enum([
  'SDFV2', 'MSIT', 'WW',
  'GCCModerate', 'GCCHigh', 'DOD',
  'Gallatin', 'BleuSC11', 'DelosSC12',
  'AG08', 'AG09',
  'Azure',
]);

export const RingStatusSchema = z.enum(['Published', 'InReview', 'ReviewComplete', 'Locked']);
export const GateStatusSchema = z.enum(['Completed', 'Pending', 'NotStarted', 'InProgress']);
export const SetupStepStatusSchema = z.enum(['Complete', 'Incomplete']);

// ───── Domain entities ─────

export const SetupStepSchema = z.object({
  key: SetupStepNameSchema,
  status: SetupStepStatusSchema,
  missing: z.array(z.string()),
});

export const SetupStatusSchema = z.object({
  isReady: z.boolean(),
  steps: z.array(SetupStepSchema),
});

export const GateSchema = z.object({
  name: GateNameSchema,
  status: GateStatusSchema,
  url: z.string().optional(),
  message: z.string().optional(),
});

export const RingPublishStatusSchema = z.object({
  taskName: z.string(),
  status: z.enum(['NotStarted', 'InProgress', 'Completed']),
});

export const RingBlockerSchema = z.object({
  name: z.string(),
  reason: z.string(),
});

export const RingSchema = z.object({
  name: RingNameSchema,
  status: RingStatusSchema,
  gates: z.array(GateSchema),
  publish: RingPublishStatusSchema,
  blockedBy: z.array(RingBlockerSchema),
});

export const NextActionSchema = z.object({
  type: z.string(),
  target: z.string(),
  ring: z.string().optional(),
  description: z.string(),
});

export const OnboardingStatusResponseSchema = z.object({
  entityType: EntityTypeSchema,
  entityId: z.string(),
  appId: z.string(),
  entityName: z.string(),
  model: AppModelSchema,
  setup: SetupStatusSchema,
  rings: z.array(RingSchema),
  currentRing: z.string().nullable(),
  phase: PhaseSchema,
  overallProgress: z.string(),
  nextAction: NextActionSchema.nullable(),
});

// ───── API request schemas ─────

export const CreateAppRequestSchema = z.object({
  name: z.string().min(1, 'App name is required').max(128, 'App name too long'),
  model: AppModelSchema,
  description: z.string().min(1, 'Description is required'),
});

export const CreateAppResponseSchema = z.object({
  identifier: z.string().min(1),
  appId: z.string(),
  name: z.string(),
  model: AppModelSchema,
});

export const ConfigureBasicInfoRequestSchema = z.object({
  description: z.string().min(1, 'Description is required'),
});

export const ConfigureTeamServiceRequestSchema = z.object({
  serviceTreeId: z.string().min(1, 'ServiceTree ID is required'),
  icmTeam: z.string().min(1, 'ICM team is required'),
});

export const ConfigureRuntimeRequestSchema = z.object({
  model: AppModelSchema,
});

export const ConfigureRepoRequestSchema = z.object({
  org: z.string().min(1, 'Organization is required'),
  project: z.string().min(1, 'Project is required'),
  repo: z.string().min(1, 'Repository is required'),
});

export const ConfigureVirtualAccountRequestSchema = z.object({
  virtualAccountName: z.string().min(1, 'Virtual account name is required'),
});

export const UploadDocResponseSchema = z.object({
  success: z.boolean(),
  fileName: z.string(),
  fileSize: z.string(),
  title: z.string(),
});

// ───── Gate & Publish schemas ─────

export const GateSubmitRequestSchema = z.object({
  ring: RingNameSchema.optional(),
  gate: GateNameSchema,
  description: z.string().optional(),
  url: z.string().optional(),
  virtualDirectory: z.string().optional(),
  isAccessInternet: z.boolean().optional(),
  isAccessAzure: z.boolean().optional(),
  isAccessedFromExternal: z.boolean().optional(),
});

export const PerfScaleRequestSchema = z.object({
  ring: RingNameSchema.optional(),
  estimatedRps: z.number().positive('RPS must be positive'),
  estimatedStorageGb: z.number().nonnegative('Storage must be non-negative'),
});

// ───── Config schemas ─────

export const EnvironmentSchema = z.enum(['local', 'ppe', 'prod']);

export const CliConfigSchema = z.object({
  apiUrl: z.string().url().optional(),
  env: EnvironmentSchema.optional(),
  tenantId: z.string().optional(),
  clientId: z.string().optional(),
  apiScope: z.string().optional(),
  authFlow: z.enum(['az-cli', 'device-code', 'browser']).optional(),
});

// ───── Validation helpers ─────

/**
 * Validate data against a Zod schema.
 * Returns the parsed (type-safe) value or throws a descriptive error.
 */
export function validate<T>(schema: z.ZodType<T>, data: unknown, context?: string): T {
  const result = schema.safeParse(data);
  if (result.success) return result.data;

  const issues = result.error.issues.map(i => `  • ${i.path.join('.')}: ${i.message}`).join('\n');
  const prefix = context ? `Validation failed (${context})` : 'Validation failed';
  throw new Error(`${prefix}:\n${issues}`);
}

/**
 * Validate and return result without throwing.
 */
export function safeValidate<T>(schema: z.ZodType<T>, data: unknown): { success: true; data: T } | { success: false; error: string } {
  const result = schema.safeParse(data);
  if (result.success) return { success: true, data: result.data };
  const issues = result.error.issues.map(i => `${i.path.join('.')}: ${i.message}`).join('; ');
  return { success: false, error: issues };
}
