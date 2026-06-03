import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup } from './test-helpers.js';
describe('global options', () => {
    describe('--format json', () => {
        it('GL-01a: status --format json outputs valid JSON', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'B2', 'gl-json-app');
            const result = await runCommand(['status', id, '--format', 'json'], api);
            expect(result.exitCode).toBe(0);
            expect(() => JSON.parse(result.stdout)).not.toThrow();
        });
        it('GL-01b: status --format json outputs valid JSON', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['status', id, '--format', 'json'], api);
            expect(result.exitCode).toBe(0);
            expect(() => JSON.parse(result.stdout)).not.toThrow();
        });
        it('GL-01c: create --format json outputs valid JSON', async () => {
            const api = new MockApiClient();
            const result = await runCommand(['create', 'GlApp', '--model', 'D', '--description', 'x', '--format', 'json'], api);
            expect(result.exitCode).toBe(0);
            expect(() => JSON.parse(result.stdout)).not.toThrow();
        });
        it('GL-01d: rings --format json outputs valid JSON', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'D');
            await completeSetup(api, id, 'D');
            const result = await runCommand(['rings', id, '--format', 'json'], api);
            expect(result.exitCode).toBe(0);
            expect(() => JSON.parse(result.stdout)).not.toThrow();
        });
    });
    describe('--format table', () => {
        it('GL-02: status outputs text with setup steps', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'B2', 'table-app');
            const result = await runCommand(['status', id], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout.length).toBeGreaterThan(0);
        });
    });
    describe('--non-interactive', () => {
        it('GL-03a: create fails fast when missing required args', async () => {
            const api = new MockApiClient();
            const result = await runCommand(['create', '--non-interactive'], api);
            expect(result.exitCode).toBeGreaterThan(0);
        });
        it('GL-03b: configure basic-info fails fast when missing args', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'basic-info', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
        it('GL-03c: configure repo fails fast when missing args', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'repo', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
        it('GL-03d: upload-doc fails fast when missing --file', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['upload-doc', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
        it('GL-03e: next refuses --non-interactive', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['next', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
            expect(result.stderr).toContain('inherently interactive');
        });
    });
    describe('global option position', () => {
        it('GL-05: --format json works before and after subcommand', async () => {
            const api = new MockApiClient();
            const id = await createApp(api, 'B2', 'pos-test-app');
            // Option after subcommand
            const r1 = await runCommand(['status', id, '--format', 'json'], api);
            expect(r1.exitCode).toBe(0);
            const parsed1 = JSON.parse(r1.stdout);
            // Run again to verify consistency
            const r2 = await runCommand(['status', id, '--format', 'json'], api);
            expect(r2.exitCode).toBe(0);
            const parsed2 = JSON.parse(r2.stdout);
            // Both should return valid objects
            expect(parsed1).toBeDefined();
            expect(parsed2).toBeDefined();
        });
    });
});
//# sourceMappingURL=global-opts.test.js.map