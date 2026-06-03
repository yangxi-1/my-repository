import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { MockApiClient } from '../../adapters/api/mock-client.js';
import { createApp, completeSetup } from './test-helpers.js';
import { Command } from 'commander';
import { registerWatchCommand } from '../watch.js';
import { addGlobalOptions } from '../../runtime/globals.js';

describe('watch command', () => {
  let exitSpy: ReturnType<typeof vi.spyOn>;
  let logSpy: ReturnType<typeof vi.spyOn>;
  let errSpy: ReturnType<typeof vi.spyOn>;
  let writeSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    vi.useFakeTimers();
    logSpy = vi.spyOn(console, 'log').mockImplementation(() => {});
    errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    writeSpy = vi.spyOn(process.stdout, 'write').mockImplementation(() => true);
    exitSpy = vi.spyOn(process, 'exit').mockImplementation((code?: any) => {
      throw new Error(`process.exit(${code})`);
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    logSpy.mockRestore();
    errSpy.mockRestore();
    writeSpy.mockRestore();
    exitSpy.mockRestore();
  });

  function createWatchProgram(api: MockApiClient) {
    const program = new Command();
    program
      .name('devx app')
      .option('--format <format>', '', 'text')
      .option('--non-interactive', '', false)
      .option('--verbose', '', false);
    program.exitOverride();
    registerWatchCommand(program, api);
    return program;
  }

  it('W-01: polls status and outputs', async () => {
    const api = new MockApiClient();
    const id = await createApp(api);

    const program = createWatchProgram(api);
    // Start watch (don't await — it runs forever)
    const watchPromise = program.parseAsync(['node', 'devx', 'watch', id, '--interval', '10']);

    // Let the first refresh execute
    await vi.advanceTimersByTimeAsync(100);

    // Verify it outputs status info
    const allOutput = logSpy.mock.calls.map((c: any[]) => c.join(' ')).join('\n');
    expect(allOutput).toContain('Watching');
  });

  it('W-02: interval < 10 is clamped to 10', async () => {
    const api = new MockApiClient();
    const id = await createApp(api);

    const program = createWatchProgram(api);
    const watchPromise = program.parseAsync(['node', 'devx', 'watch', id, '--interval', '3']);

    await vi.advanceTimersByTimeAsync(100);

    // Check the output says refresh every 10s (clamped from 3)
    const allOutput = logSpy.mock.calls.map((c: any[]) => c.join(' ')).join('\n');
    expect(allOutput).toContain('10s');
  });
});
