import { describe, it, expect } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { runCommand, createApp } from './test-helpers.js';
describe('upload-doc command', () => {
    it('UD-01: uploads with all flags', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['upload-doc', id, '--file', './test.pdf', '--title', 'My Doc', '--format', 'json'], api);
        expect(result.exitCode).toBe(0);
        const parsed = JSON.parse(result.stdout);
        expect(parsed.success).toBe(true);
    });
    it('UD-02: fails in non-interactive without --file', async () => {
        const api = new MockApiClient();
        const id = await createApp(api);
        const result = await runCommand(['upload-doc', id, '--non-interactive'], api);
        expect(result.exitCode).toBe(1);
    });
});
//# sourceMappingURL=upload-doc.test.js.map