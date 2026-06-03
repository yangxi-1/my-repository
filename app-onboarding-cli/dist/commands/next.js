import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../utils/globals.js';
import { nextActionToCommand } from '../ui/formatter.js';
import { EXIT_INPUT_ERROR, EXIT_BACKEND_ERROR } from '../utils/exit-codes.js';
export function registerNextCommand(program, api) {
    const cmd = program
        .command('next')
        .description('Execute the next recommended action')
        .argument('<id>', 'App ID or Identifier')
        .option('--dry-run', 'Show what would be executed without running it');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        if (globalOpts.nonInteractive) {
            console.error(chalk.red('Error: "next" is inherently interactive and cannot be used with --non-interactive.'));
            console.error(chalk.dim('In CI/CD, use explicit commands instead.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        try {
            const status = await api.getStatus(id);
            if (!status.nextAction) {
                if (status.phase === 'Completed') {
                    console.log(`${chalk.green('✅')} ${chalk.green.bold('No more actions — onboarding complete!')}`);
                    console.log(`   All rings published. App is fully onboarded.`);
                }
                else {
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
            }
            else {
                // Execute mode: show what we're doing, then run
                console.log(`${chalk.blue('💡 Next action:')} ${status.nextAction.description}`);
                console.log(chalk.dim(`   Launching: ${nextCmd}`));
                console.log();
                // Re-parse the command through the program
                const args = nextCmd.replace('devx app ', '').split(/\s+/);
                await program.parseAsync(['node', 'devx', ...args], { from: 'user' });
            }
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
//# sourceMappingURL=next.js.map