// ===== Entity & App Models =====
export type EntityType = 'app' | 'agent';
export type AppModel = 'B2' | 'D';

export type Phase = 'Setup' | 'Reviews' | 'Publish' | 'Completed';

export type SetupStepName = 'BasicInfo' | 'TeamAndService' | 'RuntimeModel' | 'CodeRepo' | 'Document';

export type GateName =
  | 'DesignReview'
  | 'SecurityReview'
  | 'PrivacyReview'
  | 'ComplianceReview'
  | 'PerfScale'
  | 'NetworkReview';

export type RingName =
  | 'SDFV2' | 'MSIT' | 'WW'
  | 'GCCModerate' | 'GCCHigh' | 'DOD'
  | 'Gallatin' | 'BleuSC11' | 'DelosSC12'
  | 'AG08' | 'AG09'
  | 'Azure'; // Model D single ring

export type RingStatus = 'Published' | 'InReview' | 'ReviewComplete' | 'Locked';
export type GateStatus = 'Completed' | 'Pending' | 'NotStarted' | 'InProgress';
export type SetupStepStatus = 'Complete' | 'Incomplete';

// ===== Unified Engine Response Types =====

export interface SetupStep {
  key: SetupStepName;
  status: SetupStepStatus;
  missing: string[];
}

export interface SetupStatus {
  isReady: boolean;
  steps: SetupStep[];
}

export interface Gate {
  name: GateName;
  status: GateStatus;
  url?: string;
  message?: string;
}

export interface RingPublishStatus {
  taskName: string;
  status: 'NotStarted' | 'InProgress' | 'Completed';
}

export interface RingBlocker {
  name: string;
  reason: string;
}

export interface Ring {
  name: RingName;
  status: RingStatus;
  gates: Gate[];
  publish: RingPublishStatus;
  blockedBy: RingBlocker[];
}

export interface NextAction {
  type: string;
  target: string;
  ring?: string;
  description: string;
}

export interface OnboardingStatusResponse {
  entityType: EntityType;
  entityId: string;       // Metagraph Identifier (internal node GUID)
  appId: string;          // Application App ID (user-facing, used for virtual account etc.)
  entityName: string;
  model: AppModel;
  setup: SetupStatus;
  rings: Ring[];
  currentRing: string | null;
  phase: Phase;
  overallProgress: string;
  nextAction: NextAction | null;
}

export interface AppSummary {
  identifier: string;
  name: string;
  model: AppModel;
  phase: Phase;
  progress: string;
}

// ===== API Request Types =====

export interface CreateAppRequest {
  name: string;
  model: AppModel;
  description: string;
}

export interface CreateAppResponse {
  identifier: string;     // Metagraph Identifier (internal node GUID)
  appId: string;          // Application App ID (user-facing)
  name: string;
  model: AppModel;
}

export interface ConfigureBasicInfoRequest {
  description: string;
}

export interface ConfigureTeamServiceRequest {
  serviceTreeId: string;
  icmTeam: string;
}

export interface ConfigureRuntimeRequest {
  model: AppModel;
}

export interface ConfigureRepoRequest {
  org: string;
  project: string;
  repo: string;
}

export interface ConfigureVirtualAccountRequest {
  virtualAccountName: string;
}

export interface UploadDocRequest {
  filePath: string;
  title?: string;
}

export interface UploadDocResponse {
  success: boolean;
  fileName: string;
  fileSize: string;
  title: string;
}

// ===== Error Types =====

export interface ApiError {
  code: string;
  message: string;
}

// ===== Output Format =====
export type OutputFormat = 'text' | 'json' | 'table';

export interface GlobalOptions {
  format: OutputFormat;
  nonInteractive: boolean;
  verbose: boolean;
}
