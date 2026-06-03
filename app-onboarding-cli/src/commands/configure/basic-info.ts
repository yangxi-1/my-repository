import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../../ports/api-client.js';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../runtime/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptDescription } from '../../ui/prompts.js';
import { inputError } from '../../domain/errors.js';
import { handleCommandError } from '../../runtime/handle-error.js';

export function registerBasicInfoCommand(parent: Command, api: IApiClient, program: Command): void {
  const cmd = parent
    .command('basic-info')
    .description('Configure application basic info')
    .argument('<id>', 'App ID or Identifier')
    .option('--description <text>', 'Application description');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, string>) => {
    const globalOpts = getGlobalOptions(program);

    try {
      let description = opts.description;

      if (!description) {
        if (!isInteractive(globalOpts)) {
          throw inputError('--description is required in non-interactive mode.');
        }
        description = await promptDescription();
      }

      if (!description) {
        throw inputError('description is required.');
      }

      await api.configureBasicInfo(id, { description });
      outputResult(
        { success: true, step: 'BasicInfo', app: { identifier: id } },
        globalOpts.format,
        () => [
          `${chalk.green('✅')} ${chalk.green.bold('BasicInfo configured')}`,
          `   Description: ${description}`,
        ].join('\n')
      );
    } catch (err) {
      handleCommandError(err);
    }
  });
}
