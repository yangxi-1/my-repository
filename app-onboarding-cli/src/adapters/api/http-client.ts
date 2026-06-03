import * as fs from 'node:fs';
import * as path from 'node:path';
import FormData from 'form-data';
import type {
  ConfigureBasicInfoRequest,
  ConfigureRepoRequest,
  ConfigureRuntimeRequest,
  ConfigureTeamServiceRequest,
  ConfigureVirtualAccountRequest,
  CreateAppRequest,
  CreateAppResponse,
  OnboardingStatusResponse,
  RingName,
  UploadDocRequest,
  UploadDocResponse,
} from '../../domain/types.js';
import { AppError } from '../../domain/errors.js';
import type {
  GateApproveRequest,
  GateApproveResult,
  GateSubmitBatchRequest,
  GateSubmitRequest,
  GateSubmitResult,
  IApiClient,
  PerfScaleRequest,
  PerfScaleResponse,
  PublishRequest,
  PublishResponse,
} from '../../ports/api-client.js';
import { HttpTransport, type HttpApiClientOptions } from './http-transport.js';
import { GATE_ROUTE_MAP, transformStatusResponse } from './response-mapper.js';

export type { HttpApiClientOptions } from './http-transport.js';

export class HttpApiClient implements IApiClient {
  private transport: HttpTransport;

  constructor(options: HttpApiClientOptions | string) {
    const opts = typeof options === 'string' ? { baseUrl: options } : options;
    this.transport = new HttpTransport(opts);
  }

  async createApp(req: CreateAppRequest): Promise<CreateAppResponse> {
    const app = await this.transport.post<any>('/CreateApplication', {
      Name: req.name,
      Description: req.description,
    });

    const identifier = app.Identifier || app.identifier;
    const appId = app.AppId || app.appId || '';
    const name = app.Name || app.name;

    if (req.model) {
      const configBody: Record<string, any> = { Identifier: identifier };
      configBody.RuntimeModel = req.model;
      await this.transport.post('/ConfigureApplication', configBody);
    }

    return {
      identifier,
      appId,
      name,
      model: req.model,
    };
  }

  async getStatus(id: string): Promise<OnboardingStatusResponse> {
    return this.transport
      .get<any>('/GetAppOnboardingStatus', { applicationIdentifier: id })
      .then(transformStatusResponse)
      .catch(async (error: unknown) => {
        if (!this.isStatusLookupMiss(error)) throw error;

        const resolved = await this.transport.resolveId(id);
        if (resolved === id) throw error;

        const data = await this.transport.get<any>('/GetAppOnboardingStatus', {
          applicationIdentifier: resolved,
        });
        const result = transformStatusResponse(data);
        if (!result.appId) result.appId = id;
        return result;
      });
  }

  async configureBasicInfo(id: string, req: ConfigureBasicInfoRequest): Promise<void> {
    await this.transport.post('/ConfigureApplication', {
      Identifier: await this.transport.resolveId(id),
      Description: req.description,
    });
  }

  async configureTeamService(id: string, req: ConfigureTeamServiceRequest): Promise<void> {
    const body: Record<string, unknown> = {
      Identifier: await this.transport.resolveId(id),
      BelongsToService: { ExternalId: req.serviceTreeId },
      EscalateToIcMTeam: { Name: req.icmTeam },
    };
    const email = await this.transport.getEmailFromToken();
    if (email) {
      body.FeatureTeamIdentity = { EmailAddress: email };
    }
    await this.transport.post('/ConfigureApplication', body);
  }

  async configureRuntime(id: string, req: ConfigureRuntimeRequest): Promise<void> {
    await this.transport.post('/ConfigureApplication', {
      Identifier: await this.transport.resolveId(id),
      TargetsSubstrateRuntimeModel: { Name: req.model },
    });
  }

  async configureRepo(id: string, req: ConfigureRepoRequest): Promise<void> {
    await this.transport.post('/ConfigureApplication', {
      Identifier: await this.transport.resolveId(id),
      CodeInRepositories: [{
        DevOpsAccountName: req.org,
        DevOpsProjectName: req.project,
        Name: req.repo,
      }],
    });
  }

