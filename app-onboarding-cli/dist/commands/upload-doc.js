import chalk from 'chalk';
import cliProgress from 'cli-progress';
import { basename } from 'node:path';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../utils/globals.js';
import { outputResult } from '../ui/formatter.js';
import { promptInput } from '../ui/prompts.js';
import { EXIT_INPUT_ERROR } from '../utils/exit-codes.js';
export function registerUploadDocCommand(program, api) {
    const cmd = program
        .command('upload-doc')
        .description('Upload design document')
        .argument('<id>', 'App ID or Identifier')
        .option('--file <path>', 'Path to design document file')
        .option('--title <text>', 'Document title (defaults to filename)');
    addGlobalOptions(cmd);
    cmd.action(async (id, opts) => {
        const globalOpts = getGlobalOptions(program);
        let filePath = opts.file;
        let title = opts.title;
        if (!filePath) {
            if (!isInteractive(globalOpts)) {
                console.error(chalk.red('Error: --file is required in non-interactive mode.'));
                process.exit(EXIT_INPUT_ERROR);
            }
            filePath = await promptInput('File path:');
        }
        if (!filePath) {
            console.error(chalk.red('Error: --file is required.'));
            process.exit(EXIT_INPUT_ERROR);
        }
        // Show progress bar for text mode
        if (globalOpts.format === 'text') {
            const fileName = basename(filePath);
            console.log(`Uploading ${fileName}...`);
            const bar = new cliProgress.SingleBar({
                format: '{bar} {percentage}%',
                barCompleteChar: '█',
                barIncompleteChar: '░',
                hideCursor: true,
            });
            bar.start(100, 0);
            // Simulate upload progress
            for (let i = 0; i <= 100; i += 20) {
                await new Promise(resolve => setTimeout(resolve, 100));
                bar.update(i);
            }
            bar.stop();
            console.log();
        }
        try {
            const result = await api.uploadDoc(id, { filePath, title: title || undefined });
            outputResult(result, globalOpts.format, () => [
                `${chalk.green('✅')} ${chalk.green.bold('Design document uploaded')}`,
                `   File:  ${result.fileName}`,
                `   Size:  ${result.fileSize}`,
                `   Title: ${result.title}`,
            ].join('\n'));
        }
        catch (err) {
            console.error(chalk.red(`Error: ${err.message || err}`));
            process.exit(EXIT_INPUT_ERROR);
        }
    });
}
//# sourceMappingURL=upload-doc.js.map