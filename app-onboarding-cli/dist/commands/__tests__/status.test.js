import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp } from './test-helpers.js';
describe('status command', () => {
    it('S-01: shows status for valid id', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['status', id], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('Setup Steps');
    });
    it('S-02: fails for non-existent id', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['status', 'non-existent'], api);
        expect(result.exitCode).toBe(1);
        expect(result.stderr).toContain('not found');
    });
    it('S-03: --format json outputs valid JSON', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['status', id, '--format', 'json'], api);
        expect(result.exitCode).toBe(0);
        const parsed = JSON.parse(result.stdout);
        expect(parsed.entityId).toBe(id);
        expect(parsed.setup).toBeDefined();
        expect(parsed.setup.steps).toBeDefined();
    });
});
//# sourceMappingURL=status.test.js.map