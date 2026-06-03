import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const identityMocks = vi.hoisted(() => ({
  AzureCliCredential: vi.fn(),
  DeviceCodeCredential: vi.fn(),
  InteractiveBrowserCredential: vi.fn(),
  cliGetToken: vi.fn(),
  deviceGetToken: vi.fn(),
  browserGetToken: vi.fn(),
}));

const fsMocks = vi.hoisted(() => ({
  writeFileSync: vi.fn(),
  readFile: vi.fn(),
  mkdir: vi.fn(),
  rm: vi.fn(),
}));

vi.mock('@azure/identity', () => {
  identityMocks.AzureCliCredential.mockImplementation(function AzureCliCredential() {
    return {
      getToken: identityMocks.cliGetToken,
    };
  });
  identityMocks.DeviceCodeCredential.mockImplementation(function DeviceCodeCredential() {
    return {
      getToken: identityMocks.deviceGetToken,
    };
  });
  identityMocks.InteractiveBrowserCredential.mockImplementation(function InteractiveBrowserCredential() {
    return {
      getToken: identityMocks.browserGetToken,
    };
  });

  return {
    AzureCliCredential: identityMocks.AzureCliCredential,
    DeviceCodeCredential: identityMocks.DeviceCodeCredential,
    InteractiveBrowserCredential: identityMocks.InteractiveBrowserCredential,
  };
});

vi.mock('node:fs', () => ({
  writeFileSync: fsMocks.writeFileSync,
}));

vi.mock('node:fs/promises', () => ({
  readFile: fsMocks.readFile,
  mkdir: fsMocks.mkdir,
  rm: fsMocks.rm,
}));

import { AzureAuthProvider } from '../adapters/auth/azure-auth.js';

describe('AzureAuthProvider', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2025-01-01T00:00:00Z'));
    vi.restoreAllMocks();

    identityMocks.AzureCliCredential.mockClear();
    identityMocks.DeviceCodeCredential.mockClear();
    identityMocks.InteractiveBrowserCredential.mockClear();
    identityMocks.cliGetToken.mockReset();
    identityMocks.deviceGetToken.mockReset();
    identityMocks.browserGetToken.mockReset();
    fsMocks.writeFileSync.mockReset();
    fsMocks.readFile.mockReset();
    fsMocks.mkdir.mockReset();
    fsMocks.rm.mockReset();

    identityMocks.cliGetToken.mockResolvedValue({
      token: 'test-token',
      expiresOnTimestamp: Date.now() + 60 * 60 * 1000,
    });
    identityMocks.deviceGetToken.mockResolvedValue({
      token: 'dc-token',
      expiresOnTimestamp: Date.now() + 60 * 60 * 1000,
    });
    identityMocks.browserGetToken.mockResolvedValue({
      token: 'browser-token',
      expiresOnTimestamp: Date.now() + 60 * 60 * 1000,
    });
    fsMocks.readFile.mockRejectedValue(new Error('cache miss'));
    fsMocks.mkdir.mockResolvedValue(undefined);
    fsMocks.rm.mockResolvedValue(undefined);
    fsMocks.writeFileSync.mockImplementation(() => undefined);
    vi.spyOn(console, 'log').mockImplementation(() => undefined);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function createProvider(flow: 'az-cli' | 'device-code' | 'browser' = 'az-cli') {
    return new AzureAuthProvider({
      tenantId: 'tenant-id',
      clientId: 'client-id',
      scopes: ['https://management.azure.com/.default'],
      flow,
    });
  }

  it('getToken() returns cached token when not expired', async () => {
    const provider = createProvider();
    (provider as any).cachedToken = {
      token: 'cached-token',
      expiresOnTimestamp: Date.now() + 6 * 60 * 1000,
    };

    await expect(provider.getToken()).resolves.toBe('cached-token');
    expect(identityMocks.cliGetToken).not.toHaveBeenCalled();
    expect(fsMocks.readFile).not.toHaveBeenCalled();
  });

  it('getToken() requests new token when cache expired', async () => {
    const provider = createProvider();
    (provider as any).cachedToken = {
      token: 'expired-token',
      expiresOnTimestamp: Date.now() + 4 * 60 * 1000,
    };

    await expect(provider.getToken()).resolves.toBe('test-token');
    expect(identityMocks.cliGetToken).toHaveBeenCalledWith(['https://management.azure.com/.default']);
    expect(fsMocks.mkdir).toHaveBeenCalled();
    expect(fsMocks.writeFileSync).toHaveBeenCalled();
  });

  it('isAuthenticated() returns true when token available', async () => {
    const provider = createProvider();

    await expect(provider.isAuthenticated()).resolves.toBe(true);
  });

  it('isAuthenticated() returns false when token acquisition fails', async () => {
    const provider = createProvider();
    identityMocks.cliGetToken.mockRejectedValue(new Error('denied'));

    await expect(provider.isAuthenticated()).resolves.toBe(false);
  });

  it('login() resets credential and cached token, then acquires new token', async () => {
    const provider = createProvider();
    const oldCredential = { getToken: vi.fn() };
    (provider as any).credential = oldCredential;
    (provider as any).cachedToken = {
      token: 'old-token',
      expiresOnTimestamp: Date.now() + 10 * 60 * 1000,
    };

    await provider.login();

    expect((provider as any).credential).not.toBe(oldCredential);
    expect((provider as any).cachedToken).toMatchObject({ token: 'test-token' });
    expect(identityMocks.cliGetToken).toHaveBeenCalledTimes(1);
  });

  it('logout() clears credential and cached token', async () => {
    const provider = createProvider();
    (provider as any).credential = { getToken: vi.fn() };
    (provider as any).cachedToken = {
      token: 'token',
      expiresOnTimestamp: Date.now() + 10 * 60 * 1000,
    };

    await provider.logout();

    expect((provider as any).credential).toBeNull();
    expect((provider as any).cachedToken).toBeNull();
    expect(fsMocks.rm).toHaveBeenCalled();
  });

  it("getCredential() creates AzureCliCredential for 'az-cli' flow", () => {
    const provider = createProvider('az-cli');

    const credential = (provider as any).getCredential();

    expect(credential).toBeDefined();
    expect(identityMocks.AzureCliCredential).toHaveBeenCalledWith({ tenantId: 'tenant-id' });
  });

  it("getCredential() creates DeviceCodeCredential for 'device-code' flow", () => {
    const provider = createProvider('device-code');

    const credential = (provider as any).getCredential();

    expect(credential).toBeDefined();
    expect(identityMocks.DeviceCodeCredential).toHaveBeenCalledWith(expect.objectContaining({
      tenantId: 'tenant-id',
      clientId: 'client-id',
      userPromptCallback: expect.any(Function),
    }));
  });

  it("getCredential() creates InteractiveBrowserCredential for 'browser' flow", () => {
    const provider = createProvider('browser');

    const credential = (provider as any).getCredential();

    expect(credential).toBeDefined();
    expect(identityMocks.InteractiveBrowserCredential).toHaveBeenCalledWith({
      tenantId: 'tenant-id',
      clientId: 'client-id',
      redirectUri: 'http://localhost:44328',
    });
  });
});
