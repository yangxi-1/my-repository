import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../utils/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptModel, promptConfirm } from '../../ui/prompts.js';
import { EXIT_INPUT_ERROR } from '../../utils/exit-codes.js';
export function registerRuntimeCommand(parent, api, program) {
    const cmd = parent
        .command('runtime')
        .description('Configure runtime model')
        .argument('<id>', 'App ID or Identifier')
        .option('--model <model>', 'Runtime model: B2 | D');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        let model = opts.model;
        if (!model) {
            if (!isInteractive(globalOpts)) {
                console.error(chalk.red('Error: --model is required in non-interactive mode.'));
                process.exit(EXIT_INPUT_ERROR);
            }
            model = await promptModel();
        }
        if (!['B2', 'D'].includes(model)) {
            console.error(chalk.red(`Error: Invalid model '${model}'. Must be B2 or D.`));
            process.exit(EXIT_INPUT_ERROR);
        }
        // Warn about model change impact
        if (isInteractive(globalOpts)) {
            const confirmed = await promptConfirm(`⚠️  Changing runtime model may reset ring/gate progress. Continue with model "${model}"?`);
            if (!confirmed) {
                console.log(chalk.dim('Cancelled.'));
                return;
            }
        }
        try {
            await api.configureRuntime(id, { model });
            outputResult({ success: true, step: 'RuntimeModel', app: { identifier: id } }, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold('RuntimeModel configured')}`,
                `   Model: ${model} (${model === 'B2' ? 'machine-deployed' : 'Azure-deployed'})`,
            ].join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_INPUT_ERROR);
        }
    });
}
//# sourceMappingURL=runtime.js.map