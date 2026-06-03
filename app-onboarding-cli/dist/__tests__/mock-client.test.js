import { describe, it, expect, beforeEach } from 'vitest';
import { MockApiClient } from '../api/mock-client.js';
// Each test gets a fresh client instance, but MockApiClient uses module-level Map
// We work around this by creating unique app names per test
describe('MockApiClient', () => {
    let api;
    beforeEach(() => {
        api = new MockApiClient();
    });
    async function createTestApp(model = 'B2', name) {
        const result = await api.createApp({
            name: name || `test-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
            model,
            description: 'test description',
        });
        return result.identifier;
    }
    // Complete all setup steps for an app
    async function completeSetup(id, model = 'B2') {
        await api.configureBasicInfo(id, { description: 'desc' });
        await api.configureTeamService(id, { serviceTreeId: 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', icmTeam: 'TestTeam' });
        await api.configureRuntime(id, { model });
        await api.configureRepo(id, { org: 'org', project: 'proj', repo: 'repo' });
        await api.uploadDoc(id, { filePath: 'fake.pdf', title: 'Design Doc' });
    }
    describe('createApp', () => {
        it('M-01: returns response with id', async () => {
            const result = await api.createApp({
                name: 'MyApp',
                model: 'B2',
                description: 'desc',
            });
            expect(result.identifier).toBeDefined();
            expect(typeof result.identifier).toBe('string');
            expect(result.name).toBe('MyApp');
            expect(result.model).toBe('B2');
        });
    });
    describe('getStatus', () => {
        it('M-02: throws NOT_FOUND for non-existent id', async () => {
            await expect(api.getStatus('non-existent-id')).rejects.toMatchObject({
                code: 'NOT_FOUND',
            });
        });
    });
    describe('configureBasicInfo', () => {
        it('M-05: updates description', async () => {
            const id = await createTestApp();
            await api.configureBasicInfo(id, { description: 'new desc' });
            const status = await api.getStatus(id);
            const basicInfo = status.setup.steps.find(s => s.key === 'BasicInfo');
            expect(basicInfo?.status).toBe('Complete');
            expect(basicInfo?.missing).toEqual([]);
        });
    });
    describe('configureTeamService', () => {
        it('M-06: sets serviceTreeId and icmTeam', async () => {
            const id = await createTestApp();
            await api.configureTeamService(id, {
                serviceTreeId: 'a1b2c3d4-e5f6-7890-abcd-ef1234567890',
                icmTeam: 'TestTeam',
            });
            const status = await api.getStatus(id);
            const step = status.setup.steps.find(s => s.key === 'TeamAndService');
            expect(step?.status).toBe('Complete');
        });
    });
    describe('configureRuntime', () => {
        it('M-07: changes model', async () => {
            const id = await createTestApp('B2');
            await api.configureRuntime(id, { model: 'D' });
            const status = await api.getStatus(id);
            expect(status.model).toBe('D');
        });
    });
    describe('configureRepo', () => {
        it('M-08: saves repo info', async () => {
            const id = await createTestApp();
            await api.configureRepo(id, { org: 'msft', project: 'devx', repo: 'cli' });
            const status = await api.getStatus(id);
            const step = status.setup.steps.find(s => s.key === 'CodeRepo');
            expect(step?.status).toBe('Complete');
            expect(step?.missing).toEqual([]);
        });
    });
    describe('lookup helpers', () => {
        it('M-08a: searches service tree and icm teams', async () => {
            const services = await api.searchServiceTree('devx');
            expect(services.length).toBeGreaterThan(0);
            expect(services[0]).toMatchObject({
                id: '11111111-1111-1111-1111-111111111111',
                name: 'DevX Platform',
            });
            const teams = await api.searchIcmTeams('11111111-1111-1111-1111-111111111111');
            expect(teams).toContainEqual({
                teamName: 'DevX Platform Oncall',
                tenantName: 'M365 Core',
                teamId: 'team-001',
            });
        });
        it('M-08b: returns ado orgs, projects, and repos', async () => {
            await expect(api.getAdoOrganizations()).resolves.toContain('msft');
            await expect(api.getAdoProjects('msft')).resolves.toContain('devx');
            await expect(api.getAdoRepositories('msft', 'devx')).resolves.toContain('app-onboarding-cli');
        });
    });
    describe('uploadDoc', () => {
        it('M-09: returns success', async () => {
            const id = await createTestApp();
            const result = await api.uploadDoc(id, { filePath: 'design.pdf', title: 'Design' });
            expect(result.success).toBe(true);
            expect(result.fileName).toBe('design.pdf');
            expect(result.title).toBe('Design');
        });
    });
    describe('submitGate', () => {
        it('M-10: submits single gate for D model', async () => {
            const id = await createTestApp('D');
            await completeSetup(id, 'D');
            const result = await api.submitGate(id, { gate: 'DesignReview', url: 'https://review.com' });
            expect(result.success).toBe(true);
            expect(result.gate).toBe('DesignReview');
        });
    });
    describe('submitGateBatch', () => {
        it('M-11: submits multiple gates', async () => {
            const id = await createTestApp('D');
            await completeSetup(id, 'D');
            const results = await api.submitGateBatch(id, {
                gates: [
                    { gate: 'DesignReview', url: 'https://a.com' },
                    { gate: 'SecurityReview', url: 'https://b.com' },
                ],
            });
            expect(results.length).toBe(2);
            expect(results[0].success).toBe(true);
            expect(results[1].success).toBe(true);
        });
    });
    describe('submitPerfScale + getPerfScaleStatus', () => {
        it('M-12: simulates approval on first poll', async () => {
            const id = await createTestApp('D');
            await completeSetup(id, 'D');
            const submit = await api.submitPerfScale(id, { estimatedRps: 100, estimatedStorageGb: 50 });
            expect(submit.success).toBe(true);
            expect(submit.status).toBe('Pending');
            const poll = await api.getPerfScaleStatus(id);
            expect(poll.status).toBe('Approved');
        });
    });
    describe('publish', () => {
        it('M-13: publishes ring', async () => {
            const id = await createTestApp('D');
            await completeSetup(id, 'D');
            // Complete all gates
            await api.submitGate(id, { gate: 'DesignReview', url: 'https://a.com' });
            await api.submitGate(id, { gate: 'SecurityReview', url: 'https://b.com' });
            await api.submitGate(id, { gate: 'PrivacyReview', url: 'https://c.com' });
            await api.submitGate(id, { gate: 'ComplianceReview', url: 'https://d.com' });
            // PerfScale needs special handling
            await api.submitPerfScale(id, { estimatedRps: 100, estimatedStorageGb: 50 });
            await api.getPerfScaleStatus(id); // triggers approval
            const result = await api.publish(id, {});
            expect(result.success).toBe(true);
        });
    });
});
//# sourceMappingURL=mock-client.test.js.map