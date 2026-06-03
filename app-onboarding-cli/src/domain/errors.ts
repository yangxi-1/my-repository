/**
 * Structured error types for the CLI.
 *
 * Every error carries a machine-readable code, optional HTTP status,
 * retryability flag, and user-facing suggestions so that callers can
 * decide whether to retry, which exit code to use, and what guidance
 * to show to the user.
 */

// ───── Error codes ─────

export type ErrorCode =
  // Client / input errors
  | 'INPUT_VALIDATION'
  | 'MISSING_ARGUMENT'
  | 'INVALID_IDENTIFIER'
  // Auth errors
  | 'AUTH_REQUIRED'
  | 'AUTH_EXPIRED'
  | 'AUTH_FORBIDDEN'
  // Backend errors
  | 'NOT_FOUND'
  | 'CONFLICT'
  | 'RATE_LIMITED'
  | 'SERVER_ERROR'
  | 'BAD_GATEWAY'
  | 'SERVICE_UNAVAILABLE'
  // Network errors
  | 'NETWORK_ERROR'
  | 'TIMEOUT'
  // State / workflow errors
  | 'STATE_VIOLATION'
  | 'PRECONDITION_FAILED'
  // Catch-all
  | 'UNKNOWN';

// ───── Error class ─────

export interface AppErrorOptions {
  code: ErrorCode;
  message: string;
  /** HTTP status code (when originating from an API call) */
  statusCode?: number;
  /** Whether the caller may retry the same operation */
  retryable?: boolean;
  /** Human-readable suggestions for recovery */
  suggestions?: string[];
  /** Correlation / request ID for support escalation */
  correlationId?: string;
  /** Original error, if wrapping */
  cause?: unknown;
}

export class AppError extends Error {
  readonly code: ErrorCode;
  readonly statusCode?: number;
  readonly retryable: boolean;
  readonly suggestions: string[];
  readonly correlationId?: string;

  constructor(opts: AppErrorOptions) {
    super(opts.message);
    this.name = 'AppError';
    this.code = opts.code;
    this.statusCode = opts.statusCode;
    this.retryable = opts.retryable ?? false;
    this.suggestions = opts.suggestions ?? [];
    this.correlationId = opts.correlationId;
    if (opts.cause) {
      this.cause = opts.cause;
    }
  }

  /** Compact one-liner for logging */
  toLogString(): string {
    const parts = [`[${this.code}]`, this.message];
    if (this.statusCode) parts.push(`(HTTP ${this.statusCode})`);
    if (this.correlationId) parts.push(`corr=${this.correlationId}`);
    if (this.retryable) parts.push('[retryable]');
    return parts.join(' ');
  }
}

// ───── Factory helpers ─────

export function inputError(message: string, suggestions?: string[]): AppError {
  return new AppError({ code: 'INPUT_VALIDATION', message, suggestions });
}

export function authError(message: string, statusCode?: number): AppError {
  return new AppError({
    code: statusCode === 403 ? 'AUTH_FORBIDDEN' : 'AUTH_REQUIRED',
    message,
    statusCode,
    suggestions: [
      'Run "devx app login" to authenticate',
      'Or pass --skip-auth for local testing',
    ],
  });
}

export function notFoundError(id: string): AppError {
  return new AppError({
    code: 'NOT_FOUND',
    message: `Application "${id}" not found`,
    statusCode: 404,
    suggestions: [
      'Verify the App ID or Identifier is correct',
      'Run "devx app create" to register a new application',
    ],
  });
}

export function conflictError(message: string): AppError {
  return new AppError({ code: 'CONFLICT', message, statusCode: 409 });
}

export function rateLimitError(retryAfterMs?: number): AppError {
  const suggestions = retryAfterMs
    ? [`Wait ${Math.ceil(retryAfterMs / 1000)}s before retrying`]
    : ['Wait a moment and try again'];
  return new AppError({
    code: 'RATE_LIMITED',
    message: 'API rate limit exceeded',
    statusCode: 429,
    retryable: true,
    suggestions,
  });
}

export function serverError(message: string, statusCode = 500, correlationId?: string): AppError {
  return new AppError({
    code: statusCode === 502 ? 'BAD_GATEWAY'
        : statusCode === 503 ? 'SERVICE_UNAVAILABLE'
        : 'SERVER_ERROR',
    message,
    statusCode,
    retryable: true,
    correlationId,
    suggestions: ['The backend may be temporarily unavailable — try again shortly'],
  });
}

export function networkError(message: string, cause?: unknown): AppError {
  return new AppError({
    code: 'NETWORK_ERROR',
    message,
    retryable: true,
    cause,
    suggestions: ['Check your network connection and VPN status'],
  });
}

export function stateViolation(message: string, suggestions?: string[]): AppError {
  return new AppError({ code: 'STATE_VIOLATION', message, suggestions });
}

// ───── Error-code → exit-code mapping ─────

import {
  EXIT_SUCCESS,
  EXIT_INPUT_ERROR,
  EXIT_STATE_VIOLATION,
  EXIT_BACKEND_ERROR,
  EXIT_AUTH_ERROR,
} from '../runtime/exit-codes.js';

const EXIT_CODE_MAP: Partial<Record<ErrorCode, number>> = {
  INPUT_VALIDATION: EXIT_INPUT_ERROR,
  MISSING_ARGUMENT: EXIT_INPUT_ERROR,
  INVALID_IDENTIFIER: EXIT_INPUT_ERROR,
  AUTH_REQUIRED: EXIT_AUTH_ERROR,
  AUTH_EXPIRED: EXIT_AUTH_ERROR,
  AUTH_FORBIDDEN: EXIT_AUTH_ERROR,
  NOT_FOUND: EXIT_INPUT_ERROR,
  CONFLICT: EXIT_STATE_VIOLATION,
  STATE_VIOLATION: EXIT_STATE_VIOLATION,
  PRECONDITION_FAILED: EXIT_STATE_VIOLATION,
  RATE_LIMITED: EXIT_BACKEND_ERROR,
  SERVER_ERROR: EXIT_BACKEND_ERROR,
  BAD_GATEWAY: EXIT_BACKEND_ERROR,
  SERVICE_UNAVAILABLE: EXIT_BACKEND_ERROR,
  NETWORK_ERROR: EXIT_BACKEND_ERROR,
  TIMEOUT: EXIT_BACKEND_ERROR,
  UNKNOWN: EXIT_BACKEND_ERROR,
};

/** Map an AppError (or any error) to a numeric exit code */
export function exitCodeFor(err: unknown): number {
  if (err instanceof AppError) {
    return EXIT_CODE_MAP[err.code] ?? EXIT_BACKEND_ERROR;
  }
  return EXIT_BACKEND_ERROR;
}
