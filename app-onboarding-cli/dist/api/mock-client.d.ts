import type { IApiClient, GateSubmitRequest, GateSubmitResult, GateSubmitBatchRequest, PerfScaleRequest, PerfScaleResponse, PublishRequest, PublishResponse, GateApproveRequest, GateApproveResult } from './client.js';
import type { CreateAppRequest, CreateAppResponse, ConfigureBasicInfoRequest, ConfigureTeamServiceRequest, ConfigureRuntimeRequest, ConfigureRepoRequest, ConfigureVirtualAccountRequest, UploadDocRequest, UploadDocResponse, OnboardingStatusResponse, RingName } from '../types/index.js';
export declare class MockApiClient implements IApiClient {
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
    private findApp;
    /** Initialize ring states lazily when app enters Reviews phase */
    private ensureRingStates;
    private findRingState;
    private getSetupSteps;
    private getRings;
    private computeNextAction;
    private computeOverallProgress;
}
//# sourceMappingURL=mock-client.d.ts.map