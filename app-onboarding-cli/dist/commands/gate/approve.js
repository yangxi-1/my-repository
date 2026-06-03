import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../../utils/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { EXIT_STATE_VIOLATION } from '../../utils/exit-codes.js';
export function registerGateApproveCommand(parent, api, program) {
    const cmd = parent
        .command('approve')
        .description('Approve a pending review gate')
        .argument('<id>', 'Approvable gate identifier (GUID)')
        .option('--reason <text>', 'Reason for approval');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        const reason = opts.reason;
        try {
            const result = await api.approveGate({ identifier: id, reason });
            outputResult({ success: true, action: 'approve', identifier: id }, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold('Gate approved')}`,
                `   Identifier: ${id}`,
                reason ? `   Reason: ${reason}` : '',
            ].filter(Boolean).join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_STATE_VIOLATION);
        }
    });
}
export function registerGateRejectCommand(parent, api, program) {
    const cmd = parent
        .command('reject')
        .description('Reject a pending review gate')
        .argument('<id>', 'Approvable gate identifier (GUID)')
        .option('--reason <text>', 'Reason for rejection (recommended)');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        const reason = opts.reason;
        try {
            const result = await api.rejectGate({ identifier: id, reason });
            outputResult({ success: true, action: 'reject', identifier: id }, globalOpts.format, () => [
                `${chalk.red('❌')} ${chalk.red.bold('Gate rejected')}`,
                `   Identifier: ${id}`,
                reason ? `   Reason: ${reason}` : '',
            ].filter(Boolean).join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_STATE_VIOLATION);
        }
    });
}
//# sourceMappingURL=approve.js.map