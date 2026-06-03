import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../runtime/globals.js';
import { handleCommandError } from '../runtime/handle-error.js';
import { promptConfirm, promptInput, promptSelectFromList } from '../ui/prompts.js';
import { inputError, stateViolation } from '../domain/errors.js';
import {
  AUTO_CARRY_GATES,
  B2_RING_GATES,
  B2_RING_ORDER,
  PER_RING_GATES,
  TRUST_GATE_HINTS,
} from '../domain/ring-topology.js';
import type { GateName, RingName, Ring, GateStatus } from '../domain/types.js';


export function registerAdvanceCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('advance')
    .description('Advance to the next ring — publish current ring and prepare gates for the next')
    .argument('<id>', 'App ID or Identifier')
    .option('--security-url <url>', 'Security assessment URL for trust gate')
    .option('--privacy-url <url>', 'Privacy assessment URL for trust gate')
    .option('--compliance-url <url>', 'Compliance assessment URL for trust gate')
    .option('--auto-gates', 'Reuse completed trust gate URLs from the current ring')
    .option('--rps <number>', 'Estimated RPS for PerfScale gate', parseInt)
    .option('--storage-gb <number>', 'Estimated storage (GB) for PerfScale gate', parseInt);

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, any>) => {
    const globalOpts = getGlobalOptions(program);
    const interactive = isInteractive(globalOpts);

    try {
      // Step 1: Get current status
      const status = await api.getStatus(id);

      if (status.model !== 'B2') {
        throw inputError('advance is only for B2 model apps.', [
          'Model D apps have a single ring — use "devx publish" directly.',
        ]);
      }

      if (status.phase === 'Setup') {
        throw stateViolation('Setup is not complete. Finish configure steps first.');
      }

      // Find the current ring (first non-Published, non-Locked ring)
      const currentRing = status.rings.find(r => r.status === 'InReview' || r.status === 'ReviewComplete');
      const publishedRings = status.rings.filter(r => r.status === 'Published');

      if (!currentRing) {
        if (status.phase === 'Completed') {
          console.log(chalk.green('✅ All rings are published. Onboarding is complete!'));
        } else {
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
        throw stateViolation(
          `${pendingGates.length} gate(s) still pending for ${currentRing.name}.`,
          [`Wait for gate approvals, then run "devx advance ${id.slice(0, 8)}" again.`],
        );
      }

      // Step 3: Publish current ring
      console.log(chalk.bold(`  📦 Publishing ${currentRing.name}...`));
      try {
        const pubResult = await api.publish(id, { ring: currentRing.name });
        console.log(chalk.green(`  ✅ ${currentRing.name} published: ${pubResult.message}`));
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        throw stateViolation(`Publish failed: ${message}`);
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

      // Step 5: Carry reusable gates forward
      const autoCarry = nextRingGates.filter(g => AUTO_CARRY_GATES.includes(g));
      const currentGateUrls = new Map(
        currentRing.gates
          .filter(g => g.status === 'Completed' && typeof g.url === 'string' && g.url.length > 0)
          .map(g => [g.name, g.url!] as const)
      );
      let needSubmission = nextRingGates.filter(g => !AUTO_CARRY_GATES.includes(g));

      if (autoCarry.length > 0) {
        console.log(chalk.bold.green('  🔄 Auto-carried from previous ring:'));
        for (const g of autoCarry) {
          const reason = g === 'DesignReview'
            ? 'auto-approved (carries from SDFV2 design review)'
            : 'ring-agnostic (global network config)';
          await autoSubmitGate(api, id, nextRingName, g, currentGateUrls.get(g));
          console.log(chalk.green(`    ✅ ${g.padEnd(20)} ${chalk.dim(reason)}`));
        }
        console.log();
      }

      if (opts.autoGates) {
        const autoSubmitted = await autoSubmitTrustGates(api, id, nextRingName, needSubmission, currentGateUrls);
        if (autoSubmitted.length > 0) {
          console.log(chalk.bold.green('  🤖 Auto-submitted trust gates:'));
          for (const gate of autoSubmitted) {
            console.log(chalk.green(`    ✅ ${gate.padEnd(20)} reused current ring assessment URL`));
          }
          console.log();
          needSubmission = needSubmission.filter(g => !autoSubmitted.includes(g));
        }
      }

      // Step 6: Submit remaining per-ring gates
      if (needSubmission.length === 0) {
        console.log(chalk.green('  All gates auto-carry. No manual submission needed!'));
      } else {
        console.log(chalk.bold.yellow('  📋 Gates requiring submission for ' + nextRingName + ':'));
        for (const g of needSubmission) {
          console.log(chalk.yellow(`    ⬜ ${g}`));
        }
        console.log();

        if (!interactive) {
          // Non-interactive: submit what we can from flags
          await submitGatesNonInteractive(api, id, nextRingName, needSubmission, opts);
        } else {
          // Interactive: walk through each gate
          const doSubmit = await promptConfirm(`Submit gates for ${nextRingName} now?`);
          if (!doSubmit) {
            console.log(chalk.dim('  Skipping gate submission. Submit gates manually later:'));
            for (const g of needSubmission) {
              if (PER_RING_GATES.includes(g)) {
                console.log(chalk.dim(`    devx gate submit ${id.slice(0, 8)} --gate ${g} --ring ${nextRingName} --url <URL>`));
              } else if (g === 'PerfScale') {
                console.log(chalk.dim(`    devx gate perf-scale ${id.slice(0, 8)} --ring ${nextRingName} --rps <N> --storage-gb <N>`));
              }
            }
            return;
          }

          await submitGatesInteractive(api, id, nextRingName, needSubmission);
        }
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

    } catch (err) {
      handleCommandError(err);
    }
  });
}

async function autoSubmitGate(
  api: IApiClient,
  id: string,
  ring: RingName,
  gate: GateName,
  url?: string,
): Promise<boolean> {
  if (!url || gate === 'PerfScale') return false;
  try {
    await api.submitGate(id, { ring, gate, url });
    return true;
  } catch {
    return false;
  }
}

async function autoSubmitTrustGates(
  api: IApiClient,
  id: string,
  ring: RingName,
  gates: GateName[],
  currentGateUrls: Map<GateName, string>,
): Promise<GateName[]> {
  const submitted: GateName[] = [];
  for (const gate of gates) {
    if (!PER_RING_GATES.includes(gate)) continue;
    const success = await autoSubmitGate(api, id, ring, gate, currentGateUrls.get(gate));
    if (success) submitted.push(gate);
  }
  return submitted;
}

async function submitGatesInteractive(
  api: IApiClient, id: string, ring: RingName, gates: GateName[]
): Promise<void> {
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
      } catch (err: any) {
        console.error(chalk.red(`  ⚠️  ${gate} failed: ${err.message}`));
      }
    } else if (gate === 'PerfScale') {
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
      } catch (err: any) {
        console.error(chalk.red(`  ⚠️  PerfScale failed: ${err.message}`));
      }
    }
  }
}

async function submitGatesNonInteractive(
  api: IApiClient, id: string, ring: RingName, gates: GateName[], opts: Record<string, any>
): Promise<void> {
  const urlMap: Partial<Record<GateName, string>> = {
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
      } catch (err: any) {
        console.error(chalk.red(`  ⚠️  ${gate} failed: ${err.message}`));
      }
    } else if (gate === 'PerfScale') {
      const rps = opts.rps;
      const storage = opts.storageGb;
      if (!rps || !storage) {
        console.log(chalk.yellow('  ⚠️  Skipped PerfScale — --rps and --storage-gb required'));
        continue;
      }
      try {
        await api.submitPerfScale(id, { ring, estimatedRps: rps, estimatedStorageGb: storage });
        console.log(chalk.green(`  ✅ PerfScale submitted for ${ring}`));
      } catch (err: any) {
        console.error(chalk.red(`  ⚠️  PerfScale failed: ${err.message}`));
      }
    }
  }
}
