import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp } from './test-helpers.js';
describe('configure commands', () => {
    describe('basic-info', () => {
        it('CF-01: configures with all flags', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'basic-info', id, '--description', 'new desc'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('BasicInfo configured');
        });
        it('CF-02: fails in non-interactive without description', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'basic-info', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
    });
    describe('team-service', () => {
        it('CF-03: configures with all flags', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'team-service', id, '--service-tree-id', 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', '--icm-team', 'DevX-Platform-Oncall'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('Team & Service configured');
        });
        it('CF-04: fails in non-interactive without required params', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'team-service', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
    });
    describe('repo', () => {
        it('CF-07: configures with all flags', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'repo', id, '--org', 'msft', '--project', 'devx', '--repo', 'cli'], api);
            expect(result.exitCode).toBe(0);
            expect(result.stdout).toContain('Code repository configured');
        });
        it('CF-08: fails in non-interactive without required params', async () => {
            const api = new MockApiClient();
            const id = await createApp(api);
            const result = await runCommand(['configure', 'repo', id, '--non-interactive'], api);
            expect(result.exitCode).toBe(1);
        });
    });
});
//# sourceMappingURL=configure.test.js.map