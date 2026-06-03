import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup, completeAllGates } from './test-helpers.js';
describe('advance command', () => {
    it('A-01: fails for D model apps', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'D');
        await completeSetup(api, id, 'D');
        const result = await runCommand(['advance', id], api);
        expect(result.exitCode).toBe(1);
        expect(result.stderr).toContain('B2 model');
    });
    it('A-02: fails if setup incomplete', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        // Don't complete setup
        const result = await runCommand(['advance', id], api);
        expect(result.exitCode).toBe(2);
        expect(result.stderr).toContain('Setup');
    });
    it('A-03: shows pending gates if current ring not ready', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        await completeSetup(api, id, 'B2');
        // SDFV2 has gates but none completed
        const result = await runCommand(['advance', id], api);
        expect(result.exitCode).toBe(2);
        expect(result.stdout).toContain('SDFV2');
        expect(result.stdout).toContain('pending');
    });
    it('A-04: publishes current ring and shows next ring info', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        await completeSetup(api, id, 'B2');
        await completeAllGates(api, id, 'SDFV2');
        const result = await runCommand(['advance', id, '--non-interactive', '--security-url', 'https://sec.com', '--privacy-url', 'https://priv.com', '--rps', '100', '--storage-gb', '10'], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('SDFV2 published');
        expect(result.stdout).toContain('MSIT');
        expect(result.stdout).toContain('Auto-carried');
    });
    it('A-05: shows completion when all rings published', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        await completeSetup(api, id, 'B2');
        // Publish all rings
        for (const ring of ['SDFV2', 'MSIT', 'WW', 'GCCModerate', 'GCCHigh', 'DOD', 'Gallatin', 'BleuSC11', 'DelosSC12', 'AG08', 'AG09']) {
            await completeAllGates(api, id, ring);
            await api.publish(id, { ring });
        }
        const result = await runCommand(['advance', id], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('complete');
    });
});
//# sourceMappingURL=advance.test.js.map