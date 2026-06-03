import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup } from './test-helpers.js';
describe('edge cases', () => {
    describe('B2 Ring locking', () => {
        it('cannot submit gate to locked ring (previous ring not published)', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'B2');
            await completeSetup(api, id, 'B2');
            // MSIT is locked (SDFV2 not published yet)
            const result = await runCommand(['gate', 'submit', id, '--ring', 'MSIT', '--gate', 'DesignReview', '--description', 'Test changes'], api);
            expect(result.exitCode).toBeGreaterThan(0);
            expect(result.stderr).toContain('RING_LOCKED');
        });
        it('cannot publish locked ring', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'B2');
            await completeSetup(api, id, 'B2');
            // Try to publish MSIT directly (SDFV2 not published)
            const result = await runCommand(['publish', id, '--ring', 'MSIT'], api);
            expect(result.exitCode).toBe(2); // STATE_VIOLATION
            expect(result.stderr).toContain('locked');
        });
        it('second ring unlocks after first is published', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'B2');
            await completeSetup(api, id, 'B2');
            // Complete and publish SDFV2
            await api.submitGate(id, { ring: 'SDFV2', gate: 'DesignReview', url: 'https://a.com' });
            await api.submitGate(id, { ring: 'SDFV2', gate: 'SecurityReview', url: 'https://b.com' });
            await api.submitGate(id, { ring: 'SDFV2', gate: 'PrivacyReview', url: 'https://c.com' });
            await api.submitGate(id, { ring: 'SDFV2', gate: 'ComplianceReview', url: 'https://d.com' });
            await api.submitGate(id, { ring: 'SDFV2', gate: 'NetworkReview', url: 'https://e.com' });
            await api.submitPerfScale(id, { ring: 'SDFV2', estimatedRps: 100, estimatedStorageGb: 50 });
            await api.getPerfScaleStatus(id, 'SDFV2');
            await api.publish(id, { ring: 'SDFV2' });
            // Now MSIT should be accessible
            const result = await runCommand(['gate', 'submit', id, '--ring', 'MSIT', '--gate', 'DesignReview', '--description', 'Test changes'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('DesignReview');
        });
    });
    describe('PerfScale redirect', () => {
        it('submitGate for PerfScale returns error pointing to perf-scale command', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['gate', 'submit', id, '--gate', 'PerfScale', '--url', 'https://perf.com'], api);
            expect(result.exitCode).toBeGreaterThan(0);
            expect(result.stderr).toContain('perf-scale');
        });
    });
    describe('Publish with incomplete gates', () => {
        it('publish fails when not all gates are completed', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            // Submit only one gate, leave the rest
            await api.submitGate(id, { gate: 'DesignReview', url: 'https://a.com' });
            const result = await runCommand(['publish', id], api);
            expect(result.exitCode).toBe(2); // STATE_VIOLATION
            expect(result.stderr).toContain('not completed');
        });
    });
    describe('App ID prefix matching', () => {
        it('status works with 8-char prefix of full id', async () => {
            const api = new MockApiClient();
            const fullId = await createApp(api, 'B2', 'PrefixTestApp');
            const prefix = fullId.slice(0, 8);
            const result = await runCommand(['status', prefix, '--format', 'json'], api);
            expect(result.exitCode).toBe(0);
            const parsed = JSON.parse(result.stdout);
            expect(parsed.entityId).toBe(fullId);
            expect(parsed.entityName).toBe('PrefixTestApp');
        });
        it('configure works with prefix id', async () => {
            const api = new MockApiClient();
            const fullId = await createApp(api, 'B2', 'PrefixConfigApp');
            const prefix = fullId.slice(0, 8);
            const result = await runCommand(['configure', 'basic-info', prefix, '--description', 'via prefix'], api);
            expect(result.exitCode).toBe(0);
            // Verify change took effect
            const status = await api.getStatus(fullId);
            expect(status.setup.steps.find(s => s.key === 'BasicInfo')?.missing).toEqual([]);
        });
    });
    describe('Backend error handling', () => {
        it('status handles non-NOT_FOUND errors as backend error', async () => {
            const api = new MockApiClient();
            api.getStatus = async () => { throw { code: 'TIMEOUT', message: 'Request timed out' }; };
            const result = await runCommand(['status', 'some-id'], api);
            expect(result.exitCode).toBe(3); // BACKEND_ERROR
            expect(result.stderr).toContain('Request timed out');
        });
    });
});
//# sourceMappingURL=edge-cases.test.js.map