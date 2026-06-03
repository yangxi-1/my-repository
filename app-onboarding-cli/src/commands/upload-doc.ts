import { Command } from 'commander';
import chalk from 'chalk';
import cliProgress from 'cli-progress';
import { basename } from 'node:path';
import type { IApiClient } from '../ports/api-client.js';
import { getGlobalOptions, isInteractive, addGlobalOptions } from '../runtime/globals.js';
import { outputResult } from '../ui/formatter.js';
import { promptInput } from '../ui/prompts.js';
import { inputError } from '../domain/errors.js';
import { handleCommandError } from '../runtime/handle-error.js';

export function registerUploadDocCommand(program: Command, api: IApiClient): void {
  const cmd = program
    .command('upload-doc')
    .description('Upload design document')
    .argument('<id>', 'App ID or Identifier')
    .option('--file <path>', 'Path to design document file')
    .option('--title <text>', 'Document title (defaults to filename)');

  addGlobalOptions(cmd);

  cmd.action(async (id: string, opts: Record<string, string>) => {
    const globalOpts = getGlobalOptions(program);

    try {
      let filePath = opts.file;
      let title = opts.title;

      if (!filePath) {
        if (!isInteractive(globalOpts)) {
          throw inputError('--file is required in non-interactive mode.');
        }
        filePath = await promptInput('File path:');
      }

      if (!filePath) {
        throw inputError('--file is required.');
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

      const result = await api.uploadDoc(id, { filePath, title: title || undefined });

      outputResult(result, globalOpts.format, () => [
        `${chalk.green('✅')} ${chalk.green.bold('Design document uploaded')}`,
        `   File:  ${result.fileName}`,
        `   Size:  ${result.fileSize}`,
        `   Title: ${result.title}`,
      ].join('\n'));
    } catch (err) {
      handleCommandError(err);
    }
  });
}