  async searchServiceTree(query: string): Promise<Array<{ id: string; name: string }>> {
    const data = await this.transport.get<any[]>(`${this.transport.baseUrlFor('/api/ServiceTree')}/Services`, {
      searchText: query,
    });
    const results = Array.isArray(data) ? data : [];
    return results
      .map((item: any) => ({
        id: item?.ExternalId || item?.externalId || '',
        name: item?.Name || item?.name || '',
      }))
      .filter((item: { id: string; name: string }) => Boolean(item.id && item.name));
  }

  async searchIcmTeams(serviceTreeId: string): Promise<Array<{ teamName: string; tenantName: string; teamId: string }>> {
    const data = await this.transport.get<any[]>(`${this.transport.baseUrlFor('/api/ServiceTreeMetaData')}/IcMTenantAndTeam`, {
      externalId: serviceTreeId,
    });
    const tenants = Array.isArray(data) ? data : [];
    const teams: Array<{ teamName: string; tenantName: string; teamId: string }> = [];
    for (const tenant of tenants) {
      const tenantName = tenant?.Name || tenant?.name || '';
      const tenantTeams = Array.isArray(tenant?.Teams || tenant?.teams) ? (tenant?.Teams || tenant?.teams) : [];
      for (const team of tenantTeams) {
        const name = team?.Name || team?.name || '';
        if (name) {
          teams.push({
            teamName: name,
            tenantName,
            teamId: team?.Id || team?.id || team?.TeamPublicId || team?.teamPublicId || '',
          });
        }
      }
    }

    const seen = new Map<string, { teamName: string; tenantName: string; teamId: string }>();
    for (const team of teams) {
      if (team.teamId && !seen.has(team.teamId)) {
        seen.set(team.teamId, team);
      }
    }
    return seen.size > 0 ? Array.from(seen.values()) : teams;
  }

  async getAdoOrganizations(): Promise<string[]> {
    const data = await this.transport.post(`${this.transport.baseUrlFor('/api/Vsts')}/GetOrganizations`, null);
    return this.transport.normalizeLookupList(data, ['accountName', 'organizationName']);
  }

  async getAdoProjects(org: string): Promise<string[]> {
    const data = await this.transport.post(`${this.transport.baseUrlFor('/api/Vsts')}/GetProjects`, {
      Organization: org,
    });
    return this.transport.normalizeLookupList(data, ['projectName']);
  }

  async getAdoRepositories(org: string, project: string): Promise<string[]> {
    const data = await this.transport.post(`${this.transport.baseUrlFor('/api/Vsts')}/GetRepositories`, {
      Organization: org,
      Project: project,
    });
    return this.transport.normalizeLookupList(data, ['repositoryName', 'repoName']);
  }

  async configureVirtualAccount(id: string, req: ConfigureVirtualAccountRequest): Promise<void> {
    await this.transport.post('/ConfigureApplication', {
      Identifier: await this.transport.resolveId(id),
      VirtualAccountName: req.virtualAccountName,
    });
  }

  async uploadDoc(id: string, req: UploadDocRequest): Promise<UploadDocResponse> {
    const form = new FormData();
    form.append('applicationId', await this.transport.resolveId(id));
    form.append('file', fs.createReadStream(req.filePath), path.basename(req.filePath));

    await this.transport.post('/UploadDesignDoc', form, {
      headers: form.getHeaders(),
      maxContentLength: Infinity,
      maxBodyLength: Infinity,
    });

    const stat = fs.statSync(req.filePath);
    return {
      success: true,
      fileName: path.basename(req.filePath),
      fileSize: stat.size > 1024 ? `${(stat.size / 1024).toFixed(1)} KB` : `${stat.size} B`,
      title: req.title || path.basename(req.filePath),
    };
  }

