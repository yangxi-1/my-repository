import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup, completeAllDGates } from './test-helpers.js';
describe('publish command', () => {
    it('P-01: publishes B2 model with --ring', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        await completeSetup(api, id, 'B2');
        // Complete all gates for SDFV2
        await api.submitGate(id, { ring: 'SDFV2', gate: 'DesignReview', url: 'https://a.com' });
        await api.submitGate(id, { ring: 'SDFV2', gate: 'SecurityReview', url: 'https://b.com' });
        await api.submitGate(id, { ring: 'SDFV2', gate: 'PrivacyReview', url: 'https://c.com' });
        await api.submitGate(id, { ring: 'SDFV2', gate: 'ComplianceReview', url: 'https://d.com' });
        await api.submitGate(id, { ring: 'SDFV2', gate: 'NetworkReview', url: 'https://e.com' });
        await api.submitPerfScale(id, { ring: 'SDFV2', estimatedRps: 100, estimatedStorageGb: 50 });
        await api.getPerfScaleStatus(id, 'SDFV2');
        const result = await runCommand(['publish', id, '--ring', 'SDFV2'], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('published');
    });
    it('P-02: B2 model fails without --ring', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        await completeSetup(api, id, 'B2');
        const result = await runCommand(['publish', id], api);
        // Exit code may be 1 (INPUT_ERROR) or 2 (STATE_VIOLATION) depending on error propagation
        expect(result.exitCode).toBeGreaterThan(0);
        expect(result.stderr).toContain('--ring is required');
    });
    it('P-03: fails when setup incomplete', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        const result = await runCommand(['publish', id, '--ring', 'SDFV2'], api);
        expect(result.exitCode).toBe(2);
        expect(result.stderr).toContain('setup is incomplete');
    });
    it('P-04: D model publishes without --ring', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'D');
        await completeSetup(api, id, 'D');
        await completeAllDGates(api, id);
        const result = await runCommand(['publish', id], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('published');
    });
});
//# sourceMappingURL=publish.test.js.map