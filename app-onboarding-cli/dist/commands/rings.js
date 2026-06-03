import chalk from 'chalk';
import { getGlobalOptions, addGlobalOptions } from '../utils/globals.js';
import { nextActionToCommand } from '../ui/formatter.js';
import { EXIT_INPUT_ERROR, EXIT_BACKEND_ERROR } from '../utils/exit-codes.js';
export function registerRingsCommand(program, api) {
    const cmd = program
        .command('rings')
        .description('Display ring topology and progression')
        .argument('<id>', 'App ID or Identifier');
    addGlobalOptions(cmd);
    cmd.action(async (id) => {
        const globalOpts = getGlobalOptions(program);
        try {
            const status = await api.getStatus(id);
            if (globalOpts.format === 'json') {
                console.log(JSON.stringify(status.rings, null, 2));
                return;
            }
            const displayId = status.appId && status.appId !== 'N/A' ? status.appId : status.entityId.slice(0, 8);
            console.log(`App: ${status.entityName} (${displayId}) | Model: ${status.model}`);
            console.log();
            if (status.model === 'D') {
                // Model D: single ring minimal output
                const ring = status.rings[0];
                if (ring) {
                    const done = ring.gates.filter(g => g.status === 'Completed').length;
                    const icon = ring.status === 'Published' ? chalk.green('✅') : chalk.blue('🔵');
                    console.log(`${icon} Azure ${chalk.dim(`(single ring — ${done}/${ring.gates.length} gates complete)`)}`);
                }
            }
            else {
                // B2: ASCII topology visualization
                renderB2Topology(status.rings);
                console.log();
                // Legend
                console.log(`${chalk.green('✅ Published')}  ${chalk.blue('🔵 In Review')}  ${chalk.dim('🔒 Locked')}`);
                // Current ring info
                if (status.currentRing) {
                    const currentRingData = status.rings.find(r => r.name === status.currentRing);
                    if (currentRingData) {
                        const done = currentRingData.gates.filter(g => g.status === 'Completed').length;
                        console.log();
                        console.log(`Current: ${currentRingData.name} (${done}/${currentRingData.gates.length} gates complete)`);
                    }
                }
            }
            // Next action hint
            if (status.nextAction) {
                const id8 = status.appId && status.appId !== 'N/A' ? status.appId : status.entityId.slice(0, 8);
                console.log(`${chalk.blue('💡 Next:')} ${chalk.white(nextActionToCommand(status.nextAction, id8))}`);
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
function renderB2Topology(rings) {
    const getNodeLabel = (ring) => {
        if (ring.status === 'Published')
            return chalk.green(ring.name);
        if (ring.status === 'InReview')
            return chalk.blue(ring.name);
        return chalk.dim(ring.name);
    };
    const arrow = chalk.dim(' ──► ');
    // Main line: SDFV2 → MSIT → WW → GCCModerate → GCCHigh → DOD
    const mainLine = rings.slice(0, 6).map(r => getNodeLabel(r)).join(arrow);
    console.log(mainLine);
    // Branch from WW (index 2):
    if (rings.length > 6) {
        // Sovereign line: Gallatin → BleuSC11 → DelosSC12
        const sovLine = rings.slice(6, 9).map(r => getNodeLabel(r)).join(arrow);
        console.log(chalk.dim('                         ├──► ') + sovLine);
    }
    if (rings.length > 9) {
        // AG line: AG08 → AG09
        const agLine = rings.slice(9).map(r => getNodeLabel(r)).join(arrow);
        console.log(chalk.dim('                         └──► ') + agLine);
    }
}
//# sourceMappingURL=rings.js.map