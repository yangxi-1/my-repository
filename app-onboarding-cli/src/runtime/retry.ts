import { AppError } from '../domain/errors.js';

export interface RetryOptions {
  maxRetries?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  jitter?: boolean;
}

function delay(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

/**
 * Execute an async operation with exponential backoff retry.
 * Only retries if the error is an AppError with retryable=true.
 */
export async function withRetry<T>(
  fn: () => Promise<T>,
  opts: RetryOptions = {},
): Promise<T> {
  const {
    maxRetries = 3,
    baseDelayMs = 1000,
    maxDelayMs = 30000,
    jitter = true,
  } = opts;

  for (let attempt = 0; ; attempt += 1) {
    try {
      return await fn();
    } catch (error) {
      if (!(error instanceof AppError) || !error.retryable || attempt >= maxRetries) {
        throw error;
      }

      const retryDelay = Math.min(baseDelayMs * 2 ** attempt, maxDelayMs);
      const jitterDelay = jitter ? Math.floor(Math.random() * retryDelay) : 0;
      await delay(retryDelay + jitterDelay);
    }
  }
}
