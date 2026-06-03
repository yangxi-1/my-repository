import { describe, it, expect, vi, beforeEach } from 'vitest';
import { runCommand } from './test-helpers.js';
import { MockApiClient } from '../../adapters/api/mock-client.js';

const axiosGet = vi.fn();

vi.mock('axios', () => ({
  default: {
    get: axiosGet,
  },
}));

describe('doctor command', () => {
  beforeEach(() => {
    axiosGet.mockReset();
    axiosGet.mockResolvedValue({ status: 200 });
  });
  it('runs health checks and outputs results', async () => {
    const api = new MockApiClient();
    const result = await runCommand(['doctor'], api);

    expect(result.exitCode).toBe(0);
    expect(result.stdout).toContain('Node.js version');
    expect(axiosGet).toHaveBeenCalled();
  });

  it('--format json outputs structured JSON', async () => {
    const api = new MockApiClient();
    const result = await runCommand(['doctor', '--format', 'json'], api);

    expect(result.exitCode).toBe(0);
    const checks = JSON.parse(result.stdout);
    expect(Array.isArray(checks)).toBe(true);
    expect(axiosGet).toHaveBeenCalled();
    expect(checks.length).toBeGreaterThan(0);
    expect(checks[0]).toHaveProperty('name');
    expect(checks[0]).toHaveProperty('status');
  });
});
