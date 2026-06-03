import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../../ports/api-client.js';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../runtime/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptModel, promptConfirm } from '../../ui/prompts.js';
import { inputError } from '../../domain/errors.js';
import type { AppModel } from '../../domain/types.js';
import { handleCommandError } from '../../runtime/handle-error.js';

export function registerRuntimeCommand(parent: Command, api: IApiClient, program: Command): void {
  const cmd = parent
    .command('runtime')
    .description('Configure runtime model')
    .argument('<id>', 'App ID or Identifier')
    .option('--model <model>', 'Runtime model: B2 | D');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, string>) => {
    const globalOpts = getGlobalOptions(program);

    try {
      let model = opts.model as AppModel | undefined;

      if (!model) {
        if (!isInteractive(globalOpts)) {
          throw inputError('--model is required in non-interactive mode.');
        }
        model = await promptModel();
      }

      if (!['B2', 'D'].includes(model)) {
        throw inputError(`Invalid model '${model}'. Must be B2 or D.`);
      }

      // Warn about model change impact
      if (isInteractive(globalOpts)) {
        const confirmed = await promptConfirm(
          `⚠️  Changing runtime model may reset ring/gate progress. Continue with model "${model}"?`
        );
        if (!confirmed) {
          console.log(chalk.dim('Cancelled.'));
          return;
        }
      }

      await api.configureRuntime(id, { model });
      outputResult(
        { success: true, step: 'RuntimeModel', app: { identifier: id } },
        globalOpts.format,
        () => [
          `${chalk.green('✅')} ${chalk.green.bold('RuntimeModel configured')}`,
          `   Model: ${model} (${model === 'B2' ? 'machine-deployed' : 'Azure-deployed'})`,
        ].join('\n')
      );
    } catch (err) {
      handleCommandError(err);
    }
  });
}
