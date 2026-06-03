import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../runtime/globals.js';
import { outputResult } from '../ui/formatter.js';
import { promptAppName, promptModel, promptDescription } from '../ui/prompts.js';
import { inputError } from '../domain/errors.js';
import { handleCommandError } from '../runtime/handle-error.js';
import type { AppModel } from '../domain/types.js';

export function registerCreateCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('create')
    .description('Create a new application')
    .argument('[name]', 'Application display name')
    .option('--model <model>', 'Runtime model: B2 | D')
    .option('--description <text>', 'Application description');

  addGlobalOptions(cmd);

  cmd.action(async (name: string | undefined, opts: Record<string, string>) => {
    try {
      const globalOpts = getGlobalOptions(program);

      // Resolve inputs (interactive if missing)
      let appName = name;
      let model = opts.model as AppModel | undefined;
      let description = opts.description;

      if (!appName || !model || !description) {
        if (!isInteractive(globalOpts)) {
          throw inputError(
            'Missing required arguments. Use --non-interactive only when all flags are provided.',
            ['Required: <name> --model <B2|D> --description <text>'],
          );
        }

        if (!appName) appName = await promptAppName();
        if (!model) model = await promptModel();
        if (!description) description = await promptDescription();
      }

      if (!appName || !model || !description) {
        throw inputError('name, model, and description are required.');
      }

      // Validate model
      if (!['B2', 'D'].includes(model)) {
        throw inputError(`Invalid model '${model}'.`, ['Must be B2 or D']);
      }

      const result = await api.createApp({
        name: appName,
        model,
        description,
      });

      outputResult(result, globalOpts.format, () => {
        const displayId = result.appId ? result.appId : result.identifier.slice(0, 8);
        const lines = [
          '',
          `${chalk.green('✅')} ${chalk.green.bold('Application created successfully')}`,
        ];
        if (result.appId) {
          lines.push(`   App ID:     ${result.appId}`);
          lines.push(`   Identifier: ${chalk.dim(result.identifier)}`);
        } else {
          lines.push(`   Identifier: ${result.identifier}`);
        }
        lines.push(
          `   Model:      ${result.model}`,
          `   Phase:      Setup (0/5 steps complete)`,
          '',
          `${chalk.blue('💡 Next steps — configure in any order:')}`,
          chalk.dim(`   devx app configure basic-info ${displayId}`),
          chalk.dim(`   devx app configure team-service ${displayId}`),
          chalk.dim(`   devx app configure runtime ${displayId}`),
          chalk.dim(`   devx app configure repo ${displayId}`),
          chalk.dim(`   devx app upload-doc ${displayId} --file ./design.docx`),
        );
        return lines.join('\n');
      });
    } catch (err) {
      handleCommandError(err);
    }
    });
}
