import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand } from './test-helpers.js';
describe('create command', () => {
    it('C-01: creates app with all flags', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['create', 'MyApp', '--model', 'B2', '--description', 'test desc'], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('created');
    });
    it('C-02: fails in non-interactive mode when name is missing', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['create', '--model', 'B2', '--description', 'x', '--non-interactive'], api);
        // Commander will error because [name] is optional but --model gets consumed
        // The command should detect missing name in non-interactive
        // Actually name is optional arg, so it becomes undefined
        expect(result.exitCode).not.toBe(0);
    });
    it('C-03: --format json outputs valid JSON', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['create', 'JsonApp', '--model', 'D', '--description', 'desc', '--format', 'json'], api);
        expect(result.exitCode).toBe(0);
        expect(() => JSON.parse(result.stdout)).not.toThrow();
        const parsed = JSON.parse(result.stdout);
        expect(parsed.identifier).toBeDefined();
    });
    it('ERR-05: invalid model value rejected', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['create', 'BadModel', '--model', 'X', '--description', 'desc', '--non-interactive'], api);
        expect(result.exitCode).toBe(1);
        expect(result.stderr).toContain('Invalid model');
    });
});
//# sourceMappingURL=create.test.js.map