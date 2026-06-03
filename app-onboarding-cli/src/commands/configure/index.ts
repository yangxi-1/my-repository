import { Command } from 'commander';
import type { IApiClient } from '../../ports/api-client.js';
import { registerBasicInfoCommand } from './basic-info.js';
import { registerTeamServiceCommand } from './team-service.js';
import { registerRuntimeCommand } from './runtime.js';
import { registerRepoCommand } from './repo.js';

export function registerConfigureCommand(program: Command, api: IApiClient): void {
  const configure = program
    .command('configure')
    .description('Configure application setup steps');

  registerBasicInfoCommand(configure, api, program);
  registerTeamServiceCommand(configure, api, program);
  registerRuntimeCommand(configure, api, program);
  registerRepoCommand(configure, api, program);
}
