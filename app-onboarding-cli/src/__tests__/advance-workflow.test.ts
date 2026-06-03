import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { MockApiClient } from '../adapters/api/mock-client.js';
import { B2_RING_ORDER } from '../domain/ring-topology.js';
import {
  runCommand,
  createApp,
  completeSetup,
  completeAllGates,
} from '../commands/__tests__/test-helpers.js';

describe('advance workflow', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('rejects non-B2 apps', async () => {
    const api = new MockApiClient();
    const id = await createApp(api, 'D');
    await completeSetup(api, id, 'D');

    const result = await runCommand(['advance', id], api);

    expect(result.exitCode).toBe(1);
    expect(result.stderr).toContain('B2 model');
  });

  it('rejects apps in Setup phase', async () => {
    const api = new MockApiClient();
    const id = await createApp(api, 'B2');

    const result = await runCommand(['advance', id], api);

    expect(result.exitCode).toBe(2);
    expect(result.stderr).toContain('Setup is not complete');
  });

  it('publishes SDFV2 and prepares MSIT', async () => {
    const api = new MockApiClient();
    const id = await createApp(api, 'B2');
    await completeSetup(api, id, 'B2');
    await completeAllGates(api, id, 'SDFV2');

    const result = await runCommand([
      'advance',
      id,
      '--non-interactive',
      '--security-url', 'https://reviews.example/security/msit',
      '--privacy-url', 'https://reviews.example/privacy/msit',
      '--rps', '100',
      '--storage-gb', '25',
    ], api);

    const status = await api.getStatus(id);
    const sdfv2 = status.rings.find(ring => ring.name === 'SDFV2');
    const msit = status.rings.find(ring => ring.name === 'MSIT');

    expect(result.exitCode).toBe(0);
    expect(result.stdout).toContain('SDFV2 published');
    expect(result.stdout).toContain('Next Ring: MSIT');
    expect(sdfv2?.status).toBe('Published');
    expect(msit?.status).toBe('InReview');
    expect(msit?.gates.find(gate => gate.name === 'DesignReview')?.status).toBe('Completed');
    expect(msit?.gates.find(gate => gate.name === 'NetworkReview')?.status).toBe('Completed');
    expect(msit?.gates.find(gate => gate.name === 'SecurityReview')?.status).toBe('Completed');
    expect(msit?.gates.find(gate => gate.name === 'PrivacyReview')?.status).toBe('Completed');
  });

  it('advance with --auto-gates auto-submits trust gates for the next ring', async () => {
    const api = new MockApiClient();
    const id = await createApp(api, 'B2');
    await completeSetup(api, id, 'B2');
    await completeAllGates(api, id, 'SDFV2');

    const result = await runCommand([
      'advance',
      id,
      '--non-interactive',
      '--auto-gates',
    ], api);

    const status = await api.getStatus(id);
    const msit = status.rings.find(ring => ring.name === 'MSIT');

    expect(result.exitCode).toBe(0);
    expect(result.stdout).toContain('Auto-submitted');
    expect(msit?.gates.find(gate => gate.name === 'SecurityReview')?.status).toBe('Completed');
    expect(msit?.gates.find(gate => gate.name === 'PrivacyReview')?.status).toBe('Completed');
    expect(msit?.gates.find(gate => gate.name === 'PerfScale')?.status).toBe('NotStarted');
  });

  it('advance at final ring shows completion message', async () => {
    const api = new MockApiClient();
    const id = await createApp(api, 'B2');
    await completeSetup(api, id, 'B2');

    for (const ring of B2_RING_ORDER.slice(0, -1)) {
      await completeAllGates(api, id, ring);
      await api.publish(id, { ring });
    }

    await completeAllGates(api, id, 'AG09');

    const result = await runCommand(['advance', id, '--non-interactive'], api);
    const status = await api.getStatus(id);

    expect(result.exitCode).toBe(0);
    expect(result.stdout).toContain('No more rings to advance to');
    expect(status.phase).toBe('Completed');
  });
});
