import { Command } from 'commander';
import { MockApiClient } from '../../api/mock-client.js';
import type { GateName, RingName } from '../../types/index.js';
export interface RunResult {
    exitCode: number | null;
    stdout: string;
    stderr: string;
}
/**
 * Create a fresh CLI program with all commands registered.
 * Mocks process.exit so tests don't terminate.
 */
export declare function createTestProgram(api?: MockApiClient): {
    program: Command;
    api: MockApiClient;
};
/**
 * Run a CLI command string and capture output.
 * Returns stdout, stderr, and exit code.
 */
export declare function runCommand(args: string[], api?: MockApiClient): Promise<RunResult>;
/** Create an app and return its id, using the API directly */
export declare function createApp(api: MockApiClient, model?: 'B2' | 'D', name?: string): Promise<string>;
/** Complete all setup steps for an app */
export declare function completeSetup(api: MockApiClient, id: string, model?: 'B2' | 'D'): Promise<void>;
/** Complete all gates for a D model app */
export declare function completeAllDGates(api: MockApiClient, id: string): Promise<void>;
/** Complete all gates for a B2 ring */
export declare function completeAllGates(api: MockApiClient, id: string, ring: RingName): Promise<void>;
/** Complete a single gate for a B2 ring */
export declare function completeGate(api: MockApiClient, id: string, gate: GateName, ring?: RingName): Promise<void>;
//# sourceMappingURL=test-helpers.d.ts.map