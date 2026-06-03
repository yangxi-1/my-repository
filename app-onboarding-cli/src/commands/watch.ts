import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, addGlobalOptions } from '../runtime/globals.js';
import { renderStatus } from '../ui/formatter.js';
import { EXIT_INPUT_ERROR, EXIT_BACKEND_ERROR } from '../runtime/exit-codes.js';
import { AppError } from '../domain/errors.js';

export function registerWatchCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('watch')
    .description('Auto-refresh status (polls periodically)')
    .argument('<id>', 'App ID or Identifier')
    .option('--interval <seconds>', 'Polling interval in seconds (min: 10)', '30');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, any>) => {
    const globalOpts = getGlobalOptions(program);
    let interval = parseInt(opts.interval) || 30;
    if (interval < 10) interval = 10;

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
      } catch (err: any) {
        const message = err instanceof AppError ? `[${err.code}] ${err.message}` : (err.message || err);
        console.error(chalk.red(`Error: ${message}`));
      }
    };

    await refresh();
    const timer = setInterval(refresh, interval * 1000);

    // Clean up on exit signals
    const cleanup = () => { clearInterval(timer); process.exit(0); };
    process.on('SIGINT', cleanup);
    process.on('SIGTERM', cleanup);
  });
}
