import type { IApiClient, GateSubmitRequest, GateSubmitResult, GateSubmitBatchRequest, PerfScaleRequest, PerfScaleResponse, PublishRequest, PublishResponse, GateApproveRequest, GateApproveResult } from '../../ports/api-client.js';
import type {
  CreateAppRequest,
  CreateAppResponse,
  ConfigureBasicInfoRequest,
  ConfigureTeamServiceRequest,
  ConfigureRuntimeRequest,
  ConfigureRepoRequest,
  ConfigureVirtualAccountRequest,
  UploadDocRequest,
  UploadDocResponse,
  OnboardingStatusResponse,
  AppModel,
  SetupStep,
  Ring,
  Gate,
  GateName,
  RingName,
  Phase,
  GateStatus,
  NextAction,
  RingBlocker,
  RingPublishStatus,
} from '../../domain/types.js';
import { randomUUID } from 'node:crypto';
import { basename } from 'node:path';
import { statSync } from 'node:fs';

interface MockGateState {
  status: GateStatus;
  url?: string;
}

interface MockRingState {
  name: RingName;
  gates: Map<GateName, MockGateState>;
  published: boolean;
  perfScaleStatus: 'none' | 'pending' | 'approved';
  perfScaleUrl?: string;
}

interface MockApp {
  identifier: string;
  appId: string;
  name: string;
  model: AppModel;
  description: string;
  serviceTreeId?: string;
  icmTeam?: string;
  runtimeConfigured: boolean;
  repoOrg?: string;
  repoProject?: string;
  repoName?: string;
  documentUploaded: boolean;
  documentTitle?: string;
  ringStates: MockRingState[];
}

const B2_RINGS: RingName[] = ['SDFV2', 'MSIT', 'WW', 'GCCModerate', 'GCCHigh', 'DOD', 'Gallatin', 'BleuSC11', 'DelosSC12', 'AG08', 'AG09'];
const B2_GATES: GateName[] = ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'];
const D_GATES: GateName[] = ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale'];

const MOCK_SERVICE_TREE_RESULTS: Array<{ id: string; name: string }> = [
  { id: '11111111-1111-1111-1111-111111111111', name: 'DevX Platform' },
  { id: '22222222-2222-2222-2222-222222222222', name: 'Substrate Notifications' },
  { id: '33333333-3333-3333-3333-333333333333', name: 'Teams Collaboration' },
];

const MOCK_ICM_TEAMS_BY_SERVICE: Record<string, Array<{ teamName: string; tenantName: string; teamId: string }>> = {
  '11111111-1111-1111-1111-111111111111': [
    { teamName: 'DevX Platform Oncall', tenantName: 'M365 Core', teamId: 'team-001' },
    { teamName: 'DevX CLI Oncall', tenantName: 'M365 Core', teamId: 'team-002' },
  ],
  '22222222-2222-2222-2222-222222222222': [
    { teamName: 'Notifications Primary', tenantName: 'Substrate', teamId: 'team-003' },
  ],
  '33333333-3333-3333-3333-333333333333': [
    { teamName: 'Teams Collaboration Oncall', tenantName: 'Teams', teamId: 'team-004' },
  ],
};

const MOCK_ADO_LOOKUP: Record<string, Record<string, string[]>> = {
  msft: {
    devx: ['app-onboarding-cli', 'platform-tools'],
    substrate: ['service-mapper', 'review-automation'],
  },
  office: {
    core: ['tenant-portal'],
  },
};

// In-memory store
const apps: Map<string, MockApp> = new Map();

export class MockApiClient implements IApiClient {

  async createApp(req: CreateAppRequest): Promise<CreateAppResponse> {
    const identifier = randomUUID().slice(0, 8) + '-' + randomUUID().slice(0, 4) + '-' + randomUUID().slice(0, 4) + '-' + randomUUID().slice(0, 4) + '-' + randomUUID().slice(0, 12);
    const appId = randomUUID();
    const app: MockApp = {
      identifier,
      appId,
      name: req.name,
      model: req.model,
      description: req.description,
      runtimeConfigured: false,
      documentUploaded: false,
      ringStates: [],
    };
    apps.set(identifier, app);
    return { identifier, appId, name: req.name, model: req.model };
  }

