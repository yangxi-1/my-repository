import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp, completeSetup } from './test-helpers.js';
describe('clone command', () => {
    it('CL-01: clones app with --name', async () => {
        const api = new MockApiClient();
        const sourceId = await createApp(api, 'B2', 'SourceApp');
        await completeSetup(api, sourceId, 'B2');
        const result = await runCommand(['clone', sourceId, '--name', 'ClonedApp', '--format', 'json'], api);
        expect(result.exitCode).toBe(0);
        // Check JSON output includes clone info
        const lines = result.stdout.split('\n');
        // Find the JSON output (skip non-JSON lines like "Cloning from...")
        const jsonLines = lines.filter(l => {
            try {
                JSON.parse(l);
                return true;
            }
            catch {
                return false;
            }
        });
        // stdout may have console.log lines before the JSON
        expect(result.stdout).toContain('stepsCloned');
    });
    it('CL-03: fails for invalid source id', async () => {
        const api = new MockApiClient();
        const result = await runCommand(['clone', 'invalid-source', '--name', 'NewApp'], api);
        expect(result.exitCode).toBe(3);
        expect(result.stderr).toContain('not found');
    });
    it('CL-missing-name: fails without --name', async () => {
        const api = new MockApiClient();
        const sourceId = await createApp(api, 'B2', 'Source2');
        const result = await runCommand(['clone', sourceId], api);
        expect(result.exitCode).toBe(1);
        expect(result.stderr).toContain('--name is required');
    });
    it('CL-04: always skips repo and document', async () => {
        const api = new MockApiClient();
        const sourceId = await createApp(api, 'D', 'SourceD');
        await completeSetup(api, sourceId, 'D');
        const result = await runCommand(['clone', sourceId, '--name', 'CloneD'], api);
        expect(result.exitCode).toBe(0);
        expect(result.stdout).toContain('CodeRepo');
        expect(result.stdout).toContain('skipped');
        expect(result.stdout).toContain('Document');
    });
});
//# sourceMappingURL=clone.test.js.map