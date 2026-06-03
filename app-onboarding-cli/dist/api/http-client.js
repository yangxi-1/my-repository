import axios from 'axios';
import * as fs from 'node:fs';
import * as path from 'node:path';
import FormData from 'form-data';
function extractError(err) {
    if (err instanceof Error && 'isAxiosError' in err) {
        const axErr = err;
        const data = axErr.response?.data;
        if (typeof data === 'string' && data.length > 0)
            return new Error(data);
        if (data?.message)
            return new Error(`[${data.code || axErr.response?.status || 'API_ERROR'}] ${data.message}`);
        if (axErr.response) {
            const status = axErr.response.status;
            const hint = status === 401 ? ' — authentication required, run "devx app login" or remove --skip-auth'
                : status === 403 ? ' — access denied'
                    : '';
            // Include response body for debugging 4xx errors
            let detail = '';
            if (data && status >= 400 && status < 500) {
                try {
                    detail = ` — ${typeof data === 'object' ? JSON.stringify(data) : String(data)}`;
                }
                catch { /* ignore */ }
            }
            return new Error(`API returned ${status} ${axErr.response.statusText}${hint}${detail}`);
        }
        const code = axErr.code || 'NETWORK_ERROR';
        const url = axErr.config?.baseURL || '';
        return new Error(axErr.message || `${code}: Cannot connect to ${url}`);
    }
    if (err instanceof Error)
        return err;
    return new Error(String(err));
}
// Backend gate name → CLI gate name mapping
const BACKEND_GATE_NAME_MAP = {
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
function transformStatusResponse(raw) {
    // Setup steps
    const setupStepsObj = raw.Setup?.Steps || {};
    const steps = Object.entries(setupStepsObj).map(([key, val]) => ({
        key: key,
        status: val.Status || 'Incomplete',
        missing: val.Missing || [],
    }));
    // Determine phase
    const setupReady = raw.Setup?.IsReady ?? false;
    const ringsPublished = (raw.Rings || []).filter((r) => r.Status === 'Published').length;
    const totalRings = (raw.Rings || []).length;
    let phase = 'Setup';
    if (setupReady && ringsPublished >= totalRings && totalRings > 0)
        phase = 'Completed';
    else if (setupReady && ringsPublished > 0)
        phase = 'Publish';
    else if (setupReady)
        phase = 'Reviews';
    // Rings
    const rings = (raw.Rings || []).map((r) => {
        const gatesObj = r.Gates || {};
        const gates = Object.entries(gatesObj).map(([name, status]) => ({
            name: BACKEND_GATE_NAME_MAP[name] || name,
            status: (status === 'Complete' ? 'Completed' : status),
        }));
        const statusMap = {
            Published: 'Published',
            InReview: 'InReview',
            ReviewComplete: 'ReviewComplete',
            Locked: 'Locked',
        };
        return {
            name: r.Ring,
            status: statusMap[r.Status] || 'Locked',
            gates,
            publish: { taskName: `Publish_${r.Ring}`, status: r.Publish || 'NotStarted' },
            blockedBy: (r.BlockedBy || []).map((b) => ({ name: b.Name, reason: b.Reason })),
        };
    });
    // Next action: find first incomplete setup step or first incomplete gate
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
    }
    else {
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
function extractLookupName(item, preferredKeys) {
    if (typeof item === 'string') {
        const value = item.trim();
        return value || undefined;
    }
    if (!item || typeof item !== 'object')
        return undefined;
    const record = item;
    const candidateKeys = [...preferredKeys, 'Name', 'name', 'accountName', 'organizationName', 'projectName', 'repositoryName', 'repoName'];
    for (const key of candidateKeys) {
        const value = record[key];
        if (typeof value === 'string' && value.trim()) {
            return value.trim();
        }
    }
    return undefined;
}
function normalizeLookupList(data, preferredKeys) {
    const items = Array.isArray(data)
        ? data
        : Array.isArray(data?.Results)
            ? data.Results
            : [];
    return Array.from(new Set(items
        .map(item => extractLookupName(item, preferredKeys))
        .filter((value) => Boolean(value))));
}
const GATE_ROUTE_MAP = {
    DesignReview: 'DesignReview',
    SecurityReview: 'TrustReview',
    PrivacyReview: 'TrustReview',
    ComplianceReview: 'TrustReview',
    PerfScale: 'DesignReview', // PerfScale uses separate flow, but fallback here
    NetworkReview: 'NetworkReview',
};
export class HttpApiClient {
    http;
    idCache = new Map();
    getTokenFn;
    constructor(options) {
        const opts = typeof options === 'string' ? { baseUrl: options } : options;
        this.http = axios.create({
            baseURL: opts.baseUrl.replace(/\/+$/, '') + '/api/appOnboarding',
            timeout: 120000,
            headers: { 'Content-Type': 'application/json' },
        });
        // Attach auth token interceptor
        if (opts.getToken && !opts.skipAuth) {
            this.getTokenFn = opts.getToken;
            const getToken = opts.getToken;
            this.http.interceptors.request.use(async (req) => {
                const token = await getToken();
                req.headers.Authorization = `Bearer ${token}`;
                return req;
            });
        }
    }
    /** Extract UPN/email from the current auth token (JWT payload) */
    async getEmailFromToken() {
        if (!this.getTokenFn)
            return undefined;
        try {
            const token = await this.getTokenFn();
            const parts = token.split('.');
            if (parts.length < 2)
                return undefined;
            const payload = JSON.parse(Buffer.from(parts[1], 'base64').toString('utf-8'));
            return payload.upn || payload.email || payload.preferred_username || undefined;
        }
        catch {
            return undefined;
        }
    }
    // GUID format: xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
    static GUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    /**
     * Resolve an App ID or Metagraph Identifier to the Metagraph Identifier (GUID).
     * If the input is a GUID, first tries as Identifier via GetAppOnboardingStatus.
     * If that returns 404, tries as AppId via GetApplicationByAppId (api/substrateMcp).
     * Results are cached.
     */
    async resolveId(id) {
        // Check cache
        if (this.idCache.has(id))
            return this.idCache.get(id);
        if (!HttpApiClient.GUID_RE.test(id))
            return id;
        // Try as Metagraph Identifier first (via GetAppOnboardingStatus)
        try {
            await this.http.get('/GetAppOnboardingStatus', {
                params: { applicationIdentifier: id },
            });
            // Success: it's a valid Identifier, cache identity mapping
            this.idCache.set(id, id);
            return id;
        }
        catch {
            // 404 — not a valid Identifier, try as AppId below
        }
        // Try as AppId via the existing api/substrateMcp/GetApplicationByAppId endpoint
        try {
            const mcpBaseUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/substrateMcp');
            const { data } = await this.http.get(`${mcpBaseUrl}/GetApplicationByAppId`, {
                baseURL: '', // Override baseURL to use absolute URL
                params: { appId: id },
            });
            const identifier = data?.ApplicationIdentifier || data?.Identifier;
            if (identifier) {
                this.idCache.set(id, identifier);
                return identifier;
            }
        }
        catch {
            // AppId lookup also failed
        }
        // Nothing found — return as-is, let the calling endpoint handle the error
        return id;
    }
    // ─── Create ───────────────────────────────────────────
    async createApp(req) {
        try {
            // Backend CreateApplication only accepts Name + Description
            const { data: app } = await this.http.post('/CreateApplication', {
                Name: req.name,
                Description: req.description,
            });
            const identifier = app.Identifier || app.identifier;
            const appId = app.AppId || app.appId || '';
            const name = app.Name || app.name;
            // If model provided, configure via ConfigureApplication
            if (req.model) {
                const configBody = { Identifier: identifier };
                configBody.RuntimeModel = req.model;
                await this.http.post('/ConfigureApplication', configBody);
            }
            return {
                identifier,
                appId,
                name,
                model: req.model,
            };
        }
        catch (err) {
            throw extractError(err);
        }
    }
    // ─── Status ───────────────────────────────────────────
    async getStatus(id) {
        try {
            // Try directly as Identifier first
            const { data } = await this.http.get('/GetAppOnboardingStatus', {
                params: { applicationIdentifier: id },
            });
            return transformStatusResponse(data);
        }
        catch (firstErr) {
            // Backend may return 404 directly or 500 wrapping a 404 (Not Found) in body
            const httpStatus = firstErr?.response?.status ?? 0;
            const bodyText = typeof firstErr?.response?.data === 'string' ? firstErr.response.data : JSON.stringify(firstErr?.response?.data ?? '');
            const isNotFound = httpStatus === 400 || httpStatus === 404 || (httpStatus === 500 && (bodyText.includes('404') || bodyText.toLowerCase().includes('not found')));
            if (isNotFound && HttpApiClient.GUID_RE.test(id)) {
                try {
                    const resolved = await this.resolveId(id);
                    if (resolved !== id) {
                        const { data } = await this.http.get('/GetAppOnboardingStatus', {
                            params: { applicationIdentifier: resolved },
                        });
                        const result = transformStatusResponse(data);
                        // The user entered an AppId — set it on the response since backend doesn't return it yet
                        if (!result.appId)
                            result.appId = id;
                        return result;
                    }
                }
                catch {
                    // Fall through to throw original error
                }
            }
            throw extractError(firstErr);
        }
    }
    // ─── Configure (all map to ConfigureApplication) ──────
    async configureBasicInfo(id, req) {
        try {
            id = await this.resolveId(id);
            await this.http.post('/ConfigureApplication', {
                Identifier: id,
                Description: req.description,
            });
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async configureTeamService(id, req) {
        try {
            id = await this.resolveId(id);
            const body = {
                Identifier: id,
                BelongsToService: { ExternalId: req.serviceTreeId },
                EscalateToIcMTeam: { Name: req.icmTeam },
            };
            // Auto-resolve FeatureTeamIdentity from auth token — no user input needed
            const email = await this.getEmailFromToken();
            if (email) {
                body.FeatureTeamIdentity = { EmailAddress: email };
            }
            await this.http.post('/ConfigureApplication', body);
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async configureRuntime(id, req) {
        try {
            id = await this.resolveId(id);
            await this.http.post('/ConfigureApplication', {
                Identifier: id,
                TargetsSubstrateRuntimeModel: { Name: req.model },
            });
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async configureRepo(id, req) {
        try {
            id = await this.resolveId(id);
            await this.http.post('/ConfigureApplication', {
                Identifier: id,
                CodeInRepositories: [{
                        DevOpsAccountName: req.org,
                        DevOpsProjectName: req.project,
                        Name: req.repo,
                    }],
            });
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async searchServiceTree(query) {
        try {
            const stBaseUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/ServiceTree');
            const { data } = await this.http.get(`${stBaseUrl}/Services`, {
                baseURL: '',
                params: { searchText: query },
            });
            const results = Array.isArray(data) ? data : [];
            return results
                .map((item) => ({
                id: item?.ExternalId || item?.externalId || '',
                name: item?.Name || item?.name || '',
            }))
                .filter((item) => Boolean(item.id && item.name));
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async searchIcmTeams(serviceTreeId) {
        try {
            const stMetaUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/ServiceTreeMetaData');
            const { data } = await this.http.get(`${stMetaUrl}/IcMTenantAndTeam`, {
                baseURL: '',
                params: { externalId: serviceTreeId },
            });
            // Response is array of tenants, each with nested Teams array
            const tenants = Array.isArray(data) ? data : [];
            const teams = [];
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
            // Deduplicate by teamId
            const seen = new Map();
            for (const t of teams) {
                if (t.teamId && !seen.has(t.teamId)) {
                    seen.set(t.teamId, t);
                }
            }
            return seen.size > 0 ? Array.from(seen.values()) : teams;
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async getAdoOrganizations() {
        try {
            const vstsBaseUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/Vsts');
            const { data } = await this.http.post(`${vstsBaseUrl}/GetOrganizations`, null, { baseURL: '' });
            return normalizeLookupList(data, ['accountName', 'organizationName']);
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async getAdoProjects(org) {
        try {
            const vstsBaseUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/Vsts');
            const { data } = await this.http.post(`${vstsBaseUrl}/GetProjects`, { Organization: org }, { baseURL: '' });
            return normalizeLookupList(data, ['projectName']);
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async getAdoRepositories(org, project) {
        try {
            const vstsBaseUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/Vsts');
            const { data } = await this.http.post(`${vstsBaseUrl}/GetRepositories`, { Organization: org, Project: project }, { baseURL: '' });
            return normalizeLookupList(data, ['repositoryName', 'repoName']);
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async configureVirtualAccount(id, req) {
        try {
            id = await this.resolveId(id);
            await this.http.post('/ConfigureApplication', {
                Identifier: id,
                VirtualAccountName: req.virtualAccountName,
            });
        }
        catch (err) {
            throw extractError(err);
        }
    }
    // ─── Upload Doc ───────────────────────────────────────
    async uploadDoc(id, req) {
        try {
            id = await this.resolveId(id);
            const form = new FormData();
            form.append('applicationId', id);
            const fileStream = fs.createReadStream(req.filePath);
            form.append('file', fileStream, path.basename(req.filePath));
            const { data } = await this.http.post('/UploadDesignDoc', form, {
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
        catch (err) {
            throw extractError(err);
        }
    }
    // ─── Gates ────────────────────────────────────────────
    async submitGate(id, req) {
        try {
            id = await this.resolveId(id);
            if (req.gate === 'PerfScale') {
                throw new Error('Use "devx app gate perf-scale" for PerfScale submissions');
            }
            const route = GATE_ROUTE_MAP[req.gate];
            if (route === 'DesignReview') {
                // Use MCP endpoint: api/substrateMcp/SubmitDesignReview?appId=xxx&ring=xxx
                const mcpBaseUrl = this.http.defaults.baseURL.replace(/\/api\/appOnboarding$/, '/api/substrateMcp');
                await this.http.post(`${mcpBaseUrl}/SubmitDesignReview`, null, {
                    baseURL: '',
                    params: { appId: id, ring: req.ring || undefined },
                });
            }
            else if (route === 'NetworkReview') {
                // SubmitNetworkReview: Application body with network properties
                // VirtualDirectory is required by backend; defaults to "/" for jobs without inbound
                await this.http.post('/SubmitNetworkReview', {
                    Identifier: id,
                    VirtualDirectory: req.virtualDirectory || req.url || '/',
                    IsAccessInternet: req.isAccessInternet ?? false,
                    IsAccessAzure: req.isAccessAzure ?? false,
                    IsAccessedFromExternal: req.isAccessedFromExternal ?? false,
                });
            }
            else if (route === 'TrustReview') {
                // SubmitTrustReview: ToDo body (for Security/Privacy/Compliance)
                // B2 model requires ring postfix in Name (e.g. SecurityReview_SDFV2)
                const todoName = req.ring ? `${req.gate}_${req.ring}` : req.gate;
                await this.http.post('/SubmitTrustReview', {
                    Name: todoName,
                    Url: req.url,
                    ApplicationMustDo: { Identifier: id },
                });
            }
            return { gate: req.gate, success: true };
        }
        catch (err) {
            if (err.code)
                throw err;
            throw extractError(err);
        }
    }
    async submitGateBatch(id, req) {
        // Backend doesn't have batch endpoint; submit one by one
        const results = [];
        for (const g of req.gates) {
            try {
                const result = await this.submitGate(id, { ring: req.ring, gate: g.gate, url: g.url });
                results.push(result);
            }
            catch (err) {
                results.push({ gate: g.gate, success: false, error: err.message || String(err) });
            }
        }
        return results;
    }
    // ─── PerfScale ────────────────────────────────────────
    async submitPerfScale(id, req) {
        try {
            id = await this.resolveId(id);
            // Step 1: CreatePerfScaleRequest
            const { data: scaleReq } = await this.http.post('/CreatePerfScaleRequest', {
                RequestRelatedToApplications: [{ Identifier: id }],
                EstimatedRps: req.estimatedRps,
                EstimatedStorageGb: req.estimatedStorageGb,
                TargetsDeploymentRing: req.ring ? { Name: req.ring } : undefined,
            });
            const requestId = scaleReq.Identifier || scaleReq.identifier;
            // Step 2: SubmitPerfScaleReview
            await this.http.post('/SubmitPerfScaleReview', {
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
        catch (err) {
            throw extractError(err);
        }
    }
    async getPerfScaleStatus(_id, _ring) {
        // Backend doesn't have a dedicated status endpoint.
        // PerfScale status is included in GetAppOnboardingStatus response.
        // Callers should use getStatus() and check the PerfScale gate status.
        throw new Error('Use getStatus() to check PerfScale gate status.');
    }
    // ─── Publish (→ SubmitDeployment) ─────────────────────
    async publish(id, req) {
        try {
            id = await this.resolveId(id);
            const ringName = req.ring || 'Azure';
            await this.http.post('/SubmitDeployment', {
                Name: `Deploy_${ringName}`,
                ApplicationMustDo: { Identifier: id },
            });
            return {
                success: true,
                ring: ringName,
                message: `${ringName} published successfully`,
            };
        }
        catch (err) {
            throw extractError(err);
        }
    }
    // ─── Gate Approval / Rejection ─────────────────────────
    async approveGate(req) {
        try {
            await this.http.post('/Substrate/Approvables/Approve', {
                Identifier: req.identifier,
                Reason: req.reason || '',
            });
            return { success: true, action: 'approve' };
        }
        catch (err) {
            throw extractError(err);
        }
    }
    async rejectGate(req) {
        try {
            await this.http.post('/Substrate/Approvables/Reject', {
                Identifier: req.identifier,
                Reason: req.reason || '',
            });
            return { success: true, action: 'reject' };
        }
        catch (err) {
            throw extractError(err);
        }
    }
}
//# sourceMappingURL=http-client.js.map