import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup } from './test-helpers.js';
describe('gate commands', () => {
    describe('gate submit', () => {
        it('G-01: submits single gate for D model', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['gate', 'submit', id, '--gate', 'DesignReview', '--description', 'Adding new endpoints'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('DesignReview');
        });
        it('G-03: fails without required params', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['gate', 'submit', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
        it('G-02: batch submits multiple gates', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['gate', 'submit', id, '--batch', 'DesignReview=https://a.com', 'SecurityReview=https://b.com'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('DesignReview');
            expect(result.stdout).toContain('SecurityReview');
        });
    });
    describe('gate perf-scale', () => {
        it('G-06: submits perf-scale request', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['gate', 'perf-scale', id, '--estimated-rps', '100', '--estimated-storage-gb', '50'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('PerfScale request submitted');
        });
        it('G-missing-rps: fails without --estimated-rps', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['gate', 'perf-scale', id, '--estimated-storage-gb', '50'], api);
            expect(result.exitCode).toBe(1);
        });
    });
});
//# sourceMappingURL=gate.test.js.map