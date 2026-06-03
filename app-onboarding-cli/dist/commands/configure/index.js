import { registerBasicInfoCommand } from './basic-info.js';
import { registerTeamServiceCommand } from './team-service.js';
import { registerRuntimeCommand } from './runtime.js';
import { registerRepoCommand } from './repo.js';
export function registerConfigureCommand(program, api) {
    const configure = program
        .command('configure')
        .description('Configure application setup steps');
    registerBasicInfoCommand(configure, api, program);
    registerTeamServiceCommand(configure, api, program);
    registerRuntimeCommand(configure, api, program);
    registerRepoCommand(configure, api, program);
}
//# sourceMappingURL=index.js.map