import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { AppError } from '../domain/errors.js';

const axiosMocks = vi.hoisted(() => ({
  create: vi.fn(),
  get: vi.fn(),
  post: vi.fn(),
  requestUse: vi.fn(),
}));

vi.mock('axios', () => ({
  default: {
    create: axiosMocks.create,
  },
}));

import {
  extractError,
  GUID_RE,
  HttpTransport,
  normalizeLookupList,
} from '../adapters/api/http-transport.js';

function makeAxiosError(status: number, data?: any): any {
  const err = new Error(`Request failed with status code ${status}`) as any;
  err.isAxiosError = true;
  err.response = { status, statusText: 'Error', data, headers: {} };
  err.config = { baseURL: 'https://test.com' };
  return err;
}

describe('HttpTransport', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    axiosMocks.create.mockReset();
    axiosMocks.get.mockReset();
    axiosMocks.post.mockReset();
    axiosMocks.requestUse.mockReset();
    axiosMocks.create.mockReturnValue({
      get: axiosMocks.get,
      post: axiosMocks.post,
      defaults: {
        baseURL: 'https://api.example.com/root/api/appOnboarding',
      },
      interceptors: {
        request: {
          use: axiosMocks.requestUse,
        },
      },
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('creates axios instance with correct baseURL and timeout', () => {
    new HttpTransport({ baseUrl: 'https://api.example.com/root/' });

    expect(axiosMocks.create).toHaveBeenCalledWith({
      baseURL: 'https://api.example.com/root/api/appOnboarding',
      timeout: 120000,
      headers: { 'Content-Type': 'application/json' },
    });
  });

  it('get() returns data from successful response', async () => {
    const transport = new HttpTransport({ baseUrl: 'https://api.example.com/root' });
    axiosMocks.get.mockResolvedValue({ data: { ok: true } });

    await expect(transport.get('/status', { id: '123' })).resolves.toEqual({ ok: true });
    expect(axiosMocks.get).toHaveBeenCalledWith('/status', { params: { id: '123' } });
  });

  it('post() returns data from successful response', async () => {
    const transport = new HttpTransport({ baseUrl: 'https://api.example.com/root' });
    axiosMocks.post.mockResolvedValue({ data: { created: true } });

    await expect(transport.post('/apps', { name: 'demo' })).resolves.toEqual({ created: true });
    expect(axiosMocks.post).toHaveBeenCalledWith('/apps', { name: 'demo' }, undefined);
  });

  it('resolveId() returns id as-is for non-GUID strings', async () => {
    const transport = new HttpTransport({ baseUrl: 'https://api.example.com/root' });
    const getSpy = vi.spyOn(transport, 'get');
    const id = 'demo-app';

    expect(GUID_RE.test(id)).toBe(false);
    await expect(transport.resolveId(id)).resolves.toBe(id);
    expect(getSpy).not.toHaveBeenCalled();
  });

  it('normalizeLookupList() extracts names from various response shapes', () => {
    expect(normalizeLookupList([
      { Name: 'Alpha' },
      { name: 'Beta' },
      { accountName: 'Gamma' },
      'Delta',
      { projectName: 'Epsilon' },
      { name: 'Beta' },
      { empty: true },
    ], [])).toEqual(['Alpha', 'Beta', 'Gamma', 'Delta', 'Epsilon']);

    expect(normalizeLookupList({
      Results: [
        { repositoryName: 'RepoOne' },
        { repoName: 'RepoTwo' },
        { customName: 'RepoThree' },
      ],
    }, ['customName'])).toEqual(['RepoOne', 'RepoTwo', 'RepoThree']);
  });

  it('baseUrlFor() correctly replaces API path prefix', () => {
    const transport = new HttpTransport({ baseUrl: 'https://api.example.com/root/' });

    expect(transport.baseUrlFor('/api/substrateMcp')).toBe('https://api.example.com/root/api/substrateMcp');
  });
});

describe('extractError', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('maps AxiosError 401 to AUTH_REQUIRED', () => {
    const error = extractError(makeAxiosError(401, { message: 'Login required' }));

    expect(error).toBeInstanceOf(AppError);
    expect(error.code).toBe('AUTH_REQUIRED');
  });

  it('maps AxiosError 403 to AUTH_FORBIDDEN', () => {
    const error = extractError(makeAxiosError(403, { message: 'Forbidden' }));

    expect(error.code).toBe('AUTH_FORBIDDEN');
  });

  it('maps AxiosError 404 to NOT_FOUND', () => {
    const error = extractError(makeAxiosError(404, { message: 'Missing' }));

    expect(error.code).toBe('NOT_FOUND');
  });

  it('maps AxiosError 429 to RATE_LIMITED and retryable', () => {
    const error = extractError(makeAxiosError(429));

    expect(error.code).toBe('RATE_LIMITED');
    expect(error.retryable).toBe(true);
  });

  it('maps AxiosError 500 to SERVER_ERROR and retryable', () => {
    const error = extractError(makeAxiosError(500, { message: 'Backend down' }));

    expect(error.code).toBe('SERVER_ERROR');
    expect(error.retryable).toBe(true);
  });

  it('maps network AxiosError with no response to NETWORK_ERROR', () => {
    const err = new Error('socket hang up') as any;
    err.isAxiosError = true;
    err.config = { baseURL: 'https://test.com' };

    const error = extractError(err);

    expect(error.code).toBe('NETWORK_ERROR');
  });

  it('maps non-axios Error to UNKNOWN', () => {
    const error = extractError(new Error('boom'));

    expect(error.code).toBe('UNKNOWN');
    expect(error.message).toBe('boom');
  });
});
