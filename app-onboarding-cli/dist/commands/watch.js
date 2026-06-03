import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../utils/globals.js';
import { renderStatus } from '../ui/formatter.js';
export function registerWatchCommand(program, api) {
    const cmd = program
        .command('watch')
        .description('Auto-refresh status (polls periodically)')
        .argument('<id>', 'App ID or Identifier')
        .option('--interval <seconds>', 'Polling interval in seconds (min: 10)', '30');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        let interval = parseInt(opts.interval) || 30;
        if (interval < 10)
            interval = 10;
        console.log(chalk.dim(`Watching ${id} (refresh every ${interval}s, Ctrl+C to stop)...`));
        console.log();
        const refresh = async () => {
            try {
                // Clear screen for refresh effect
                process.stdout.write('\x1B[2J\x1B[0f');
                console.log(chalk.dim(`[${new Date().toLocaleTimeString()}] Watching (Ctrl+C to stop)`));
                console.log();
                const status = await api.getStatus(id);
                renderStatus(status, globalOpts.format);
                if (status.phase === 'Completed') {
                    console.log();
                    console.log(chalk.green('✅ Onboarding complete! Stopping watch.'));
                    process.exit(0);
                }
            }
            catch (err) {
                console.error(chalk.red(`Error: ${err.message || err}`));
            }
        };
        await refresh();
        setInterval(refresh, interval * 1000);
    });
}
//# sourceMappingURL=watch.js.map