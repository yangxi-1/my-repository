import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppError } from '../domain/errors.js';
import { withRetry } from '../runtime/retry.js';

function retryableError(message = 'retry me') {
  return new AppError({
    code: 'NETWORK_ERROR',
    message,
    retryable: true,
  });
}

describe('withRetry', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('succeeds on first try without retrying', async () => {
    const fn = vi.fn().mockResolvedValue('ok');

    await expect(withRetry(fn)).resolves.toBe('ok');
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it('retries retryable errors up to maxRetries', async () => {
    vi.useFakeTimers();
    const fn = vi.fn()
      .mockRejectedValueOnce(retryableError('first'))
      .mockRejectedValueOnce(retryableError('second'))
      .mockResolvedValue('ok');

    const promise = withRetry(fn, { maxRetries: 3, baseDelayMs: 10, jitter: false });
    await vi.advanceTimersByTimeAsync(30);

    await expect(promise).resolves.toBe('ok');
    expect(fn).toHaveBeenCalledTimes(3);
  });

  it('does not retry non-retryable errors', async () => {
    const error = new AppError({ code: 'UNKNOWN', message: 'stop', retryable: false });
    const fn = vi.fn().mockRejectedValue(error);

    await expect(withRetry(fn)).rejects.toBe(error);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it('respects the maxRetries limit', async () => {
    vi.useFakeTimers();
    const error = retryableError('always fails');
    const fn = vi.fn().mockRejectedValue(error);

    const promise = withRetry(fn, { maxRetries: 2, baseDelayMs: 10, jitter: false });
    const assertion = expect(promise).rejects.toBe(error);
    await vi.advanceTimersByTimeAsync(30);

    await assertion;
    expect(fn).toHaveBeenCalledTimes(3);
  });

  it('uses exponential backoff between retries', async () => {
    vi.useFakeTimers();
    const fn = vi.fn().mockRejectedValue(retryableError());

    const promise = withRetry(fn, { maxRetries: 3, baseDelayMs: 100, jitter: false }).catch(() => undefined);

    expect(fn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(99);
    expect(fn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(fn).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(199);
    expect(fn).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(fn).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(399);
    expect(fn).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(1);
    expect(fn).toHaveBeenCalledTimes(4);

    await promise;
  });
});
