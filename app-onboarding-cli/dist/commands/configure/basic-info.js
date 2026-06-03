import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../utils/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptDescription } from '../../ui/prompts.js';
import { EXIT_INPUT_ERROR } from '../../utils/exit-codes.js';
export function registerBasicInfoCommand(parent, api, program) {
    const cmd = parent
        .command('basic-info')
        .description('Configure application basic info')
        .argument('<id>', 'App ID or Identifier')
        .option('--description <text>', 'Application description');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        let description = opts.description;
        if (!description) {
            if (!isInteractive(globalOpts)) {
                console.error(chalk.red('Error: --description is required in non-interactive mode.'));
                process.exit(EXIT_INPUT_ERROR);
            }
            description = await promptDescription();
        }
        if (!description) {
            console.error(chalk.red('Error: description is required.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        try {
            await api.configureBasicInfo(id, { description });
            outputResult({ success: true, step: 'BasicInfo', app: { identifier: id } }, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold('BasicInfo configured')}`,
                `   Description: ${description}`,
            ].join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_INPUT_ERROR);
        }
    });
}
//# sourceMappingURL=basic-info.js.map