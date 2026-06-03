import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup } from './test-helpers.js';
describe('rings command', () => {
    it('R-01: B2 model shows multi-ring topology', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'B2');
        await completeSetup(api, id, 'B2');
        const result = await runCommand(['rings', id], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('SDFV2');
        expect(result.stdout).toContain('MSIT');
    });
    it('R-02: D model shows single ring', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'D');
        await completeSetup(api, id, 'D');
        const result = await runCommand(['rings', id], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('Azure');
        expect(result.stdout).toContain('single ring');
    });
    it('R-03: --format json outputs rings JSON', async () => {
        const api = new MockApiClient();
        const id = await createApp(api, 'D');
        await completeSetup(api, id, 'D');
        const result = await runCommand(['rings', id, '--format', 'json'], api);
        expect(result.exitCode).toBe(0);
        const parsed = JSON.parse(result.stdout);
        expect(Array.isArray(parsed)).toBe(true);
        expect(parsed[0].name).toBe('Azure');
    });
});
//# sourceMappingURL=rings.test.js.map