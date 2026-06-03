import { Command } from 'commander';
import { vi } from 'vitest';
import { MockApiClient } from '../../api/mock-client.js';
import { registerCreateCommand } from '../create.js';
import { registerStatusCommand } from '../status.js';
import { registerConfigureCommand } from '../configure/index.js';
import { registerUploadDocCommand } from '../upload-doc.js';
import { registerGateCommand } from '../gate/index.js';
import { registerPublishCommand } from '../publish.js';
import { registerRingsCommand } from '../rings.js';
import { registerWatchCommand } from '../watch.js';
import { registerNextCommand } from '../next.js';
import { registerCloneCommand } from '../clone.js';
import { registerAdvanceCommand } from '../advance.js';
/**
 * Create a fresh CLI program with all commands registered.
 * Mocks process.exit so tests don't terminate.
 */
export function createTestProgram(api) {
    const client = api || new MockApiClient();
    const program = new Command();
    program
        .name('devx app')
        .version('0.1.0')
        .option('--format <format>', 'Output format', 'text')
        .option('--non-interactive', 'Fail fast', false)
        .option('--verbose', 'Debug', false);
    program.exitOverride();
    registerCreateCommand(program, client);
    registerStatusCommand(program, client);
    registerConfigureCommand(program, client);
    registerUploadDocCommand(program, client);
    registerGateCommand(program, client);
    registerPublishCommand(program, client);
    registerRingsCommand(program, client);
    registerWatchCommand(program, client);
    registerNextCommand(program, client);
    registerCloneCommand(program, client);
    registerAdvanceCommand(program, client);
    return { program, api: client };
}
/**
 * Run a CLI command string and capture output.
 * Returns stdout, stderr, and exit code.
 */
export async function runCommand(args, api) {
    const { program } = createTestProgram(api);
    const stdoutLogs = [];
    const stderrLogs = [];
    let exitCode = null;
    const logSpy = vi.spyOn(console, 'log').mockImplementation((...a) => {
        stdoutLogs.push(a.map(String).join(' '));
    });
    const errSpy = vi.spyOn(console, 'error').mockImplementation((...a) => {
        stderrLogs.push(a.map(String).join(' '));
    });
    const exitSpy = vi.spyOn(process, 'exit').mockImplementation((code) => {
        exitCode = code ?? 0;
        throw new Error(`process.exit(${code})`);
    });
    try {
        await program.parseAsync(['node', 'devx', ...args]);
    }
    catch (e) {
        // process.exit mock or commander exitOverride
        if (!e.message?.startsWith('process.exit')) {
            // commander error (e.g., missing arg)
            if (e.exitCode !== undefined) {
                exitCode = e.exitCode;
            }
        }
    }
    finally {
        logSpy.mockRestore();
        errSpy.mockRestore();
        exitSpy.mockRestore();
    }
    return {
        exitCode: exitCode ?? 0,
        stdout: stdoutLogs.join('\n'),
        stderr: stderrLogs.join('\n'),
    };
}
/** Create an app and return its id, using the API directly */
export async function createApp(api, model = 'B2', name) {
    const result = await api.createApp({
        name: name || `test-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        model,
        description: 'test description',
    });
    return result.identifier;
}
/** Complete all setup steps for an app */
export async function completeSetup(api, id, model = 'B2') {
    await api.configureBasicInfo(id, { description: 'desc' });
    await api.configureTeamService(id, { serviceTreeId: 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', icmTeam: 'TestTeam' });
    await api.configureRuntime(id, { model });
    await api.configureRepo(id, { org: 'org', project: 'proj', repo: 'repo' });
    await api.uploadDoc(id, { filePath: 'fake.pdf', title: 'Design Doc' });
}
/** Complete all gates for a D model app */
export async function completeAllDGates(api, id) {
    await api.submitGate(id, { gate: 'DesignReview', url: 'https://a.com' });
    await api.submitGate(id, { gate: 'SecurityReview', url: 'https://b.com' });
    await api.submitGate(id, { gate: 'PrivacyReview', url: 'https://c.com' });
    await api.submitGate(id, { gate: 'ComplianceReview', url: 'https://d.com' });
    await api.submitPerfScale(id, { estimatedRps: 100, estimatedStorageGb: 50 });
    await api.getPerfScaleStatus(id); // triggers approval
}
/** Complete all gates for a B2 ring */
export async function completeAllGates(api, id, ring) {
    // Mock client uses B2_GATES for all rings: Design, Security, Privacy, Compliance, PerfScale, Network
    const ALL_GATES = ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'NetworkReview'];
    for (const gate of ALL_GATES) {
        await api.submitGate(id, {
            ring, gate,
            url: `https://test.com/${gate}`,
            virtualDirectory: gate === 'NetworkReview' ? 'TestSvc' : undefined,
        });
    }
    // PerfScale uses separate flow: submit + poll to trigger mock approval
    await api.submitPerfScale(id, { ring, estimatedRps: 100, estimatedStorageGb: 50 });
    await api.getPerfScaleStatus(id, ring);
}
/** Complete a single gate for a B2 ring */
export async function completeGate(api, id, gate, ring) {
    if (gate === 'PerfScale') {
        await api.submitPerfScale(id, { ring, estimatedRps: 100, estimatedStorageGb: 50 });
        await api.getPerfScaleStatus(id, ring);
    }
    else {
        await api.submitGate(id, {
            ring, gate,
            url: `https://test.com/${gate}`,
            virtualDirectory: gate === 'NetworkReview' ? 'TestSvc' : undefined,
        });
    }
}
//# sourceMappingURL=test-helpers.js.map