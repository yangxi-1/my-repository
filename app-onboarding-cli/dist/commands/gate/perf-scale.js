import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../../utils/globals.js';
import { EXIT_INPUT_ERROR, EXIT_STATE_VIOLATION } from '../../utils/exit-codes.js';
export function registerGatePerfScaleCommand(parent, api, program) {
    const cmd = parent
        .command('perf-scale')
        .description('Submit a PerfScale review request')
        .argument('<id>', 'App ID or Identifier')
        .option('--ring <name>', 'Target ring (required for B2)')
        .option('--estimated-rps <n>', 'Estimated requests per second')
        .option('--estimated-storage-gb <n>', 'Estimated storage in GB')
        .option('--watch-gate', 'Poll until approval');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        const ring = opts.ring;
        const estimatedRps = parseInt(opts.estimatedRps);
        const estimatedStorageGb = parseInt(opts.estimatedStorageGb);
        if (!estimatedRps || isNaN(estimatedRps)) {
            console.error(chalk.red('Error: --estimated-rps is required and must be a number.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        if (!estimatedStorageGb || isNaN(estimatedStorageGb)) {
            console.error(chalk.red('Error: --estimated-storage-gb is required and must be a number.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        try {
            const result = await api.submitPerfScale(id, { ring, estimatedRps, estimatedStorageGb });
            console.log(`${chalk.green('✅')} ${chalk.green.bold('PerfScale request submitted')}`);
            console.log(`   Request: ${result.requestUrl}`);
            console.log(`   RPS: ${estimatedRps}  |  Storage: ${estimatedStorageGb} GB`);
            if (opts.watchGate) {
                console.log();
                console.log(chalk.yellow('⏳ Waiting for approval... (polling every 5s, Ctrl+C to detach)'));
                // Poll for approval
                let approved = false;
                const startTime = Date.now();
                while (!approved) {
                    await new Promise(resolve => setTimeout(resolve, 5000));
                    const status = await api.getPerfScaleStatus(id, ring);
                    const elapsed = Math.round((Date.now() - startTime) / 1000);
                    if (status.status === 'Approved') {
                        approved = true;
                        console.log();
                        console.log(`${chalk.green('✅')} ${chalk.green.bold(`PerfScale approved! (waited ${elapsed}s)`)}`);
                    }
                    else {
                        const time = new Date().toLocaleTimeString();
                        console.log(chalk.dim(`   [${time}] Pending...`));
                    }
                }
            }
            if (globalOpts.format === 'json') {
                const finalStatus = await api.getPerfScaleStatus(id, ring);
                console.log(JSON.stringify(finalStatus, null, 2));
            }
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_STATE_VIOLATION);
        }
    });
}
//# sourceMappingURL=perf-scale.js.map