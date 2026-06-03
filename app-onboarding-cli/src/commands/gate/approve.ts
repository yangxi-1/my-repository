import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../../ports/api-client.js';
import { getGlobalOptions, addGlobalOptions } from '../../runtime/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { handleCommandError } from '../../runtime/handle-error.js';

export function registerGateApproveCommand(parent: Command, api: IApiClient, program: Command): void {
  const cmd = parent
    .command('approve')
    .description('Approve a pending review gate')
    .argument('<id>', 'Approvable gate identifier (GUID)')
    .option('--reason <text>', 'Reason for approval');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, any>) => {
    const globalOpts = getGlobalOptions(program);
    const reason = opts.reason as string | undefined;

    try {
      await api.approveGate({ identifier: id, reason });

      outputResult(
        { success: true, action: 'approve', identifier: id },
        globalOpts.format,
        () => [
          `${chalk.green('✅')} ${chalk.green.bold('Gate approved')}`,
          `   Identifier: ${id}`,
          reason ? `   Reason: ${reason}` : '',
        ].filter(Boolean).join('\n')
      );
    } catch (err) {
      handleCommandError(err);
    }
  });
}

export function registerGateRejectCommand(parent: Command, api: IApiClient, program: Command): void {
  const cmd = parent
    .command('reject')
    .description('Reject a pending review gate')
    .argument('<id>', 'Approvable gate identifier (GUID)')
    .option('--reason <text>', 'Reason for rejection (recommended)');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, any>) => {
    const globalOpts = getGlobalOptions(program);
    const reason = opts.reason as string | undefined;

    try {
      await api.rejectGate({ identifier: id, reason });

      outputResult(
        { success: true, action: 'reject', identifier: id },
        globalOpts.format,
        () => [
          `${chalk.red('❌')} ${chalk.red.bold('Gate rejected')}`,
          `   Identifier: ${id}`,
          reason ? `   Reason: ${reason}` : '',
        ].filter(Boolean).join('\n')
      );
    } catch (err) {
      handleCommandError(err);
    }
  });
}
