import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup } from './test-helpers.js';
describe('E2E lifecycle', () => {
    describe('E2E-01: B2 model full lifecycle', () => {
        it('completes create → configure all → gate → publish flow', async () => {
            const api = new MockApiClient();
            // 1. Create B2 app
            const createResult = await runCommand(['create', 'B2LifecycleApp', '--model', 'B2', '--description', 'lifecycle test', '--format', 'json'], api);
            expect(createResult.exitCode).toBe(0);
            const created = JSON.parse(createResult.stdout);
            const id = created.identifier;
            expect(id).toBeDefined();
            // 2. Configure basic-info
            const biResult = await runCommand(['configure', 'basic-info', id, '--description', 'updated desc'], api);
            expect(biResult.exitCode).toBe(0);
            // 3. Configure team-service
            const tsResult = await runCommand(['configure', 'team-service', id, '--service-tree-id', 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', '--icm-team', 'DevX-Platform-Oncall'], api);
            expect(tsResult.exitCode).toBe(0);
            // 4. Configure repo
            const repoResult = await runCommand(['configure', 'repo', id, '--org', 'msft', '--project', 'devx', '--repo', 'onboarding-cli'], api);
            expect(repoResult.exitCode).toBe(0);
            // 5. Upload doc
            const docResult = await runCommand(['upload-doc', id, '--file', 'design.pdf', '--title', 'Design', '--format', 'json'], api);
            expect(docResult.exitCode).toBe(0);
            // 6. Configure runtime (completes setup)
            // Use API directly to avoid interactive confirm prompt
            await api.configureRuntime(id, { model: 'B2' });
            // 7. Verify status is now in Reviews
            const statusResult = await runCommand(['status', id, '--format', 'json'], api);
            expect(statusResult.exitCode).toBe(0);
            const status = JSON.parse(statusResult.stdout);
            expect(status.phase).toBe('Reviews');
            // 8. Check rings
            const ringsResult = await runCommand(['rings', id, '--format', 'json'], api);
            expect(ringsResult.exitCode).toBe(0);
            const rings = JSON.parse(ringsResult.stdout);
            expect(rings.length).toBe(11); // B2 has 11 rings
            expect(rings[0].name).toBe('SDFV2');
            expect(rings[0].status).toBe('InReview');
            // 9. Submit gates for SDFV2 (batch)
            const batchResult = await runCommand(['gate', 'submit', id, '--ring', 'SDFV2', '--batch',
                'DesignReview=https://a.com', 'SecurityReview=https://b.com',
                'PrivacyReview=https://c.com', 'ComplianceReview=https://d.com',
                'NetworkReview=https://e.com'], api);
            expect(batchResult.exitCode).toBe(0);
            // 10. Submit PerfScale for SDFV2
            const perfResult = await runCommand(['gate', 'perf-scale', id, '--ring', 'SDFV2', '--estimated-rps', '500', '--estimated-storage-gb', '100'], api);
            expect(perfResult.exitCode).toBe(0);
            // Trigger PerfScale approval
            await api.getPerfScaleStatus(id, 'SDFV2');
            // 11. Publish SDFV2
            const pubResult = await runCommand(['publish', id, '--ring', 'SDFV2'], api);
            expect(pubResult.exitCode).toBe(0);
            expect(pubResult.stdout).toContain('published');
            // 12. Verify SDFV2 is published and MSIT is now InReview
            const rings2 = JSON.parse((await runCommand(['rings', id, '--format', 'json'], api)).stdout);
            expect(rings2[0].status).toBe('Published');
            expect(rings2[1].status).toBe('InReview');
        });
    });
    describe('E2E-03: D model full lifecycle', () => {
        it('completes create → configure → gate → publish (no rings)', async () => {
            const api = new MockApiClient();
            // 1. Create D app
            const createResult = await runCommand(['create', 'DLifecycleApp', '--model', 'D', '--description', 'D model test', '--format', 'json'], api);
            expect(createResult.exitCode).toBe(0);
            const id = JSON.parse(createResult.stdout).identifier;
            // 2. Configure all setup steps
            await runCommand(['configure', 'basic-info', id, '--description', 'D app'], api);
            await runCommand(['configure', 'team-service', id, '--service-tree-id', 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', '--icm-team', 'DevX-Platform-Oncall'], api);
            await runCommand(['configure', 'repo', id, '--org', 'msft', '--project', 'devx', '--repo', 'd-app'], api);
            await runCommand(['upload-doc', id, '--file', 'design.pdf', '--title', 'Design', '--format', 'json'], api);
            await api.configureRuntime(id, { model: 'D' });
            // 3. Verify in Reviews
            const status = JSON.parse((await runCommand(['status', id, '--format', 'json'], api)).stdout);
            expect(status.phase).toBe('Reviews');
            // 4. Rings shows single Azure ring
            const rings = JSON.parse((await runCommand(['rings', id, '--format', 'json'], api)).stdout);
            expect(rings.length).toBe(1);
            expect(rings[0].name).toBe('Azure');
            // 5. Submit all gates (no --ring needed for D)
            await api.submitGate(id, { gate: 'DesignReview', url: 'https://a.com' });
            await api.submitGate(id, { gate: 'SecurityReview', url: 'https://b.com' });
            await api.submitGate(id, { gate: 'PrivacyReview', url: 'https://c.com' });
            await api.submitGate(id, { gate: 'ComplianceReview', url: 'https://d.com' });
            await api.submitPerfScale(id, { estimatedRps: 100, estimatedStorageGb: 50 });
            await api.getPerfScaleStatus(id);
            // 6. Publish (no --ring)
            const pubResult = await runCommand(['publish', id], api);
            expect(pubResult.exitCode).toBe(0);
            expect(pubResult.stdout).toContain('published');
        });
    });
    describe('E2E-04: Clone flow', () => {
        it('clones existing app and new app can continue onboarding', async () => {
            const api = new MockApiClient();
            // Setup source app
            const sourceId = await createApp(api, 'B2', 'SourceApp');
            await completeSetup(api, sourceId, 'B2');
            // Clone
            const cloneResult = await runCommand(['clone', sourceId, '--name', 'ClonedApp', '--format', 'json'], api);
            expect(cloneResult.exitCode).toBe(0);
            // Extract the cloned app identifier from the JSON portion of the output
            const jsonMatch = cloneResult.stdout.match(/\{[\s\S]*"identifier"\s*:\s*"([^"]+)"[\s\S]*\}/);
            expect(jsonMatch).not.toBeNull();
            const clonedId = jsonMatch[1];
            // Verify cloned app has Setup phase (repo/doc not copied)
            const statusResult = await runCommand(['status', clonedId, '--format', 'json'], api);
            const status = JSON.parse(statusResult.stdout);
            expect(status.phase).toBe('Setup');
            // Verify BasicInfo was cloned
            const basicInfo = status.setup.steps.find((s) => s.key === 'BasicInfo');
            expect(basicInfo?.status).toBe('Complete');
        });
    });
    describe('E2E-05: Next --dry-run guidance', () => {
        it('recommends correct next steps throughout lifecycle', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D', 'NextGuideApp');
            // Fresh app: next should recommend a setup action
            const r1 = await runCommand(['next', id, '--dry-run', '--format', 'json'], api);
            expect(r1.exitCode).toBe(0);
            const step1 = JSON.parse(r1.stdout);
            expect(step1.nextAction).toBeDefined();
            // Should be a configure action since BasicInfo already completed (via description in createApp)
            expect(step1.nextAction.type).toBeDefined();
            // Complete all setup
            await completeSetup(api, id, 'D');
            // Now next should recommend gate/review actions
            const r2 = await runCommand(['next', id, '--dry-run', '--format', 'json'], api);
            expect(r2.exitCode).toBe(0);
            const step2 = JSON.parse(r2.stdout);
            expect(step2.nextAction).toBeDefined();
            expect(step2.command).toContain('gate');
        });
    });
});
//# sourceMappingURL=e2e-lifecycle.test.js.map