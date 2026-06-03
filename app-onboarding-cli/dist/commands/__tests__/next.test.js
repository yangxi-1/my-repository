import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp } from './test-helpers.js';
describe('next command', () => {
    it('N-01: --dry-run shows recommended command', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['next', id, '--dry-run'], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('Next action');
        expect(result.stdout).toContain('Would run');
    });
    it('N-03: refuses --non-interactive', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['next', id, '--non-interactive'], api);
        expect(result.exitCode).toBe(1);
        expect(result.stderr).toContain('inherently interactive');
    });
    it('N-01b: --dry-run --format json outputs JSON', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['next', id, '--dry-run', '--format', 'json'], api);
        expect(result.exitCode).toBe(0);
        const parsed = JSON.parse(result.stdout);
        expect(parsed.nextAction).toBeDefined();
        expect(parsed.nextAction.type).toBeDefined();
        expect(parsed.command).toBeDefined();
    });
    it('ERR-01: fails for non-existent id', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['next', 'nonexistent', '--dry-run'], api);
        expect(result.exitCode).toBe(1);
        expect(result.stderr).toContain('not found');
    });
});
//# sourceMappingURL=next.test.js.map