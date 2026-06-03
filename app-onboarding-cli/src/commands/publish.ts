import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, addGlobalOptions } from '../runtime/globals.js';
import { outputResult } from '../ui/formatter.js';
import { inputError, stateViolation } from '../domain/errors.js';
import { handleCommandError } from '../runtime/handle-error.js';
import type { RingName } from '../domain/types.js';

export function registerPublishCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('publish')
    .description('Publish application to a ring')
    .argument('<id>', 'App ID or Identifier')
    .option('--ring <name>', 'Target ring to publish (required for B2)')
    .option('--watch-gate', 'Poll until deployment completes');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, any>) => {
    const globalOpts = getGlobalOptions(program);
    const ring = opts.ring as RingName | undefined;

    // Pre-flight: check status to show what's pending
    try {
      const status = await api.getStatus(id);

      if (status.phase === 'Setup') {
        const incomplete = status.setup.steps.filter(s => s.status !== 'Complete');
        for (const step of incomplete) {
          console.error(chalk.dim(`   ⬜ ${step.key} — Missing: ${step.missing.join(', ')}`));
        }
        throw stateViolation('Cannot publish — setup is incomplete.');
      }

      // For B2, ring is required
      if (status.model === 'B2' && !ring) {
        throw inputError('--ring is required for B2 model apps.', [
          'Example: devx app publish <id> --ring SDFV2',
        ]);
      }

      const result = await api.publish(id, { ring });

      outputResult(
        result,
        globalOpts.format,
        () => [
          `${chalk.green('✅')} ${chalk.green.bold(`${result.ring} published`)}`,
          `   ${result.message}`,
        ].join('\n')
      );
    } catch (err) {
      handleCommandError(err);
    }
  });
}