  async getStatus(id: string): Promise<OnboardingStatusResponse> {
    const app = this.findApp(id);
    const setupSteps = this.getSetupSteps(app);
    const allSetupDone = setupSteps.every(s => s.status === 'Complete');
    const rings = this.getRings(app, allSetupDone);
    const allRingsPublished = rings.length > 0 && rings.every(r => r.status === 'Published');
    const currentRing = rings.find(r => r.status !== 'Locked' && r.status !== 'Published');
    const hasReviewComplete = currentRing?.status === 'ReviewComplete';
    const phase: Phase = !allSetupDone ? 'Setup'
      : allRingsPublished ? 'Completed'
      : hasReviewComplete ? 'Publish'
      : 'Reviews';
    const currentRingName = currentRing?.name ?? null;
    const nextAction = this.computeNextAction(app, phase, setupSteps, currentRingName);
    const overallProgress = this.computeOverallProgress(phase, setupSteps, rings);

    return {
      entityType: 'app',
      entityId: app.identifier,
      appId: app.appId,
      entityName: app.name,
      model: app.model,
      setup: {
        isReady: allSetupDone,
        steps: setupSteps,
      },
      rings,
      currentRing: currentRingName,
      phase,
      overallProgress,
      nextAction,
    };
  }

  async configureBasicInfo(id: string, req: ConfigureBasicInfoRequest): Promise<void> {
    const app = this.findApp(id);
    app.description = req.description;
  }

  async configureTeamService(id: string, req: ConfigureTeamServiceRequest): Promise<void> {
    const app = this.findApp(id);
    app.serviceTreeId = req.serviceTreeId;
    app.icmTeam = req.icmTeam;
  }

  async configureRuntime(id: string, req: ConfigureRuntimeRequest): Promise<void> {
    const app = this.findApp(id);
    app.model = req.model;
    app.runtimeConfigured = true;
  }

  async configureRepo(id: string, req: ConfigureRepoRequest): Promise<void> {
    const app = this.findApp(id);
    app.repoOrg = req.org;
    app.repoProject = req.project;
    app.repoName = req.repo;
  }

  async configureVirtualAccount(id: string, req: ConfigureVirtualAccountRequest): Promise<void> {
    const app = this.findApp(id);
    (app as any).virtualAccountName = req.virtualAccountName;
  }

  async uploadDoc(id: string, req: UploadDocRequest): Promise<UploadDocResponse> {
    const app = this.findApp(id);
    const fileName = basename(req.filePath);
    let fileSize = '0 B';
    try {
      const stats = statSync(req.filePath);
      const mb = stats.size / (1024 * 1024);
      fileSize = mb >= 1 ? `${mb.toFixed(1)} MB` : `${(stats.size / 1024).toFixed(1)} KB`;
    } catch {
      fileSize = '1.0 MB'; // mock size if file doesn't exist
    }
    app.documentUploaded = true;
    app.documentTitle = req.title || fileName;
    return { success: true, fileName, fileSize, title: app.documentTitle };
  }

  async searchServiceTree(query: string): Promise<Array<{ id: string; name: string }>> {
    const normalizedQuery = query.trim().toLowerCase();
    if (!normalizedQuery) return [];
    return MOCK_SERVICE_TREE_RESULTS.filter(service =>
      service.name.toLowerCase().includes(normalizedQuery) || service.id.toLowerCase().includes(normalizedQuery)
    );
  }

  async searchIcmTeams(serviceTreeId: string): Promise<Array<{ teamName: string; tenantName: string; teamId: string }>> {
    return MOCK_ICM_TEAMS_BY_SERVICE[serviceTreeId] || [];
  }

  async getAdoOrganizations(): Promise<string[]> {
    return Object.keys(MOCK_ADO_LOOKUP);
  }

  async getAdoProjects(org: string): Promise<string[]> {
    return Object.keys(MOCK_ADO_LOOKUP[org] || {});
  }

  async getAdoRepositories(org: string, project: string): Promise<string[]> {
    return MOCK_ADO_LOOKUP[org]?.[project] || [];
  }


  // ===== Gate & Publish Methods =====

  async submitGate(id: string, req: GateSubmitRequest): Promise<GateSubmitResult> {
    const app = this.findApp(id);
    this.ensureRingStates(app);

    const ringState = this.findRingState(app, req.ring);
    if (!ringState) {
      return { gate: req.gate, success: false, error: `RING_LOCKED: Ring '${req.ring || 'Azure'}' not found or locked` };
    }

    const gateState = ringState.gates.get(req.gate);
    if (!gateState) {
      return { gate: req.gate, success: false, error: `GATE_NOT_AVAILABLE: Gate '${req.gate}' is not available for this ring` };
    }

    if (req.gate === 'PerfScale') {
      return { gate: req.gate, success: false, error: 'Use "devx app gate perf-scale" for PerfScale submissions' };
    }

    gateState.status = 'Completed';
    gateState.url = req.url;
    return { gate: req.gate, success: true };
  }

