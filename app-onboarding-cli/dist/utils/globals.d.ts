import type { GlobalOptions } from '../types/index.js';
import { Command } from 'commander';
/** Add global options to a subcommand so they work in any position */
export declare function addGlobalOptions(cmd: Command): Command;
export declare function getGlobalOptions(cmd: Command): GlobalOptions;
export declare function isInteractive(opts: GlobalOptions): boolean;
//# sourceMappingURL=globals.d.ts.map