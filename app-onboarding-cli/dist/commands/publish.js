import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../utils/globals.js';
import { outputResult } from '../ui/formatter.js';
import { EXIT_INPUT_ERROR, EXIT_STATE_VIOLATION } from '../utils/exit-codes.js';
export function registerPublishCommand(program, api) {
    const cmd = program
        .command('publish')
        .description('Publish application to a ring')
        .argument('<id>', 'App ID or Identifier')
        .option('--ring <name>', 'Target ring to publish (required for B2)')
        .option('--watch-gate', 'Poll until deployment completes');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        const ring = opts.ring;
        // Pre-flight: check status to show what's pending
        try {
            const status = await api.getStatus(id);
            if (status.phase === 'Setup') {
                console.error(chalk.red('Error: Cannot publish — setup is incomplete.'));
                const incomplete = status.setup.steps.filter(s => s.status !== 'Complete');
                for (const step of incomplete) {
                    console.error(chalk.dim(`   ⬜ ${step.key} — Missing: ${step.missing.join(', ')}`));
                }
                process.exit(EXIT_STATE_VIOLATION);
            }
            // For B2, ring is required
            if (status.model === 'B2' && !ring) {
                console.error(chalk.red('Error: --ring is required for B2 model apps.'));
                console.error(chalk.dim('Example: devx app publish <id> --ring SDFV2'));
                process.exit(EXIT_INPUT_ERROR);
            }
            const result = await api.publish(id, { ring });
            outputResult(result, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold(`${result.ring} published`)}`,
                `   ${result.message}`,
            ].join('\n'));
        }
        catch (err) {
            if (err.code === 'SETUP_INCOMPLETE') {
                console.error(chalk.red(`Error: ${err.message}`));
                process.exit(EXIT_STATE_VIOLATION);
            }
            if (err.code === 'RING_LOCKED') {
                console.error(chalk.red(`Error: ${err.message}`));
                console.error(chalk.dim('Previous ring must be published first.'));
                process.exit(EXIT_STATE_VIOLATION);
            }
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_STATE_VIOLATION);
        }
    });
}
//# sourceMappingURL=publish.js.map