  async submitGateBatch(id: string, req: GateSubmitBatchRequest): Promise<GateSubmitResult[]> {
    const results: GateSubmitResult[] = [];
    for (const g of req.gates) {
      const result = await this.submitGate(id, { ring: req.ring, gate: g.gate, url: g.url });
      results.push(result);
    }
    return results;
  }

  async submitPerfScale(id: string, req: PerfScaleRequest): Promise<PerfScaleResponse> {
    const app = this.findApp(id);
    this.ensureRingStates(app);

    const ringState = this.findRingState(app, req.ring);
    if (!ringState) {
      throw { code: 'RING_LOCKED', message: `Ring '${req.ring || 'Azure'}' not found or locked` };
    }

    ringState.perfScaleStatus = 'pending';
    ringState.perfScaleUrl = `https://perfscale.microsoft.com/requests/${randomUUID().slice(0, 8)}`;

    return { success: true, requestUrl: ringState.perfScaleUrl, status: 'Pending' };
  }

  async getPerfScaleStatus(id: string, ring?: RingName): Promise<PerfScaleResponse> {
    const app = this.findApp(id);
    this.ensureRingStates(app);

    const ringState = this.findRingState(app, ring);
    if (!ringState || ringState.perfScaleStatus === 'none') {
      throw { code: 'NOT_FOUND', message: 'No PerfScale request found' };
    }

    // Simulate approval after first poll
    if (ringState.perfScaleStatus === 'pending') {
      ringState.perfScaleStatus = 'approved';
      const gateState = ringState.gates.get('PerfScale');
      if (gateState) gateState.status = 'Completed';
    }

    return {
      success: true,
      requestUrl: ringState.perfScaleUrl!,
      status: ringState.perfScaleStatus === 'approved' ? 'Approved' : 'Pending',
    };
  }

  async publish(id: string, req: PublishRequest): Promise<PublishResponse> {
    const app = this.findApp(id);
    this.ensureRingStates(app);

    const ringState = this.findRingState(app, req.ring);
    if (!ringState) {
      throw { code: 'RING_LOCKED', message: `Ring '${req.ring || 'Azure'}' is locked or not found` };
    }

    // Check all gates complete
    for (const [gateName, gate] of ringState.gates) {
      if (gate.status !== 'Completed') {
        throw { code: 'SETUP_INCOMPLETE', message: `Gate '${gateName}' is not completed. Complete all gates before publishing.` };
      }
    }

    ringState.published = true;
    return { success: true, ring: ringState.name, message: `${ringState.name} published successfully` };
  }

  // ===== Gate Approval =====

  async approveGate(req: GateApproveRequest): Promise<GateApproveResult> {
    return { success: true, action: 'approve' };
  }

  async rejectGate(req: GateApproveRequest): Promise<GateApproveResult> {
    return { success: true, action: 'reject' };
  }

  // ===== Private helpers =====

  private findApp(id: string): MockApp {
    // Support lookup by identifier (prefix match) or appId
    for (const [key, app] of apps) {
      if (key === id || key.startsWith(id) || app.appId === id) return app;
    }
    throw { code: 'NOT_FOUND', message: `Application '${id}' not found` };
  }

  /** Initialize ring states lazily when app enters Reviews phase */
  private ensureRingStates(app: MockApp): void {
    if (app.ringStates.length > 0) return;

    const gateNames = app.model === 'D' ? D_GATES : B2_GATES;
    const ringNames: RingName[] = app.model === 'D' ? ['Azure'] : B2_RINGS;

    app.ringStates = ringNames.map(name => ({
      name,
      gates: new Map(gateNames.map(g => [g, { status: 'NotStarted' as GateStatus }])),
      published: false,
      perfScaleStatus: 'none',
    }));
  }

  private findRingState(app: MockApp, ring?: RingName): MockRingState | null {
    if (app.model === 'D') {
      return app.ringStates[0] || null;
    }
    if (!ring) return null;

    // For B2, check ring is not locked (previous ring must be published)
    const idx = app.ringStates.findIndex(r => r.name === ring);
    if (idx < 0) return null;
    if (idx > 0 && !app.ringStates[idx - 1].published) {
      return null; // locked
    }
    return app.ringStates[idx];
  }

