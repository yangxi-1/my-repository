/**
 * Unified error handler for CLI commands.
 *
 * Replaces the duplicated try/catch + console.error + process.exit pattern
 * found across every command file.
 */

import chalk from 'chalk';
import { AppError, type ErrorCode, exitCodeFor } from '../domain/errors.js';

export interface HandleErrorOptions {
  /** When true, print suggestions from AppError (default: true) */
  showSuggestions?: boolean;
  /** When true, print correlation ID if present (default: true) */
  showCorrelationId?: boolean;
}

/**
 * Print a structured error message and exit with the correct code.
 *
 * Usage in commands:
 * ```ts
 * try { ... } catch (err) { handleCommandError(err); }
 * ```
 */
export function handleCommandError(err: unknown, opts: HandleErrorOptions = {}): never {
  const { showSuggestions = true, showCorrelationId = true } = opts;

  // Normalize plain objects thrown by mock client (e.g. { code: 'NOT_FOUND', message: '...' })
  const appErr = toAppError(err);

  // Primary error line
  console.error(chalk.red(`Error [${appErr.code}]: ${appErr.message}`));

  // Suggestions
  if (showSuggestions && appErr.suggestions.length > 0) {
    console.error();
    for (const s of appErr.suggestions) {
      console.error(chalk.dim(`  💡 ${s}`));
    }
  }

  // Correlation ID for support
  if (showCorrelationId && appErr.correlationId) {
    console.error(chalk.dim(`\n  Correlation ID: ${appErr.correlationId}`));
  }

  // Retryable hint
  if (appErr.retryable) {
    console.error(chalk.dim('\n  This error may be transient — retrying could help.'));
  }

  process.exit(exitCodeFor(appErr));
}

/**
 * Convert any thrown value into an AppError.
 * Handles: AppError, Error, plain objects with code/message, and strings.
 */
function toAppError(err: unknown): AppError {
  if (err instanceof AppError) return err;

  // Plain objects thrown by mock client or similar: { code: 'NOT_FOUND', message: '...' }
  if (err && typeof err === 'object' && 'code' in err && 'message' in err) {
    const obj = err as { code: string; message: string };
    const codeMap: Record<string, ErrorCode> = {
      NOT_FOUND: 'NOT_FOUND',
      RING_LOCKED: 'STATE_VIOLATION',
      SETUP_INCOMPLETE: 'STATE_VIOLATION',
      PRECONDITION_FAILED: 'PRECONDITION_FAILED',
      TIMEOUT: 'TIMEOUT',
      NETWORK_ERROR: 'NETWORK_ERROR',
      SERVER_ERROR: 'SERVER_ERROR',
    };
    return new AppError({
      code: codeMap[obj.code] || 'UNKNOWN',
      message: obj.message,
    });
  }

  if (err instanceof Error) {
    return new AppError({ code: 'UNKNOWN', message: err.message, cause: err });
  }

  return new AppError({ code: 'UNKNOWN', message: String(err) });
}
