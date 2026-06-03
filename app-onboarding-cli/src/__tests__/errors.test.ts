import { describe, it, expect } from 'vitest';
import {
  AppError,
  inputError,
  authError,
  notFoundError,
  conflictError,
  rateLimitError,
  serverError,
  networkError,
  stateViolation,
  exitCodeFor,
} from '../domain/errors.js';
import {
  EXIT_INPUT_ERROR,
  EXIT_AUTH_ERROR,
  EXIT_BACKEND_ERROR,
  EXIT_STATE_VIOLATION,
} from '../runtime/exit-codes.js';

describe('AppError', () => {
  it('should create an error with all fields', () => {
    const err = new AppError({
      code: 'SERVER_ERROR',
      message: 'Something broke',
      statusCode: 500,
      retryable: true,
      suggestions: ['Try again later'],
      correlationId: 'abc-123',
    });

    expect(err).toBeInstanceOf(Error);
    expect(err).toBeInstanceOf(AppError);
    expect(err.name).toBe('AppError');
    expect(err.code).toBe('SERVER_ERROR');
    expect(err.message).toBe('Something broke');
    expect(err.statusCode).toBe(500);
    expect(err.retryable).toBe(true);
    expect(err.suggestions).toEqual(['Try again later']);
    expect(err.correlationId).toBe('abc-123');
  });

  it('should default retryable to false and suggestions to empty', () => {
    const err = new AppError({ code: 'UNKNOWN', message: 'test' });
    expect(err.retryable).toBe(false);
    expect(err.suggestions).toEqual([]);
  });

  it('toLogString should include relevant info', () => {
    const err = new AppError({
      code: 'RATE_LIMITED',
      message: 'Too many requests',
      statusCode: 429,
      retryable: true,
      correlationId: 'xyz',
    });
    const log = err.toLogString();
    expect(log).toContain('[RATE_LIMITED]');
    expect(log).toContain('Too many requests');
    expect(log).toContain('HTTP 429');
    expect(log).toContain('corr=xyz');
    expect(log).toContain('[retryable]');
  });
});

describe('Factory helpers', () => {
  it('inputError creates INPUT_VALIDATION', () => {
    const err = inputError('bad input', ['fix it']);
    expect(err.code).toBe('INPUT_VALIDATION');
    expect(err.retryable).toBe(false);
    expect(err.suggestions).toEqual(['fix it']);
  });

  it('authError creates AUTH_REQUIRED for 401', () => {
    const err = authError('no token', 401);
    expect(err.code).toBe('AUTH_REQUIRED');
    expect(err.statusCode).toBe(401);
  });

  it('authError creates AUTH_FORBIDDEN for 403', () => {
    const err = authError('denied', 403);
    expect(err.code).toBe('AUTH_FORBIDDEN');
  });

  it('notFoundError includes the id', () => {
    const err = notFoundError('my-app');
    expect(err.code).toBe('NOT_FOUND');
    expect(err.message).toContain('my-app');
    expect(err.statusCode).toBe(404);
  });

  it('conflictError', () => {
    const err = conflictError('already exists');
    expect(err.code).toBe('CONFLICT');
    expect(err.statusCode).toBe(409);
  });

  it('rateLimitError is retryable', () => {
    const err = rateLimitError(5000);
    expect(err.code).toBe('RATE_LIMITED');
    expect(err.retryable).toBe(true);
    expect(err.suggestions[0]).toContain('5');
  });

  it('serverError maps status codes', () => {
    expect(serverError('bad gw', 502).code).toBe('BAD_GATEWAY');
    expect(serverError('down', 503).code).toBe('SERVICE_UNAVAILABLE');
    expect(serverError('oops', 500).code).toBe('SERVER_ERROR');
  });

  it('networkError is retryable', () => {
    const err = networkError('ECONNREFUSED');
    expect(err.code).toBe('NETWORK_ERROR');
    expect(err.retryable).toBe(true);
  });

  it('stateViolation', () => {
    const err = stateViolation('ring not ready', ['wait']);
    expect(err.code).toBe('STATE_VIOLATION');
    expect(err.suggestions).toEqual(['wait']);
  });
});

describe('exitCodeFor', () => {
  it('maps AppError codes to exit codes', () => {
    expect(exitCodeFor(inputError('x'))).toBe(EXIT_INPUT_ERROR);
    expect(exitCodeFor(authError('x', 401))).toBe(EXIT_AUTH_ERROR);
    expect(exitCodeFor(notFoundError('x'))).toBe(EXIT_INPUT_ERROR);
    expect(exitCodeFor(conflictError('x'))).toBe(EXIT_STATE_VIOLATION);
    expect(exitCodeFor(serverError('x'))).toBe(EXIT_BACKEND_ERROR);
    expect(exitCodeFor(networkError('x'))).toBe(EXIT_BACKEND_ERROR);
    expect(exitCodeFor(stateViolation('x'))).toBe(EXIT_STATE_VIOLATION);
  });

  it('returns BACKEND_ERROR for non-AppError', () => {
    expect(exitCodeFor(new Error('random'))).toBe(EXIT_BACKEND_ERROR);
    expect(exitCodeFor('string error')).toBe(EXIT_BACKEND_ERROR);
  });
});
