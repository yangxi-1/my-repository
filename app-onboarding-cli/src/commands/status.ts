import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, addGlobalOptions } from '../runtime/globals.js';
import { renderStatus } from '../ui/formatter.js';
import { handleCommandError } from '../runtime/handle-error.js';
import { inputError } from '../domain/errors.js';

export function registerStatusCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('status')
    .description('Display current onboarding state with guided next actions')
    .argument('<id>', 'App ID or Identifier');

  addGlobalOptions(cmd);

  cmd.action(async (id: string) => {
      const globalOpts = getGlobalOptions(program);

      try {
        if (!id) {
          throw inputError('Application ID is required.');
        }

        const status = await api.getStatus(id);
        renderStatus(status, globalOpts.format);
      } catch (err) {
        handleCommandError(err);
      }
    });
}
