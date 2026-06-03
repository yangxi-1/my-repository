import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../../utils/globals.js';
import { outputResult } from '../../ui/formatter.js';
import { promptInput } from '../../ui/prompts.js';
import { EXIT_INPUT_ERROR } from '../../utils/exit-codes.js';
export function registerRepoCommand(parent, api, program) {
    const cmd = parent
        .command('repo')
        .description('Configure code repository')
        .argument('<id>', 'App ID or Identifier')
        .option('--org <name>', 'Azure DevOps organization')
        .option('--project <name>', 'Azure DevOps project')
        .option('--repo <name>', 'Repository name');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        let org = opts.org;
        let project = opts.project;
        let repo = opts.repo;
        if (!org || !project || !repo) {
            if (!isInteractive(globalOpts)) {
                console.error(chalk.red('Error: --org, --project, and --repo are required in non-interactive mode.'));
                process.exit(EXIT_INPUT_ERROR);
            }
            if (!org)
                org = await promptInput('Azure DevOps org:');
            if (!project)
                project = await promptInput('Project:');
            if (!repo)
                repo = await promptInput('Repository:');
        }
        if (!org || !project || !repo) {
            console.error(chalk.red('Error: org, project, and repo are all required.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        try {
            await api.configureRepo(id, { org, project, repo });
            outputResult({ success: true, step: 'CodeRepo', app: { identifier: id } }, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold('Code repository configured')}`,
                `   Org:     ${org}`,
                `   Project: ${project}`,
                `   Repo:    ${repo}`,
            ].join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_INPUT_ERROR);
        }
    });
}
//# sourceMappingURL=repo.js.map