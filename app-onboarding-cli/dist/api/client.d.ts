import type { CreateAppRequest, CreateAppResponse, ConfigureBasicInfoRequest, ConfigureTeamServiceRequest, ConfigureRuntimeRequest, ConfigureRepoRequest, ConfigureVirtualAccountRequest, UploadDocRequest, UploadDocResponse, OnboardingStatusResponse, GateName, RingName } from '../types/index.js';
export interface GateSubmitRequest {
    ring?: RingName;
    gate: GateName;
    description?: string;
    url?: string;
    virtualDirectory?: string;
    isAccessInternet?: boolean;
    isAccessAzure?: boolean;
    isAccessedFromExternal?: boolean;
}
export interface GateSubmitBatchRequest {
    ring?: RingName;
    gates: Array<{
        gate: GateName;
        url: string;
    }>;
}
export interface GateSubmitResult {
    gate: GateName;
    success: boolean;
    error?: string;
}
export interface PerfScaleRequest {
    ring?: RingName;
    estimatedRps: number;
    estimatedStorageGb: number;
}
export interface PerfScaleResponse {
    success: boolean;
    requestUrl: string;
    status: 'Pending' | 'Approved';
}
export interface PublishRequest {
    ring?: RingName;
}
export interface PublishResponse {
    success: boolean;
    ring: string;
    message: string;
}
export interface GateApproveRequest {
    identifier: string;
    reason?: string;
}
export interface GateApproveResult {
    success: boolean;
    action: 'approve' | 'reject';
    error?: string;
}
export interface IApiClient {
    createApp(req: CreateAppRequest): Promise<CreateAppResponse>;
    getStatus(id: string): Promise<OnboardingStatusResponse>;
    configureBasicInfo(id: string, req: ConfigureBasicInfoRequest): Promise<void>;
    configureTeamService(id: string, req: ConfigureTeamServiceRequest): Promise<void>;
    configureRuntime(id: string, req: ConfigureRuntimeRequest): Promise<void>;
    configureRepo(id: string, req: ConfigureRepoRequest): Promise<void>;
    configureVirtualAccount(id: string, req: ConfigureVirtualAccountRequest): Promise<void>;
    uploadDoc(id: string, req: UploadDocRequest): Promise<UploadDocResponse>;
    searchServiceTree(query: string): Promise<Array<{
        id: string;
        name: string;
    }>>;
    searchIcmTeams(serviceTreeId: string): Promise<Array<{
        teamName: string;
        tenantName: string;
        teamId: string;
    }>>;
    getAdoOrganizations(): Promise<string[]>;
    getAdoProjects(org: string): Promise<string[]>;
    getAdoRepositories(org: string, project: string): Promise<string[]>;
    submitGate(id: string, req: GateSubmitRequest): Promise<GateSubmitResult>;
    submitGateBatch(id: string, req: GateSubmitBatchRequest): Promise<GateSubmitResult[]>;
    submitPerfScale(id: string, req: PerfScaleRequest): Promise<PerfScaleResponse>;
    getPerfScaleStatus(id: string, ring?: RingName): Promise<PerfScaleResponse>;
    publish(id: string, req: PublishRequest): Promise<PublishResponse>;
    approveGate(req: GateApproveRequest): Promise<GateApproveResult>;
    rejectGate(req: GateApproveRequest): Promise<GateApproveResult>;
}
//# sourceMappingURL=client.d.ts.map