  private getSetupSteps(app: MockApp): SetupStep[] {
    return [
      {
        key: 'BasicInfo',
        status: app.description ? 'Complete' : 'Incomplete',
        missing: app.description ? [] : ['Description'],
      },
      {
        key: 'TeamAndService',
        status: app.serviceTreeId ? 'Complete' : 'Incomplete',
        missing: app.serviceTreeId ? [] : ['ServiceTreeId', 'IcmTeam'],
      },
      {
        key: 'RuntimeModel',
        status: app.runtimeConfigured ? 'Complete' : 'Incomplete',
        missing: app.runtimeConfigured ? [] : ['RuntimeModel'],
      },
      {
        key: 'CodeRepo',
        status: app.repoOrg ? 'Complete' : 'Incomplete',
        missing: app.repoOrg ? [] : ['Org', 'Project', 'Repo'],
      },
      {
        key: 'Document',
        status: app.documentUploaded ? 'Complete' : 'Incomplete',
        missing: app.documentUploaded ? [] : ['DesignDocument'],
      },
    ];
  }

  private getRings(app: MockApp, setupDone: boolean): Ring[] {
    if (!setupDone) return [];

    this.ensureRingStates(app);

    return app.ringStates.map((rs, i) => {
      const allGatesComplete = Array.from(rs.gates.values()).every(g => g.status === 'Completed');
      let status: Ring['status'];
      if (rs.published) {
        status = 'Published';
      } else if (i === 0 || app.ringStates[i - 1].published) {
        status = allGatesComplete ? 'ReviewComplete' : 'InReview';
      } else {
        status = 'Locked';
      }

      const gates: Gate[] = Array.from(rs.gates.entries()).map(([name, state]) => ({
        name,
        status: state.status,
        url: state.url,
      }));

      const blockedBy: RingBlocker[] = (i > 0 && !app.ringStates[i - 1].published)
        ? [{ name: app.ringStates[i - 1].name, reason: 'Previous ring not published' }]
        : [];

      const publish: RingPublishStatus = {
        taskName: `GriffinServiceOnboarding_${rs.name}`,
        status: rs.published ? 'Completed' : 'NotStarted',
      };

      return {
        name: rs.name,
        status,
        gates,
        publish,
        blockedBy,
      };
    });
  }

  private computeNextAction(app: MockApp, phase: Phase, steps: SetupStep[], currentRing: string | null): NextAction | null {
    if (phase === 'Setup') {
      const incomplete = steps.find(s => s.status === 'Incomplete');
      if (!incomplete) return null;

      const actionMap: Record<string, { type: string; description: string }> = {
        BasicInfo: { type: 'ConfigureStep', description: 'Configure basic information' },
        TeamAndService: { type: 'ConfigureStep', description: 'Configure team and service tree' },
        RuntimeModel: { type: 'ConfigureStep', description: 'Configure runtime model' },
        CodeRepo: { type: 'ConfigureStep', description: 'Configure code repository' },
        Document: { type: 'UploadDocument', description: 'Upload design document' },
      };

      const action = actionMap[incomplete.key];
      return {
        type: action.type,
        target: incomplete.key,
        description: action.description,
      };
    }

    // Reviews phase
    this.ensureRingStates(app);
    const activeRing = app.ringStates.find((rs, i) => !rs.published && (i === 0 || app.ringStates[i - 1].published));

    if (!activeRing) return null;

    const incompleteGates = Array.from(activeRing.gates.entries()).filter(([_, s]) => s.status !== 'Completed');

    if (incompleteGates.length > 0) {
      const [gateName] = incompleteGates[0];
      if (gateName === 'PerfScale') {
        return {
          type: 'SubmitPerfScale',
          target: 'PerfScale',
          ring: activeRing.name,
          description: `Submit perf & scale request for ${activeRing.name}`,
        };
      }
      return {
        type: 'CompleteGate',
        target: gateName,
        ring: activeRing.name,
        description: `Submit ${gateName} for ${activeRing.name}`,
      };
    }

    return {
      type: 'PublishRing',
      target: activeRing.name,
      ring: activeRing.name,
      description: `Publish ${activeRing.name}`,
    };
  }

  private computeOverallProgress(phase: Phase, steps: SetupStep[], rings: Ring[]): string {
    if (phase === 'Setup') {
      const completed = steps.filter(s => s.status === 'Complete').length;
      return `${completed}/${steps.length} setup steps complete`;
    }
    const published = rings.filter(r => r.status === 'Published').length;
    return `${published}/${rings.length} rings published`;
  }
}