  async submitGate(id: string, req: GateSubmitRequest): Promise<GateSubmitResult> {
    id = await this.transport.resolveId(id);
    if (req.gate === 'PerfScale') {
      throw new Error('Use "devx app gate perf-scale" for PerfScale submissions');
    }

    const route = GATE_ROUTE_MAP[req.gate];

    if (route === 'DesignReview') {
      await this.transport.post(`${this.transport.baseUrlFor('/api/substrateMcp')}/SubmitDesignReview`, null, {
        params: { appId: id, ring: req.ring || undefined },
      });
    } else if (route === 'NetworkReview') {
      await this.transport.post('/SubmitNetworkReview', {
        Identifier: id,
        VirtualDirectory: req.virtualDirectory || req.url || '/',
        IsAccessInternet: req.isAccessInternet ?? false,
        IsAccessAzure: req.isAccessAzure ?? false,
        IsAccessedFromExternal: req.isAccessedFromExternal ?? false,
      });
    } else if (route === 'TrustReview') {
      const todoName = req.ring ? `${req.gate}_${req.ring}` : req.gate;
      await this.transport.post('/SubmitTrustReview', {
        Name: todoName,
        Url: req.url,
        ApplicationMustDo: { Identifier: id },
      });
    }

    return { gate: req.gate, success: true };
  }

  async submitGateBatch(id: string, req: GateSubmitBatchRequest): Promise<GateSubmitResult[]> {
    const results: GateSubmitResult[] = [];
    for (const gate of req.gates) {
      try {
        const result = await this.submitGate(id, { ring: req.ring, gate: gate.gate, url: gate.url });
        results.push(result);
      } catch (error: any) {
        results.push({ gate: gate.gate, success: false, error: error.message || String(error) });
      }
    }
    return results;
  }

  async submitPerfScale(id: string, req: PerfScaleRequest): Promise<PerfScaleResponse> {
    id = await this.transport.resolveId(id);
    const scaleReq = await this.transport.post<any>('/CreatePerfScaleRequest', {
      RequestRelatedToApplications: [{ Identifier: id }],
      EstimatedRps: req.estimatedRps,
      EstimatedStorageGb: req.estimatedStorageGb,
      TargetsDeploymentRing: req.ring ? { Name: req.ring } : undefined,
    });

    const requestId = scaleReq.Identifier || scaleReq.identifier;

    await this.transport.post('/SubmitPerfScaleReview', {
      Name: `PerfScale_${requestId}`,
      BelongsToApplication: { Identifier: id },
      TargetsDeploymentRing: req.ring ? { Name: req.ring } : undefined,
    });

    return {
      success: true,
      requestUrl: scaleReq.Url || `https://perfscale.microsoft.com/requests/${requestId}`,
      status: scaleReq.Status || 'Pending',
    };
  }

  async getPerfScaleStatus(_id: string, _ring?: RingName): Promise<PerfScaleResponse> {
    throw new Error('Use getStatus() to check PerfScale gate status.');
  }

  async publish(id: string, req: PublishRequest): Promise<PublishResponse> {
    id = await this.transport.resolveId(id);
    const ringName = req.ring || 'Azure';
    await this.transport.post('/SubmitDeployment', {
      Name: `Deploy_${ringName}`,
      ApplicationMustDo: { Identifier: id },
    });

    return {
      success: true,
      ring: ringName,
      message: `${ringName} published successfully`,
    };
  }

  async approveGate(req: GateApproveRequest): Promise<GateApproveResult> {
    await this.transport.post('/Substrate/Approvables/Approve', {
      Identifier: req.identifier,
      Reason: req.reason || '',
    });
    return { success: true, action: 'approve' };
  }

  async rejectGate(req: GateApproveRequest): Promise<GateApproveResult> {
    await this.transport.post('/Substrate/Approvables/Reject', {
      Identifier: req.identifier,
      Reason: req.reason || '',
    });
    return { success: true, action: 'reject' };
  }

  private isStatusLookupMiss(error: unknown): error is AppError {
    if (!(error instanceof AppError)) return false;
    const message = error.message.toLowerCase();
    return error.code === 'NOT_FOUND'
      || error.statusCode === 400
      || error.statusCode === 404
      || (error.statusCode === 500 && (message.includes('404') || message.includes('not found')));
  }
}
