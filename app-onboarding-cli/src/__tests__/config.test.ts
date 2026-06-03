import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { ConfigManager } from '../config/index.js';

describe('ConfigManager', () => {
  const originalEnv = { ...process.env };

  beforeEach(() => {
    // Clear relevant env vars before each test
    delete process.env.DEVX_API_URL;
    delete process.env.DEVX_ENV;
    delete process.env.AZURE_TENANT_ID;
    delete process.env.AZURE_CLIENT_ID;
    delete process.env.API_SCOPE;
    delete process.env.AUTH_FLOW;
    delete process.env.SKIP_AUTH;
  });

  afterEach(() => {
    // Restore original env
    for (const key of Object.keys(process.env)) {
      if (!(key in originalEnv)) delete process.env[key];
    }
    Object.assign(process.env, originalEnv);
  });

  describe('defaults', () => {
    it('resolves built-in defaults when no overrides', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve();

      expect(config.env.value).toBe('ppe');
      expect(config.env.source).toBe('default');
      expect(config.apiUrl.value).toContain('ppe');
      expect(config.mock.value).toBe(false);
      expect(config.skipAuth.value).toBe(false);
      expect(config.authFlow.value).toBe('az-cli');
      expect(config.authFlow.source).toBe('default');
      expect(config.tenantId.source).toBe('default');
      expect(config.clientId.source).toBe('default');
    });
  });

  describe('CLI flag priority', () => {
    it('--api-url overrides everything', () => {
      process.env.DEVX_API_URL = 'https://env-url.example.com';
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ apiUrl: 'https://cli-url.example.com' });

      expect(config.apiUrl.value).toBe('https://cli-url.example.com');
      expect(config.apiUrl.source).toBe('cli');
    });

    it('--env overrides default', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ env: 'prod' });

      expect(config.env.value).toBe('prod');
      expect(config.env.source).toBe('cli');
      expect(config.apiUrl.value).toContain('substratedevcenterbackend.devx');
    });

    it('--mock flag is respected', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ mock: true });

      expect(config.mock.value).toBe(true);
      expect(config.mock.source).toBe('cli');
    });

    it('--skip-auth flag is respected', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ skipAuth: true });

      expect(config.skipAuth.value).toBe(true);
      expect(config.skipAuth.source).toBe('cli');
    });
  });

  describe('environment variable priority', () => {
    it('DEVX_API_URL overrides default', () => {
      process.env.DEVX_API_URL = 'https://custom.example.com';
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve();

      expect(config.apiUrl.value).toBe('https://custom.example.com');
      expect(config.apiUrl.source).toBe('env');
    });

    it('AZURE_TENANT_ID overrides default', () => {
      process.env.AZURE_TENANT_ID = 'custom-tenant';
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve();

      expect(config.tenantId.value).toBe('custom-tenant');
      expect(config.tenantId.source).toBe('env');
    });

    it('AUTH_FLOW env var is recognized', () => {
      process.env.AUTH_FLOW = 'browser';
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve();

      expect(config.authFlow.value).toBe('browser');
      expect(config.authFlow.source).toBe('env');
    });

    it('DEVX_ENV env var sets environment', () => {
      process.env.DEVX_ENV = 'local';
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve();

      expect(config.env.value).toBe('local');
      expect(config.env.source).toBe('env');
    });
  });

  describe('TLS configuration', () => {
    it('disables TLS for ppe', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ env: 'ppe' });
      expect(config.tlsRejectUnauthorized.value).toBe(false);
    });

    it('disables TLS for local', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ env: 'local' });
      expect(config.tlsRejectUnauthorized.value).toBe(false);
    });

    it('enables TLS for prod', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ env: 'prod' });
      expect(config.tlsRejectUnauthorized.value).toBe(true);
    });
  });

  describe('explain', () => {
    it('returns readable explanation', () => {
      const mgr = new ConfigManager();
      mgr.load();
      const config = mgr.resolve({ env: 'prod' });
      const output = mgr.explain(config);

      expect(output).toContain('Configuration:');
      expect(output).toContain('Environment');
      expect(output).toContain('prod');
      expect(output).toContain('CLI flag');
      expect(output).toContain('built-in default');
    });
  });

  describe('environments', () => {
    it('lists valid environments', () => {
      const mgr = new ConfigManager();
      expect(mgr.environments).toEqual(['local', 'ppe', 'prod']);
    });
  });
});
