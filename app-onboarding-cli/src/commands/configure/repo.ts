import { Command } from 'commander';
import chalk from 'chalk';
import type { IApiClient } from '../../ports/api-client.js';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../runtime/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptInput } from '../../ui/prompts.js';
import { inputError } from '../../domain/errors.js';
import { handleCommandError } from '../../runtime/handle-error.js';

export function registerRepoCommand(parent: Command, api: IApiClient, program: Command): void {
  const cmd = parent
    .command('repo')
    .description('Configure code repository')
    .argument('<id>', 'App ID or Identifier')
    .option('--org <name>', 'Azure DevOps organization')
    .option('--project <name>', 'Azure DevOps project')
    .option('--repo <name>', 'Repository name');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, string>) => {
    const globalOpts = getGlobalOptions(program);

    try {
      let org = opts.org;
      let project = opts.project;
      let repo = opts.repo;

      if (!org || !project || !repo) {
        if (!isInteractive(globalOpts)) {
          throw inputError('--org, --project, and --repo are required in non-interactive mode.');
        }
        if (!org) org = await promptInput('Azure DevOps org:');
        if (!project) project = await promptInput('Project:');
        if (!repo) repo = await promptInput('Repository:');
      }

      if (!org || !project || !repo) {
        throw inputError('org, project, and repo are all required.');
      }

      await api.configureRepo(id, { org, project, repo });
      outputResult(
        { success: true, step: 'CodeRepo', app: { identifier: id } },
        globalOpts.format,
        () => [
          `${chalk.green('✅')} ${chalk.green.bold('Code repository configured')}`,
          `   Org:     ${org}`,
          `   Project: ${project}`,
          `   Repo:    ${repo}`,
        ].join('\n')
      );
    } catch (err) {
      handleCommandError(err);
    }
  });
}
