import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../utils/globals.js';
import { EXIT_INPUT_ERROR, EXIT_STATE_VIOLATION, EXIT_BACKEND_ERROR } from '../utils/exit-codes.js';
import { promptConfirm, promptInput } from '../ui/prompts.js';
/**
 * B2 ring gate definitions — which gates are required per ring.
 * Matches AppB2Flow.cs in the backend.
 */
const B2_RING_GATES = {
    SDFV2: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'NetworkReview'],
    MSIT: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'PerfScale', 'NetworkReview'],
    WW: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    GCCModerate: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    GCCHigh: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    DOD: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    Gallatin: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    BleuSC11: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    DelosSC12: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    AG08: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
    AG09: ['DesignReview', 'SecurityReview', 'PrivacyReview', 'ComplianceReview', 'PerfScale', 'NetworkReview'],
};
/**
 * Gates that auto-carry to subsequent rings (don't need re-submission):
 * - DesignReview: backend auto-creates and auto-approves for subsequent rings
 * - NetworkReview: ring-agnostic (global config, approved once for all rings)
 */
const AUTO_CARRY_GATES = ['DesignReview', 'NetworkReview'];
/**
 * Gates that need per-ring submission (ring-specific ToDo with "{gate}_{ring}" naming)
 */
const PER_RING_GATES = ['SecurityReview', 'PrivacyReview', 'ComplianceReview'];
/** Gate submission guidance for trust gates */
const TRUST_GATE_HINTS = {
    SecurityReview: 'Link to TARA security assessment (e.g. https://aka.ms/tara)',
    PrivacyReview: 'Link to CELA privacy assessment (e.g. https://aka.ms/privacy)',
    ComplianceReview: 'Link to compliance review document',
};
/** B2 ring order */
const B2_RING_ORDER = [
    'SDFV2', 'MSIT', 'WW',
    'GCCModerate', 'GCCHigh', 'DOD',
    'Gallatin', 'BleuSC11', 'DelosSC12',
    'AG08', 'AG09',
];
export function registerAdvanceCommand(program, api) {
    const cmd = program
        .command('advance')
        .description('Advance to the next ring — publish current ring and prepare gates for the next')
        .argument('<id>', 'App ID or Identifier')
        .option('--security-url <url>', 'Security assessment URL for trust gate')
        .option('--privacy-url <url>', 'Privacy assessment URL for trust gate')
        .option('--compliance-url <url>', 'Compliance assessment URL for trust gate')
        .option('--rps <number>', 'Estimated RPS for PerfScale gate', parseInt)
        .option('--storage-gb <number>', 'Estimated storage (GB) for PerfScale gate', parseInt);
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        const interactive = isInteractive(globalOpts);
        try {
            // Step 1: Get current status
            const status = await api.getStatus(id);
            if (status.model !== 'B2') {
                console.error(chalk.red('Error: advance is only for B2 model apps.'));
                console.error(chalk.dim('Model D apps have a single ring — use "devx publish" directly.'));
                process.exit(EXIT_INPUT_ERROR);
            }
            if (status.phase === 'Setup') {
                console.error(chalk.red('Error: Setup is not complete. Finish configure steps first.'));
                process.exit(EXIT_STATE_VIOLATION);
            }
            // Find the current ring (first non-Published, non-Locked ring)
            const currentRing = status.rings.find(r => r.status === 'InReview' || r.status === 'ReviewComplete');
            const publishedRings = status.rings.filter(r => r.status === 'Published');
            if (!currentRing) {
                if (status.phase === 'Completed') {
                    console.log(chalk.green('✅ All rings are published. Onboarding is complete!'));
                }
                else {
                    console.log(chalk.yellow('No ring is currently in review.'));
                    console.log(chalk.dim('Check status with: devx status ' + id.slice(0, 8)));
                }
                return;
            }
            console.log();
            console.log(chalk.bold.cyan(`━━━ Ring Advancement: ${status.entityName} ━━━`));
            console.log(chalk.dim(`Progress: ${publishedRings.length}/${status.rings.length} rings published`));
            console.log();
            // Step 2: Check if current ring is ready to publish
            const pendingGates = currentRing.gates.filter(g => g.status !== 'Completed');
            const allGatesComplete = pendingGates.length === 0;
            console.log(chalk.bold(`  Current Ring: ${chalk.cyan(currentRing.name)}`));
            for (const gate of currentRing.gates) {
                const icon = gate.status === 'Completed' ? chalk.green('✅') : chalk.yellow('⏳');
                console.log(`    ${icon} ${gate.name.padEnd(20)} ${gate.status}`);
            }
            console.log();
            if (!allGatesComplete) {
                console.log(chalk.yellow(`  ⚠️  ${pendingGates.length} gate(s) still pending for ${currentRing.name}:`));
                for (const g of pendingGates) {
                    console.log(chalk.dim(`     - ${g.name}: ${g.status}`));
                }
                console.log();
                console.log(chalk.dim(`  Wait for gate approvals, then run "devx advance ${id.slice(0, 8)}" again.`));
                process.exit(EXIT_STATE_VIOLATION);
            }
            // Step 3: Publish current ring
            console.log(chalk.bold(`  📦 Publishing ${currentRing.name}...`));
            try {
                const pubResult = await api.publish(id, { ring: currentRing.name });
                console.log(chalk.green(`  ✅ ${currentRing.name} published: ${pubResult.message}`));
            }
            catch (err) {
                console.error(chalk.red(`  ❌ Publish failed: ${err.message}`));
                process.exit(EXIT_STATE_VIOLATION);
            }
            // Step 4: Determine next ring
            const currentIdx = B2_RING_ORDER.indexOf(currentRing.name);
            if (currentIdx < 0 || currentIdx >= B2_RING_ORDER.length - 1) {
                console.log();
                console.log(chalk.green('🎉 No more rings to advance to!'));
                return;
            }
            const nextRingName = B2_RING_ORDER[currentIdx + 1];
            const nextRingGates = B2_RING_GATES[nextRingName] || [];
            console.log();
            console.log(chalk.bold(`  ➡️  Next Ring: ${chalk.cyan(nextRingName)}`));
            console.log(chalk.dim(`  Gates required: ${nextRingGates.join(', ')}`));
            console.log();
            // Step 5: Show auto-carry gates
            const autoCarry = nextRingGates.filter(g => AUTO_CARRY_GATES.includes(g));
            const needSubmission = nextRingGates.filter(g => !AUTO_CARRY_GATES.includes(g));
            if (autoCarry.length > 0) {
                console.log(chalk.bold.green('  🔄 Auto-carried from previous ring:'));
                for (const g of autoCarry) {
                    const reason = g === 'DesignReview'
                        ? 'auto-approved (carries from SDFV2 design review)'
                        : 'ring-agnostic (global network config)';
                    console.log(chalk.green(`    ✅ ${g.padEnd(20)} ${chalk.dim(reason)}`));
                }
                console.log();
            }
            // Step 6: Submit per-ring gates
            if (needSubmission.length === 0) {
                console.log(chalk.green('  All gates auto-carry. No manual submission needed!'));
                return;
            }
            console.log(chalk.bold.yellow('  📋 Gates requiring submission for ' + nextRingName + ':'));
            for (const g of needSubmission) {
                console.log(chalk.yellow(`    ⬜ ${g}`));
            }
            console.log();
            if (!interactive) {
                // Non-interactive: submit what we can from flags
                await submitGatesNonInteractive(api, id, nextRingName, needSubmission, opts);
            }
            else {
                // Interactive: walk through each gate
                const doSubmit = await promptConfirm(`Submit gates for ${nextRingName} now?`);
                if (!doSubmit) {
                    console.log(chalk.dim('  Skipping gate submission. Submit gates manually later:'));
                    for (const g of needSubmission) {
                        if (PER_RING_GATES.includes(g)) {
                            console.log(chalk.dim(`    devx gate submit ${id.slice(0, 8)} --gate ${g} --ring ${nextRingName} --url <URL>`));
                        }
                        else if (g === 'PerfScale') {
                            console.log(chalk.dim(`    devx gate perf-scale ${id.slice(0, 8)} --ring ${nextRingName} --rps <N> --storage-gb <N>`));
                        }
                    }
                    return;
                }
                await submitGatesInteractive(api, id, nextRingName, needSubmission);
            }
            // Step 7: Show final status
            console.log();
            console.log(chalk.bold('  📊 Refreshing status...'));
            const finalStatus = await api.getStatus(id);
            const nextRing = finalStatus.rings.find(r => r.name === nextRingName);
            if (nextRing) {
                for (const gate of nextRing.gates) {
                    const icon = gate.status === 'Completed' ? chalk.green('✅')
                        : gate.status === 'Pending' ? chalk.yellow('⏳')
                            : chalk.dim('⬜');
                    console.log(`    ${icon} ${gate.name.padEnd(20)} ${gate.status}`);
                }
            }
            console.log();
            console.log(chalk.dim(`  Next: wait for gate approvals, then run "devx advance ${id.slice(0, 8)}"`));
        }
        catch (err) {
            // Re-throw process.exit mock errors (from tests)
            if (err?.message?.startsWith('process.exit'))
                throw err;
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_BACKEND_ERROR);
        }
    });
}
async function submitGatesInteractive(api, id, ring, gates) {
    for (const gate of gates) {
        console.log();
        console.log(chalk.bold(`  📋 ${gate} → ${ring}`));
        if (PER_RING_GATES.includes(gate)) {
            const hint = TRUST_GATE_HINTS[gate] || 'Assessment document URL';
            console.log(chalk.dim(`     ${hint}`));
            const url = await promptInput(`  Assessment URL for ${gate}:`);
            if (!url) {
                console.log(chalk.yellow(`  ⚠️  Skipped ${gate} (no URL provided)`));
                continue;
            }
            try {
                await api.submitGate(id, { ring, gate, url });
                console.log(chalk.green(`  ✅ ${gate} submitted for ${ring}`));
            }
            catch (err) {
                console.error(chalk.red(`  ⚠️  ${gate} failed: ${err.message}`));
            }
        }
        else if (gate === 'PerfScale') {
            console.log(chalk.dim('     Performance & scale review — will be evaluated by Substrate Perf team'));
            const rpsStr = await promptInput('  Estimated requests per second (RPS):');
            const storageStr = await promptInput('  Estimated storage (GB):');
            const rps = parseInt(rpsStr);
            const storage = parseInt(storageStr);
            if (isNaN(rps) || isNaN(storage)) {
                console.log(chalk.yellow('  ⚠️  Skipped PerfScale (invalid numbers)'));
                continue;
            }
            try {
                await api.submitPerfScale(id, { ring, estimatedRps: rps, estimatedStorageGb: storage });
                console.log(chalk.green(`  ✅ PerfScale submitted for ${ring}`));
            }
            catch (err) {
                console.error(chalk.red(`  ⚠️  PerfScale failed: ${err.message}`));
            }
        }
    }
}
async function submitGatesNonInteractive(api, id, ring, gates, opts) {
    const urlMap = {
        SecurityReview: opts.securityUrl,
        PrivacyReview: opts.privacyUrl,
        ComplianceReview: opts.complianceUrl,
    };
    for (const gate of gates) {
        if (PER_RING_GATES.includes(gate)) {
            const url = urlMap[gate];
            if (!url) {
                console.log(chalk.yellow(`  ⚠️  Skipped ${gate} — no --${gate === 'SecurityReview' ? 'security' : gate === 'PrivacyReview' ? 'privacy' : 'compliance'}-url provided`));
                continue;
            }
            try {
                await api.submitGate(id, { ring, gate, url });
                console.log(chalk.green(`  ✅ ${gate} submitted for ${ring}`));
            }
            catch (err) {
                console.error(chalk.red(`  ⚠️  ${gate} failed: ${err.message}`));
            }
        }
        else if (gate === 'PerfScale') {
            const rps = opts.rps;
            const storage = opts.storageGb;
            if (!rps || !storage) {
                console.log(chalk.yellow('  ⚠️  Skipped PerfScale — --rps and --storage-gb required'));
                continue;
            }
            try {
                await api.submitPerfScale(id, { ring, estimatedRps: rps, estimatedStorageGb: storage });
                console.log(chalk.green(`  ✅ PerfScale submitted for ${ring}`));
            }
            catch (err) {
                console.error(chalk.red(`  ⚠️  PerfScale failed: ${err.message}`));
            }
        }
    }
}
//# sourceMappingURL=advance.js.map