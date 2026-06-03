import type { CreateAppRequest, CreateAppResponse, ConfigureBasicInfoRequest, ConfigureTeamServiceRequest, ConfigureRuntimeRequest, ConfigureRepoRequest, UploadDocRequest, UploadDocResponse, OnboardingStatusResponse, RingName, ConfigureVirtualAccountRequest } from '../types/index.js';
import type { IApiClient, GateSubmitRequest, GateSubmitResult, GateSubmitBatchRequest, PerfScaleRequest, PerfScaleResponse, PublishRequest, PublishResponse, GateApproveRequest, GateApproveResult } from './client.js';
export interface HttpApiClientOptions {
    baseUrl: string;
    /** If provided, attaches Bearer token to every request */
    getToken?: () => Promise<string>;
    /** Skip auth entirely (for local/mock testing) */
    skipAuth?: boolean;
}
export declare class HttpApiClient implements IApiClient {
    private http;
    private idCache;
    private getTokenFn?;
    constructor(options: HttpApiClientOptions | string);
    /** Extract UPN/email from the current auth token (JWT payload) */
    private getEmailFromToken;
    private static readonly GUID_RE;
    /**
     * Resolve an App ID or Metagraph Identifier to the Metagraph Identifier (GUID).
     * If the input is a GUID, first tries as Identifier via GetAppOnboardingStatus.
     * If that returns 404, tries as AppId via GetApplicationByAppId (api/substrateMcp).
     * Results are cached.
     */
    private resolveId;
    createApp(req: CreateAppRequest): Promise<CreateAppResponse>;
    getStatus(id: string): Promise<OnboardingStatusResponse>;
    configureBasicInfo(id: string, req: ConfigureBasicInfoRequest): Promise<void>;
    configureTeamService(id: string, req: ConfigureTeamServiceRequest): Promise<void>;
    configureRuntime(id: string, req: ConfigureRuntimeRequest): Promise<void>;
    configureRepo(id: string, req: ConfigureRepoRequest): Promise<void>;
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
    configureVirtualAccount(id: string, req: ConfigureVirtualAccountRequest): Promise<void>;
    uploadDoc(id: string, req: UploadDocRequest): Promise<UploadDocResponse>;
    submitGate(id: string, req: GateSubmitRequest): Promise<GateSubmitResult>;
    submitGateBatch(id: string, req: GateSubmitBatchRequest): Promise<GateSubmitResult[]>;
    submitPerfScale(id: string, req: PerfScaleRequest): Promise<PerfScaleResponse>;
    getPerfScaleStatus(_id: string, _ring?: RingName): Promise<PerfScaleResponse>;
    publish(id: string, req: PublishRequest): Promise<PublishResponse>;
    approveGate(req: GateApproveRequest): Promise<GateApproveResult>;
    rejectGate(req: GateApproveRequest): Promise<GateApproveResult>;
}
//# sourceMappingURL=http-client.d.ts.map