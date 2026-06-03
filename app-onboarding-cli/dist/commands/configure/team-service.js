import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../utils/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptInput, promptSelectFromList, promptServiceTreeSearch } from '../../ui/prompts.js';
import { EXIT_INPUT_ERROR } from '../../utils/exit-codes.js';
function shortenId(id) {
    return id.length > 8 ? `${id.slice(0, 8)}...` : id;
}
export function registerTeamServiceCommand(parent, api, program) {
    const cmd = parent
        .command('team-service')
        .description('Configure team and service mapping')
        .argument('<id>', 'App ID or Identifier')
        .option('--service-tree-id <guid>', 'ServiceTree service GUID')
        .option('--icm-team <name>', 'ICM oncall team name');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        let serviceTreeId = opts.serviceTreeId;
        let icmTeam = opts.icmTeam;
        if (!serviceTreeId || !icmTeam) {
            if (!isInteractive(globalOpts)) {
                console.error(chalk.red('Error: --service-tree-id and --icm-team are required in non-interactive mode.'));
                process.exit(EXIT_INPUT_ERROR);
            }
            if (!serviceTreeId) {
                const query = await promptServiceTreeSearch();
                if (query) {
                    try {
                        const services = await api.searchServiceTree(query);
                        if (services.length > 0) {
                            serviceTreeId = await promptSelectFromList('Select ServiceTree service:', services.map(service => ({
                                value: service.id,
                                name: `${service.name} (${shortenId(service.id)})`,
                            })));
                        }
                    }
                    catch {
                        // Fall back to manual input below.
                    }
                }
            }
            if (!serviceTreeId) {
                serviceTreeId = await promptInput('ServiceTree ID (GUID):');
            }
            if (!icmTeam && serviceTreeId) {
                try {
                    const teams = await api.searchIcmTeams(serviceTreeId);
                    if (teams.length > 0) {
                        icmTeam = await promptSelectFromList('Select ICM team:', teams.map(team => ({
                            value: team.teamName,
                            name: team.tenantName ? `${team.teamName} (${team.tenantName})` : team.teamName,
                        })));
                    }
                }
                catch {
                    // Fall back to manual input below.
                }
            }
            if (!icmTeam) {
                icmTeam = await promptInput('ICM team name:');
            }
            if (!serviceTreeId || !icmTeam) {
                console.error(chalk.red('Error: ServiceTree ID and ICM team are required.'));
                process.exit(EXIT_INPUT_ERROR);
            }
        }
        try {
            await api.configureTeamService(id, { serviceTreeId, icmTeam });
            outputResult({ success: true, step: 'TeamAndService', app: { identifier: id } }, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold('Team & Service configured')}`,
                `   Service:  ${serviceTreeId.slice(0, 8)}...`,
                `   ICM Team: ${icmTeam}`,
            ].join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_INPUT_ERROR);
        }
    });
}
//# sourceMappingURL=team-service.js.map