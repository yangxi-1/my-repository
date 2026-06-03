import chalk from 'chalk';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../utils/globals.js';
import { outputResult } from '../ui/formatter.js';
import { promptAppName, promptModel, promptDescription } from '../ui/prompts.js';
import { EXIT_INPUT_ERROR } from '../utils/exit-codes.js';
export function registerCreateCommand(program, api) {
    const cmd = program
        .command('create')
        .description('Create a new application')
        .argument('[name]', 'Application display name')
        .option('--model <model>', 'Runtime model: B2 | D')
        .option('--description <text>', 'Application description');
    addGlobalOptions(cmd);
    cmd.action(async (name, opts) => {
        const globalOpts = getGlobalOptions(program);
        // Resolve inputs (interactive if missing)
        let appName = name;
        let model = opts.model;
        let description = opts.description;
        if (!appName || !model || !description) {
            if (!isInteractive(globalOpts)) {
                console.error(chalk.red('Error: Missing required arguments. Use --non-interactive only when all flags are provided.'));
                console.error(chalk.dim('Required: <name> --model <B2|D> --description <text>'));
                process.exit(EXIT_INPUT_ERROR);
            }
            if (!appName)
                appName = await promptAppName();
            if (!model)
                model = await promptModel();
            if (!description)
                description = await promptDescription();
        }
        if (!appName || !model || !description) {
            console.error(chalk.red('Error: name, model, and description are required.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        // Validate model
        if (!['B2', 'D'].includes(model)) {
            console.error(chalk.red(`Error: Invalid model '${model}'. Must be B2 or D.`));
            process.exit(EXIT_INPUT_ERROR);
        }
        try {
            const result = await api.createApp({
                name: appName,
                model,
                description,
            });
            outputResult(result, globalOpts.format, () => {
                const displayId = result.appId ? result.appId : result.identifier.slice(0, 8);
                const lines = [
                    '',
                    `${chalk.green('✅')} ${chalk.green.bold('Application created successfully')}`,
                ];
                if (result.appId) {
                    lines.push(`   App ID:     ${result.appId}`);
                    lines.push(`   Identifier: ${chalk.dim(result.identifier)}`);
                }
                else {
                    lines.push(`   Identifier: ${result.identifier}`);
                }
                lines.push(`   Model:      ${result.model}`, `   Phase:      Setup (0/5 steps complete)`, '', `${chalk.blue('💡 Next steps — configure in any order:')}`, chalk.dim(`   devx app configure basic-info ${displayId}`), chalk.dim(`   devx app configure team-service ${displayId}`), chalk.dim(`   devx app configure runtime ${displayId}`), chalk.dim(`   devx app configure repo ${displayId}`), chalk.dim(`   devx app upload-doc ${displayId} --file ./design.docx`));
                return lines.join('\n');
            });
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_INPUT_ERROR);
        }
    });
}
//# sourceMappingURL=create.js.map