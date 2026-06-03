import type { GlobalOptions, OutputFormat } from '../domain/types.js';
import { Command, Option } from 'commander';

/** Add global options to a subcommand so they work in any position */
export function addGlobalOptions(cmd: Command): Command {
  return cmd
    .addOption(new Option('--format <format>', 'Output format: text | json | table').default('text').hideHelp())
    .addOption(new Option('--non-interactive', 'Fail fast if required input missing').default(false).hideHelp())
    .addOption(new Option('--verbose', 'Show raw API request/response').default(false).hideHelp());
}

export function getGlobalOptions(cmd: Command): GlobalOptions {
  const opts = cmd.optsWithGlobals();
  return {
    format: (opts.format || 'text') as OutputFormat,
    nonInteractive: opts.nonInteractive || false,
    verbose: opts.verbose || false,
  };
}

export function isInteractive(opts: GlobalOptions): boolean {
  return !opts.nonInteractive;
}
