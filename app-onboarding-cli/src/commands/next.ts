import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, addGlobalOptions } from '../runtime/globals.js';
import { nextActionToCommand } from '../ui/formatter.js';
import { handleCommandError } from '../runtime/handle-error.js';
import { inputError } from '../domain/errors.js';

export function registerNextCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('next')
    .description('Execute the next recommended action')
    .argument('<id>', 'App ID or Identifier')
    .option('--dry-run', 'Show what would be executed without running it');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, any>) => {
    try {
      const globalOpts = getGlobalOptions(program);

      if (globalOpts.nonInteractive) {
        throw inputError(
          '"next" is inherently interactive and cannot be used with --non-interactive.',
          ['In CI/CD, use explicit commands instead.'],
        );
      }

      const status = await api.getStatus(id);

      if (!status.nextAction) {
        if (status.phase === 'Completed') {
          console.log(`${chalk.green('✅')} ${chalk.green.bold('No more actions — onboarding complete!')}`);
          console.log(`   All rings published. App is fully onboarded.`);
        } else {
          console.log(chalk.dim('No recommended next action. Check status for details:'));
          console.log(chalk.dim(`   devx app status ${id}`));
        }
        return;
      }

      const appIdShort = status.appId || status.entityId.slice(0, 8);
      const nextCmd = nextActionToCommand(status.nextAction, appIdShort);

      if (opts.dryRun) {
        // Dry run output
        if (globalOpts.format === 'json') {
          console.log(JSON.stringify({
            nextAction: status.nextAction,
            command: nextCmd,
          }, null, 2));
          return;
        }

        console.log(`${chalk.blue('💡 Next action:')} ${status.nextAction.description}`);
        console.log(`${chalk.dim('Would run:')} ${chalk.white(nextCmd)}`);
      } else {
        // Execute mode: show what we're doing, then run
        console.log(`${chalk.blue('💡 Next action:')} ${status.nextAction.description}`);
        console.log(chalk.dim(`   Launching: ${nextCmd}`));
        console.log();

        // Re-parse the command through the program
        const args = nextCmd.replace('devx app ', '').split(/\s+/);
        await program.parseAsync(['node', 'devx', ...args], { from: 'user' });
      }
    } catch (err) {
      handleCommandError(err);
    }
  });
}
