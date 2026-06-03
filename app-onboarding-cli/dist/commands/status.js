import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../utils/globals.js';
import { renderStatus } from '../ui/formatter.js';
import { EXIT_INPUT_ERROR, EXIT_BACKEND_ERROR } from '../utils/exit-codes.js';
export function registerStatusCommand(program, api) {
    const cmd = program
        .command('status')
        .description('Display current onboarding state with guided next actions')
        .argument('<id>', 'App ID or Identifier');
    addGlobalOptions(cmd);
    cmd.action(async (id) => {
        const globalOpts = getGlobalOptions(program);
        if (!id) {
            console.error(chalk.red('Error: Application ID is required.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        try {
            const status = await api.getStatus(id);
            renderStatus(status, globalOpts.format);
        }
        catch (err) {
            if (err.code === 'NOT_FOUND') {
                console.error(chalk.red(`Error: ${err.message}`));
                process.exit(EXIT_INPUT_ERROR);
            }
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_BACKEND_ERROR);
        }
    });
}
//# sourceMappingURL=status.js.map