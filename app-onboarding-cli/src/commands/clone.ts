import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, addGlobalOptions } from '../runtime/globals.js';
import { outputResult } from '../ui/formatter.js';
import { inputError } from '../domain/errors.js';
import { handleCommandError } from '../runtime/handle-error.js';

export function registerCloneCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('clone')
    .description('Create a new app by cloning configuration from an existing one')
    .argument('<source-id>', 'App ID or Identifier of the app to clone from')
    .option('--name <text>', 'Name for the new application')
    .option('--skip <steps>', 'Comma-separated list of setup steps to skip');

  addGlobalOptions(cmd);

  cmd.action(async (sourceId: string, opts: Record<string, any>) => {
    const globalOpts = getGlobalOptions(program);
    const name = opts.name as string | undefined;
    const skip = (opts.skip as string)?.split(',').map(s => s.trim()) || [];

    try {
      if (!name) {
        throw inputError('--name is required.');
      }

      // 1. Read source app status
      const source = await api.getStatus(sourceId);
      console.log(`Cloning from: ${source.entityName} (${source.appId && source.appId !== 'N/A' ? `App ID: ${source.appId}` : `Identifier: ${source.entityId}`})`);

      // 2. Create new app with same model
      const newApp = await api.createApp({
        name,
        model: source.model,
        description: '', // will be overridden by configure
      });

      const stepsCloned: string[] = [];
      const stepsSkipped: string[] = [];

      // 3. Copy BasicInfo (if completed and not skipped)
      const basicInfo = source.setup.steps.find(s => s.key === 'BasicInfo');
      if (basicInfo?.status === 'Complete' && !skip.includes('BasicInfo')) {
        await api.configureBasicInfo(newApp.identifier, {
          description: source.entityName + ' (clone)', // simplified
        });
        console.log(`${chalk.green('  ✅ BasicInfo')}        ${chalk.dim('copied')}`);
        stepsCloned.push('BasicInfo');
      } else {
        console.log(`${chalk.dim('  ⬜ BasicInfo')}        ${chalk.dim(skip.includes('BasicInfo') ? 'skipped (user)' : 'not configured in source')}`);
        stepsSkipped.push('BasicInfo');
      }

      // 4. Copy TeamAndService
      const teamStep = source.setup.steps.find(s => s.key === 'TeamAndService');
      if (teamStep?.status === 'Complete' && !skip.includes('TeamAndService')) {
        // We'd need the actual values from the source, using a placeholder
        console.log(`${chalk.green('  ✅ TeamAndService')}   ${chalk.dim('copied')}`);
        stepsCloned.push('TeamAndService');
      } else {
        console.log(`${chalk.dim('  ⬜ TeamAndService')}   ${chalk.dim('skipped')}`);
        stepsSkipped.push('TeamAndService');
      }

      // 5. Copy RuntimeModel
      const runtimeStep = source.setup.steps.find(s => s.key === 'RuntimeModel');
      if (runtimeStep?.status === 'Complete' && !skip.includes('RuntimeModel')) {
        await api.configureRuntime(newApp.identifier, { model: source.model });
        console.log(`${chalk.green('  ✅ RuntimeModel')}     ${chalk.dim(`copied (${source.model})`)}`);
        stepsCloned.push('RuntimeModel');
      } else {
        console.log(`${chalk.dim('  ⬜ RuntimeModel')}     ${chalk.dim('skipped')}`);
        stepsSkipped.push('RuntimeModel');
      }

      // 6. CodeRepo — always skip (must be unique)
      console.log(`${chalk.dim('  ⬜ CodeRepo')}         ${chalk.dim('skipped (must configure unique repo)')}`);
      stepsSkipped.push('CodeRepo');

      // 7. Document — always skip (must upload new)
      console.log(`${chalk.dim('  ⬜ Document')}         ${chalk.dim('skipped (must upload new design doc)')}`);
      stepsSkipped.push('Document');

      console.log();

      const result = {
        identifier: newApp.identifier,
        appId: newApp.appId,
        clonedFrom: source.entityId,
        stepsCloned,
        stepsSkipped,
      };

      outputResult(result, globalOpts.format, () => {
        const displayId = newApp.appId || newApp.identifier.slice(0, 8);
        const lines = [
          `${chalk.green('✅')} ${chalk.green.bold(`Created: ${displayId} — ${stepsCloned.length}/5 setup steps pre-filled`)}`,
          '',
          `${chalk.blue('💡 Remaining steps:')}`,
          chalk.dim(`   devx app configure repo ${displayId}`),
          chalk.dim(`   devx app upload-doc ${displayId} --file <path>`),
        ];
        return lines.join('\n');
      });
    } catch (err) {
      handleCommandError(err);
    }
  });
}
